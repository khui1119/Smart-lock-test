"""Authenticated HTTP hub. Device code is imported only by Windows executors."""
from __future__ import annotations

import base64
import gzip
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import shutil
import threading
import time
import zipfile
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from automation.cloud_database import connect_database
from automation.cloud_content import CloudContent
from automation.device_profiles import ProfileError
from automation.protocol_catalog import CatalogError
from automation.runtime_paths import read_resource_bytes

from automation.cloud_protocol import MAX_BODY, MAX_REPORT_BYTES, VERSION, BRIDGE_MQTT_PATH, allowed_request, json_bytes, safe_report_path


class HubError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000).hex()


@dataclass
class Job:
    user: int
    agent: str
    boot: str
    method: str
    path: str
    body: dict
    id: str = field(default_factory=lambda: secrets.token_hex(16))
    created: float = field(default_factory=time.time)
    state: str = "queued"
    result: dict | None = None


class Hub:
    """One user owns one executor; bindings never come from a device request body."""
    def __init__(self, root: Path, request_timeout: float = 3600, offline_after: float = 45, recover: bool = True, settings=None):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = connect_database(self.root, {"engine": settings.database, "mysql": settings.mysql} if settings else None)
        self.cv = threading.Condition(threading.RLock())
        self.request_timeout = request_timeout
        self.offline_after = offline_after
        self.sessions: dict[str, tuple[int, float]] = {}
        self.pairings: dict[str, tuple[int, float]] = {}
        self.online: dict[str, tuple[str, float]] = {}
        self.jobs: dict[str, Job] = {}
        self.mqtt_sessions: dict[str, int] = {}
        self.listen_sessions: dict[str, int] = {}
        self.attempts: dict[str, list[float]] = {}
        self.db.initialize(recover=recover)
        try:
            self.content = CloudContent(self)
        except Exception:
            self.db.close()
            raise


    def add_user(self, name: str, password: str, role: str = "user") -> None:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", name) or not password:
            raise HubError("用户名须为 1–40 位字母、数字、点、横线；密码不能为空")
        if role not in {"admin", "user"}:
            raise HubError("账号角色无效")
        if name.casefold() == "admin" and role != "admin":
            raise HubError("系统账号 admin 必须使用管理员角色")
        salt = secrets.token_hex(16)
        hashed = password_hash(password, salt)
        with self.cv:
            if name.casefold() == "admin" and self.db.execute("SELECT id FROM users WHERE LOWER(name)=?", ("admin",)).fetchone():
                raise HubError("系统账号 admin 已存在")
            try:
                self.db.execute("INSERT INTO users(name,salt,password,role) VALUES(?,?,?,?)", (name, salt, hashed, role))
                self.db.commit()
            except self.db.integrity_errors as exc:
                self.db.rollback()
                raise HubError("用户名已存在") from exc

    @staticmethod
    def is_system_admin(account) -> bool:
        """The canonical admin login is a protected identity, separate from the admin role."""
        return str(account["name"]).casefold() == "admin"

    def update_user(self, actor: int, target: int, name: str | None = None, role: str | None = None, password: str | None = None) -> None:
        """Update an account without exposing password material or weakening the last admin."""
        if not isinstance(target, int):
            raise HubError("账号编号无效")
        if role is not None and role not in {"admin", "user"}:
            raise HubError("账号角色无效")
        if name is not None and not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", name):
            raise HubError("用户名须为 1–40 位字母、数字、点、横线")
        if password is not None and not password:
            raise HubError("密码不能为空")
        if name is None and role is None and password is None:
            raise HubError("没有需要保存的修改")
        with self.cv:
            account = self.db.execute("SELECT id,name,role FROM users WHERE id=?", (target,)).fetchone()
            if not account:
                raise HubError("账号不存在", 404)
            if self.is_system_admin(account):
                if name is not None and name != account["name"]:
                    raise HubError("系统账号 admin 的用户名不能修改", 409)
                if role is not None and role != "admin":
                    raise HubError("系统账号 admin 必须保留管理员角色", 409)
            elif name is not None and name.casefold() == "admin":
                raise HubError("系统账号 admin 已存在", 409)
            if role is not None and target == actor and role != account["role"]:
                raise HubError("不能修改自己的管理员角色", 409)
            if role == "user" and account["role"] == "admin":
                admins = self.db.execute("SELECT COUNT(*) AS total FROM users WHERE role='admin'").fetchone()["total"]
                if admins <= 1:
                    raise HubError("必须至少保留一个管理员", 409)
            try:
                if name is not None:
                    self.db.execute("UPDATE users SET name=? WHERE id=?", (name, target))
                if role is not None:
                    self.db.execute("UPDATE users SET role=? WHERE id=?", (role, target))
                if password is not None:
                    salt = secrets.token_hex(16)
                    self.db.execute("UPDATE users SET salt=?,password=? WHERE id=?", (salt, password_hash(password, salt), target))
                self.db.commit()
            except self.db.integrity_errors as exc:
                self.db.rollback()
                raise HubError("用户名已存在") from exc
            if password is not None:
                self.sessions = {key: value for key, value in self.sessions.items() if value[0] != target}

    def delete_user(self, actor: int, target: int) -> None:
        if not isinstance(target, int):
            raise HubError("账号编号无效")
        with self.cv:
            account = self.db.execute("SELECT id,name,role FROM users WHERE id=?", (target,)).fetchone()
            if not account:
                raise HubError("账号不存在", 404)
            if self.is_system_admin(account):
                raise HubError("系统账号 admin 不允许删除", 409)
            if target == actor:
                raise HubError("不能删除当前登录账号", 409)
            self.db.begin()
            try:
                self.db.execute("DELETE FROM cloud_documents WHERE owner=?", (target,))
                self.db.execute("DELETE FROM history WHERE user=?", (target,))
                self.db.execute("DELETE FROM agents WHERE user=?", (target,))
                self.db.execute("DELETE FROM users WHERE id=?", (target,))
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise
            self.sessions = {key: value for key, value in self.sessions.items() if value[0] != target}
            self.pairings = {key: value for key, value in self.pairings.items() if value[0] != target}
            self.jobs = {key: value for key, value in self.jobs.items() if value.user != target}
        for directory in (self.root / "reports" / str(target), self.root / "resources" / str(target)):
            shutil.rmtree(directory, ignore_errors=True)

    def users(self) -> list[dict]:
        return [
            {**dict(row), "system": self.is_system_admin(row)}
            for row in self.db.execute("SELECT id,name,role FROM users ORDER BY id")
        ]

    def rate_limit(self, key: str, limit: int = 15) -> None:
        now = time.time()
        with self.cv:
            self.attempts = {k: [t for t in v if t > now - 60] for k, v in self.attempts.items() if v[-1] > now - 60}
            entries = self.attempts.setdefault(key, [])
            if len(entries) >= limit:
                raise HubError("尝试过于频繁，请一分钟后再试", 429)
            entries.append(now)

    def login(self, name: str, password: str) -> str:
        with self.cv:
            row = self.db.execute("SELECT * FROM users WHERE name=?", (name,)).fetchone()
        candidate = password_hash(password, row["salt"] if row else "00" * 16)
        if not row or not hmac.compare_digest(candidate, row["password"]):
            raise HubError("用户名或密码错误", 401)
        token = secrets.token_urlsafe(32)
        with self.cv:
            self.sessions = {k: v for k, v in self.sessions.items() if v[1] > time.time()}
            self.sessions[digest(token)] = (row["id"], time.time() + 12 * 3600)
        return token

    def user_for_session(self, token: str) -> int:
        with self.cv:
            entry = self.sessions.get(digest(token))
            if not entry or entry[1] <= time.time():
                raise HubError("请先登录", 401)
            return entry[0]

    def agent_for_token(self, token: str):
        with self.cv:
            row = self.db.execute("SELECT * FROM agents WHERE token=?", (digest(token),)).fetchone()
            if not row:
                raise HubError("执行端认证失效，请重新配对", 401)
            return row

    def status(self, user: int) -> dict:
        with self.cv:
            account = self.db.execute("SELECT id,name,role FROM users WHERE id=?", (user,)).fetchone()
            agent = self.db.execute("SELECT * FROM agents WHERE user=?", (user,)).fetchone()
            live = self.online.get(agent["id"]) if agent else None
            online = bool(live and time.time() - live[1] < self.offline_after)
            return {"ok": True, "user": account["name"], "userId": user, "role": account["role"], "agent": agent["name"] if agent else None,
                    "online": online, "binding": f"{user}:{agent['id']}:{live[0]}" if online else "",
                    "scope": f"cloud-{user}"}

    def pairing(self, user: int) -> str:
        with self.cv:
            # Replacing a live executor could redirect an old browser's next command.
            if self.status(user)["online"]:
                raise HubError("请先关闭已绑定电脑的执行端，等待离线后再更换", 409)
            self.pairings = {k: v for k, v in self.pairings.items() if v[0] != user and v[1] > time.time()}
            code = secrets.token_hex(6).upper()
            self.pairings[digest(code)] = (user, time.time() + 300)
            return code

    def enroll(self, code: str, name: str, version: int) -> dict:
        if version != VERSION:
            raise HubError("云端与执行端版本不一致，请更新执行端", 409)
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise HubError("执行电脑名称须为 1–80 个字符")
        with self.cv:
            pair = self.pairings.get(digest(code.strip().upper()))
            if not pair or pair[1] <= time.time():
                raise HubError("配对码无效或已过期", 403)
            user = pair[0]
            if self.status(user)["online"]:
                raise HubError("已有执行端在线，请先关闭旧执行端", 409)
            del self.pairings[digest(code.strip().upper())]
            agent, token = secrets.token_hex(16), secrets.token_urlsafe(32)
            self.db.execute("DELETE FROM agents WHERE user=?", (user,))
            self.db.execute("INSERT INTO agents VALUES(?,?,?,?)", (agent, user, digest(token), name.strip()))
            self.db.commit()
            self.cv.notify_all()
            return {"ok": True, "token": token, "agentId": agent, "version": VERSION}

    def _history(self, job: Job) -> None:
        if job.path == BRIDGE_MQTT_PATH:
            return
        self.db.record_history(job)

    def account(self, user: int):
        row = self.db.execute("SELECT id,name,role FROM users WHERE id=?", (user,)).fetchone()
        if not row:
            raise HubError("账号不存在", 404)
        return dict(row)

    def require_admin(self, user: int):
        if self.account(user)["role"] != "admin":
            raise HubError("仅管理员可执行此操作", 403)


    def dispatch(self, user: int, binding: str, method: str, path: str, body: dict) -> dict:
        if not allowed_request(method, path):
            raise HubError("接口不存在或已移除", 404)
        with self.cv:
            status = self.status(user)
            if not status["online"]:
                raise HubError("执行电脑离线，未发送设备请求", 503)
            if not hmac.compare_digest(binding, status["binding"]):
                raise HubError("账号或执行端已变更，请在右上角账号菜单确认连接状态后重试", 409)
            self.jobs = {k: v for k, v in self.jobs.items() if v.created > time.time() - 86400}
            if sum(j.user == user for j in self.jobs.values()) >= 64 or len(self.jobs) >= 512:
                raise HubError("等待中的请求过多，请稍后再试", 429)
            _, agent, boot = binding.split(":")
            job = Job(user, agent, boot, method, path, body)
            if path != BRIDGE_MQTT_PATH:
                request_context = {"profiles": self.content.profiles()}
                if path == "/api/ble/run":
                    request_context["bleCases"] = self.content.catalog(user, "ble")["catalog"]
                    from automation.protocol_catalog_service import empty_document
                    request_context["protocolCatalog"] = self.content.get(0, "protocol-catalog", empty_document())
                self.content.put(user, "request-" + job.id, {"id": job.id, "path": path, "created": job.created,
                                                              "request": body, **request_context})
            self._history(job)
            self.jobs[job.id] = job
            self.cv.notify_all()
            deadline = time.monotonic() + self.request_timeout
            while job.result is None:
                current = self.status(user)
                if time.monotonic() >= deadline or not current["online"] or current["binding"] != binding:
                    delivered = job.state == "delivered"
                    job.state = "unknown" if delivered else "not-sent"
                    job.body = {}
                    self._history(job)
                    if not delivered:
                        self.jobs.pop(job.id, None)
                    raise HubError("执行端断线或请求超时，结果未知；不会自动重发，请核对设备状态" if delivered else "执行端离线或等待超时，请求未发送", 504)
                self.cv.wait(min(1, max(0.01, deadline - time.monotonic())))
            self.jobs.pop(job.id, None)
            return job.result

    def poll(self, token: str, boot: str, capacity: int = 1, wait: float = 20) -> dict:
        if not re.fullmatch(r"[a-f0-9]{32}", boot):
            raise HubError("执行端运行标识无效")
        if not isinstance(capacity, int) or not 0 <= capacity <= 8:
            raise HubError("执行端容量无效")
        deadline = time.monotonic() + wait
        with self.cv:
            while True:
                agent = self.agent_for_token(token)
                previous = self.online.get(agent["id"])
                if previous and previous[0] != boot and time.time() - previous[1] < self.offline_after:
                    raise HubError("同一执行端已有进程在线，请关闭旧进程并等待离线", 409)
                self.online[agent["id"]] = (boot, time.time())
                for job in self.jobs.values():
                    if capacity and job.agent == agent["id"] and job.boot == boot and job.state == "queued":
                        job.state = "delivered"
                        self._history(job)
                        cloud_context = None
                        if job.path != BRIDGE_MQTT_PATH:
                            stored_request = self.content.get(job.user, "request-" + job.id, {})
                            cloud_context = {"profiles": stored_request.get("profiles", self.content.profiles())}
                            if "bleCases" in stored_request:
                                cloud_context["bleCases"] = stored_request["bleCases"]
                        result = {"id": job.id, "method": job.method, "path": job.path, "body": job.body,
                                  "cloudContext": cloud_context}
                        job.body = {}
                        return {"ok": True, "job": result}
                if time.monotonic() >= deadline:
                    return {"ok": True, "job": None}
                self.cv.wait(min(1, deadline - time.monotonic()))

    def complete(self, token: str, boot: str, job_id: str, result: dict, files: list) -> None:
        with self.cv:
            agent = self.agent_for_token(token)
            job = self.jobs.get(job_id)
            if not job or job.agent != agent["id"] or job.boot != boot or job.state not in {"delivered", "unknown"}:
                raise HubError("请求已结束或不属于该执行端", 409)
            if not isinstance(result, dict) or not isinstance(result.get("body"), dict) or result.get("status") not in range(200, 600):
                raise HubError("无效执行结果")
            if not isinstance(files, list) or len(files) > 30:
                raise HubError("无效报告列表")
            from automation.cloud_protocol import REPORT_ROUTES
            if files and job.path not in REPORT_ROUTES:
                raise HubError("此接口不能上传报告")
            total = 0
            decoded = []
            for item in files:
                if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"].startswith(job.id + "/"):
                    raise HubError("无效报告名称")
                path = safe_report_path(self.root / "reports" / str(job.user) / job.id, item["name"][len(job.id) + 1:])
                if path.suffix.lower() not in {".html", ".md", ".json", ".xlsx", ".zip"}:
                    raise HubError("不支持的报告类型")
                data = base64.b64decode(item["data"], validate=True)
                total += len(data)
                if total > MAX_REPORT_BYTES:
                    raise HubError("报告总大小超过 100 MiB")
                decoded.append((path, data))
            for path, data in decoded:
                path.parent.mkdir(parents=True, exist_ok=True)
                temporary = path.with_name(path.name + ".partial")
                temporary.write_bytes(data)
                temporary.replace(path)
            self.content.put(job.user, "result-" + job.id, {"id": job.id, "path": job.path, "result": result, "completed": time.time()})
            job.result = result
            was_unknown = job.state == "unknown"
            job.state = "completed" if result["status"] < 400 and result["body"].get("ok", True) else "failed"
            self._history(job)
            if was_unknown:
                self.jobs.pop(job.id, None)
            self.cv.notify_all()

    def history(self, user: int) -> list:
        with self.cv:
            return [dict(row) for row in self.db.execute("SELECT id,path,created,state FROM history WHERE user=? ORDER BY created DESC LIMIT 30", (user,))]


class HubServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple, hub: Hub, web_root: Path, secure_cookies: bool = False, bridge_path: Path | None = None):
        self.hub, self.web_root, self.secure_cookies = hub, web_root.resolve(), secure_cookies
        self.bridge_path = (bridge_path or Path("downloads/DeviceTestBridge.exe")).resolve()
        self.web_assets = None
        if self.web_root.suffix.lower() == ".zip":
            # The frontend is small and immutable for this process. Loading it once
            # avoids repeated ZIP scans, decompression and cross-thread archive I/O.
            with zipfile.ZipFile(self.web_root) as archive:
                self.web_assets = {name: archive.read(name) for name in archive.namelist() if not name.endswith("/")}
        super().__init__(address, HubHandler)


class HubHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    server_version = "SmartLockHub/1"

    def setup(self):
        super().setup()
        self.connection.settimeout(60)

    def log_message(self, *args):
        # URLs, cookies and protocol responses may contain private data.
        pass

    @property
    def hub(self) -> Hub:
        return self.server.hub

    def token(self) -> str:
        cookie = SimpleCookie()
        cookie.load(self.headers.get("Cookie", ""))
        return cookie["smartlock_session"].value if "smartlock_session" in cookie else ""

    def reply(self, data: bytes, status: int = 200, content_type: str = "application/json; charset=utf-8", headers: dict | None = None,
              cache_control: str = "no-store"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def json(self, value: dict, status: int = 200, headers: dict | None = None):
        data = json_bytes(value)
        headers = dict(headers or {})
        # Compress large read-only catalogs, never login responses or device traffic.
        if self.command == "GET" and status == 200 and (urlsplit(self.path).path.startswith('/api/management/') or urlsplit(self.path).path in {
            "/api/device-profiles", "/api/protocol-catalog", "/api/generated-case-drafts",
            "/api/builtin-case-overrides", "/api/presets", "/api/ble/presets",
        }):
            headers["Vary"] = "Accept-Encoding"
            encodings = {}
            for item in self.headers.get("Accept-Encoding", "").lower().split(","):
                name, *parameters = item.strip().split(";")
                try:
                    quality = next((float(p.strip()[2:]) for p in parameters if p.strip().startswith("q=")), 1.0)
                except ValueError:
                    quality = 0.0
                encodings[name] = quality
            if encodings.get("gzip", encodings.get("*", 0)) > 0 and len(data) >= 1024:
                compressed = gzip.compress(data, compresslevel=5, mtime=0)
                if len(compressed) < len(data):
                    data = compressed
                    headers["Content-Encoding"] = "gzip"
        self.reply(data, status, headers=headers)

    def redirect(self, location: str):
        self.reply(b"", status=302, content_type="text/plain; charset=utf-8", headers={"Location": location})

    def serve_download(self, path: Path, filename: str):
        from urllib.parse import quote
        fallback = "report" + path.suffix.lower()
        ascii_name = filename if re.fullmatch(r"[A-Za-z0-9._ -]{1,150}", filename) else fallback
        disposition = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename, safe='')}"
        return self.serve_file(path, "application/octet-stream", {"Content-Disposition": disposition}, "private, no-cache")

    def serve_file(self, path: Path, content_type: str, headers: dict | None = None, cache_control: str = "no-store"):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(path.stat().st_size))
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        with path.open("rb") as source:
            while chunk := source.read(1024 * 1024):
                self.wfile.write(chunk)

    def do_GET(self):
        self.handle_request("GET")

    def do_POST(self):
        self.handle_request("POST")

    def handle_request(self, method: str):
        try:
            self.route(method)
        except HubError as exc:
            self.json({"ok": False, "error": str(exc)}, exc.status)
        except (ProfileError, CatalogError) as exc:
            self.json({"ok": False, "error": str(exc)}, 400)
        except (ValueError, TypeError, KeyError):
            self.json({"ok": False, "error": "请求格式无效"}, 400)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception:
            self.json({"ok": False, "error": "云端处理失败，请检查服务状态"}, 500)

    def route(self, method: str):
        path = urlsplit(self.path).path
        body = {}
        if method == "POST":
            if self.headers.get_content_type() != "application/json" or self.headers.get("Transfer-Encoding"):
                raise HubError("需要 JSON 请求", 415)
            length = int(self.headers.get("Content-Length", "0"))
            if path.startswith(("/api/protocol-catalog/", "/api/generated-case-drafts/")) and length > 2 * 1024 * 1024:
                self.close_connection = True
                raise HubError("协议或用例草稿请求超过 2 MiB", 413)
            if not 0 < length <= MAX_BODY:
                self.close_connection = True
                raise HubError("请求大小无效", 413)
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise HubError("请求必须是 JSON 对象")
            if not path.startswith("/bridge/"):
                origin = self.headers.get("Origin")
                if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                    raise HubError("不允许跨站请求", 403)
                if self.headers.get("X-Smartlock-Request") != "1":
                    raise HubError("请求缺少来源标识", 403)
        if path == "/health" and method == "GET":
            return self.json({"ok": True, "version": VERSION})
        if path == "/cloud/login" and method == "POST":
            self.hub.rate_limit("login:" + self.client_address[0])
            token = self.hub.login(str(body.get("username", "")), str(body.get("password", "")))
            account = self.hub.account(self.hub.user_for_session(token))
            cookie = f"smartlock_session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200"
            if self.server.secure_cookies:
                cookie += "; Secure"
            return self.json({"ok": True, "user": account["name"], "role": account["role"]}, headers={"Set-Cookie": cookie})
        if path == "/bridge/enroll" and method == "POST":
            self.hub.rate_limit("enroll:" + self.client_address[0])
            return self.json(self.hub.enroll(body.get("code", ""), body.get("name", ""), body.get("version")))
        if path.startswith("/bridge/") and method == "POST":
            token = self.headers.get("Authorization", "").removeprefix("Bearer ")
            self.hub.agent_for_token(token)
            if body.get("version") != VERSION:
                raise HubError("执行端版本不一致", 409)
            if path == "/bridge/poll":
                return self.json(self.hub.poll(token, body.get("boot", ""), body.get("capacity", 1)))
            if path == "/bridge/result":
                self.hub.complete(token, body.get("boot", ""), body.get("id", ""), body.get("result"), body.get("files", []))
                return self.json({"ok": True})
            raise HubError("接口不存在", 404)
        public = {"/", "/cloud.html", "/cloud-ui.mjs", "/cloud.css"}
        if path in public and method == "GET":
            if path == "/" and self.token():
                try:
                    self.hub.user_for_session(self.token())
                    self.send_response(302)
                    self.send_header("Location", "/platform")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    return
                except HubError:
                    pass
            return self.serve_static("cloud.html" if path == "/" else path[1:])
        if path == "/platform" and method == "GET":
            try:
                user = self.hub.user_for_session(self.token())
            except HubError:
                return self.redirect("/")
        else:
            user = self.hub.user_for_session(self.token())
        if path == "/reports/edit" and method == "GET":
            self.target_user(user)
            return self.serve_static("markdown-editor.html", user)
        account_header = self.headers.get("X-Smartlock-Account")
        if account_header and account_header != str(user):
            raise HubError("登录账号已切换，请刷新页面", 409)
        if path == "/cloud/status" and method == "GET":
            return self.json(self.hub.status(user))
        if path == "/cloud/logout" and method == "POST":
            with self.hub.cv:
                self.hub.sessions.pop(digest(self.token()), None)
            return self.json({"ok": True}, headers={"Set-Cookie": "smartlock_session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"})
        if path == "/cloud/pair" and method == "POST":
            return self.json({"ok": True, "code": self.hub.pairing(user), "expiresIn": 300})
        if path == "/cloud/history" and method == "GET":
            return self.json({"ok": True, "jobs": self.hub.history(self.target_user(user))})
        if path == "/cloud/reports" and method == "GET":
            owner = self.target_user(user)
            root = self.hub.root / "reports" / str(owner)
            from urllib.parse import quote
            files = sorted((p for p in root.rglob("*") if p.is_file() and p.suffix != ".partial"), key=lambda p: p.stat().st_mtime, reverse=True)[:150]
            values = []
            previewable = {".html", ".htm", ".md", ".txt", ".json", ".csv", ".log", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".pdf"}
            for report in files:
                relative = report.relative_to(root).as_posix()
                query = f"user={owner}" if owner != user else ""
                url = "/reports/" + quote(relative)
                values.append({"name": report.name, "path": relative, "url": url + ("?" + query if query else ""),
                               "downloadUrl": url + "?" + (query + "&" if query else "") + "download=1",
                               "previewable": report.suffix.lower() in previewable, "size": report.stat().st_size,
                               "modified": int(report.stat().st_mtime)})
            return self.json({"ok": True, "files": values})
        if path == "/cloud/reports/delete" and method == "POST":
            relative = body.get("path")
            if not isinstance(relative, str) or not relative or len(relative) > 500:
                raise HubError("报告路径无效")
            root = self.hub.root / "reports" / str(user)
            target = safe_report_path(root, relative)
            if not target.is_file() or target.suffix == ".partial":
                raise HubError("报告不存在", 404)
            target.unlink()
            return self.json({"ok": True})
        if path == "/cloud/reports/markdown" and method in {"GET", "POST"}:
            query = parse_qs(urlsplit(self.path).query)
            requested_user = body.get("user") if method == "POST" else query.get("user", [None])[0]
            owner = self.target_user(user, requested_user)
            relative = body.get("path") if method == "POST" else query.get("path", [""])[0]
            if not isinstance(relative, str) or not relative.lower().endswith(".md"):
                raise HubError("仅支持 Markdown 报告")
            root = self.hub.root / "reports" / str(owner)
            target = safe_report_path(root, relative)
            if not target.is_file():
                raise HubError("报告不存在", 404)
            if method == "GET":
                try:
                    content = target.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    raise HubError("报告不是 UTF-8 文本", 415)
                return self.json({"ok": True, "path": relative, "content": content, "revision": self.markdown_revision(content)})
            content, revision = body.get("content"), body.get("revision")
            if not isinstance(content, str) or not isinstance(revision, str):
                raise HubError("缺少 Markdown 内容或版本")
            if len(content.encode("utf-8")) > MAX_BODY:
                raise HubError("Markdown 内容过大", 413)
            with self.hub.cv:
                try:
                    current = target.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    raise HubError("报告不是 UTF-8 文本", 415)
                actual = self.markdown_revision(current)
                if revision != actual:
                    raise HubError("报告已被其他操作修改，请重新加载", 409)
                temporary = target.with_name(target.name + f".{secrets.token_hex(8)}.partial")
                try:
                    temporary.write_text(content, encoding="utf-8", newline="")
                    os.replace(temporary, target)
                finally:
                    temporary.unlink(missing_ok=True)
            return self.json({"ok": True, "path": relative, "revision": self.markdown_revision(content)})
        if path.startswith("/reports/") and method == "GET":
            root = self.hub.root / "reports" / str(self.target_user(user))
            target = safe_report_path(root, unquote(path[len("/reports/"):]))
            if not target.is_file() or target.suffix == ".partial":
                raise HubError("报告不存在", 404)
            if parse_qs(urlsplit(self.path).query).get("download") == ["1"]:
                return self.serve_download(target, target.name)
            return self.serve_file(target, self.mime(target), {
                "Content-Disposition": "inline",
                "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"
            })
        if path == "/downloads/DeviceTestBridge.exe" and method == "GET":
            target = self.server.bridge_path
            if not target.is_file():
                raise HubError("设备桥安装包尚未部署", 404)
            return self.serve_download(target, "DeviceTestBridge.exe")
        if path.startswith("/cloud/"):
            return self.cloud_api(user, path, method, body)
        if path.startswith("/api/"):
            managed = self.managed_api(user, path, method, body)
            if managed is not None:
                return self.json(managed)
            result = self.hub.dispatch(user, self.headers.get("X-Smartlock-Binding", ""), method, self.path, body)
            return self.json(result["body"], result["status"])
        if method == "GET":
            return self.serve_static("index.html" if path == "/platform" else path.lstrip("/"), user)
        raise HubError("接口不存在", 404)

    def target_user(self, current, requested=None):
        query = parse_qs(urlsplit(self.path).query)
        target = int(requested if requested is not None else query.get("user", [current])[0])
        with self.hub.cv:
            if target != current:
                self.hub.require_admin(current)
            self.hub.account(target)
        return target

    def cloud_api(self, user, path, method, body):
        with self.hub.cv:
            content = self.hub.content
            if path == "/cloud/preferences":
                if method == "GET":
                    return self.json({"ok": True, **content.preferences(self.target_user(user))})
                return self.json(content.save_preference(user, body))
            if path == "/cloud/resources" and method == "GET":
                return self.json(content.resources(self.target_user(user)))
            if path in {"/cloud/resources", "/cloud/resources/delete"} and method == "POST":
                return self.json(content.save_resource(user, body, delete=path.endswith("/delete")))
            if path == "/cloud/result" and method == "GET":
                owner = self.target_user(user)
                job_id = parse_qs(urlsplit(self.path).query).get("id", [""])[0]
                if not re.fullmatch(r"[a-f0-9]{32}", job_id):
                    raise HubError("无效请求标识")
                result = content.get(owner, "result-" + job_id)
                if result is None:
                    raise HubError("结果尚未上传或不存在", 404)
                return self.json({"ok": True, **result})
            if path == "/cloud/users":
                self.hub.require_admin(user)
                if method == "POST":
                    action = body.get("action", "create")
                    if action == "update":
                        self.hub.update_user(
                            user,
                            body.get("id"),
                            body["name"] if "name" in body else None,
                            body["role"] if "role" in body else None,
                            body["password"] if "password" in body else None,
                        )
                    elif action == "delete":
                        self.hub.delete_user(user, body.get("id"))
                    elif action == "create":
                        self.hub.add_user(body.get("name", ""), body.get("password", ""), body.get("role", "user"))
                    else:
                        raise HubError("账号操作无效")
                return self.json({"ok": True, "users": self.hub.users()})
            if path == "/cloud/public-cases":
                self.hub.require_admin(user)
                if method == "POST":
                    return self.json(content.save_catalog(user, body, public=True))
                protocol = parse_qs(urlsplit(self.path).query).get("protocol", ["mqtt"])[0]
                return self.json(content.catalog(user, protocol))
        raise HubError("接口不存在", 404)

    def managed_api(self, user, path, method, body):
        """Cloud-owned data never falls back to the connected computer's files."""
        if path == BRIDGE_MQTT_PATH:
            raise HubError('MQTT 传输接口仅供服务端内部调用', 403)
        mqtt_paths = {
            "/api/build", "/api/run", "/api/mqtt/concurrent-query", "/api/mqtt/session/start",
            "/api/mqtt/session/stop", "/api/listen", "/api/listen/start", "/api/listen/poll",
            "/api/listen/stop", "/api/report",
        }
        if path in mqtt_paths:
            if method != "POST":
                raise HubError("接口请求方式无效", 405)
            return self.cloud_mqtt_api(user, path, body)
        with self.hub.cv:
            content = self.hub.content
            if path == "/api/custom-cases/load" and method == "POST":
                return content.catalog(user, body.get("protocol"))
            if path.startswith('/api/management/') and method == 'GET':
                query = {key: values[0] for key, values in parse_qs(urlsplit(self.path).query).items()}
                return content.management_query(user, path.removeprefix('/api/management/'), query)
            if path == "/api/custom-cases/save" and method == "POST":
                return content.save_catalog(user, body)
            if path == "/api/builtin-case-overrides" and method == "GET":
                return content.builtin_case_override_api(user, None)
            if path == "/api/builtin-case-overrides/save" and method == "POST":
                try:
                    return content.builtin_case_override_api(user, body)
                except ValueError as exc:
                    raise HubError(str(exc), 400) from exc
            if path == "/api/device-profiles" and method == "GET":
                return content.profile_api(path, body, self.hub.account(user)["name"])
            if path == "/api/protocol-catalog" and method == "GET":
                return content.protocol_api("list", body)
            if path == "/api/generated-case-drafts" and method == "GET":
                return content.generated_case_draft_api(user, "list", {key: values[0] for key, values in parse_qs(urlsplit(self.path).query, keep_blank_values=True).items()})
            if path.startswith("/api/generated-case-drafts/") and method == "POST":
                try:
                    return content.generated_case_draft_api(user, path.removeprefix("/api/generated-case-drafts/"), body)
                except ValueError as exc:
                    raise HubError(str(exc), 409 if "其他页面修改" in str(exc) else 400) from exc
            if path.startswith("/api/protocol-catalog/") and method == "POST":
                if path not in {"/api/protocol-catalog/feature-definition", "/api/protocol-catalog/operations", "/api/protocol-catalog/preview-ble-frames"}:
                    self.hub.require_admin(user)
                if path == "/api/protocol-catalog/preview-document":
                    raise HubError("协议文件只能在本机服务离线导入", 403)
                from automation.protocol_catalog import CatalogError
                try:
                    return content.protocol_api(path.removeprefix("/api/protocol-catalog/"), body)
                except CatalogError as exc:
                    raise HubError(str(exc), 409 if "其他页面修改" in str(exc) else 400) from exc
            if path.startswith("/api/device-profiles/") and method == "POST" and allowed_request(method, path):
                self.hub.require_admin(user)
                return content.profile_api(path, body, self.hub.account(user)["name"])
            if path == "/api/config" and method == "GET":
                from automation.configuration import browser_configuration
                return browser_configuration({"values": json.loads(read_resource_bytes("config", "default.json")), "environment": "cloud"})
            if method == "GET" and path in {"/api/presets", "/api/ble/presets"}:
                from automation.cases import COMMAND_PRESETS, BLE_PRESETS, list_cases, list_ble_cases
                from automation.feature_execution import decorate_cases
                from automation.protocol_catalog_service import empty_document
                document = content.get(0, "protocol-catalog", empty_document())
                if path == "/api/presets":
                    cases = list_cases()
                    model_id = parse_qs(urlsplit(self.path).query).get("modelId", [""])[0]
                    presets, cases = decorate_cases(document, model_id, "mqtt", COMMAND_PRESETS, cases)
                    return {"presets": presets, "safeBatch": [case["id"] for case in cases if case["defaultSelected"] and not case.get("needsProtocolReview")], "cases": cases}
                from automation.ble_profiles import ble_firmware_profiles_payload
                model_id = parse_qs(urlsplit(self.path).query).get("modelId", ["002"])[0]
                cases = list_ble_cases(model_id)
                presets, cases = decorate_cases(document, model_id, "ble", BLE_PRESETS, cases)
                return {"presets": presets, "safeBatch": [case["id"] for case in cases if case["defaultSelected"] and case["direction"] != "event" and not case.get("needsProtocolReview")],
                        "cases": cases, "firmwareProfiles": ble_firmware_profiles_payload()}
        if path in {"/api/ble/run", "/api/consistency/start", "/api/advanced/run-case"}:
            if path == "/api/ble/run" and str(body.get("caseId") or "").startswith("custom.ble."):
                catalog = self.hub.content.catalog(user, "ble")["catalog"]
                model_id = str(body.get("modelId") or "").strip()
                case_id = str(body.get("caseId") or "")
                saved = next((item for item in catalog.get("cases", [])
                              if item.get("id") == case_id and item.get("modelId") == model_id
                              and model_id and case_id not in (catalog.get("hiddenCaseIds") or [])), None)
                if saved is None:
                    raise HubError("BLE 手动用例型号未分配、型号不匹配或用例未保存；未发送设备命令", 409)
            from automation.protocol_catalog_service import empty_document, normalize_document
            with self.hub.cv:
                protocol_document = normalize_document(self.hub.content.get(0, "protocol-catalog", empty_document()))
            if protocol_document["catalog"]["bindings"]:
                raise HubError("云端已有新协议绑定，设备桥尚未接入版本门禁；未发送设备请求", 409)
        return None

    def cloud_mqtt_api(self, user: int, path: str, body: dict):
        from automation import mqtt_runtime, mqtt_service
        from automation.cloud_mqtt_bridge import start_bridge_batch, BridgeListenSession
        headers = getattr(self, 'headers', {})
        # Legacy API clients without the selector keep their existing cloud execution path.
        location = headers.get('X-Smartlock-Mqtt-Location', 'cloud')
        if location not in ('bridge', 'cloud'):
            raise HubError('请选择本机设备桥或云服务器')
        binding = headers.get('X-Smartlock-Binding', '')
        def rpc(request):
            try:
                result = self.hub.dispatch(user, binding, 'POST', BRIDGE_MQTT_PATH, request)
            except HubError as exc:
                if exc.status == 503:
                    raise HubError('本机设备桥未连接，请在右上角连接本机设备后重试', 503) from exc
                raise
            if result.get('status', 500) >= 400:
                raise HubError('本机 MQTT 执行失败：' + str(result.get('body', {}).get('error') or '设备桥未返回结果'), result['status'])
            return result['body']
        def addresses_provider():
            addresses = rpc({'action': 'mqtt/addresses'}).get('addresses')
            if not isinstance(addresses, list) or any(not isinstance(value, str) for value in addresses):
                raise HubError('设备桥未返回有效的本机 MQTT 地址')
            return addresses
        if path in ('/api/run', '/api/mqtt/concurrent-query', '/api/listen/poll'):
            listener = path == '/api/listen/poll'
            session_id = str(body.get('sessionId' if listener else 'mqttSessionId') or '')
            if session_id:
                with self.hub.cv:
                    owners = self.hub.listen_sessions if listener else self.hub.mqtt_sessions
                    if owners.get(session_id) != user:
                        raise HubError('MQTT 会话不存在或不属于当前账号', 404)
                lock = mqtt_service.LISTEN_SESSIONS_LOCK if listener else mqtt_runtime.MQTT_BATCH_SESSIONS_LOCK
                with lock:
                    sessions = mqtt_service.LISTEN_SESSIONS if listener else mqtt_runtime.MQTT_BATCH_SESSIONS
                    session = sessions.get(session_id)
                if session is None or getattr(session, 'execution_location', 'cloud') != location:
                    raise HubError('MQTT 执行位置已变化，请停止当前会话并重新开始', 409)
        if location == 'bridge' and path == '/api/mqtt/session/start':
            result = start_bridge_batch(body, rpc)
            with self.hub.cv:
                self.hub.mqtt_sessions[result['sessionId']] = user
            return result
        if location == 'bridge' and path == '/api/listen':
            return {**rpc({'action': 'listen/once', 'request': body}), 'executionLocation': location}
        temporary_session = ''
        try:
            if location == 'bridge' and path in ('/api/run', '/api/mqtt/concurrent-query') and not body.get('mqttSessionId'):
                result = start_bridge_batch(body, rpc)
                temporary_session = result['sessionId']
                with self.hub.cv:
                    self.hub.mqtt_sessions[temporary_session] = user
                body = {**body, 'mqttSessionId': temporary_session}
            factory = (lambda request, **kwargs: BridgeListenSession(request, rpc, **kwargs)) if location == 'bridge' else None
            result = self._cloud_mqtt_api(user, path, body, listen_session_factory=factory,
                mqtt_addresses_provider=addresses_provider if location == 'bridge' else None)
            return {**result, 'executionLocation': location}
        finally:
            if temporary_session:
                with self.hub.cv:
                    self.hub.mqtt_sessions.pop(temporary_session, None)
                mqtt_runtime.stop_mqtt_batch_session({'sessionId': temporary_session})

    def _cloud_mqtt_api(self, user: int, path: str, body: dict, *, listen_session_factory=None, mqtt_addresses_provider=None):
        """Execute MQTT on the cloud host; BLE and serial requests still use the on-demand bridge."""
        from automation import mqtt_service
        def network_provider(host):
            result = self.hub.dispatch(user, self.headers.get("X-Smartlock-Binding", ""),
                                       "POST", "/api/network/static-config", {"host": host})
            payload = result.get("body", {})
            if result.get("status", 500) >= 400 or not payload.get("ok") or not isinstance(payload.get("network"), dict):
                raise HubError(payload.get("error") or "本地设备桥未返回网络参数，请更新并连接设备桥；未发送修改请求")
            return payload['network']
        try:
            if path == "/api/build":
                from automation.protocol_catalog_service import empty_document
                from automation.device_profiles import DeviceProfileCatalog
                message = mqtt_service.build_published_message(body, self.hub.content.get(0, "protocol-catalog", empty_document()),
                    generated_case_document=self.hub.content.generated_case_draft_api(user, 'list', {}) if str(body.get('caseId', '')).startswith('draft.case.') else {},
                    profile_catalog=DeviceProfileCatalog.from_document(self.hub.content.profiles(), strict=True), network_provider=network_provider,
                    **({'mqtt_addresses_provider': mqtt_addresses_provider} if mqtt_addresses_provider else {}))
                return {"ok": True, "topic": message.topic, "payload": message.payload, "json": message.json()}
            if path == "/api/mqtt/session/start":
                result = mqtt_service.start_mqtt_batch_session(body, mqtt_service.import_paho())
                with self.hub.cv:
                    self.hub.mqtt_sessions[result["sessionId"]] = user
                return result
            if path in {"/api/run", "/api/mqtt/concurrent-query"}:
                session_id = str(body.get("mqttSessionId") or "")
                if session_id:
                    with self.hub.cv:
                        if self.hub.mqtt_sessions.get(session_id) != user:
                            raise HubError("MQTT 会话不存在或不属于当前账号", 404)
                from automation.protocol_catalog_service import empty_document
                from automation.device_profiles import DeviceProfileCatalog
                protocol_document = self.hub.content.get(0, "protocol-catalog", empty_document())
                custom_catalog = self.hub.content.catalog(user, "mqtt")["catalog"]
                profile_catalog = DeviceProfileCatalog.from_document(self.hub.content.profiles(), strict=True)
                return (mqtt_service.run_mqtt_case_with_profile(
                            body, protocol_catalog_document=protocol_document,
                            custom_case_catalog=custom_catalog, profile_catalog=profile_catalog,
                            generated_case_document=self.hub.content.generated_case_draft_api(user, 'list', {}) if str(body.get('caseId', '')).startswith('draft.case.') else {}, network_provider=network_provider,
                            **({'mqtt_addresses_provider': mqtt_addresses_provider} if mqtt_addresses_provider else {}))
                        if path == "/api/run" else mqtt_service.run_mqtt_concurrent_query(
                            body, protocol_catalog_document=protocol_document, profile_catalog=profile_catalog))
            if path == "/api/mqtt/session/stop":
                session_id = str(body.get("sessionId") or "")
                with self.hub.cv:
                    if self.hub.mqtt_sessions.get(session_id) != user:
                        return {"ok": True, "sessionId": session_id, "stopped": False}
                    self.hub.mqtt_sessions.pop(session_id, None)
                return mqtt_service.stop_mqtt_batch_session(body)
            if path == "/api/listen":
                return mqtt_service.run_mqtt_listen(body)
            if path == "/api/listen/start":
                from automation.protocol_catalog_service import empty_document
                from automation.device_profiles import DeviceProfileCatalog
                result = mqtt_service.start_listen_session(body, context_provider=lambda: (
                    self.hub.content.get(0, 'protocol-catalog', empty_document()),
                    self.hub.content.generated_case_draft_api(user, 'list', {}),
                    DeviceProfileCatalog.from_document(self.hub.content.profiles(), strict=True)),
                    **({'session_factory': listen_session_factory} if listen_session_factory else {}))
                with self.hub.cv:
                    self.hub.listen_sessions[result["sessionId"]] = user
                return result
            if path in {"/api/listen/poll", "/api/listen/stop"}:
                session_id = str(body.get("sessionId") or "")
                with self.hub.cv:
                    if self.hub.listen_sessions.get(session_id) != user:
                        raise HubError("MQTT 监听会话不存在或不属于当前账号", 404)
                    if path.endswith("/stop"):
                        self.hub.listen_sessions.pop(session_id, None)
                return mqtt_service.stop_listen_session(body) if path.endswith("/stop") else mqtt_service.poll_listen_session(body)
            if path == "/api/report":
                from automation.reporting import save_report
                return save_report(body, self.hub.root / "reports" / str(user))
        except HubError:
            raise
        except Exception as exc:
            if isinstance(exc, OSError) and exc.errno in {101, 113, 10051, 10065}:
                broker = body.get("broker") or {}
                host = str(broker.get("host") or "未填写")
                port = broker.get("port") or 1883
                raise HubError(
                    f"云服务器无法访问 MQTT Broker {host}:{port}（网络不可达，错误码 {exc.errno}）。"
                    "MQTT 连接由云服务器发起，不是当前电脑或设备桥。"
                    "若使用局域网地址，请配置服务器到该局域网的 VPN/路由，"
                    "或改用服务器与设备均可访问的 Broker；并检查目标端口及防火墙。"
                ) from exc
            raise HubError(str(exc) or "MQTT 云端执行失败") from exc
        raise HubError("接口不存在", 404)

    @staticmethod
    def mime(path: Path) -> str:
        if path.suffix in {".js", ".mjs"}:
            return "text/javascript; charset=utf-8"
        if path.suffix.lower() in {".md", ".log", ".txt", ".csv"}:
            return "text/plain; charset=utf-8"
        result = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return result + "; charset=utf-8" if result.startswith("text/") else result

    @staticmethod
    def markdown_revision(content: str) -> str:
        return hashlib.sha256(content.encode("utf-8")).hexdigest()

    def serve_static(self, name: str, user: int | None = None):
        name = unquote(name).lstrip("/")
        if self.server.web_assets is not None:
            if name not in self.server.web_assets:
                raise HubError("页面不存在", 404)
            data = self.server.web_assets[name]
            display_path = Path(name)
        else:
            path = safe_report_path(self.server.web_root, name)
            if not path.is_file():
                raise HubError("页面不存在", 404)
            data = path.read_bytes()
            suffix = path.suffix
            display_path = path
        if display_path.name == "index.html":
            status = self.hub.status(user)
            # Read before any application module, and fence every API request to this binding.
            with self.hub.cv:
                status.update(self.hub.content.preferences(user))
            config = json.dumps(status, ensure_ascii=True).replace("<", "\\u003c")
            injected = f'<script>window.SMARTLOCK_CLOUD={config};window.SMARTLOCK_STORAGE_SCOPE=window.SMARTLOCK_CLOUD.scope;document.documentElement.classList.add("cloud-mode");document.documentElement.dataset.cloudRole=window.SMARTLOCK_CLOUD.role;</script><script src="/cloud-session.js"></script>'
            data = data.replace(b"</head>", injected.encode() + b"</head>", 1)
        cache_control = "no-store" if display_path.suffix.lower() in {".html", ".htm"} else "private, max-age=300"
        return self.reply(data, content_type=self.mime(display_path), cache_control=cache_control)

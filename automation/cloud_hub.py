"""Authenticated HTTP hub. Device code is imported only by Windows executors."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import mimetypes
import re
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from automation.cloud_protocol import MAX_BODY, MAX_REPORT_BYTES, VERSION, allowed_request, json_bytes, safe_report_path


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
    def __init__(self, root: Path, request_timeout: float = 3600, offline_after: float = 45, recover: bool = True):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / "hub.sqlite3", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.cv = threading.Condition(threading.RLock())
        self.request_timeout = request_timeout
        self.offline_after = offline_after
        self.sessions: dict[str, tuple[int, float]] = {}
        self.pairings: dict[str, tuple[int, float]] = {}
        self.online: dict[str, tuple[str, float]] = {}
        self.jobs: dict[str, Job] = {}
        self.attempts: dict[str, list[float]] = {}
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
                salt TEXT NOT NULL, password TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS agents(id TEXT PRIMARY KEY, user INTEGER UNIQUE NOT NULL,
                token TEXT UNIQUE NOT NULL, name TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS history(id TEXT PRIMARY KEY, user INTEGER NOT NULL,
                path TEXT NOT NULL, created REAL NOT NULL, state TEXT NOT NULL);
        """)
        if recover:
            self.db.execute("UPDATE history SET state='unknown' WHERE state='delivered'")
            self.db.execute("UPDATE history SET state='not-sent' WHERE state='queued'")
        self.db.commit()

    def add_user(self, name: str, password: str) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", name) or len(password) < 10:
            raise HubError("用户名须为 1–40 位字母、数字、点、横线；密码至少 10 位")
        salt = secrets.token_hex(16)
        hashed = password_hash(password, salt)
        with self.cv:
            try:
                self.db.execute("INSERT INTO users(name,salt,password) VALUES(?,?,?)", (name, salt, hashed))
                self.db.commit()
            except sqlite3.IntegrityError as exc:
                raise HubError("用户名已存在") from exc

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

    def agent_for_token(self, token: str) -> sqlite3.Row:
        with self.cv:
            row = self.db.execute("SELECT * FROM agents WHERE token=?", (digest(token),)).fetchone()
            if not row:
                raise HubError("执行端认证失效，请重新配对", 401)
            return row

    def status(self, user: int) -> dict:
        with self.cv:
            account = self.db.execute("SELECT name FROM users WHERE id=?", (user,)).fetchone()
            agent = self.db.execute("SELECT * FROM agents WHERE user=?", (user,)).fetchone()
            live = self.online.get(agent["id"]) if agent else None
            online = bool(live and time.time() - live[1] < self.offline_after)
            return {"ok": True, "user": account["name"], "agent": agent["name"] if agent else None,
                    "online": online, "binding": f"{user}:{agent['id']}:{live[0]}" if online else "",
                    "scope": f"cloud-{user}-{agent['id']}" if agent else f"cloud-{user}"}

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
        # Persist metadata only: protocol payloads and device credentials stay in memory.
        self.db.execute("INSERT OR REPLACE INTO history VALUES(?,?,?,?,?)",
                        (job.id, job.user, job.path, job.created, job.state))
        self.db.execute("DELETE FROM history WHERE user=? AND id NOT IN (SELECT id FROM history WHERE user=? ORDER BY created DESC LIMIT 500)", (job.user, job.user))
        self.db.commit()

    def dispatch(self, user: int, binding: str, method: str, path: str, body: dict) -> dict:
        if not allowed_request(method, path):
            raise HubError("接口不存在或已移除", 404)
        with self.cv:
            status = self.status(user)
            if not status["online"]:
                raise HubError("执行电脑离线，未发送设备请求", 503)
            if not hmac.compare_digest(binding, status["binding"]):
                raise HubError("账号或执行端已变更，请返回执行端管理页重新进入", 409)
            self.jobs = {k: v for k, v in self.jobs.items() if v.created > time.time() - 86400}
            if sum(j.user == user for j in self.jobs.values()) >= 64 or len(self.jobs) >= 512:
                raise HubError("等待中的请求过多，请稍后再试", 429)
            _, agent, boot = binding.split(":")
            job = Job(user, agent, boot, method, path, body)
            self.jobs[job.id] = job
            self._history(job)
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
                        result = {"id": job.id, "method": job.method, "path": job.path, "body": job.body}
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

    def __init__(self, address: tuple, hub: Hub, web_root: Path, secure_cookies: bool = False):
        self.hub, self.web_root, self.secure_cookies = hub, web_root.resolve(), secure_cookies
        super().__init__(address, HubHandler)


class HubHandler(BaseHTTPRequestHandler):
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

    def reply(self, data: bytes, status: int = 200, content_type: str = "application/json; charset=utf-8", headers: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def json(self, value: dict, status: int = 200, headers: dict | None = None):
        self.reply(json_bytes(value), status, headers=headers)

    def do_GET(self):
        self.handle_request("GET")

    def do_POST(self):
        self.handle_request("POST")

    def handle_request(self, method: str):
        try:
            self.route(method)
        except HubError as exc:
            self.json({"ok": False, "error": str(exc)}, exc.status)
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
            cookie = f"smartlock_session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200"
            if self.server.secure_cookies:
                cookie += "; Secure"
            return self.json({"ok": True}, headers={"Set-Cookie": cookie})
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
            return self.serve_static("cloud.html" if path == "/" else path[1:])
        user = self.hub.user_for_session(self.token())
        if path == "/cloud/status" and method == "GET":
            return self.json(self.hub.status(user))
        if path == "/cloud/logout" and method == "POST":
            with self.hub.cv:
                self.hub.sessions.pop(digest(self.token()), None)
            return self.json({"ok": True}, headers={"Set-Cookie": "smartlock_session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"})
        if path == "/cloud/pair" and method == "POST":
            return self.json({"ok": True, "code": self.hub.pairing(user), "expiresIn": 300})
        if path == "/cloud/history" and method == "GET":
            return self.json({"ok": True, "jobs": self.hub.history(user)})
        if path == "/cloud/reports" and method == "GET":
            root = self.hub.root / "reports" / str(user)
            from urllib.parse import quote
            files = sorted((p for p in root.rglob("*") if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)[:150]
            return self.json({"ok": True, "files": [{"name": p.name, "url": "/reports/" + quote(p.relative_to(root).as_posix())} for p in files if p.is_file() and p.suffix != ".partial"]})
        if path.startswith("/reports/") and method == "GET":
            root = self.hub.root / "reports" / str(user)
            target = safe_report_path(root, unquote(path[len("/reports/"):]))
            if not target.is_file() or target.suffix == ".partial":
                raise HubError("报告不存在", 404)
            return self.reply(target.read_bytes(), content_type=self.mime(target), headers={
                "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"
            })
        if path.startswith("/api/"):
            result = self.hub.dispatch(user, self.headers.get("X-Smartlock-Binding", ""), method, self.path, body)
            return self.json(result["body"], result["status"])
        if method == "GET":
            return self.serve_static("index.html" if path == "/platform" else path.lstrip("/"), user)
        raise HubError("接口不存在", 404)

    @staticmethod
    def mime(path: Path) -> str:
        if path.suffix in {".js", ".mjs"}:
            return "text/javascript; charset=utf-8"
        result = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return result + "; charset=utf-8" if result.startswith("text/") else result

    def serve_static(self, name: str, user: int | None = None):
        path = safe_report_path(self.server.web_root, unquote(name))
        if not path.is_file():
            raise HubError("页面不存在", 404)
        data = path.read_bytes()
        if path.name == "index.html":
            status = self.hub.status(user)
            if not status["online"]:
                return self.reply(b"", 302, headers={"Location": "/"})
            # Read before any application module, and fence every API request to this binding.
            config = json.dumps(status, ensure_ascii=True).replace("<", "\\u003c")
            injected = f'<script>window.SMARTLOCK_CLOUD={config};window.SMARTLOCK_STORAGE_SCOPE=window.SMARTLOCK_CLOUD.scope;</script><script src="/cloud-session.js"></script>'
            data = data.replace(b"</head>", injected.encode() + b"</head>", 1)
        return self.reply(data, content_type=self.mime(path))

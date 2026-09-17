"""Manage the bundled Mosquitto broker and correlate native broker trace events."""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import mqtt_protocol as protocol

from automation.runtime_paths import data_path, resource_path


MAX_EVENTS = 20_000
MAX_LIVE_TRACE_EVENTS = 1_200
_DEVICE_CLIENT_PATTERN = re.compile(r"^([0-9A-Fa-f]{6})_[0-9A-Za-z]+$")


def _percentile(values: list[float], ratio: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[max(0, min(len(ordered) - 1, int(len(ordered) * ratio + 0.999999) - 1))], 3)


def _stats(values: Iterable[float]) -> dict[str, float | None]:
    items = [round(float(value), 3) for value in values if value is not None and value >= 0]
    return {
        "count": len(items),
        "averageMs": round(sum(items) / len(items), 3) if items else None,
        "p95Ms": _percentile(items, 0.95),
        "maxMs": round(max(items), 3) if items else None,
    }


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _payload(event: dict[str, Any]) -> dict[str, Any]:
    value = event.get("payload")
    if not isinstance(value, str) or event.get("truncated"):
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _redact_event(event: dict[str, Any], include_payload: bool = True) -> dict[str, Any]:
    clean = dict(event)
    payload = _payload(event)
    for key in ("password", "authKey", "token", "secret"):
        if key in payload:
            payload[key] = "***"
    if include_payload:
        clean["payload"] = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) if payload else clean.get("payload", "")
    else:
        clean.pop("payload", None)
    clean["serialNo"] = str(clean.get("serialNo") or payload.get("serialNo") or "")
    clean["cmd"] = str(clean.get("cmd") or payload.get("cmd") or "")
    clean["uuid"] = str(clean.get("uuid") or payload.get("uuid") or "")
    clean["messageType"] = str(clean.get("messageType") or ("reply" if "code" in payload else "request"))
    return clean


def _serial_resolver(values: Iterable[str]):
    """Resolve exact or truncated serial numbers without an O(N²) scan."""
    ordered = list(dict.fromkeys(str(value) for value in values if str(value)))
    exact = {value: value for value in ordered}
    prefixes: dict[str, str] = {}
    for value in ordered:
        for end in range(1, len(value) + 1):
            prefixes.setdefault(value[:end], value)

    def resolve(value: Any) -> str | None:
        serial = str(value or "")
        if not serial:
            return None
        if serial in exact:
            return exact[serial]
        if serial in prefixes:
            return prefixes[serial]
        for end in range(len(serial) - 1, 0, -1):
            if serial[:end] in exact:
                return exact[serial[:end]]
        return None

    return resolve


def _logical_device_id(client_id: str) -> str:
    match = _DEVICE_CLIENT_PATTERN.fullmatch(client_id)
    return match.group(1).upper() if match else ""


def correlate_trace(
    events: Iterable[dict[str, Any]],
    serials: Iterable[str] | None = None,
    platform_sent_utc_us: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Build T1-T4 timing from Mosquitto MESSAGE_IN/OUT events."""
    wanted = [str(item) for item in (serials or []) if str(item)]
    cleaned = [
        _redact_event(raw, include_payload=False)
        for raw in events
        if raw.get("event") in {"message_in", "message_out"}
    ]
    request_serials = wanted or list(dict.fromkeys(
        str(event.get("serialNo") or "")
        for event in cleaned
        if event.get("event") == "message_in"
        and event.get("messageType") == "request"
        and event.get("serialNo")
    ))
    wanted_set = set(wanted)
    resolve_request = _serial_resolver(request_serials)
    sent_times = platform_sent_utc_us or {}
    resolve_sent = _serial_resolver(sent_times)
    groups: dict[str, list[dict[str, Any]]] = {}
    for event in cleaned:
        serial = event.get("serialNo") or ""
        if not serial:
            continue
        canonical = resolve_request(serial) or serial
        if wanted and canonical not in wanted_set:
            continue
        groups.setdefault(canonical, []).append(event)

    links: list[dict[str, Any]] = []
    for serial, group in groups.items():
        group.sort(key=lambda item: _safe_int(item.get("utcUs")))
        request_in = next((item for item in group if item["event"] == "message_in" and item["messageType"] == "request"), None)
        if request_in is None:
            continue
        requester = request_in.get("clientId") or ""
        t1 = _safe_int(request_in.get("utcUs"))
        sent_serial = resolve_sent(serial) or ""
        t0 = _safe_int(sent_times.get(sent_serial)) or None
        reply_in = next((item for item in group if item["event"] == "message_in" and item["messageType"] == "reply" and item.get("clientId") != requester and _safe_int(item.get("utcUs")) >= t1), None)
        lock_client = (reply_in or {}).get("clientId")
        request_out = next((item for item in group if item["event"] == "message_out" and item["messageType"] == "request" and item.get("clientId") != requester and (not lock_client or item.get("clientId") == lock_client) and _safe_int(item.get("utcUs")) >= t1), None)
        t2 = _safe_int((request_out or {}).get("utcUs")) or None
        t3 = _safe_int((reply_in or {}).get("utcUs")) or None
        reply_out = next((item for item in group if item["event"] == "message_out" and item["messageType"] == "reply" and item.get("clientId") == requester and (t3 is None or _safe_int(item.get("utcUs")) >= t3)), None)
        t4 = _safe_int((reply_out or {}).get("utcUs")) or None
        def duration(end: int | None, start: int | None) -> float | None:
            return round((end - start) / 1000, 3) if end is not None and start is not None and end >= start else None
        links.append({
            "serialNo": serial,
            "cmd": request_in.get("cmd"),
            "requesterClientId": requester,
            "lockClientId": lock_client or (request_out or {}).get("clientId"),
            "t0UtcUs": t0,
            "t1UtcUs": t1,
            "t2UtcUs": t2,
            "t3UtcUs": t3,
            "t4UtcUs": t4,
            "brokerDownstreamMs": duration(t2, t1),
            "lockAndNetworkMs": duration(t3, t2),
            "brokerUpstreamMs": duration(t4, t3),
            "brokerObservedRttMs": duration(t4, t1),
            "platformToBrokerMs": duration(t1, t0),
            "endToEndMs": duration(t4, t0),
            "complete": all(value is not None for value in (t2, t3, t4)),
        })
    links.sort(key=lambda item: item["t1UtcUs"])
    return {
        "available": bool(links),
        "links": links,
        "requests": len(links),
        "completeLinks": sum(bool(item["complete"]) for item in links),
        "missingStages": sum(4 - sum(item.get(key) is not None for key in ("t1UtcUs", "t2UtcUs", "t3UtcUs", "t4UtcUs")) for item in links),
        "brokerDownstream": _stats(item["brokerDownstreamMs"] for item in links),
        "lockAndNetwork": _stats(item["lockAndNetworkMs"] for item in links),
        "brokerUpstream": _stats(item["brokerUpstreamMs"] for item in links),
        "brokerObservedRtt": _stats(item["brokerObservedRttMs"] for item in links),
        "platformToBroker": _stats(item["platformToBrokerMs"] for item in links),
        "endToEnd": _stats(item["endToEndMs"] for item in links),
    }


@dataclass(frozen=True)
class EmbeddedBrokerConfig:
    port: int = 1883
    username: str = ""
    password: str = ""

    @classmethod
    def from_body(cls, body: dict[str, Any]) -> "EmbeddedBrokerConfig":
        try:
            port = int(body.get("port", 1883))
        except (TypeError, ValueError) as exc:
            raise ValueError("Broker 端口必须是整数") from exc
        if not 1 <= port <= 65535:
            raise ValueError("Broker 端口必须在 1~65535 之间")
        username = str(body.get("username") or "").strip()
        password = str(body.get("password") or "")
        if bool(username) != bool(password):
            raise ValueError("用户名和密码必须同时填写或同时留空")
        if any(ch in username for ch in "\r\n"):
            raise ValueError("用户名包含非法换行")
        return cls(port=port, username=username, password=password)


class EmbeddedBrokerManager:
    def __init__(self, runtime_root: Path | None = None, work_root: Path | None = None) -> None:
        self.runtime_root = (runtime_root or resource_path("runtime", "mosquitto")).resolve()
        self.work_root = (work_root or data_path("runtime_data", "embedded_mqtt_broker")).resolve()
        self.process: subprocess.Popen[str] | None = None
        self.config = EmbeddedBrokerConfig()
        self.started_at: float | None = None
        self.last_error = ""
        self.output: deque[str] = deque(maxlen=500)
        self.events: deque[dict[str, Any]] = deque(maxlen=MAX_EVENTS)
        self.clients: dict[str, dict[str, Any]] = {}
        self._trace_offset = 0
        self._next_event_id = 1
        self._lock = threading.RLock()
        self._output_thread: threading.Thread | None = None
        self._version_value: str | None = None
        self._loopback_conflict_checked_at = 0.0
        self._loopback_conflict_cache: list[int] = []
        self._attached_pid: int | None = None
        self._attached_verified = False
        self._restore_managed_state()

    @property
    def trace_path(self) -> Path:
        return self.work_root / "trace.jsonl"

    @property
    def executable(self) -> Path:
        return self.runtime_root / "mosquitto.exe"

    @property
    def state_path(self) -> Path:
        return self.work_root / "broker-state.json"

    @property
    def generated_config_path(self) -> Path:
        return self.work_root / "mosquitto.generated.conf"

    def _restore_managed_state(self) -> None:
        state: dict[str, Any] = {}
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            pass
        port = _safe_int(state.get("port"), 0)
        username = str(state.get("username") or "")
        password_configured = bool(state.get("passwordConfigured"))
        if not port and self.generated_config_path.is_file():
            try:
                generated = self.generated_config_path.read_text(encoding="utf-8")
                match = re.search(r"(?m)^listener\s+(\d+)\s+", generated)
                port = _safe_int(match.group(1), 1883) if match else 1883
                password_configured = "allow_anonymous false" in generated
                password_file = self.work_root / "passwords.txt"
                if password_configured and password_file.is_file():
                    username = password_file.read_text(encoding="utf-8", errors="replace").split(":", 1)[0].strip()
            except OSError:
                pass
        if 1 <= port <= 65535:
            self.config = EmbeddedBrokerConfig(port=port, username=username, password="*" if password_configured else "")
        self.started_at = _safe_float(state.get("startedAt"))
        self._attached_pid = _safe_int(state.get("pid"), 0) or None
        self._attached_verified = False

    def _save_managed_state(self, pid: int) -> None:
        self.work_root.mkdir(parents=True, exist_ok=True)
        state = {
            "pid": pid,
            "port": self.config.port,
            "username": self.config.username,
            "passwordConfigured": bool(self.config.password),
            "startedAt": self.started_at,
        }
        temporary = self.state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.state_path)

    def _listener_pids(self, port: int) -> list[int]:
        if os.name != "nt":
            return []
        try:
            result = subprocess.run(
                ["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True, timeout=3,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            return []
        listeners: set[int] = set()
        suffix = f":{port}"
        for line in result.stdout.splitlines():
            parts = line.split()
            if len(parts) < 4 or not parts[-1].isdigit():
                continue
            if parts[1].lower().endswith(suffix) and "listen" in line.lower():
                listeners.add(int(parts[-1]))
        return sorted(listeners)

    def _process_executable(self, pid: int) -> Path | None:
        if os.name != "nt" or pid <= 0:
            return None
        command = f"$p=Get-CimInstance Win32_Process -Filter 'ProcessId={pid}'; if ($p) {{$p.ExecutablePath}}"
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                capture_output=True, text=True, timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            value = result.stdout.strip()
            return Path(value).resolve() if value else None
        except Exception:
            return None

    def _is_owned_process(self, pid: int) -> bool:
        executable = self._process_executable(pid)
        return executable is not None and executable == self.executable.resolve()

    def _managed_pid(self) -> int | None:
        process = self.process
        if process is not None and process.poll() is None:
            return process.pid
        self.process = None
        if not self.state_path.is_file() and not self.generated_config_path.is_file():
            self._attached_pid = None
            self._attached_verified = False
            return None
        listeners = self._listener_pids(self.config.port)
        candidates = ([self._attached_pid] if self._attached_pid else []) + listeners
        for pid in dict.fromkeys(value for value in candidates if value):
            verified = pid == self._attached_pid and self._attached_verified
            if pid in listeners and (verified or self._is_owned_process(pid)):
                needs_save = self._attached_pid != pid or not self.state_path.is_file()
                self._attached_pid = pid
                self._attached_verified = True
                if needs_save:
                    self._save_managed_state(pid)
                return pid
        self._attached_pid = None
        self._attached_verified = False
        return None

    def _write_config(self, config: EmbeddedBrokerConfig) -> Path:
        self.work_root.mkdir(parents=True, exist_ok=True)
        plugin = self.runtime_root / "plugins" / "smartlock_trace.dll"
        if not self.executable.is_file():
            raise FileNotFoundError(f"内嵌 Mosquitto 不存在：{self.executable}")
        if not plugin.is_file():
            raise FileNotFoundError(f"Mosquitto 追踪插件不存在：{plugin}")
        lines = [
            f"listener {config.port} 0.0.0.0",
            "protocol mqtt",
            "persistence false",
            "connection_messages true",
            "log_type all",
            f"plugin {plugin.as_posix()}",
            f"plugin_opt_trace_file {self.trace_path.as_posix()}",
        ]
        if config.username:
            passwd = self.work_root / "passwords.txt"
            command = [str(self.runtime_root / "mosquitto_passwd.exe"), "-b", "-c", str(passwd), config.username, config.password]
            completed = subprocess.run(command, capture_output=True, text=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if completed.returncode != 0:
                raise RuntimeError("生成 Broker 密码文件失败")
            lines.extend(["allow_anonymous false", f"password_file {passwd.as_posix()}"])
        else:
            lines.append("allow_anonymous true")
        target = self.work_root / "mosquitto.generated.conf"
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return target

    def _capture_output(self) -> None:
        process = self.process
        if process is None or process.stdout is None:
            return
        for line in process.stdout:
            with self._lock:
                self.output.append(line.rstrip())

    def _wait_ready(self, port: int, timeout: float = 8.0) -> None:
        deadline = time.monotonic() + timeout
        probe_hosts = self.lan_addresses() or ["127.0.0.1"]
        while time.monotonic() < deadline:
            process = self.process
            if process is None or process.poll() is not None:
                details = self.output[-1] if self.output else "进程提前退出"
                raise RuntimeError(f"内嵌 Broker 启动失败：{details}")
            for host in probe_hosts:
                try:
                    with socket.create_connection((host, port), timeout=0.2):
                        return
                except OSError:
                    continue
            time.sleep(0.05)
        raise TimeoutError("内嵌 Broker 启动超时，请检查端口占用和防火墙")

    def start(self, body: dict[str, Any]) -> dict[str, Any]:
        config = EmbeddedBrokerConfig.from_body(body)
        with self._lock:
            if self._managed_pid() is not None:
                same_config = (
                    config.port == self.config.port
                    and config.username == self.config.username
                    and bool(config.password) == bool(self.config.password)
                )
                if same_config:
                    return self.status()
                raise RuntimeError("Broker 已运行；修改配置前请先停止")
            self.last_error = ""
            self.output.clear()
            self.events.clear()
            self.clients.clear()
            self._trace_offset = 0
            self._next_event_id = 1
            self._loopback_conflict_checked_at = 0.0
            self._loopback_conflict_cache = []
            if self.trace_path.exists():
                self.trace_path.unlink()
            conf = self._write_config(config)
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self.process = subprocess.Popen(
                [str(self.executable), "-c", str(conf), "-v"],
                cwd=str(self.runtime_root), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                creationflags=creation_flags,
            )
            self._attached_pid = None
            self._attached_verified = False
            self.config = config
            self.started_at = time.time()
            self._save_managed_state(self.process.pid)
            self._output_thread = threading.Thread(target=self._capture_output, name="embedded-mosquitto-output", daemon=True)
            self._output_thread.start()
        try:
            self._wait_ready(config.port)
        except Exception as exc:
            self.last_error = str(exc)
            self.stop()
            raise
        return self.status()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            process = self.process
            managed_pid = self._managed_pid()
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)
            elif managed_pid is not None:
                completed = subprocess.run(
                    ["taskkill", "/PID", str(managed_pid), "/T", "/F"],
                    capture_output=True, text=True, timeout=8,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if completed.returncode != 0 and self._is_owned_process(managed_pid):
                    raise RuntimeError(f"停止内嵌 Broker 失败：PID {managed_pid}")
            self.process = None
            self._attached_pid = None
            self._attached_verified = False
            self.state_path.unlink(missing_ok=True)
            self._read_trace()
        return self.status()

    @property
    def is_running(self) -> bool:
        return self._managed_pid() is not None

    def _read_trace(self) -> None:
        if not self.trace_path.is_file():
            return
        with self.trace_path.open("rb") as file:
            file.seek(self._trace_offset)
            for raw in file:
                try:
                    event = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    continue
                event["id"] = self._next_event_id
                self._next_event_id += 1
                clean = _redact_event(event)
                self.events.append(clean)
                client = clean.get("clientId") or ""
                if client and clean.get("event") in {"connect", "disconnect"}:
                    logical_device_id = _logical_device_id(client)
                    if clean["event"] == "connect" and logical_device_id:
                        for previous_id, previous in self.clients.items():
                            if previous_id != client and previous.get("logicalDeviceId") == logical_device_id and previous.get("online"):
                                previous.update({
                                    "online": False,
                                    "lastEvent": "superseded",
                                    "disconnectReason": f"已由 {client} 新会话替代",
                                    "supersededBy": client,
                                })
                    self.clients[client] = {
                        "clientId": client,
                        "logicalDeviceId": logical_device_id or None,
                        "online": clean["event"] == "connect",
                        "lastEvent": clean["event"],
                        "lastSeenUtcUs": clean.get("utcUs"),
                        "disconnectReason": clean.get("reason") if clean["event"] == "disconnect" else None,
                    }
            self._trace_offset = file.tell()

    def events_after(self, cursor: int = 0, limit: int = 500) -> dict[str, Any]:
        with self._lock:
            self._read_trace()
            selected = [event for event in self.events if _safe_int(event.get("id")) > cursor][:max(1, min(limit, 2000))]
            live_events = list(self.events)[-MAX_LIVE_TRACE_EVENTS:]
            return {"ok": True, "events": selected, "cursor": selected[-1]["id"] if selected else cursor, "trace": correlate_trace(live_events)}

    def trace_for_serials(
        self,
        serials: Iterable[str],
        platform_sent_utc_us: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            self._read_trace()
            return correlate_trace(self.events, serials, platform_sent_utc_us)

    def trace_for_mqtt(
        self,
        mqtt_config: dict[str, Any],
        serials: Iterable[str],
        platform_sent_utc_us: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        host = str(mqtt_config.get("host") or "").strip().lower()
        local_hosts = {"127.0.0.1", "localhost", "::1", *self.lan_addresses()}
        if not self.is_running or _safe_int(mqtt_config.get("port"), 1883) != self.config.port or host not in local_hosts:
            return {"available": False, "reason": "当前测试未使用正在运行的内嵌 Broker", "links": []}
        return self.trace_for_serials(serials, platform_sent_utc_us)

    def clear_trace(self) -> dict[str, Any]:
        with self._lock:
            self.events.clear()
            self._trace_offset = self.trace_path.stat().st_size if self.trace_path.exists() else 0
            self._next_event_id = 1
        return {"ok": True}

    def _version(self) -> str:
        if self._version_value is not None:
            return self._version_value
        try:
            result = subprocess.run([str(self.executable), "-h"], capture_output=True, text=True, timeout=3, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            first = next((line.strip() for line in (result.stdout + result.stderr).splitlines() if "mosquitto version" in line.lower()), "")
            self._version_value = first
            return first
        except Exception:
            return ""

    @staticmethod
    def lan_addresses() -> list[str]:
        addresses: set[str] = set()
        try:
            for result in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                value = str(result[4][0])
                if value and not value.startswith("127.") and not value.startswith("169.254."):
                    addresses.add(value)
        except OSError:
            pass
        return sorted(addresses)

    def loopback_conflict_pids(self) -> list[int]:
        """Return other Windows processes that intercept loopback on this broker port."""
        managed_pid = self._managed_pid()
        if os.name != "nt" or managed_pid is None:
            return []
        now = time.monotonic()
        if now - self._loopback_conflict_checked_at < 10:
            return list(self._loopback_conflict_cache)
        try:
            result = subprocess.run(
                ["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True, timeout=3,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            return []
        conflicts: set[int] = set()
        suffix = f":{self.config.port}"
        for line in result.stdout.splitlines():
            parts = line.split()
            if len(parts) < 4 or not parts[-1].isdigit():
                continue
            local = parts[1].lower()
            remote = parts[2].lower()
            pid = int(parts[-1])
            is_loopback = local.startswith("127.") or local.startswith("[::1]") or local.startswith("::1")
            is_listener = remote in {"0.0.0.0:0", "[::]:0", ":::0"}
            if is_loopback and local.endswith(suffix) and is_listener and pid != managed_pid:
                conflicts.add(pid)
        self._loopback_conflict_checked_at = now
        self._loopback_conflict_cache = sorted(conflicts)
        return list(self._loopback_conflict_cache)

    def status(self) -> dict[str, Any]:
        with self._lock:
            self._read_trace()
            managed_pid = self._managed_pid()
            running = managed_pid is not None
            if not running:
                for client in self.clients.values():
                    if client.get("online"):
                        client.update(online=False, lastEvent="broker-stopped", disconnectReason="Broker 已停止")
            lan_addresses = self.lan_addresses()
            loopback_conflicts = self.loopback_conflict_pids()
            platform_host = lan_addresses[0] if loopback_conflicts and lan_addresses else "127.0.0.1"
            standalone_clients: list[dict[str, Any]] = []
            latest_device_clients: dict[str, dict[str, Any]] = {}
            for client in self.clients.values():
                logical_device_id = str(client.get("logicalDeviceId") or "")
                if not logical_device_id:
                    standalone_clients.append(client)
                    continue
                previous = latest_device_clients.get(logical_device_id)
                client_rank = (bool(client.get("online")), _safe_int(client.get("lastSeenUtcUs")))
                previous_rank = (bool(previous.get("online")), _safe_int(previous.get("lastSeenUtcUs"))) if previous else (False, 0)
                if previous is None or client_rank >= previous_rank:
                    latest_device_clients[logical_device_id] = client
            visible_clients = standalone_clients + list(latest_device_clients.values())
            return {
                "ok": True,
                "running": running,
                "pid": managed_pid,
                "version": self._version(),
                "listenHost": "0.0.0.0",
                "platformHost": platform_host,
                "port": self.config.port,
                "username": self.config.username,
                "passwordConfigured": bool(self.config.password),
                "lanAddresses": lan_addresses,
                "loopbackConflict": bool(loopback_conflicts),
                "loopbackConflictPids": loopback_conflicts,
                "startedAt": self.started_at,
                "uptimeSeconds": round(time.time() - self.started_at, 3) if running and self.started_at else 0,
                "lastError": self.last_error,
                "clients": sorted(visible_clients, key=lambda item: item["clientId"]),
                "onlineClients": sum(bool(item.get("online")) for item in visible_clients),
                "eventCount": len(self.events),
                "output": list(self.output)[-50:],
                "firewallHint": f"锁需连接本机局域网 IP:{self.config.port}；若跨主机无法连接，请允许 mosquitto.exe 通过 Windows 专用网络防火墙。",
            }


EMBEDDED_BROKER = EmbeddedBrokerManager()


def start_embedded_broker(body: dict[str, Any]) -> dict[str, Any]:
    return EMBEDDED_BROKER.start(body)


def stop_embedded_broker(_body: dict[str, Any] | None = None) -> dict[str, Any]:
    return EMBEDDED_BROKER.stop()


def embedded_broker_status(_body: dict[str, Any] | None = None) -> dict[str, Any]:
    return EMBEDDED_BROKER.status()


def poll_embedded_broker_events(body: dict[str, Any]) -> dict[str, Any]:
    return EMBEDDED_BROKER.events_after(_safe_int(body.get("cursor")), _safe_int(body.get("limit"), 500))


def clear_embedded_broker_trace(_body: dict[str, Any] | None = None) -> dict[str, Any]:
    return EMBEDDED_BROKER.clear_trace()

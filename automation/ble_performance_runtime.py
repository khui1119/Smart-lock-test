from __future__ import annotations

import json
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import mqtt_protocol as protocol
from automation.ble_runtime import parse_auth_key
from automation.serial_support import serial_modules


_COM_PATTERN = re.compile(r"^COM\d+$", re.IGNORECASE)
_TERMINAL_STATES = {"completed", "failed", "stopped"}


def _integer(body: dict[str, Any], key: str, minimum: int, maximum: int, default: int | None = None) -> int:
    raw = body.get(key, default)
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise protocol.ProtocolError(f"{key} 必须是整数") from exc
    if not minimum <= value <= maximum:
        raise protocol.ProtocolError(f"{key} 必须在 {minimum}~{maximum} 之间")
    return value


def build_ble_performance_command(body: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    test_type = str(body.get("testType") or "").strip().lower()
    if test_type not in {"timing", "stability", "cycle", "stress"}:
        raise protocol.ProtocolError("蓝牙性能测试类型仅支持 timing、stability、cycle、stress")
    port = str(body.get("port") or "").strip().upper()
    if not _COM_PATTERN.fullmatch(port):
        raise protocol.ProtocolError("请选择有效的 ESP32 USB 串口")
    target = str(body.get("target") or "").strip()
    if not 1 <= len(target.encode("utf-8")) <= 32:
        raise protocol.ProtocolError("目标 SN/名称长度必须为 1~32 字节")
    auth_key = parse_auth_key(str(body.get("authKey") or ""))
    baudrate = _integer(body, "baudrate", 1_200, 4_000_000, 115_200)
    scan_timeout_ms = _integer(body, "scanTimeoutMs", 1_000, 120_000, 10_000)
    stage_timeout_ms = _integer(body, "stageTimeoutMs", 1_000, 120_000, 10_000)
    scenario = str(body.get("scenario") or "").strip()

    command: dict[str, Any] = {
        "command": "run",
        "testType": test_type,
        "target": target,
        "authKeyHex": auth_key.hex().upper(),
        "scanTimeoutMs": scan_timeout_ms,
        "stageTimeoutMs": stage_timeout_ms,
    }
    public_config: dict[str, Any] = {
        "testType": test_type,
        "port": port,
        "baudrate": baudrate,
        "target": target,
        "scanTimeoutMs": scan_timeout_ms,
        "stageTimeoutMs": stage_timeout_ms,
        "scenario": scenario,
    }
    if test_type == "timing":
        command["samples"] = _integer(body, "samples", 1, 10_000, 1)
        public_config["samples"] = command["samples"]
    elif test_type == "stability":
        command["durationSeconds"] = _integer(body, "durationSeconds", 1, 604_800, 3_600)
        command["queryIntervalMs"] = _integer(body, "queryIntervalMs", 100, 3_600_000, 5_000)
        command["rssiIntervalMs"] = _integer(body, "rssiIntervalMs", 100, 3_600_000, 5_000)
        command["autoReconnect"] = bool(body.get("autoReconnect", True))
        public_config.update({key: command[key] for key in ("durationSeconds", "queryIntervalMs", "rssiIntervalMs", "autoReconnect")})
    elif test_type == "cycle":
        command["cycles"] = _integer(body, "cycles", 1, 100_000, 100)
        command["cooldownMs"] = _integer(body, "cooldownMs", 0, 3_600_000, 1_000)
        command["retries"] = _integer(body, "retries", 0, 100, 0)
        public_config.update({key: command[key] for key in ("cycles", "cooldownMs", "retries")})
    else:
        command["durationSeconds"] = _integer(body, "durationSeconds", 1, 604_800, 1_800)
        command["startIntervalMs"] = _integer(body, "startIntervalMs", 100, 60_000, 2_000)
        command["minIntervalMs"] = _integer(body, "minIntervalMs", 100, 60_000, 250)
        command["stepEvery"] = _integer(body, "stepEvery", 1, 100_000, 100)
        public_config.update({key: command[key] for key in ("durationSeconds", "startIntervalMs", "minIntervalMs", "stepEvery")})
    return command, public_config


@dataclass
class BlePerformanceSession:
    session_id: str
    command: dict[str, Any]
    config: dict[str, Any]
    created_at: float = field(default_factory=time.time)
    state: str = "starting"
    events: list[dict[str, Any]] = field(default_factory=list)
    raw_lines: list[str] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    finished_at: float | None = None
    stop_requested: bool = False
    stop_requested_at: float | None = None
    connection: Any = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def start(self) -> None:
        threading.Thread(target=self._run, name=f"ble-performance-{self.session_id}", daemon=True).start()

    def _run(self) -> None:
        serial, _list_ports = serial_modules()
        try:
            self.connection = serial.Serial(
                port=self.config["port"],
                baudrate=self.config["baudrate"],
                timeout=0.25,
                write_timeout=2,
                dsrdtr=False,
                rtscts=False,
            )
            self.connection.dtr = False
            self.connection.rts = False
            self._wait_for_firmware()
            wire_command = {"id": self.session_id, **self.command}
            self._write_json(wire_command)
            with self.lock:
                self.state = "running"
            while True:
                raw = self.connection.readline()
                if not raw:
                    if self.stop_requested and self.stop_requested_at and time.monotonic() - self.stop_requested_at > 5:
                        with self.lock:
                            self.state = "stopped"
                        break
                    continue
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                with self.lock:
                    self.raw_lines.append(line)
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get("id") not in {None, self.session_id}:
                    continue
                safe_event = dict(event)
                safe_event.pop("authKeyHex", None)
                with self.lock:
                    self.events.append(safe_event)
                if event.get("type") == "result":
                    status = str(event.get("status") or "completed")
                    summary = event.get("summary")
                    with self.lock:
                        self.summary = summary if isinstance(summary, dict) else {}
                        self.state = status if status in _TERMINAL_STATES else "completed"
                    break
                if event.get("type") == "error":
                    with self.lock:
                        self.error = str(event.get("message") or "ESP32 固件返回错误")
        except Exception as exc:
            with self.lock:
                self.error = str(exc)
                self.state = "failed"
        finally:
            if self.connection:
                try:
                    self.connection.close()
                except Exception:
                    pass
            self.finished_at = time.time()

    def _write_json(self, payload: dict[str, Any]) -> None:
        self.connection.write((json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8"))
        self.connection.flush()

    def _wait_for_firmware(self) -> None:
        deadline = time.monotonic() + 8
        next_probe = 0.0
        while time.monotonic() < deadline:
            now = time.monotonic()
            if now >= next_probe:
                self._write_json({"command": "hello"})
                next_probe = now + 1
            raw = self.connection.readline()
            if not raw:
                continue
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            with self.lock:
                self.raw_lines.append(line)
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(event, dict) and event.get("type") == "hello":
                with self.lock:
                    self.events.append(event)
                return
        raise protocol.ProtocolError("8秒内未收到ESP32固件hello，请确认已烧录性能固件并选择右侧USB串口")

    def stop(self) -> None:
        self.stop_requested = True
        self.stop_requested_at = time.monotonic()
        connection = self.connection
        if connection and getattr(connection, "is_open", False):
            try:
                self._write_json({"command": "stop", "id": self.session_id})
            except Exception:
                return

    def payload(self, cursor: int) -> dict[str, Any]:
        with self.lock:
            cursor = max(0, min(cursor, len(self.events)))
            payload: dict[str, Any] = {
                "ok": True,
                "sessionId": self.session_id,
                "state": self.state,
                "cursor": len(self.events),
                "events": self.events[cursor:],
                "error": self.error,
                "config": self.config,
            }
            if self.state in _TERMINAL_STATES:
                payload["record"] = self.record()
            return payload

    def record(self) -> dict[str, Any]:
        return {
            "id": self.session_id,
            "kind": "ble-performance",
            "testType": self.config["testType"],
            "status": self.state,
            "config": self.config,
            "elapsedSeconds": round((self.finished_at or time.time()) - self.created_at, 3),
            "summary": self.summary,
            "events": list(self.events),
            "rawOutput": list(self.raw_lines),
            "error": self.error,
        }


_BLE_PERFORMANCE_SESSIONS: dict[str, BlePerformanceSession] = {}
_BLE_PERFORMANCE_LOCK = threading.Lock()


def start_ble_performance(body: dict[str, Any]) -> dict[str, Any]:
    command, config = build_ble_performance_command(body)
    session_id = uuid.uuid4().hex
    session = BlePerformanceSession(session_id, command, config)
    with _BLE_PERFORMANCE_LOCK:
        _BLE_PERFORMANCE_SESSIONS[session_id] = session
    session.start()
    return {"ok": True, "sessionId": session_id, "config": config}


def _session(body: dict[str, Any]) -> BlePerformanceSession:
    session_id = str(body.get("sessionId") or "").strip()
    with _BLE_PERFORMANCE_LOCK:
        session = _BLE_PERFORMANCE_SESSIONS.get(session_id)
    if not session:
        raise protocol.ProtocolError("蓝牙性能测试会话不存在")
    return session


def poll_ble_performance(body: dict[str, Any]) -> dict[str, Any]:
    try:
        cursor = int(body.get("cursor", 0))
    except (TypeError, ValueError) as exc:
        raise protocol.ProtocolError("cursor 必须是整数") from exc
    return _session(body).payload(cursor)


def stop_ble_performance(body: dict[str, Any]) -> dict[str, Any]:
    session = _session(body)
    session.stop()
    return {"ok": True, "sessionId": session.session_id, "state": "stopping"}

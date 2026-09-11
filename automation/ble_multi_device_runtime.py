from __future__ import annotations

import atexit
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import mqtt_protocol as protocol
from automation.ble_performance_runtime import (
    BlePerformanceSession,
    _BLE_SESSION_ID_ALPHABET,
    _wait_for_hello,
    build_ble_performance_command,
    prepare_ble_performance_for_multi_device,
    require_connection_tx_power,
)
from automation.serial_support import serial_modules
from automation.ble_serial_resources import reserve as reserve_ble_resources, release as release_ble_resources


TERMINAL_STATES = {"completed", "failed", "stopped"}
MAX_DEVICES = 5
SESSIONS: dict[str, "BleMultiDeviceSession"] = {}
SESSIONS_LOCK = threading.Lock()


def _new_id() -> str:
    return "".join(secrets.choice(_BLE_SESSION_ID_ALPHABET) for _ in range(6))


def build_ble_multi_device_config(
    body: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    devices = body.get("devices")
    if not isinstance(devices, list) or not 1 <= len(devices) <= MAX_DEVICES:
        raise protocol.ProtocolError("多设备 BLE 性能测试请选择 1~5 台锁")

    base = dict(body)
    base.pop("devices", None)
    base.pop("port", None)
    base.pop("target", None)
    base.pop("authKey", None)
    prepared: list[dict[str, Any]] = []
    ports: set[str] = set()
    targets: set[str] = set()
    for index, raw in enumerate(devices, start=1):
        if not isinstance(raw, dict):
            raise protocol.ProtocolError(f"第 {index} 台设备配置格式错误")
        merged = {
            **base,
            "port": raw.get("port"),
            "target": raw.get("target"),
            "authKey": raw.get("authKey"),
        }
        command, public_config = build_ble_performance_command(merged)
        port_key = public_config["port"].casefold()
        target_key = public_config["target"].casefold()
        name = public_config["target"]
        if port_key in ports:
            raise protocol.ProtocolError(f"ESP32 串口重复：{public_config['port']}")
        if target_key in targets:
            raise protocol.ProtocolError(f"目标锁重复：{public_config['target']}")
        ports.add(port_key)
        targets.add(target_key)
        device_id = f"device-{index}"
        public_config.update({"deviceId": device_id, "deviceName": name})
        prepared.append({
            "id": device_id,
            "name": name,
            "command": command,
            "config": public_config,
            "connection": None,
        })

    first = prepared[0]["config"]
    config = {
        key: value for key, value in first.items()
        if key not in {"testType", "port", "target", "deviceId", "deviceName"}
    }
    config.update({
        "testType": "ble-multi",
        "sourceTestType": first["testType"],
        "deviceCount": len(prepared),
        "devices": [
            {
                "id": item["id"],
                "port": item["config"]["port"],
                "target": item["config"]["target"],
            }
            for item in prepared
        ],
    })
    return prepared, config


@dataclass
class BleMultiDeviceSession:
    session_id: str
    prepared: list[dict[str, Any]]
    config: dict[str, Any]
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    state: str = "starting"
    error: str | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    child_sessions: list[BlePerformanceSession] = field(default_factory=list)
    connections: list[Any] = field(default_factory=list)
    stop_event: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)
    thread: threading.Thread | None = None

    def start(self) -> None:
        self.thread = threading.Thread(
            target=self._run,
            name=f"ble-multi-{self.session_id}",
            daemon=True,
        )
        self.thread.start()

    def emit(self, event: dict[str, Any]) -> None:
        safe = dict(event)
        safe.pop("authKeyHex", None)
        with self.lock:
            self.events.append(safe)

    def _open_connections(self) -> None:
        serial, _list_ports = serial_modules()
        for item in self.prepared:
            if self.stop_event.is_set():
                raise protocol.ProtocolError("用户已停止多设备测试")
            port = item["config"]["port"]
            self.emit({"type": "device-state", "deviceId": item["id"], "name": item["name"], "port": port, "state": "preparing"})
            connection = None
            try:
                connection = serial.Serial(
                    port=port,
                    baudrate=item["config"]["baudrate"],
                    timeout=0.25,
                    write_timeout=2,
                    dsrdtr=False,
                    rtscts=False,
                )
                connection.dtr = False
                connection.rts = False
                connection.reset_input_buffer()
                hello = _wait_for_hello(connection, 8.0)
                if hello is None:
                    raise protocol.ProtocolError("8秒内未确认ESP32串口命令接收就绪，请检查固件启动日志和USB串口")
                require_connection_tx_power(hello)
                item["hello"] = hello
                item["connection"] = connection
                with self.lock:
                    self.connections.append(connection)
                self.emit({"type": "device-state", "deviceId": item["id"], "name": item["name"], "port": port, "state": "ready"})
            except Exception as exc:
                if connection is not None:
                    try:
                        connection.close()
                    except Exception:
                        pass
                self.emit({"type": "device-state", "deviceId": item["id"], "name": item["name"], "port": port, "state": "failed", "error": str(exc)})
                raise protocol.ProtocolError(f"{item['name']}（{port}）准备失败：{exc}") from exc

    def _run(self) -> None:
        cursors: dict[str, tuple[int, int]] = {}
        try:
            self._open_connections()
            barrier = threading.Barrier(len(self.prepared))
            for item in self.prepared:
                child = BlePerformanceSession(
                    session_id=_new_id(),
                    command=item["command"],
                    config=item["config"],
                    connection=item["connection"],
                    firmware_ready=True,
                    firmware_info=item["hello"],
                    start_barrier=barrier,
                    close_connection_on_finish=True,
                )
                self.child_sessions.append(child)
                cursors[child.session_id] = (0, 0)
            for child in self.child_sessions:
                child.start()
            with self.lock:
                self.state = "running"
            while True:
                all_terminal = True
                for item, child in zip(self.prepared, self.child_sessions):
                    event_cursor, tx_cursor = cursors[child.session_id]
                    payload = child.payload(event_cursor, tx_cursor)
                    cursors[child.session_id] = (payload["cursor"], payload["transmittedCursor"])
                    for command in payload["transmitted"]:
                        self.emit({
                            "type": "device-transmit", "deviceId": item["id"],
                            "name": item["name"], "port": item["config"]["port"],
                            "command": command,
                        })
                    for event in payload["events"]:
                        self.emit({
                            "type": "device-receive", "deviceId": item["id"],
                            "name": item["name"], "port": item["config"]["port"],
                            "event": event,
                        })
                    if child.state not in TERMINAL_STATES:
                        all_terminal = False
                if all_terminal:
                    break
                if self.stop_event.is_set():
                    for child in self.child_sessions:
                        if child.state not in TERMINAL_STATES:
                            child.stop()
                time.sleep(0.1)

            if self.stop_event.is_set():
                self.state = "stopped"
            elif any(child.state != "completed" for child in self.child_sessions):
                self.state = "failed"
                failed = [child.error for child in self.child_sessions if child.error]
                self.error = "；".join(failed) or "至少一台设备执行失败"
            else:
                self.state = "completed"
        except Exception as exc:
            self.error = str(exc)
            self.state = "stopped" if self.stop_event.is_set() else "failed"
        finally:
            if self.state == "failed":
                for child in self.child_sessions:
                    if child.state not in TERMINAL_STATES:
                        child.stop()
            for child in self.child_sessions:
                if child.thread is not None:
                    child.thread.join(timeout=6.0)
            self._close_connections()
            self.finished_at = time.time()
            release_ble_resources(self.session_id)

    def _close_connections(self) -> None:
        with self.lock:
            connections = list(self.connections)
            self.connections.clear()
        for connection in connections:
            try:
                connection.close()
            except Exception:
                pass

    def stop(self) -> None:
        self.stop_event.set()
        for child in self.child_sessions:
            if child.state not in TERMINAL_STATES:
                child.stop()
        if not self.child_sessions:
            self._close_connections()

    def _device_records(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        by_device_id = {
            child.config.get("deviceId"): child.record()
            for child in self.child_sessions
        }
        for item in self.prepared:
            record = by_device_id.get(item["id"])
            if record is None:
                record = {
                    "id": item["id"],
                    "kind": "ble-performance",
                    "testType": item["config"]["testType"],
                    "status": "failed" if self.state == "failed" else "stopped",
                    "config": item["config"],
                    "elapsedSeconds": 0,
                    "summary": {},
                    "evaluation": {"passed": False, "message": self.error or "未执行", "checks": []},
                    "events": [],
                    "transmitted": [],
                    "error": self.error or "未执行",
                }
            records.append(record)
        return records

    def record(self) -> dict[str, Any]:
        records = self._device_records()
        devices = []
        for record in records:
            cfg = record.get("config") or {}
            evaluation = record.get("evaluation") or {}
            devices.append({
                "id": cfg.get("deviceId"),
                "name": cfg.get("deviceName"),
                "port": cfg.get("port"),
                "target": cfg.get("target"),
                "status": record.get("status"),
                "passed": bool(evaluation.get("passed") and record.get("status") == "completed"),
                "message": evaluation.get("message"),
                "error": record.get("error"),
                "summary": record.get("summary") or {},
            })
        started = [child.run_started_at for child in self.child_sessions if child.run_started_at is not None]
        spread_ms = round((max(started) - min(started)) * 1000, 3) if len(started) > 1 else 0.0 if started else None
        passed = sum(bool(item["passed"]) for item in devices)
        failed = len(devices) - passed
        summary = {
            "devicesTotal": len(devices),
            "devicesPassed": passed,
            "devicesFailed": failed,
            "syncStartSpreadMs": spread_ms,
            "devices": devices,
        }
        checks = [
            {
                "name": str(item.get("name") or item.get("target") or "设备"),
                "actual": "通过" if item["passed"] else "失败",
                "operator": "=",
                "limit": "通过",
                "passed": item["passed"],
            }
            for item in devices
        ]
        return {
            "id": self.session_id,
            "kind": "ble-performance",
            "testType": "ble-multi",
            "status": self.state,
            "config": self.config,
            "elapsedSeconds": round((self.finished_at or time.time()) - self.created_at, 3),
            "summary": summary,
            "evaluation": {
                "passed": self.state == "completed" and failed == 0,
                "message": "通过" if self.state == "completed" and failed == 0 else "失败",
                "checks": checks,
            },
            "records": records,
            "events": list(self.events),
            "error": self.error,
        }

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
        if self.state in TERMINAL_STATES:
            payload["record"] = self.record()
        return payload


def start_ble_multi_device(body: dict[str, Any]) -> dict[str, Any]:
    prepared, config = build_ble_multi_device_config(body)
    session_id = _new_id()
    owner = session_id
    try:
        reserve_ble_resources(owner, [item["config"]["port"] for item in prepared], [item["config"]["target"] for item in prepared])
    except RuntimeError as exc:
        raise protocol.ProtocolError(str(exc)) from exc
    with SESSIONS_LOCK:
        # Keep unrelated single-device sessions alive; the common lease table
        # already rejects overlapping ports and targets.
        session = BleMultiDeviceSession(session_id, prepared, config)
        SESSIONS[session_id] = session
    try:
        session.start()
    except Exception:
        release_ble_resources(session_id)
        with SESSIONS_LOCK:
            SESSIONS.pop(session_id, None)
        raise
    return {"ok": True, "sessionId": session_id, "config": config}


def _session(body: dict[str, Any]) -> BleMultiDeviceSession:
    session_id = str(body.get("sessionId") or "").strip()
    with SESSIONS_LOCK:
        session = SESSIONS.get(session_id)
    if session is None:
        raise protocol.ProtocolError("多设备 BLE 性能测试会话不存在")
    return session


def poll_ble_multi_device(body: dict[str, Any]) -> dict[str, Any]:
    try:
        cursor = int(body.get("cursor", 0))
    except (TypeError, ValueError) as exc:
        raise protocol.ProtocolError("cursor 必须是整数") from exc
    return _session(body).payload(cursor)


def stop_ble_multi_device(body: dict[str, Any]) -> dict[str, Any]:
    session = _session(body)
    session.stop()
    return {"ok": True, "sessionId": session.session_id, "state": "stopping"}


def stop_all_ble_multi_device() -> None:
    with SESSIONS_LOCK:
        sessions = list(SESSIONS.values())
    for session in sessions:
        if session.state not in TERMINAL_STATES:
            session.stop()


atexit.register(stop_all_ble_multi_device)

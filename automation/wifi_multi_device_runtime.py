from __future__ import annotations

import atexit
import copy
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import mqtt_protocol as protocol
from automation.performance_runtime import (
    WifiPerformanceSession,
    _WIFI_SESSIONS,
    _WIFI_SESSIONS_LOCK,
    _WIFI_START_LOCK,
    build_wifi_command,
)


MAX_DEVICES = 5
TERMINAL_STATES = {"completed", "failed", "stopped"}
MQTT_TEST_TYPES = {"mqtt-blocking", "mqtt-concurrency", "wifi-stability"}
SESSIONS: dict[str, "WifiMultiDeviceSession"] = {}
SESSIONS_LOCK = threading.Lock()


def _new_id() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(6))


def _public_config(config: dict[str, Any]) -> dict[str, Any]:
    safe = copy.deepcopy(config)
    mqtt = safe.get("mqtt")
    if isinstance(mqtt, dict):
        mqtt.pop("password", None)
    return safe


def build_wifi_multi_device_config(
    body: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    devices = body.get("devices")
    if not isinstance(devices, list) or not 1 <= len(devices) <= MAX_DEVICES:
        raise protocol.ProtocolError("多设备 WiFi 性能测试请选择 1~5 台锁")

    base = copy.deepcopy(body)
    base.pop("devices", None)
    base["bleSessionId"] = ""
    base["lockWifiSsid"] = ""
    test_type = str(base.get("testType") or "").strip().lower()
    if not test_type:
        raise protocol.ProtocolError("缺少 WiFi 性能测试类型")

    prepared: list[dict[str, Any]] = []
    sns: set[str] = set()
    hosts: set[str] = set()
    uuids: set[str] = set()
    for index, raw in enumerate(devices, start=1):
        if not isinstance(raw, dict):
            raise protocol.ProtocolError(f"第 {index} 台设备配置格式错误")
        sn = str(raw.get("sn") or "").strip()
        host = str(raw.get("host") or "").strip()
        device_uuid = str(raw.get("uuid") or "").strip()
        if not 1 <= len(sn) <= 64:
            raise protocol.ProtocolError(f"第 {index} 台设备 SN 长度必须为 1~64 个字符")
        if sn.casefold() in sns:
            raise protocol.ProtocolError(f"设备 SN 重复：{sn}")
        if test_type != "mqtt-concurrency":
            if not host:
                raise protocol.ProtocolError(f"{sn} 缺少目标 IP")
            if host.casefold() in hosts:
                raise protocol.ProtocolError(f"目标 IP 重复：{host}")
        if test_type in MQTT_TEST_TYPES:
            if not device_uuid:
                raise protocol.ProtocolError(f"{sn} 缺少设备 UUID")
            if device_uuid.casefold() in uuids:
                raise protocol.ProtocolError(f"设备 UUID 重复：{device_uuid}")

        merged = copy.deepcopy(base)
        if test_type != "mqtt-concurrency":
            merged["host"] = host
        if test_type in MQTT_TEST_TYPES:
            merged.setdefault("mqtt", {})["uuid"] = device_uuid
        command, config = build_wifi_command(merged)
        device_id = f"device-{index}"
        config.update({"deviceId": device_id, "deviceSn": sn})
        prepared.append({
            "id": device_id,
            "sn": sn,
            "host": host,
            "uuid": device_uuid,
            "command": command,
            "config": config,
        })
        sns.add(sn.casefold())
        if host:
            hosts.add(host.casefold())
        if device_uuid:
            uuids.add(device_uuid.casefold())

    parent_config = {
        "testType": "wifi-multi",
        "sourceTestType": test_type,
        "deviceCount": len(prepared),
        "scenario": str(base.get("scenario") or "").strip(),
        "thresholds": copy.deepcopy(base.get("thresholds") or {}),
        "wifiRssi": {
            "available": False,
            "reason": "多设备并行模式未绑定每台锁的独立 BLE 会话，因此不采集锁端 WiFi RSSI",
        },
        "devices": [
            {"id": item["id"], "sn": item["sn"], "host": item["host"], "uuid": item["uuid"]}
            for item in prepared
        ],
    }
    return prepared, parent_config


@dataclass
class WifiMultiDeviceSession:
    session_id: str
    prepared: list[dict[str, Any]]
    config: dict[str, Any]
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    state: str = "starting"
    error: str | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    child_sessions: list[WifiPerformanceSession] = field(default_factory=list)
    stop_event: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)
    thread: threading.Thread | None = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self._run, name=f"wifi-multi-{self.session_id}", daemon=True)
        self.thread.start()

    def emit(self, event: dict[str, Any]) -> None:
        with self.lock:
            self.events.append(event)

    def _run(self) -> None:
        cursors: dict[str, int] = {}
        try:
            barrier = threading.Barrier(len(self.prepared))
            for item in self.prepared:
                child = WifiPerformanceSession(
                    session_id=_new_id(),
                    command=item["command"],
                    config=item["config"],
                    start_barrier=barrier,
                )
                self.child_sessions.append(child)
                cursors[child.session_id] = 0
                self.emit({"type": "device-state", "deviceId": item["id"], "sn": item["sn"], "state": "ready"})
            for child in self.child_sessions:
                child.start()
            self.state = "running"

            while True:
                all_terminal = True
                for item, child in zip(self.prepared, self.child_sessions):
                    payload = child.payload(cursors[child.session_id])
                    cursors[child.session_id] = payload["cursor"]
                    for line in payload.get("lines") or []:
                        self.emit({
                            "type": "device-output",
                            "deviceId": item["id"],
                            "sn": item["sn"],
                            "line": line,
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
                errors = [child.error for child in self.child_sessions if child.error]
                self.error = "；".join(errors) or "至少一台设备执行失败"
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
                process = child.process
                if process is not None and process.poll() is None:
                    child.stop()
            self.finished_at = time.time()

    def stop(self) -> None:
        self.stop_event.set()
        for child in self.child_sessions:
            if child.state not in TERMINAL_STATES:
                child.stop()

    def _device_records(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for item, child in zip(self.prepared, self.child_sessions):
            record = child.record()
            record["status"] = child.state
            records.append(record)
        return records

    def record(self) -> dict[str, Any]:
        records = self._device_records()
        devices: list[dict[str, Any]] = []
        for record in records:
            config = record.get("config") or {}
            evaluation = record.get("evaluation") or {}
            devices.append({
                "id": config.get("deviceId"),
                "sn": config.get("deviceSn"),
                "host": config.get("host"),
                "uuid": (config.get("mqtt") or {}).get("uuid"),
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
            "wifiRssiAvailable": False,
            "wifiRssiNote": self.config["wifiRssi"]["reason"],
            "devices": devices,
        }
        return {
            "id": self.session_id,
            "kind": "wifi-performance",
            "testType": "wifi-multi",
            "status": self.state,
            "config": _public_config(self.config),
            "elapsedSeconds": round((self.finished_at or time.time()) - self.created_at, 3),
            "summary": summary,
            "evaluation": {
                "passed": self.state == "completed" and failed == 0,
                "message": "通过" if self.state == "completed" and failed == 0 else "失败",
                "checks": [
                    {
                        "name": item["sn"] or "设备",
                        "actual": "通过" if item["passed"] else "失败",
                        "operator": "=",
                        "limit": "通过",
                        "passed": item["passed"],
                    }
                    for item in devices
                ],
            },
            "records": records,
            "events": [],
            "error": self.error,
        }

    def payload(self, cursor: int) -> dict[str, Any]:
        with self.lock:
            cursor = max(0, min(int(cursor), len(self.events)))
            payload: dict[str, Any] = {
                "ok": True,
                "sessionId": self.session_id,
                "state": self.state,
                "cursor": len(self.events),
                "events": self.events[cursor:],
                "error": self.error,
                "config": _public_config(self.config),
            }
        if self.state in TERMINAL_STATES:
            payload["record"] = self.record()
        return payload


def wifi_multi_device_active() -> bool:
    with SESSIONS_LOCK:
        return any(session.state not in TERMINAL_STATES for session in SESSIONS.values())


def start_wifi_multi_device(body: dict[str, Any]) -> dict[str, Any]:
    prepared, config = build_wifi_multi_device_config(body)
    with _WIFI_START_LOCK:
        with _WIFI_SESSIONS_LOCK:
            if any(session.state in {"starting", "running"} for session in _WIFI_SESSIONS.values()):
                raise protocol.ProtocolError("已有单设备 WiFi 性能测试正在运行，请先停止当前测试")
        with SESSIONS_LOCK:
            if any(session.state not in TERMINAL_STATES for session in SESSIONS.values()):
                raise protocol.ProtocolError("已有多设备 WiFi 性能测试正在运行")
            session_id = _new_id()
            session = WifiMultiDeviceSession(session_id, prepared, config)
            SESSIONS[session_id] = session
    session.start()
    return {"ok": True, "sessionId": session_id, "config": _public_config(config)}


def _session(body: dict[str, Any]) -> WifiMultiDeviceSession:
    session_id = str(body.get("sessionId") or "").strip()
    with SESSIONS_LOCK:
        session = SESSIONS.get(session_id)
    if session is None:
        raise protocol.ProtocolError("多设备 WiFi 性能测试会话不存在")
    return session


def poll_wifi_multi_device(body: dict[str, Any]) -> dict[str, Any]:
    return _session(body).payload(int(body.get("cursor") or 0))


def stop_wifi_multi_device(body: dict[str, Any]) -> dict[str, Any]:
    session = _session(body)
    session.stop()
    return {"ok": True, "sessionId": session.session_id, "state": "stopping"}


def stop_all_wifi_multi_device() -> None:
    with SESSIONS_LOCK:
        sessions = list(SESSIONS.values())
    for session in sessions:
        if session.state not in TERMINAL_STATES:
            session.stop()


atexit.register(stop_all_wifi_multi_device)

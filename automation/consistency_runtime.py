from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import mqtt_protocol as protocol
from automation.ble_runtime import run_ble_visual_case_with_profile
from automation.mqtt_runtime import start_mqtt_batch_session, stop_mqtt_batch_session


_SESSIONS: dict[str, "ConsistencySession"] = {}
_LOCK = threading.Lock()


def _reply_ok(result: dict[str, Any]) -> bool:
    return bool(result.get("ok")) and any(
        str((item.get("payload") or {}).get("code") or "") == "000000"
        for item in result.get("received") or [] if isinstance(item, dict)
    )


def _ble_ok(result: dict[str, Any]) -> bool:
    return bool(result.get("ok")) and any(
        str((item.get("payload") or {}).get("status") or "").upper() == "0X00"
        for item in result.get("received") or [] if isinstance(item, dict)
    )


def _mqtt_value(result: dict[str, Any], section: str, field: str) -> Any:
    for item in result.get("received") or []:
        payload = item.get("payload") if isinstance(item, dict) else None
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, dict) and isinstance(data.get(section), dict):
            return data[section].get(field)
    return None


def _ble_switch_value(result: dict[str, Any], tag: str) -> int | None:
    for item in result.get("received") or []:
        payload = item.get("payload") if isinstance(item, dict) else None
        for tlv in (payload or {}).get("tlv") or []:
            if str(tlv.get("tag") or "").upper() != tag.upper():
                continue
            raw = str(tlv.get("valueHex") or "").replace(" ", "")
            if len(raw) == 2:
                return int(raw, 16)
    return None


@dataclass
class ConsistencySession:
    session_id: str
    body: dict[str, Any]
    state: str = "starting"
    error: str = ""
    records: list[dict[str, Any]] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def start(self) -> None:
        threading.Thread(target=self._run, name=f"consistency-{self.session_id}", daemon=True).start()

    def _run(self) -> None:
        broker = self.body.get("broker") or {}
        mqtt_session_id = ""
        try:
            self.state = "running"
            import importlib
            mqtt = importlib.import_module("paho.mqtt.client")
            started = start_mqtt_batch_session({"broker": broker, "timeout": self.body.get("timeout", 8)}, mqtt)
            mqtt_session_id = str(started["sessionId"])
            cases = [
                ("设备状态", "devInfo.queryStatus", "getConfig", "doorInfo", None, None),
                ("锁声音开启", "config.soundOn", "getConfig", "doorInfo", "config.querySound", ("sound", "0x02", 1)),
                ("锁声音关闭", "config.soundOff", "getConfig", "doorInfo", "config.querySound", ("sound", "0x02", 0)),
                ("自动开锁开启", "config.autoUnlockOn", "getConfig", "doorInfo", "config.queryAutoUnlock", ("unlock", "0x03", 1)),
                ("自动落锁开启", "config.autoLockOn", "getConfig", "doorInfo", "config.queryAutoLock", ("lock", "0x04", 1)),
                ("键盘启用", "config.keyboardOn", "getConfig", "doorInfo", "config.queryKeyboard", ("keyboard", "0x05", 1)),
            ]
            for title, write_case, mqtt_cmd, mqtt_data, query_case, mapping in cases:
                if not self.body.get("items", {}).get(write_case, True):
                    continue
                request = {"caseId": write_case, "sessionId": self.body["bleSessionId"], "timeout": self.body.get("timeout", 8), "ble": {"headerMode": "none"}}
                ble_write = run_ble_visual_case_with_profile(request)
                mqtt_result = self._run_mqtt(mqtt_session_id, mqtt_cmd, mqtt_data)
                ble_query = run_ble_visual_case_with_profile({**request, "caseId": query_case}) if query_case else ble_write
                expected = mapping[2] if mapping else None
                ble_value = _ble_switch_value(ble_query, mapping[1]) if mapping else None
                mqtt_value = _mqtt_value(mqtt_result, "doorInfo", mapping[0]) if mapping else None
                passed = _ble_ok(ble_write) and _ble_ok(ble_query) and _reply_ok(mqtt_result)
                if mapping:
                    passed = passed and ble_value == expected and mqtt_value == expected
                record = {"title": title, "passed": passed, "bleWrite": ble_write, "bleQuery": ble_query, "mqtt": mqtt_result, "expected": expected, "bleValue": ble_value, "mqttValue": mqtt_value}
                with self.lock:
                    self.records.append(record)
                    self.lines.append(f"{'通过' if passed else '失败'}：{title} | BLE={ble_value if mapping else '已回复'} MQTT={mqtt_value if mapping else '已回复'}")
            self.state = "completed"
        except Exception as exc:
            self.error = str(exc)
            self.state = "failed"
        finally:
            if mqtt_session_id:
                stop_mqtt_batch_session({"mqttSessionId": mqtt_session_id})

    def _run_mqtt(self, session_id: str, cmd: str, data: Any) -> dict[str, Any]:
        from mqtt_visual_runner import run_mqtt_case_with_profile
        request = {"uuid": self.body["uuid"], "cmd": cmd, "data": data, "timeout": self.body.get("timeout", 8), "mqttSessionId": session_id, "caseId": "getConfig.doorInfo"}
        return run_mqtt_case_with_profile(request)

    def payload(self) -> dict[str, Any]:
        with self.lock:
            return {"ok": True, "sessionId": self.session_id, "state": self.state, "error": self.error, "records": self.records, "lines": self.lines}


def start_consistency_session(body: dict[str, Any]) -> dict[str, Any]:
    if not str(body.get("bleSessionId") or "").strip():
        from automation.ble_runtime import BLE_SESSIONS, BLE_SESSIONS_LOCK
        with BLE_SESSIONS_LOCK:
            sessions = list(BLE_SESSIONS)
        if len(sessions) != 1:
            raise protocol.ProtocolError("请先在 BLE 自动化页面连接并认证唯一的门锁")
        body = dict(body, bleSessionId=sessions[0])
    if not str(body.get("uuid") or "").strip():
        raise protocol.ProtocolError("请填写设备 UUID")
    if not str((body.get("broker") or {}).get("host") or "").strip():
        raise protocol.ProtocolError("请填写 MQTT 地址")
    session = ConsistencySession(uuid.uuid4().hex[:8], body)
    with _LOCK:
        _SESSIONS[session.session_id] = session
    session.start()
    return {"ok": True, "sessionId": session.session_id}


def poll_consistency_session(body: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        session = _SESSIONS.get(str(body.get("sessionId") or ""))
    if not session:
        raise protocol.ProtocolError("一致性验证会话不存在")
    return session.payload()

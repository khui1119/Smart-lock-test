from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from typing import Any

import mqtt_protocol as protocol
from automation.ble_runtime import run_ble_visual_case_with_profile
from automation.connection_parameters import normalize_mqtt_connection
from automation.mqtt_runtime import start_mqtt_batch_session, stop_mqtt_batch_session


@dataclass(frozen=True)
class ConsistencyCase:
    id: str
    title: str
    category: str
    ble_write_case: str | None
    ble_query_case: str
    mqtt_section: str
    mqtt_field: str
    expected: int | None
    ble_tag: str
    mqtt_write_case: str
    mqtt_case_id: str = "getConfig.doorInfo"


CONSISTENCY_CASES: tuple[ConsistencyCase, ...] = (
    ConsistencyCase("config.openTimeout20", "配置开门超时时间", "配置设置", "config.openTimeout20s", "config.queryOpenTimeout", "doorInfo", "openTimeout", 20, "0x15", "setConfig.openTimeout"),
    ConsistencyCase("config.soundOff", "关闭锁声音", "配置设置", "config.soundOff", "config.querySound", "doorInfo", "sound", 0, "0x02", "setConfig.soundOff"),
    ConsistencyCase("config.soundOn", "开启锁声音", "配置设置", "config.soundOn", "config.querySound", "doorInfo", "sound", 1, "0x02", "setConfig.sound"),
    ConsistencyCase("config.autoUnlockOff", "关闭自动开锁", "配置设置", "config.autoUnlockOff", "config.queryAutoUnlock", "doorInfo", "unlock", 0, "0x03", "setConfig.unlockOff"),
    ConsistencyCase("config.autoUnlockOn", "开启自动开锁", "配置设置", "config.autoUnlockOn", "config.queryAutoUnlock", "doorInfo", "unlock", 1, "0x03", "setConfig.unlock"),
    ConsistencyCase("config.autoLockOff", "关闭自动落锁", "配置设置", "config.autoLockOff", "config.queryAutoLock", "doorInfo", "lock", 0, "0x04", "setConfig.lockOff"),
    ConsistencyCase("config.autoLockOn", "开启自动落锁", "配置设置", "config.autoLockOn", "config.queryAutoLock", "doorInfo", "lock", 1, "0x04", "setConfig.lock"),
    ConsistencyCase("config.keyboardOff", "禁用键盘", "配置设置", "config.keyboardOff", "config.queryKeyboard", "doorInfo", "keyboard", 0, "0x05", "setConfig.keyboardOff"),
    ConsistencyCase("config.keyboardOn", "启用键盘", "配置设置", "config.keyboardOn", "config.queryKeyboard", "doorInfo", "keyboard", 1, "0x05", "setConfig.keyboard"),
)

_SESSIONS: dict[str, "ConsistencySession"] = {}
_LOCK = threading.Lock()


def list_consistency_cases() -> list[dict[str, Any]]:
    return [{"id": item.id, "title": item.title, "category": item.category, "defaultSelected": True} for item in CONSISTENCY_CASES]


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


def _ble_tlv_value(result: dict[str, Any], tag: str) -> int | None:
    for item in result.get("received") or []:
        payload = item.get("payload") if isinstance(item, dict) else None
        for tlv in (payload or {}).get("tlv") or []:
            if str(tlv.get("tag") or "").upper() != tag.upper():
                continue
            raw = str(tlv.get("valueHex") or "").replace(" ", "")
            try:
                return int.from_bytes(bytes.fromhex(raw), "little") if raw else None
            except ValueError:
                return None
    return None


def _ble_switch_value(result: dict[str, Any], tag: str) -> int | None:
    return _ble_tlv_value(result, tag)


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

    def _line(self, message: str) -> None:
        with self.lock:
            self.lines.append(message)

    def _run(self) -> None:
        broker = self.body.get("broker") or {}
        mqtt_session_id = ""
        try:
            self.state = "running"
            import importlib
            mqtt = importlib.import_module("paho.mqtt.client")
            started = start_mqtt_batch_session({"broker": broker, "timeout": self.body.get("timeout", 8)}, mqtt)
            mqtt_session_id = str(started["sessionId"])
            selected = set(self.body.get("caseIds") or [])
            for case in CONSISTENCY_CASES:
                if selected and case.id not in selected:
                    continue
                self._line(f"开始：{case.title}")
                try:
                    record = self._run_case(case, mqtt_session_id)
                except Exception as exc:
                    record = {"id": case.id, "title": case.title, "category": case.category, "passed": False, "error": str(exc), "expected": case.expected, "directions": []}
                with self.lock:
                    self.records.append(record)
                    self.lines.append(f"{'通过' if record['passed'] else '失败'}：{case.title}{' | ' + record.get('error', '') if record.get('error') else ''}")
            self.state = "completed" if self.records else "failed"
            if not self.records:
                self.error = "未选择一致性验证项目"
        except Exception as exc:
            self.error = str(exc)
            self.state = "failed"
        finally:
            if mqtt_session_id:
                stop_mqtt_batch_session({"sessionId": mqtt_session_id})

    def _run_case(self, case: ConsistencyCase, mqtt_session_id: str) -> dict[str, Any]:
        expected = case.expected
        if case.id == "config.openTimeout20":
            expected = int(self.body.get("openTimeoutSeconds") or 20)
            if not 1 <= expected <= 65535:
                raise protocol.ProtocolError("开门超时时间必须为 1~65535 秒")
        if expected is None or not case.ble_write_case:
            raise protocol.ProtocolError("该一致性项目缺少可回查写入定义")
        mqtt_data = {case.mqtt_section: {case.mqtt_field: expected}}

        ble_write = self._run_ble(case.ble_write_case, open_timeout_seconds=expected if case.id == "config.openTimeout20" else None)
        ble_after_ble = self._run_ble(case.ble_query_case)
        mqtt_after_ble = self._run_mqtt(mqtt_session_id, "getConfig", case.mqtt_section, case.mqtt_case_id)
        ble_direction = self._direction_result("BLE 写入", case, expected, ble_write, ble_after_ble, mqtt_after_ble)

        mqtt_write = self._run_mqtt(mqtt_session_id, "setConfig", mqtt_data, case.mqtt_write_case)
        mqtt_after_mqtt = self._run_mqtt(mqtt_session_id, "getConfig", case.mqtt_section, case.mqtt_case_id)
        ble_after_mqtt = self._run_ble(case.ble_query_case)
        mqtt_direction = self._direction_result("MQTT 写入", case, expected, mqtt_write, ble_after_mqtt, mqtt_after_mqtt, write_is_ble=False)

        passed = ble_direction["passed"] and mqtt_direction["passed"]
        title = f"配置开门超时时间（{expected} 秒）" if case.id == "config.openTimeout20" else case.title
        return {"id": case.id, "title": title, "category": case.category, "passed": passed, "expected": expected, "directions": [ble_direction, mqtt_direction]}

    def _direction_result(self, name: str, case: ConsistencyCase, expected: int, write: dict[str, Any], ble_query: dict[str, Any], mqtt_query: dict[str, Any], *, write_is_ble: bool = True) -> dict[str, Any]:
        ble_value = _ble_tlv_value(ble_query, case.ble_tag)
        mqtt_value = _mqtt_value(mqtt_query, case.mqtt_section, case.mqtt_field)
        write_ok = _ble_ok(write) if write_is_ble else _reply_ok(write)
        passed = write_ok and _ble_ok(ble_query) and _reply_ok(mqtt_query) and ble_value == expected and mqtt_value == expected
        return {"name": name, "passed": passed, "write": write, "bleQuery": ble_query, "mqttQuery": mqtt_query, "bleValue": ble_value, "mqttValue": mqtt_value}

    def _run_ble(self, case_id: str, *, open_timeout_seconds: int | None = None) -> dict[str, Any]:
        request = {"caseId": case_id, "sessionId": self.body["bleSessionId"], "timeout": self.body.get("timeout", 8), "ble": {"headerMode": "none"}}
        if open_timeout_seconds is not None:
            request["openTimeoutSeconds"] = open_timeout_seconds
        return run_ble_visual_case_with_profile(request)

    def _run_mqtt(self, session_id: str, cmd: str, data: Any, case_id: str) -> dict[str, Any]:
        from mqtt_visual_runner import run_mqtt_case_with_profile
        request = {"uuid": self.body["uuid"], "cmd": cmd, "data": data, "timeout": self.body.get("timeout", 8), "mqttSessionId": session_id, "caseId": case_id, "modelId": self.body.get("modelId")}
        return run_mqtt_case_with_profile(request)

    def payload(self) -> dict[str, Any]:
        with self.lock:
            return {"ok": True, "sessionId": self.session_id, "state": self.state, "error": self.error, "records": self.records, "lines": self.lines}


def start_consistency_session(body: dict[str, Any]) -> dict[str, Any]:
    body = dict(body, broker=normalize_mqtt_connection(body.get("broker"), require_host=True))
    if not str(body.get("bleSessionId") or "").strip():
        from automation.ble_runtime import BLE_SESSIONS, BLE_SESSIONS_LOCK
        with BLE_SESSIONS_LOCK:
            sessions = [key for key, value in BLE_SESSIONS.items() if value.status().get("connected") and value.status().get("authenticated")]
        if len(sessions) != 1:
            raise protocol.ProtocolError("请先在 BLE 自动化页面连接并认证唯一的门锁")
        body = dict(body, bleSessionId=sessions[0])
    if not str(body.get("uuid") or "").strip():
        raise protocol.ProtocolError("请填写设备 UUID")
    if not body.get("caseIds"):
        raise protocol.ProtocolError("请至少选择一个一致性验证项目")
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

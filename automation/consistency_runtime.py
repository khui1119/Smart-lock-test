from __future__ import annotations

import secrets
import threading
import time
import uuid
from datetime import datetime
from dataclasses import dataclass, field, replace
from typing import Any

import mqtt_protocol as protocol
from automation.ble_runtime import run_ble_visual_case_with_profile
from automation.connection_parameters import normalize_mqtt_connection
from automation.mqtt_runtime import start_mqtt_batch_session, stop_mqtt_batch_session
from automation.case_definitions import COMMAND_PRESETS
from automation.cases import ble_case_ids_for_model
from automation.device_profiles import load_device_profile_catalog
from automation.consistency_protocol import require_success, matching_permission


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
    required_parameters: tuple[str, ...] = ()
    required_capabilities: tuple[str, ...] = ()
    kind: str = "config"


CONFIG_CASES = (
    ConsistencyCase("config.openTimeout20", "配置开门超时时间", "配置设置", "config.openTimeout20s", "config.queryOpenTimeout", "doorInfo", "openTimeout", 20, "0x15", "setConfig.openTimeout", required_parameters=("openTimeoutSeconds",), required_capabilities=("configuration.open_timeout",)),
    ConsistencyCase("config.soundOff", "关闭锁声音", "配置设置", "config.soundOff", "config.querySound", "doorInfo", "sound", 0, "0x02", "setConfig.soundOff", required_capabilities=("configuration.sound",)),
    ConsistencyCase("config.soundOn", "开启锁声音", "配置设置", "config.soundOn", "config.querySound", "doorInfo", "sound", 1, "0x02", "setConfig.sound", required_capabilities=("configuration.sound",)),
    ConsistencyCase("config.autoUnlockOff", "关闭自动开锁", "配置设置", "config.autoUnlockOff", "config.queryAutoUnlock", "doorInfo", "unlock", 0, "0x03", "setConfig.unlockOff", required_capabilities=("configuration.auto_unlock", "configuration.unlock_switch")),
    ConsistencyCase("config.autoUnlockOn", "开启自动开锁", "配置设置", "config.autoUnlockOn", "config.queryAutoUnlock", "doorInfo", "unlock", 1, "0x03", "setConfig.unlock", required_capabilities=("configuration.auto_unlock", "configuration.unlock_switch")),
    ConsistencyCase("config.autoLockOff", "关闭自动落锁", "配置设置", "config.autoLockOff", "config.queryAutoLock", "doorInfo", "lock", 0, "0x04", "setConfig.lockOff", required_capabilities=("configuration.auto_lock",)),
    ConsistencyCase("config.autoLockOn", "开启自动落锁", "配置设置", "config.autoLockOn", "config.queryAutoLock", "doorInfo", "lock", 1, "0x04", "setConfig.lock", required_capabilities=("configuration.auto_lock",)),
    ConsistencyCase("config.keyboardOff", "禁用键盘", "配置设置", "config.keyboardOff", "config.queryKeyboard", "doorInfo", "keyboard", 0, "0x05", "setConfig.keyboardOff", required_capabilities=("configuration.keyboard",)),
    ConsistencyCase("config.keyboardOn", "启用键盘", "配置设置", "config.keyboardOn", "config.queryKeyboard", "doorInfo", "keyboard", 1, "0x05", "setConfig.keyboard", required_capabilities=("configuration.keyboard",)),
    ConsistencyCase("config.systemTime", "同步系统时间", "配置设置", "config.setTime", "config.queryTime", "sysInfo", "sysTime", None, "0x06", "setConfig.sysTime", "getConfig.sysInfo", required_capabilities=("configuration.device_time.read", "configuration.device_time.write")),
)
QUERY_CASES = tuple(replace(case, id="query."+case.mqtt_field, title="查询"+label+"一致性", category="配置查询", kind="query")
    for case, label in ((CONFIG_CASES[0], "开门超时"), (CONFIG_CASES[1], "声音开关"), (CONFIG_CASES[3], "自动开锁"), (CONFIG_CASES[5], "自动落锁"), (CONFIG_CASES[7], "键盘开关"), (CONFIG_CASES[9], "系统时间")))
PERMISSION_CASES = tuple(ConsistencyCase(
    "permission."+kind, label+"：新增 / 回查 / 删除", "密码权限", "whitelist.addPassword"+suffix,
    "whitelist.queryPassword", "", "", None, "", "insertPermission.password"+suffix,
    required_parameters=("permissionCode",), required_capabilities=("credential.password.create", "credential.password.query", "credential.password.delete", "credential.filter.code")+(("credential.constraint."+capability,) if capability else ()), kind="permission")
    for kind, suffix, label, capability in (
        ("passwordLifecycle", "", "普通密码", ""), ("effectiveTime", ".effectiveTime", "有效期密码", "effective_time"),
        ("count", ".count", "次数密码", "count"), ("period", ".period", "时段一密码", "period1"),
        ("period2", ".period2", "时段二密码", "period2"), ("period3", ".period3", "时段三密码", "period3"),
        ("week", ".week", "周重复密码", "week"), ("combined", ".combined", "组合周期密码", "combined")))
CONSISTENCY_CASES = (*QUERY_CASES, *CONFIG_CASES, *PERMISSION_CASES)
_SESSIONS: dict[str, "ConsistencySession"] = {}
_LOCK = threading.Lock()


def _canonical_model(value):
    model = str(value or "").strip().upper()
    return model[1:] if model in {"L001", "L002"} else model


def _supported_models(case):
    required = {case.ble_query_case}
    if case.kind != "query":
        required.add(case.ble_write_case)
    if case.kind == "permission":
        required.add("whitelist.deletePassword")
    return [model for model in ("001", "002") if required <= ble_case_ids_for_model(model)]


def list_consistency_cases():
    return [{"id": case.id, "title": case.title, "category": case.category, "defaultSelected": case.kind != "permission",
             "description": "BLE 新增 → MQTT 回查并删除；MQTT 新增 → BLE 回查并删除" if case.kind == "permission" else "仅查询两端当前配置" if case.kind == "query" else "MQTT 修改 → MQTT 查询 → BLE 查询 → BLE 修改 → BLE 查询 → MQTT 查询",
             "requiredParameters": [], "requiredCapabilities": list(case.required_capabilities),
             "supportedModels": _supported_models(case)} for case in CONSISTENCY_CASES]


def _reply_ok(result):
    try:
        require_success(result, "mqtt")
        return True
    except protocol.ProtocolError:
        return False


def _ble_ok(result):
    try:
        require_success(result, "ble")
        return True
    except protocol.ProtocolError:
        return False


def _mqtt_value(result, section, key):
    for item in result.get("received") or []:
        data = (item.get("payload") or {}).get("data")
        if isinstance(data, dict) and isinstance(data.get(section), dict):
            return data[section].get(key)
    return None


def _ble_tlv_value(result, tag):
    for item in result.get("received") or []:
        for tlv in (item.get("payload") or {}).get("tlv") or []:
            if str(tlv.get("tag", "")).lower() == tag.lower():
                try:
                    raw = bytes.fromhex(tlv.get("valueHex", ""))
                    if tag.lower() == "0x04" and len(raw) == 5:
                        return raw[0]  # The remaining four bytes are auto-lock delay.
                    return int.from_bytes(raw, "little") if raw else None
                except ValueError:
                    return None
    return None


_ble_switch_value = _ble_tlv_value


@dataclass
class ConsistencySession:
    session_id: str
    body: dict[str, Any]
    state: str = "starting"
    error: str = ""
    records: list = field(default_factory=list)
    lines: list = field(default_factory=list)
    events: list = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    steps: list = field(default_factory=list)

    def start(self):
        threading.Thread(target=self._run, name=f"consistency-{self.session_id}", daemon=True).start()

    def _line(self, message, kind="info"):
        with self.lock:
            self.lines.append(message)
            self.events.append({"time": datetime.now().isoformat(timespec="milliseconds"), "kind": kind, "message": message})

    def _run(self):
        session_id = ""
        try:
            import importlib
            self.state = "running"
            session_id = start_mqtt_batch_session({"broker": self.body.get("broker") or {}, "timeout": self.body.get("timeout", 8)}, importlib.import_module("paho.mqtt.client"))["sessionId"]
            for case in CONSISTENCY_CASES:
                if case.id not in self.body.get("caseIds", []):
                    continue
                self._line(f"开始：{case.title}")
                record = self._run_case(case, session_id)
                with self.lock:
                    self.records.append(record)
                label = "通过" if record["passed"] else "已跳过" if record["resultCategory"] in {"skipped", "not-supported", "blocked"} else "失败"
                self._line(f"{label}：{case.title} {record.get('error', '')}", "ok" if record["passed"] else "bad" if label == "失败" else "warn")
            self.state = "completed"
        except Exception as exc:
            self.error, self.state = str(exc), "failed"
        finally:
            if session_id:
                stop_mqtt_batch_session({"sessionId": session_id})

    def _step(self, name, transport, call, reader=None, expected=None, check=False, tolerance=0):
        step = {"name": name, "protocol": transport, "passed": False, "result": {}}
        self.steps.append(step)
        self._line(f"开始：步骤 {len(self.steps)}｜{name}")
        try:
            result = call()
            step["result"] = result
            if reader:
                actual = reader(result)
                step["actual"] = actual
                if check:
                    step["expected"] = expected
                    matches = actual == expected
                    if tolerance and isinstance(actual, int) and not isinstance(actual, bool) and isinstance(expected, int):
                        matches = abs(actual-expected) <= tolerance
                    if not matches:
                        raise protocol.ProtocolError("回查值与预期不一致")
            else:
                require_success(result, transport)
                actual = None
            step["passed"] = True
            received = result.get("received") or []
            payload = next((item.get("payload") for item in received if isinstance(item.get("payload"), dict)), {})
            code = payload.get("status" if transport == "ble" else "code", "-")
            self._line(f"{name}｜{'status' if transport == 'ble' else 'code'}={code}｜返回 {len(received)} 条｜{result.get('elapsedMs', 0)} ms", "ok")
            return actual
        except Exception as exc:
            step["error"] = str(exc)
            self._line(f"{name}｜{exc}", "bad")
            raise

    def _run_case(self, case, mqtt_session_id):
        self.steps = []
        started = time.monotonic()
        record = {"id": case.id, "title": case.title, "category": case.category, "passed": False, "resultCategory": "failed", "error": "", "steps": self.steps}
        model = _canonical_model(self.body.get("modelId"))
        try:
            if model not in _supported_models(case):
                record.update(resultCategory="not-supported", error="当前型号没有该双协议测试项")
                return record
            catalog = load_device_profile_catalog(strict=True)
            decision = catalog.evaluate_required_capabilities(catalog.resolve_model(model).profile, case.required_capabilities)
            if not decision.allows_execution:
                record.update(resultCategory="not-supported" if "not-supported" in decision.result_statuses else "blocked", error=decision.reason or "型号能力不支持或待确认")
                return record
            if case.kind == "permission":
                code = str(self.body.get("permissionCode") or f"{secrets.randbelow(900000) + 100000}").strip()
                record["parameters"] = {"permissionCode": code}
                if len(code) != 6 or not code.isascii() or not code.isdigit():
                    record.update(resultCategory="skipped", error="请填写 6 位专用权限测试密码，本用例已跳过")
                    return record
                if not self._permission_case(case, mqtt_session_id, code):
                    record.update(resultCategory="skipped", error="测试密码已存在，未修改该权限")
                    return record
            else:
                timeout = self.body.get("openTimeoutSeconds")
                if case.kind == "config" and case.mqtt_field == "openTimeout":
                    timeout = timeout if timeout is not None else secrets.randbelow(56) + 5
                    record["parameters"] = {"openTimeoutSeconds": timeout}
                self._config_case(case, mqtt_session_id, timeout)
            record.update(passed=True, resultCategory="passed")
        except Exception as exc:
            record["error"] = str(exc)
        finally:
            record["elapsedMs"] = round((time.monotonic()-started)*1000)
        return record

    def _config_reader(self, case, transport, result):
        require_success(result, transport, "0x07" if transport == "ble" else "getConfig")
        value = _ble_tlv_value(result, case.ble_tag) if transport == "ble" else _mqtt_value(result, case.mqtt_section, case.mqtt_field)
        if not isinstance(value, int) or isinstance(value, bool):
            raise protocol.ProtocolError("配置回查缺少整数状态字段")
        return value

    def _config_case(self, case, session_id, open_timeout_seconds=None):
        tolerance = 5 if case.mqtt_field == "sysTime" else 0
        def query(transport, expected=None, check=False):
            call = (lambda: self._run_ble(case.ble_query_case)) if transport == "ble" else (lambda: self._run_mqtt(session_id, "getConfig", case.mqtt_section, case.mqtt_case_id))
            label = "查询确认 "+case.mqtt_section+"."+case.mqtt_field if transport == "mqtt" else "查询设备"+{"sound": "声音", "unlock": "自动开锁", "lock": "自动落锁", "keyboard": "键盘", "sysTime": "时间", "openTimeout": "开门超时"}[case.mqtt_field]
            return self._step(transport.upper()+" "+label, transport, call, lambda result: self._config_reader(case, transport, result), expected, check, tolerance)
        if case.kind == "query":
            expected = query("ble")
            query("mqtt", expected, True)
            return
        expected = int(time.time()) if tolerance else int(open_timeout_seconds if open_timeout_seconds is not None else secrets.randbelow(56) + 5) if case.mqtt_field == "openTimeout" else case.expected
        if case.mqtt_field == "openTimeout" and not 1 <= expected <= 65535:
            raise protocol.ProtocolError("开门超时时间必须为 1~65535 秒")
        for transport in ("mqtt", "ble"):
            other = "ble" if transport == "mqtt" else "mqtt"
            self._config_write(case, session_id, transport, expected)
            query(transport, expected, True)
            query(other, expected, True)

    def _config_write(self, case, session_id, transport, value):
        if transport == "mqtt":
            call = lambda: self._run_mqtt(session_id, "setConfig", {case.mqtt_section: {case.mqtt_field: value}}, case.mqtt_write_case)
        else:
            case_id = case.ble_write_case
            options = {}
            if case.mqtt_field == "openTimeout":
                options["open_timeout_seconds"] = value
            elif case.mqtt_field == "sysTime":
                options["system_time"] = value
            call = lambda: self._run_ble(case_id, **options)
        self._step(transport.upper()+" "+case.title, transport, call)

    def _permission_case(self, case, session_id, code):
        data = {**COMMAND_PRESETS[case.mqtt_write_case]["data"], "code": code}
        if "beginTime" in data:
            data.update(beginTime=int(time.time())-60, endTime=int(time.time())+86400)
        def query(transport, expected, label):
            call = (lambda: self._run_ble("whitelist.queryPassword", permission_code=code)) if transport == "ble" else (lambda: self._run_mqtt(session_id, "getPermission", {"page": 0, "size": 5, "code": code, "type": 0}, "getPermission.codeAndType"))
            def read(result):
                found = matching_permission(result, transport, code)
                return {key: found.get(key) for key in data} if found else None
            return self._step(transport.upper()+" "+label, transport, call, read, expected, True)
        # Unknown/malformed replies stop before any insert or delete.
        for transport in ("mqtt", "ble"):
            call = (lambda: self._run_ble("whitelist.queryPassword", permission_code=code)) if transport == "ble" else (lambda: self._run_mqtt(session_id, "getPermission", {"page": 0, "size": 5, "code": code, "type": 0}, "getPermission.codeAndType"))
            found = self._step(transport.upper()+" 检查测试密码是否已存在", transport, call, lambda result: matching_permission(result, transport, code))
            if found is not None:
                return False
        for transport in ("ble", "mqtt"):
            other = "mqtt" if transport == "ble" else "ble"
            owned = False
            try:
                call = (lambda: self._run_ble(case.ble_write_case, permission_code=code, permission_data=data)) if transport == "ble" else (lambda: self._run_mqtt(session_id, "insertPermission", data, case.mqtt_write_case))
                self._step(transport.upper()+" 新增测试权限", transport, call)
                owned = True
                query(other, data, "跨协议回查新增权限及规则")
                query(transport, data, "回查新增权限及规则")
            finally:
                if owned:
                    call = (lambda: self._run_ble("whitelist.deletePassword", permission_code=code)) if other == "ble" else (lambda: self._run_mqtt(session_id, "delPermission", {"code": code, "type": 0}, "delPermission"))
                    self._step(other.upper()+" 删除本次创建的测试权限", other, call)
                    query(transport, None, "跨协议确认权限已删除")
                    query(other, None, "确认权限已删除")
        return True

    def _run_ble(self, case_id, *, open_timeout_seconds=None, permission_code=None, permission_data=None, system_time=None):
        request = {"caseId": case_id, "sessionId": self.body["bleSessionId"], "modelId": _canonical_model(self.body.get("modelId")), "timeout": self.body.get("timeout", 8), "ble": {"headerMode": "none"}}
        for key, value in (("openTimeoutSeconds", open_timeout_seconds), ("permissionCode", permission_code), ("permissionData", permission_data), ("systemTime", system_time)):
            if value is not None:
                request[key] = value
        return run_ble_visual_case_with_profile(request)

    def _run_mqtt(self, session_id, cmd, data, case_id):
        from mqtt_visual_runner import run_mqtt_case_with_profile
        return run_mqtt_case_with_profile({"uuid": self.body["uuid"], "cmd": cmd, "data": data, "timeout": self.body.get("timeout", 8), "mqttSessionId": session_id, "caseId": case_id, "modelId": _canonical_model(self.body.get("modelId"))})

    def payload(self):
        with self.lock:
            return {"ok": True, "sessionId": self.session_id, "state": self.state, "error": self.error, "records": list(self.records), "lines": list(self.lines), "events": list(self.events)}


def start_consistency_session(body: dict[str, Any]) -> dict[str, Any]:
    body = dict(body, broker=normalize_mqtt_connection(body.get("broker"), require_host=True))
    if not str(body.get("bleSessionId") or "").strip():
        from automation.ble_runtime import BLE_SESSIONS, BLE_SESSIONS_LOCK
        with BLE_SESSIONS_LOCK:
            sessions = [key for key, value in BLE_SESSIONS.items() if value.status().get("connected") and value.status().get("authenticated")]
        if len(sessions) != 1:
            raise protocol.ProtocolError("请先在 BLE 自动化页面连接并认证唯一的门锁")
        body = dict(body, bleSessionId=sessions[0])
    if not body.get("caseIds"):
        raise protocol.ProtocolError("请至少选择一个一致性验证项目")
    if not isinstance(body["caseIds"], list) or any(case_id not in {case.id for case in CONSISTENCY_CASES} for case_id in body["caseIds"]):
        raise protocol.ProtocolError("测试项不存在，请刷新一致性目录")
    from automation.ble_runtime import BLE_SESSIONS, BLE_SESSIONS_LOCK
    with BLE_SESSIONS_LOCK:
        ble_session = BLE_SESSIONS.get(body["bleSessionId"])
    if not ble_session or not ble_session.status().get("authenticated") or not ble_session.status().get("connected"):
        raise protocol.ProtocolError("请先连接并认证 BLE 设备")
    catalog = load_device_profile_catalog(strict=True)
    actual = catalog.resolve_manufacturer(getattr(ble_session, "manufacturer_id", None)).profile
    if not actual or actual.model_id not in {"001", "002"}:
        raise protocol.ProtocolError("当前 BLE 型号不支持 MQTT 一致性测试")
    from automation.protocol_catalog_service import explicit_binding_for_model
    if any(explicit_binding_for_model(actual.model_id, transport) for transport in ("ble", "mqtt")):
        raise protocol.ProtocolError("当前型号已关联新协议版本，一致性适配器尚未接入，执行已阻止")
    from automation.protocol_catalog_service import local_api
    from automation.feature_execution import changed_operations
    protocol_document = local_api("list")
    if any(changed_operations(protocol_document, actual.model_id, transport) for transport in ("ble", "mqtt")):
        raise protocol.ProtocolError("协议收发已更新；旧一致性流程的双协议回查与清理需重新审核，未发送")
    matched = getattr(ble_session, "connection_metadata", {}).get("matchedDevice") or {}
    body["uuid"] = str(matched.get("sn") or "").strip()
    if not body["uuid"]:
        raise protocol.ProtocolError("当前 BLE 连接缺少设备 SN，请重新扫描并连接")
    body["modelId"] = actual.model_id
    session = ConsistencySession(uuid.uuid4().hex[:8], body)
    with _LOCK:
        if any(item.state in {"starting", "running"} for item in _SESSIONS.values()):
            raise protocol.ProtocolError("已有一致性测试正在运行")
        _SESSIONS[session.session_id] = session
    session.start()
    return {"ok": True, "sessionId": session.session_id, "uuid": body["uuid"], "modelId": body["modelId"], "total": len(body["caseIds"])}


def poll_consistency_session(body: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        session = _SESSIONS.get(str(body.get("sessionId") or ""))
    if not session:
        raise protocol.ProtocolError("一致性验证会话不存在")
    return session.payload()

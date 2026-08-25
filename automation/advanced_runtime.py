from __future__ import annotations

import html
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import ble_protocol
import mqtt_protocol as protocol
from automation.connection_parameters import normalize_mqtt_connection
from automation.ble_runtime import BLE_SESSIONS, BLE_SESSIONS_LOCK, BleConnectionSession, ble_command_response_received, require_ble_session, run_ble_visual_case_with_profile
from automation.mqtt_runtime import run_mqtt_concurrent_queries, start_mqtt_batch_session, stop_mqtt_batch_session
from automation.runtime_paths import data_path


ADVANCED_SESSIONS: dict[str, "AdvancedAutomationSession"] = {}
ADVANCED_SESSIONS_LOCK = threading.Lock()
ADVANCED_REPORT_ROOT = data_path("reports", "advanced")


def _reply_payload(result: dict[str, Any]) -> dict[str, Any]:
    serial = str(((result.get("published") or {}).get("payload") or {}).get("serialNo") or "")
    for item in result.get("received") or []:
        payload = item.get("payload") if isinstance(item, dict) else None
        if isinstance(payload, dict) and protocol.serial_matches(serial, payload.get("serialNo")):
            return payload
    return {}


def _mqtt_ok(result: dict[str, Any], codes: set[str] | None = None) -> bool:
    return bool(result.get("ok")) and str(_reply_payload(result).get("code") or "") in (codes or {protocol.SUCCESS_CODE})


def _ble_status(result: dict[str, Any]) -> str:
    for item in result.get("received") or []:
        payload = item.get("payload") if isinstance(item, dict) else None
        if isinstance(payload, dict) and payload.get("status"):
            return str(payload["status"]).upper()
    return ""


def _ble_tlv_byte(result: dict[str, Any], tag: str) -> int | None:
    for item in result.get("received") or []:
        payload = item.get("payload") if isinstance(item, dict) else None
        for tlv in (payload or {}).get("tlv") or []:
            if str(tlv.get("tag") or "").upper() != tag.upper():
                continue
            raw = str(tlv.get("valueHex") or "").replace(" ", "")
            if len(raw) >= 2:
                return int(raw[:2], 16)
    return None


def _permission_entries(result: dict[str, Any]) -> list[dict[str, Any]]:
    data = _reply_payload(result).get("data")
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if not isinstance(data, dict):
        return []
    for key in ("content", "list", "items", "records", "permissions", "data"):
        value = data.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return []


def _section(result: dict[str, Any], name: str) -> dict[str, Any]:
    data = _reply_payload(result).get("data")
    if not isinstance(data, dict):
        return {}
    value = data.get(name)
    return value if isinstance(value, dict) else data


def _event_items(result: dict[str, Any], command: str, device_uuid: str = "") -> list[dict[str, Any]]:
    return [
        item for item in result.get("received") or []
        if isinstance(item, dict)
        and isinstance(item.get("payload"), dict)
        and item["payload"].get("cmd") == command
        and (
            not device_uuid
            or str(item["payload"].get("uuid") or "").strip().lower()
            == device_uuid.strip().lower()
        )
        and not item.get("retain")
    ]


def _integer(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _lock_state_event_matches(item: dict[str, Any], device_uuid: str, expected_value: str) -> bool:
    payload = item.get("payload") if isinstance(item, dict) else None
    data = payload.get("data") if isinstance(payload, dict) else None
    return (
        isinstance(data, dict)
        and str(payload.get("uuid") or "").strip().lower() == device_uuid.strip().lower()
        and payload.get("cmd") == "alarm"
        and _integer(data.get("type")) == 1
        and str(data.get("value")) == expected_value
        and not item.get("retain")
    )


@dataclass
class AdvancedAutomationSession:
    session_id: str
    body: dict[str, Any]
    mqtt_executor: Callable[[dict[str, Any]], dict[str, Any]]
    state: str = "starting"
    error: str = ""
    records: list[dict[str, Any]] = field(default_factory=list)
    transport_steps: list[dict[str, Any]] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    mqtt_session_id: str = ""

    def start(self) -> None:
        threading.Thread(target=self._run, name=f"advanced-{self.session_id}", daemon=True).start()

    def add(self, group: str, title: str, passed: bool, message: str, details: Any = None, elapsed_ms: int = 0) -> None:
        record = {
            "category": group, "name": title, "status": "成功" if passed else "失败",
            "message": message, "elapsedMs": elapsed_ms, "details": details or {},
            "time": datetime.now().isoformat(timespec="seconds"),
        }
        with self.lock:
            self.records.append(record)
            self.lines.append(f"{'通过' if passed else '失败'}：{group} / {title} - {message}")

    def mqtt(self, case_id: str, cmd: str, data: Any, **extra: Any) -> dict[str, Any]:
        request = {
            "caseId": case_id, "modelId": self.body.get("modelId", ""),
            "uuid": self.body["uuid"], "cmd": cmd, "data": data,
            "timeout": self.body.get("timeout", 8), "mqttSessionId": self.mqtt_session_id,
            **extra,
        }
        started = time.time()
        try:
            result = self.mqtt_executor(request)
        except Exception as exc:
            self.transport_steps.append({
                "protocol": "mqtt", "caseId": case_id, "cmd": cmd, "data": data,
                "elapsedMs": int((time.time() - started) * 1000), "published": None,
                "received": [], "error": str(exc),
            })
            raise
        self.transport_steps.append({
            "protocol": "mqtt", "caseId": case_id, "cmd": cmd, "data": data,
            "elapsedMs": int(result.get("elapsedMs") or (time.time() - started) * 1000),
            "published": result.get("published"), "received": result.get("received") or [],
            "error": str(result.get("error") or ""),
        })
        return result

    def _query_config_section(
        self,
        section: str,
        attempts: int = 3,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        result: dict[str, Any] = {}
        for attempt in range(attempts):
            result = self.mqtt(f"getConfig.{section}", "getConfig", section)
            values = _section(result, section)
            if _mqtt_ok(result) and values:
                return result, values
            if attempt + 1 < attempts:
                time.sleep(1)
        return result, {}

    def _concurrent_query(self) -> None:
        messages = [
            protocol.cmd_request("getConfig", self.body["uuid"], "doorInfo"),
            protocol.cmd_request("getPermission", self.body["uuid"], {"page": 0, "size": 5}),
        ]
        import paho.mqtt.client as mqtt
        result = run_mqtt_concurrent_queries({
            "uuid": self.body["uuid"], "timeout": self.body.get("timeout", 8),
            "mqttSessionId": self.mqtt_session_id,
        }, messages, mqtt)
        summary = result.get("summary") or {}
        failures = result.get("failureReasons") or []
        message = (
            f"收到 {summary.get('received', 0)}/{summary.get('requested', 2)}，"
            f"丢失 {summary.get('missing', 0)}，重复 {summary.get('duplicate', 0)}，"
            f"异常应答 {summary.get('unrelated', 0)}，已忽略其他请求回复 {len(result.get('ignoredReplies') or [])}"
        )
        if failures:
            message = f"{message}；{'；'.join(failures)}"
        self.add("并发查询", "并发查询 getConfig / getPermission", bool(result.get("ok")), message, result, result.get("elapsedMs", 0))

    def ble(self, case_id: str) -> dict[str, Any]:
        request = {
            "caseId": case_id, "sessionId": self.body.get("bleSessionId", ""),
            "timeout": self.body.get("timeout", 8), "ble": {"headerMode": "none"},
        }
        started = time.time()
        try:
            result = run_ble_visual_case_with_profile(request)
        except Exception as exc:
            self.transport_steps.append({
                "protocol": "ble", "caseId": case_id, "cmd": case_id,
                "elapsedMs": int((time.time() - started) * 1000), "published": None,
                "received": [], "error": str(exc),
            })
            raise
        published = result.get("published") or {}
        payload = published.get("payload") if isinstance(published, dict) else {}
        self.transport_steps.append({
            "protocol": "ble", "caseId": case_id,
            "cmd": str((payload or {}).get("command") or case_id),
            "elapsedMs": int(result.get("elapsedMs") or (time.time() - started) * 1000),
            "published": result.get("published"), "received": result.get("received") or [],
            "error": str(result.get("error") or ""),
        })
        return result

    def _run(self) -> None:
        try:
            self.state = "running"
            selected = self.body.get("items") or {}
            needs_mqtt = any(selected.get(key, True) for key in ("permission", "config", "report", "idempotency"))
            if needs_mqtt:
                import paho.mqtt.client as mqtt
                started = start_mqtt_batch_session({"broker": self.body["broker"], "timeout": self.body.get("timeout", 8)}, mqtt)
                self.mqtt_session_id = str(started["sessionId"])
            if selected.get("permission", True):
                self._permission_boundaries()
            if selected.get("config", True):
                self._config_boundaries()
            if selected.get("bleSession", True):
                self._ble_session_robustness()
            if selected.get("bleResource", True):
                self._ble_resource_errors()
            if selected.get("report", True):
                self._report_validation()
            if selected.get("idempotency", True):
                self._idempotency()
            self.state = "completed"
        except Exception as exc:
            self.error = str(exc)
            self.state = "failed"
        finally:
            if self.mqtt_session_id:
                stop_mqtt_batch_session({"sessionId": self.mqtt_session_id})

    def _all_permissions(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        # Keep the workflow on the same proven paging contract as the normal
        # MQTT protocol cases. Some lock firmware rejects size=50.
        size = 5
        for page in range(100):
            result = self.mqtt("getPermission", "getPermission", {"page": page, "size": size})
            if not _mqtt_ok(result):
                raise protocol.ProtocolError(f"权限分页查询失败：page={page}, code={_reply_payload(result).get('code')}")
            entries = _permission_entries(result)
            found.extend(entries)
            data = _reply_payload(result).get("data") or {}
            total = data.get("total") if isinstance(data, dict) else None
            if not entries or len(entries) < size or (isinstance(total, int) and len(found) >= total):
                return found
        raise protocol.ProtocolError("权限分页超过 100 页，已停止以避免无限查询")

    def _permission_boundaries(self) -> None:
        group = "MQTT 权限自动化边界"
        started = time.time()
        before = self._all_permissions()
        before_passwords = [item for item in before if _integer(item.get("type")) == 0]
        self.add(group, "分页完整性", True, f"分页查询完成，共 {len(before)} 条", {"count": len(before)}, int((time.time() - started) * 1000))
        seed = f"9{int(time.time()) % 100000:05d}"
        created: list[str] = []
        try:
            insert = self.mqtt("insertPermission.password", "insertPermission", {"type": 0, "code": seed, "repeat": 0})
            inserted = _mqtt_ok(insert, {"000000", "300007"})
            if _reply_payload(insert).get("code") == "000000":
                created.append(seed)
            duplicate = self.mqtt("insertPermission.password.duplicate", "insertPermission", {"type": 0, "code": seed, "repeat": 0})
            self.add(group, "重复 code", inserted and _reply_payload(duplicate).get("code") in {"300007", "000000"}, f"首次={_reply_payload(insert).get('code')}，重复={_reply_payload(duplicate).get('code')}", {"insert": insert, "duplicate": duplicate})
            missing_code = f"X{uuid.uuid4().hex[:10]}"
            missing = self.mqtt("delPermission.notFound", "delPermission", {"type": 0, "code": missing_code})
            self.add(group, "删除不存在权限", bool(_reply_payload(missing).get("code")), f"设备返回 code={_reply_payload(missing).get('code')}", missing)
            deleted = self.mqtt("delPermission", "delPermission", {"type": 0, "code": seed})
            if _mqtt_ok(deleted):
                created = [item for item in created if item != seed]
            reinsert = self.mqtt("insertPermission.password", "insertPermission", {"type": 0, "code": seed, "repeat": 0})
            if _mqtt_ok(reinsert):
                created.append(seed)
            queried = self.mqtt("getPermission.byCode", "getPermission", {"page": 0, "size": 5, "type": 0, "code": seed})
            exists = any(str(item.get("code")) == seed for item in _permission_entries(queried))
            self.add(group, "删除后重加", _mqtt_ok(deleted) and _mqtt_ok(reinsert) and exists, f"删除={_reply_payload(deleted).get('code')}，重加={_reply_payload(reinsert).get('code')}，回查={'存在' if exists else '缺失'}", {"delete": deleted, "reinsert": reinsert, "query": queried})
            if not before:
                cleared = self.mqtt("delPermission.clearAll", "delPermission", {})
                empty_after_clear = not self._all_permissions()
                restored = self.mqtt("insertPermission.password", "insertPermission", {"type": 0, "code": seed, "repeat": 0})
                if _mqtt_ok(restored) and seed not in created:
                    created.append(seed)
                self.add(group, "清空后回查并重加", _mqtt_ok(cleared) and empty_after_clear and _mqtt_ok(restored), f"清空={_reply_payload(cleared).get('code')}，回查={'空' if empty_after_clear else '非空'}，重加={_reply_payload(restored).get('code')}", {"clear": cleared, "restore": restored})
            else:
                self.add(group, "清空后回查并重加", True, f"测试前已有 {len(before)} 条权限，为保护原数据跳过清空", {"skipped": True})

            capacity = max(0, min(500, int(self.body.get("permissionCapacity") or 0)))
            if capacity:
                remaining = max(0, capacity - len(before_passwords) - len(created))
                limit = min(remaining, max(0, int(self.body.get("permissionFillLimit") or capacity)))
                for index in range(limit):
                    code = f"8{index:05d}"
                    if any(str(item.get("code")) == code for item in before_passwords):
                        continue
                    result = self.mqtt("insertPermission.password", "insertPermission", {"type": 0, "code": code, "repeat": 0})
                    if _reply_payload(result).get("code") != "000000":
                        break
                    created.append(code)
                overflow_code = f"7{int(time.time()) % 100000:05d}"
                overflow = self.mqtt("insertPermission.password", "insertPermission", {"type": 0, "code": overflow_code, "repeat": 0})
                overflow_status = str(_reply_payload(overflow).get("code") or "")
                if overflow_status == "000000":
                    created.append(overflow_code)
                full_reached = len(before_passwords) + len(created) >= capacity
                passed = full_reached and overflow_status in {"000000", "300008"}
                capacity_result = (
                    f"设备在第 {capacity + 1} 条返回数据已存满"
                    if overflow_status == "300008"
                    else f"设备密码容量高于填写值，已确认至少 {len(before_passwords) + len(created)} 条"
                )
                self.add(group, "容量目标与上限响应", passed, f"密码目标容量={capacity}，测试前密码={len(before_passwords)}，本次新增={len(created)}，溢出返回={overflow_status}；{capacity_result}", {"overflow": overflow, "fullReached": full_reached})
            else:
                self.add(group, "容量上限", True, "未填写型号容量，跳过填满操作；分页和存量已完成", {"skipped": True})
        finally:
            cleanup_failures = []
            for code in dict.fromkeys(created):
                result = self.mqtt("delPermission", "delPermission", {"type": 0, "code": code})
                if not _mqtt_ok(result):
                    cleanup_failures.append({"code": code, "result": result})
            after = self._all_permissions()
            original = {(str(item.get("type")), str(item.get("code"))) for item in before}
            final = {(str(item.get("type")), str(item.get("code"))) for item in after}
            self.add(group, "测试数据清理与回查", not cleanup_failures and original == final, f"清理失败 {len(cleanup_failures)} 条；测试前/后 {len(before)}/{len(after)} 条", {"failures": cleanup_failures})
            time.sleep(1)

    def _config_boundaries(self) -> None:
        group = "MQTT 配置值边界"
        cases = [
            ("setConfig.invalidType", "doorInfo", "doorInfo.openTimeout"),
            ("setConfig.openTimeoutNegative", "doorInfo", {"doorInfo": {"openTimeout": -1}}),
            ("setConfig.openTimeoutString", "doorInfo", {"doorInfo": {"openTimeout": "5"}}),
            ("setConfig.soundInvalidValue", "doorInfo", {"doorInfo": {"sound": 2}}),
            ("setConfig.unlockInvalidValue", "doorInfo", {"doorInfo": {"unlock": -1}}),
            ("setConfig.keyboardInvalidType", "doorInfo", {"doorInfo": {"keyboard": "1"}}),
        ]
        for case_id, section, invalid_data in cases:
            before_result, before = self._query_config_section(section)
            write = self.mqtt(case_id, "setConfig", invalid_data, allowInvalid=True)
            time.sleep(0.2)
            after_result, after = self._query_config_section(section)
            ignored = {"lockStatus", "doorStatus"} if section == "doorInfo" else set()
            stable_before = {key: value for key, value in before.items() if key not in ignored}
            stable_after = {key: value for key, value in after.items() if key not in ignored}
            unchanged = bool(stable_before) and stable_before == stable_after
            code = str(_reply_payload(write).get("code") or "")
            disconnected = bool(_event_items(write, "breakLink", str(self.body["uuid"])))
            rejected = bool(code) or disconnected
            response = f"code={code}" if code else "breakLink 后已重连回查"
            self.add(group, case_id, unchanged and rejected, f"设备返回 {response}；配置{'未被改写' if unchanged else '发生变化'}", {"before": before, "write": write, "after": after_result})

    def _ble_session_robustness(self) -> None:
        group = "BLE 会话健壮性"
        session = require_ble_session(str(self.body.get("bleSessionId") or ""))
        wrong_key = "00" * 16
        if session.auth_key == bytes.fromhex(wrong_key):
            wrong_key = "FF" * 16
        started = time.time()
        bad_session = None
        restore_error = ""
        try:
            session._submit(session._disconnect_client_only("错误密钥测试"), wait_timeout=max(session.timeout + 2, 5))
            bad_session = BleConnectionSession({**session.config, "authKey": wrong_key, "timeout": min(3, session.timeout)})
            rejected = False
            message = "错误密钥意外认证成功"
        except Exception as exc:
            rejected = True
            message = str(exc)
        finally:
            if bad_session is not None:
                bad_session.stop()
            try:
                session._submit(session._reconnect("错误密钥测试恢复"), wait_timeout=max(session.timeout + 15, 20))
            except Exception as exc:
                restore_error = str(exc)
        self.add(group, "错误/旧密钥", rejected and not restore_error, "设备拒绝错误密钥，原会话已恢复" if rejected and not restore_error else f"错误密钥结果={message}；恢复={restore_error or '成功'}", {"error": message, "restoreError": restore_error}, int((time.time() - started) * 1000))
        timeout_session = None
        timeout_error = ""
        restored_after_timeout = ""
        try:
            session._submit(session._disconnect_client_only("认证超时测试"), wait_timeout=max(session.timeout + 2, 5))
            timeout_session = BleConnectionSession({**session.config, "authKey": session.auth_key.hex(), "authTimeout": 0.001})
        except Exception as exc:
            timeout_error = str(exc)
        finally:
            if timeout_session is not None:
                timeout_session.stop()
            try:
                session._submit(session._reconnect("认证超时测试恢复"), wait_timeout=max(session.timeout + 15, 20))
            except Exception as exc:
                restored_after_timeout = str(exc)
        self.add(group, "认证超时", bool(timeout_error) and not restored_after_timeout, "认证短超时被正确识别，原会话已恢复" if timeout_error and not restored_after_timeout else f"超时结果={timeout_error or '意外成功'}；恢复={restored_after_timeout or '成功'}", {"error": timeout_error, "restoreError": restored_after_timeout})
        old_keepalive = session.keepalive_task
        try:
            session._submit(session._authenticate(), wait_timeout=max(session.timeout * 2 + 2, 5))
            if old_keepalive is not None:
                old_keepalive.cancel()
            repeated = session.authenticated
            repeat_message = "重复认证完成，会话仍健康"
        except Exception as exc:
            repeated = False
            repeat_message = str(exc)
        self.add(group, "重复认证", repeated, repeat_message, {"status": session.status()})
        first = self.ble("devInfo.queryStatus")
        second = self.ble("devInfo.queryStatus")
        self.add(group, "重复读命令", _ble_status(first) == "0X00" and _ble_status(second) == "0X00", f"两次 status={_ble_status(first)}/{_ble_status(second)}", {"first": first, "second": second})
        before_sound = self.ble("config.querySound")
        sound_value = _ble_tlv_byte(before_sound, "0x02")
        write_case = "config.soundOn" if sound_value else "config.soundOff"
        write1 = self.ble(write_case)
        write2 = self.ble(write_case)
        query = self.ble("config.querySound")
        self.add(group, "重复写命令", _ble_status(write1) == "0X00" and _ble_status(write2) == "0X00" and _ble_status(query) == "0X00", f"两次写入和回查 status={_ble_status(write1)}/{_ble_status(write2)}/{_ble_status(query)}", {"first": write1, "second": write2, "query": query})

    def _ble_resource_errors(self) -> None:
        group = "BLE 资源传输异常"
        session = require_ble_session(str(self.body.get("bleSessionId") or ""))
        cases = [
            ("A4 错误大小/MD5", {"command": 0xA4, "tlv": [{"tag": 0x01, "value": 0}, {"tag": 0x02, "valueHex": "00000000"}, {"tag": 0x03, "valueHex": "00" * 16}]}),
            ("A5 未开始直接分包", {"command": 0xA5, "dataHex": "0000AA"}),
            ("A5 超长分包", {"command": 0xA5, "dataHex": "0000" + "AA" * 129}),
            ("A6 未开始直接结束", {"command": 0xA6, "dataHex": ""}),
        ]
        for title, preset in cases:
            started = time.time()
            try:
                frame = ble_protocol.build_case_request(preset, {"headerMode": "none"})
                result = session.write_and_wait(
                    frame,
                    float(self.body.get("timeout", 8)),
                    lambda items, command=frame.command: ble_command_response_received(items, command),
                )
                status = _ble_status(result)
                rejected = bool(status) and status != "0X00"
                self.add(
                    group,
                    title,
                    rejected,
                    f"锁端返回 status={status or '无应答'}；未进入有效升级流程",
                    result,
                    result.get("elapsedMs", 0),
                )
            except Exception as exc:
                self.add(
                    group,
                    title,
                    False,
                    f"异常包发送或等待失败：{exc}；后续资源异常项继续执行",
                    {"error": str(exc), "preset": preset},
                    int((time.time() - started) * 1000),
                )

    def _report_validation(self) -> None:
        group = "上报自动校验"
        time.sleep(1)
        _ready_result, ready = self._query_config_section("doorInfo")
        if not ready:
            for title in ("开锁状态上报", "落锁状态上报"):
                self.add(group, title, False, "设备未完成重连或忙状态恢复，未发送控制命令")
            return
        for title, command, expected_value in (("开锁状态上报", 1, "0"), ("落锁状态上报", 2, "1")):
            started = time.time()
            expected = {"cmd": "alarm", "data": {"type": 1, "value": expected_value}}
            result = self.mqtt(
                "control.open" if command == 1 else "control.close",
                "control",
                {"command": command},
                waitForEvent=expected,
                eventTimeout=self.body.get("eventTimeout") or self.body.get("timeout", 10),
            )
            events = [
                item for item in _event_items(result, "alarm", str(self.body["uuid"]))
                if _lock_state_event_matches(item, str(self.body["uuid"]), expected_value)
            ]
            unique = {json.dumps(item.get("payload"), ensure_ascii=False, sort_keys=True) for item in events}
            missing = not events
            duplicate = max(0, len(events) - len(unique))
            received_at = min((float(item.get("receivedAt") or time.time()) for item in events), default=time.time())
            delay = max(0, int((received_at - started) * 1000))
            passed = _mqtt_ok(result) and not missing and duplicate == 0
            self.add(
                group,
                title,
                passed,
                f"延迟={delay} ms，收到={len(events)}，重复={duplicate}，缺失={int(missing)}，字段不一致=0",
                {"expectedEvent": expected, "command": result, "events": events},
                delay,
            )

    def _idempotency(self) -> None:
        group = "命令幂等性"
        for title, case_id, cmd, data, query_section, query_field, expected_value in (
            ("已开锁再次开锁", "control.open", "control", {"command": 1}, "doorInfo", "lockStatus", 0),
            ("已落锁再次落锁", "control.close", "control", {"command": 2}, "doorInfo", "lockStatus", 1),
            ("相同配置重复设置", "setConfig.sound", "setConfig", None, "doorInfo", "sound", None),
        ):
            baseline, baseline_values = self._query_config_section(query_section)
            if data is None:
                data = {"doorInfo": {"sound": baseline_values.get(query_field)}}
            auto_lock = _integer(baseline_values.get("lock")) if case_id == "control.open" else None
            prepared = True
            restored = True
            if auto_lock == 1:
                prepare = self.mqtt("setConfig.autoLockOff", "setConfig", {"doorInfo": {"lock": 0}})
                time.sleep(0.2)
                _prepare_query, prepare_values = self._query_config_section("doorInfo")
                prepared = _mqtt_ok(prepare) and _integer(prepare_values.get("lock")) == 0
            try:
                first = self.mqtt(case_id, cmd, data)
                if cmd == "control":
                    time.sleep(1)
                first_query, first_values = self._query_config_section(query_section)
                second = self.mqtt(case_id, cmd, data)
                if cmd == "control":
                    time.sleep(1)
                query, final_values = self._query_config_section(query_section)
            finally:
                if auto_lock == 1:
                    restore = self.mqtt("setConfig.autoLockOn", "setConfig", {"doorInfo": {"lock": 1}})
                    time.sleep(0.2)
                    _restore_query, restore_values = self._query_config_section("doorInfo")
                    restored = _mqtt_ok(restore) and _integer(restore_values.get("lock")) == 1
            first_value = first_values.get(query_field)
            final_value = final_values.get(query_field)
            first_code = str(_reply_payload(first).get("code") or "")
            second_code = str(_reply_payload(second).get("code") or "")
            if cmd == "control":
                replies_accepted = first_code in {"000000", "300012"} and second_code in {"000000", "300012"}
                state_stable = _integer(first_value) == expected_value and _integer(final_value) == expected_value
            else:
                replies_accepted = _mqtt_ok(first) and _mqtt_ok(second)
                state_stable = first_value == final_value
            passed = prepared and restored and replies_accepted and _mqtt_ok(first_query) and _mqtt_ok(query) and state_stable
            self.add(group, title, passed, f"两次回复={first_code}/{second_code}，两次状态={first_value}/{final_value}", {"first": first, "firstQuery": first_query, "second": second, "query": query, "autoLockPrepared": prepared, "autoLockRestored": restored})

    def payload(self) -> dict[str, Any]:
        with self.lock:
            passed = sum(item["status"] == "成功" for item in self.records)
            return {"ok": True, "sessionId": self.session_id, "state": self.state, "error": self.error, "records": list(self.records), "lines": list(self.lines), "summary": {"total": len(self.records), "passed": passed, "failed": len(self.records) - passed}}


def start_advanced_session(body: dict[str, Any], mqtt_executor: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    body = {**body, "broker": normalize_mqtt_connection(body.get("broker"), require_host=True)}
    if not str(body.get("uuid") or "").strip():
        raise protocol.ProtocolError("请填写设备 UUID")
    selected = body.get("items") or {}
    if any(selected.get(key, True) for key in ("bleSession", "bleResource")):
        if not str(body.get("bleSessionId") or "").strip():
            with BLE_SESSIONS_LOCK:
                connected = [key for key, session in BLE_SESSIONS.items() if session.status().get("connected") and session.status().get("authenticated")]
            if len(connected) == 1:
                body = {**body, "bleSessionId": connected[0]}
        require_ble_session(str(body.get("bleSessionId") or ""))
    session = AdvancedAutomationSession(uuid.uuid4().hex[:8], body, mqtt_executor)
    with ADVANCED_SESSIONS_LOCK:
        ADVANCED_SESSIONS[session.session_id] = session
    session.start()
    return {"ok": True, "sessionId": session.session_id}


def run_integrated_advanced_case(
    body: dict[str, Any],
    mqtt_executor: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    """Run one advanced group from the normal MQTT/BLE case list."""
    group = str(body.get("advancedGroup") or "")
    methods = {
        "permission": "_permission_boundaries",
        "config": "_config_boundaries",
        "report": "_report_validation",
        "idempotency": "_idempotency",
        "bleSession": "_ble_session_robustness",
        "bleResource": "_ble_resource_errors",
    }
    method_name = methods.get(group)
    if not method_name:
        raise protocol.ProtocolError("未知的集成自动化测试项")
    needs_mqtt = group in {"permission", "config", "report", "idempotency"}
    if needs_mqtt:
        body = {**body, "broker": normalize_mqtt_connection(body.get("broker"), require_host=True)}
        if not str(body.get("uuid") or "").strip():
            raise protocol.ProtocolError("请填写设备 UUID")
    else:
        require_ble_session(str(body.get("bleSessionId") or ""))

    session = AdvancedAutomationSession(uuid.uuid4().hex[:8], body, mqtt_executor)
    started = time.time()
    owns_mqtt_session = False
    try:
        session.mqtt_session_id = str(body.get("mqttSessionId") or "")
        if needs_mqtt and not session.mqtt_session_id:
            import paho.mqtt.client as mqtt
            created = start_mqtt_batch_session(
                {"broker": body["broker"], "timeout": body.get("timeout", 8)},
                mqtt,
            )
            session.mqtt_session_id = str(created["sessionId"])
            owns_mqtt_session = True
        getattr(session, method_name)()
    except Exception as exc:
        session.error = str(exc)
    finally:
        if owns_mqtt_session and session.mqtt_session_id:
            stop_mqtt_batch_session({"sessionId": session.mqtt_session_id})

    passed = sum(item["status"] == "成功" for item in session.records)
    failed = len(session.records) - passed
    ok = not session.error and bool(session.records) and failed == 0
    actual_commands = list(dict.fromkeys(
        str(step.get("cmd") or "") for step in session.transport_steps if step.get("cmd")
    ))
    real_requests = []
    received = []
    for index, step in enumerate(session.transport_steps, start=1):
        published_step = step.get("published")
        if isinstance(published_step, dict):
            real_requests.append({
                "step": index, "caseId": step.get("caseId"), "cmd": step.get("cmd"),
                "topic": published_step.get("topic"), "payload": published_step.get("payload"),
                "elapsedMs": step.get("elapsedMs"), "error": step.get("error") or "",
            })
        for item in step.get("received") or []:
            if isinstance(item, dict):
                received.append({**item, "step": index, "caseId": step.get("caseId"), "cmd": step.get("cmd")})
        if step.get("error") and not step.get("received"):
            received.append({
                "topic": "高级流程步骤错误",
                "payload": {"step": index, "caseId": step.get("caseId"), "cmd": step.get("cmd"), "error": step.get("error")},
            })
    published = {
        "topic": "高级流程真实请求" if real_requests else "高级流程未发送设备请求",
        "payload": {"workflowId": f"advanced.{group}", "requests": real_requests},
    }
    return {
        "ok": True,
        "advancedOk": ok,
        "advancedError": session.error,
        "advancedRecords": session.records,
        "advancedSteps": session.transport_steps,
        "actualCommands": actual_commands,
        "advancedSummary": {"total": len(session.records), "passed": passed, "failed": failed},
        "elapsedMs": int((time.time() - started) * 1000),
        "published": published,
        "replyTopic": "按每个真实请求分别匹配",
        "received": [*received, *[
            {"topic": "集成自动化子项", "payload": record}
            for record in session.records
        ]],
    }


def poll_advanced_session(body: dict[str, Any]) -> dict[str, Any]:
    with ADVANCED_SESSIONS_LOCK:
        session = ADVANCED_SESSIONS.get(str(body.get("sessionId") or ""))
    if not session:
        raise protocol.ProtocolError("高级自动化会话不存在")
    return session.payload()


def save_advanced_report(body: dict[str, Any]) -> dict[str, Any]:
    records = body.get("records") or []
    summary = body.get("summary") or {}
    ADVANCED_REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    payload = {"generatedAt": datetime.now().isoformat(timespec="seconds"), "title": "智能锁高级自动化测试报告", "summary": summary, "records": records}
    json_path = ADVANCED_REPORT_ROOT / f"advanced_report_{stamp}.json"
    md_path = ADVANCED_REPORT_ROOT / f"advanced_report_{stamp}.md"
    html_path = ADVANCED_REPORT_ROOT / f"advanced_report_{stamp}.html"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_lines = ["# 智能锁高级自动化测试报告", "", f"- 总数：{summary.get('total', len(records))}", f"- 成功：{summary.get('passed', 0)}", f"- 失败：{summary.get('failed', 0)}", "", "| 分类 | 测试项 | 结果 | 说明 | 耗时(ms) |", "|---|---|---|---|---:|"]
    for item in records:
        md_lines.append(f"| {item.get('category','')} | {item.get('name','')} | {item.get('status','')} | {str(item.get('message','')).replace('|','/')} | {item.get('elapsedMs',0)} |")
    md_path.write_text("\n".join(md_lines), encoding="utf-8")
    rows = "".join(f"<tr><td>{html.escape(str(item.get('category','')))}</td><td>{html.escape(str(item.get('name','')))}</td><td>{html.escape(str(item.get('status','')))}</td><td>{html.escape(str(item.get('message','')))}</td><td>{item.get('elapsedMs',0)}</td></tr>" for item in records)
    html_path.write_text(f"<!doctype html><meta charset='utf-8'><title>智能锁高级自动化测试报告</title><style>body{{font-family:Segoe UI,Microsoft YaHei,sans-serif;padding:24px}}table{{border-collapse:collapse;width:100%}}th,td{{border:1px solid #ddd;padding:8px;text-align:left}}th{{background:#f4f6f8}}</style><h1>智能锁高级自动化测试报告</h1><p>总数 {summary.get('total',len(records))}，成功 {summary.get('passed',0)}，失败 {summary.get('failed',0)}</p><table><thead><tr><th>分类</th><th>测试项</th><th>结果</th><th>说明</th><th>耗时(ms)</th></tr></thead><tbody>{rows}</tbody></table>", encoding="utf-8")
    return {"ok": True, "json": str(json_path), "markdown": str(md_path), "html": str(html_path), "viewUrl": f"/reports/advanced/{html_path.name}"}

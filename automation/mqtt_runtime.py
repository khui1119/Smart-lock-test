from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable

import mqtt_protocol as protocol
from automation.connection_parameters import normalize_mqtt_connection


MQTT_BATCH_SESSIONS: dict[str, "MqttBatchSession"] = {}
MQTT_BATCH_SESSIONS_LOCK = threading.Lock()
MQTT_COMMAND_QOS = 1
MQTT_REPLY_SUBSCRIPTION_QOS = 1
MQTT_REPLY_GRACE_MAX_SECONDS = 5.0


def serial_matches(request_serial: str | None, reply_serial: Any) -> bool:
    return protocol.serial_matches(request_serial, reply_serial)


def event_data_matches(actual: Any, expected: Any) -> bool:
    if expected is None:
        return True
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and event_data_matches(actual[key], value)
            for key, value in expected.items()
        )
    if actual == expected:
        return True
    try:
        return float(actual) == float(expected)
    except (TypeError, ValueError):
        return str(actual) == str(expected)


def contains_expected_event(items: list[dict[str, Any]], device_uuid: str, expected: dict[str, Any]) -> bool:
    return any(
        item.get("topic") == protocol.EVENT_TOPIC
        and not item.get("retain")
        and isinstance(item.get("payload"), dict)
        and _uuid_matches(device_uuid, item["payload"].get("uuid"))
        and item["payload"].get("cmd") == expected.get("cmd")
        and event_data_matches(item["payload"].get("data"), expected.get("data"))
        for item in items
    )


def contains_expected_events(items: list[dict[str, Any]], device_uuid: str, expected_events: list[dict[str, Any]]) -> bool:
    return all(contains_expected_event(items, device_uuid, expected) for expected in expected_events)


def is_upgrade_failure_event(item: dict[str, Any], device_uuid: str) -> bool:
    payload = item.get("payload")
    data = payload.get("data") if isinstance(payload, dict) else None
    return (
        item.get("topic") == protocol.EVENT_TOPIC
        and not item.get("retain")
        and isinstance(payload, dict)
        and _uuid_matches(device_uuid, payload.get("uuid"))
        and payload.get("cmd") == "alarm"
        and isinstance(data, dict)
        and str(data.get("type")) == "5"
        and str(data.get("value")) == "0"
    )


def command_reply_succeeded(items: list[dict[str, Any]], serial_no: str | None) -> bool:
    return any(
        isinstance(item.get("payload"), dict)
        and serial_matches(serial_no, item["payload"].get("serialNo"))
        and item["payload"].get("code") == protocol.SUCCESS_CODE
        for item in items
    )


class MqttBatchSession:
    """One MQTT connection and inbox shared by a visual-runner batch."""

    def __init__(self, request: dict[str, Any], mqtt_module: Any) -> None:
        broker = normalize_mqtt_connection(request.get("broker"), require_host=True)
        host = broker["host"]

        self.session_id = protocol.serial_no()
        self.started = time.time()
        self.events: list[dict[str, Any]] = []
        self._messages: list[dict[str, Any]] = []
        self._next_sequence = 1
        self._condition = threading.Condition()
        self._command_lock = threading.Lock()
        self._ready = threading.Event()
        self._stopped = False
        self._connected = False
        self._desired_topics = {protocol.CMD_REPLY_TOPIC, protocol.EVENT_TOPIC}
        self._subscribed_topics: set[str] = set()
        self._mid_topics: dict[int, str] = {}
        self._early_acked_mids: set[int] = set()
        self._start_error = ""

        client_id = broker.get("clientId") or f"mqtt-batch-{self.session_id}"
        self.client = mqtt_module.Client(mqtt_module.CallbackAPIVersion.VERSION2, client_id=client_id)
        username = broker.get("username") or None
        password = broker.get("password") or None
        if username:
            self.client.username_pw_set(username, password)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_subscribe = self._on_subscribe
        self.client.on_message = self._on_message

        try:
            self.client.connect(
                host,
                int(broker.get("port") or 1883),
                keepalive=int(broker.get("keepalive") or 30),
            )
            self.client.loop_start()
            ready_timeout = max(1.0, min(30.0, float(request.get("timeout") or 10)))
            if not self._ready.wait(ready_timeout):
                detail = self._start_error or "等待命令回复和设备事件两个 Topic 的 SUBACK 超时"
                raise protocol.ProtocolError(f"MQTT 批次会话未就绪：{detail}")
        except Exception:
            self.stop()
            raise

    def _on_connect(self, client, userdata, flags, reason_code, properties=None) -> None:
        failed = bool(getattr(reason_code, "is_failure", False))
        if not failed:
            try:
                failed = int(reason_code) != 0
            except (TypeError, ValueError):
                failed = str(reason_code).lower() not in {"0", "success"}
        with self._condition:
            self._connected = not failed
            self._subscribed_topics.clear()
            self._mid_topics.clear()
            self._early_acked_mids.clear()
            self._ready.clear()
            self.events.append(
                {
                    "type": "connect",
                    "reason": str(reason_code),
                    "at": time.time(),
                }
            )
            if failed:
                self._start_error = f"连接失败：{reason_code}"
                self._condition.notify_all()
                return
        for topic in tuple(self._desired_topics):
            self._subscribe(topic)

    def _on_disconnect(self, client, userdata, disconnect_flags=None, reason_code=None, properties=None) -> None:
        with self._condition:
            self._connected = False
            self._ready.clear()
            self._subscribed_topics.clear()
            self.events.append(
                {
                    "type": "disconnect",
                    "reason": str(reason_code),
                    "at": time.time(),
                }
            )
            self._condition.notify_all()

    def _subscribe(self, topic: str) -> None:
        try:
            result = self.client.subscribe(topic, qos=MQTT_REPLY_SUBSCRIPTION_QOS)
        except Exception as exc:
            with self._condition:
                self._start_error = f"订阅 {topic} 失败：{exc}"
                self._condition.notify_all()
            return

        # Minimal test doubles often return None and have no asynchronous SUBACK.
        if result is None:
            with self._condition:
                self._mark_topic_subscribed(topic, None)
            return
        try:
            result_code, mid = result
        except (TypeError, ValueError):
            with self._condition:
                self._start_error = f"订阅 {topic} 返回值无法识别"
                self._condition.notify_all()
            return
        if int(result_code) != 0:
            with self._condition:
                self._start_error = f"订阅 {topic} 失败，result={result_code}"
                self._condition.notify_all()
            return
        with self._condition:
            self._mid_topics[int(mid)] = topic
            if int(mid) in self._early_acked_mids:
                self._early_acked_mids.remove(int(mid))
                self._mark_topic_subscribed(topic, int(mid))

    def _on_subscribe(self, client, userdata, mid, reason_codes, properties=None) -> None:
        with self._condition:
            topic = self._mid_topics.get(int(mid))
            if topic is None:
                self._early_acked_mids.add(int(mid))
                return
            failures = [
                code
                for code in (reason_codes or [])
                if bool(getattr(code, "is_failure", False))
            ]
            if failures:
                self._start_error = f"订阅 {topic} 被 Broker 拒绝：{failures[0]}"
                self._condition.notify_all()
                return
            self._mark_topic_subscribed(topic, int(mid))

    def _mark_topic_subscribed(self, topic: str, mid: int | None) -> None:
        self._subscribed_topics.add(topic)
        self.events.append(
            {
                "type": "subscribe",
                "topic": topic,
                "mid": mid,
                "at": time.time(),
            }
        )
        if self._connected and self._desired_topics.issubset(self._subscribed_topics):
            self._ready.set()
        self._condition.notify_all()

    def _on_message(self, client, userdata, mqtt_message) -> None:
        raw = mqtt_message.payload.decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = raw
        with self._condition:
            item = {
                "sequence": self._next_sequence,
                "receivedAt": time.time(),
                "topic": mqtt_message.topic,
                "payload": payload,
                "raw": raw,
                "retain": bool(getattr(mqtt_message, "retain", False)),
            }
            self._next_sequence += 1
            self._messages.append(item)
            if len(self._messages) > 10000:
                del self._messages[:1000]
            self._condition.notify_all()

    def ensure_subscription(self, topic: str, timeout: float) -> None:
        with self._condition:
            if topic in self._subscribed_topics:
                return
            self._desired_topics.add(topic)
            connected = self._connected
            self._ready.clear()
        if connected:
            self._subscribe(topic)
        deadline = time.monotonic() + timeout
        with self._condition:
            while topic not in self._subscribed_topics and not self._stopped:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise protocol.ProtocolError(f"等待订阅 {topic} 的 SUBACK 超时")
                self._condition.wait(min(0.2, remaining))

    def execute(self, request: dict[str, Any], message: protocol.MqttMessage, *, reply_topic=None) -> dict[str, Any]:
        strict_envelope = reply_topic is not None
        with self._command_lock:
            if self._stopped:
                raise protocol.ProtocolError("MQTT 批次会话已停止")
            timeout = max(0.1, float(request.get("timeout") or 5))
            reply_grace = self._reply_grace_seconds(request, timeout)
            direction = request.get("direction", "command")
            reply_topic = reply_topic or (
                protocol.CMD_REPLY_TOPIC
                if direction == "command"
                else protocol.event_reply_topic(request["uuid"])
            )
            if reply_topic not in {protocol.CMD_REPLY_TOPIC, protocol.EVENT_TOPIC}:
                self.ensure_subscription(reply_topic, timeout)
            if not self._ready.wait(timeout):
                raise protocol.ProtocolError("MQTT 批次连接或订阅尚未就绪")

            started = time.time()
            event_index = len(self.events)
            start_sequence = self._last_sequence()
            publish_info = self.client.publish(message.topic, message.json(), qos=MQTT_COMMAND_QOS)
            publish_info.wait_for_publish(timeout=timeout)

            def primary_predicate(item: dict[str, Any]) -> bool:
                if strict_envelope and (not isinstance(item.get('payload'), dict)
                        or item['payload'].get('serialNo') != message.payload.get('serialNo')
                        or item['payload'].get('uuid') != request['uuid']):
                    return False
                return _reply_matches(
                    item,
                    reply_topic,
                    message.payload.get("serialNo"),
                    request["uuid"],
                    message.payload.get("cmd"),
                )
            primary_reply, primary_reply_was_late = self._wait_for_with_grace(
                primary_predicate,
                start_sequence,
                timeout,
                reply_grace,
            )
            primary_items = [_public_message(primary_reply)] if primary_reply else []
            during_upgrade_result = None
            during_reply_sequence = None
            during_upgrade = request.get("duringUpgrade")

            if during_upgrade and command_reply_succeeded(primary_items, message.payload.get("serialNo")):
                during_message = protocol.cmd_request(
                    str(during_upgrade.get("cmd") or "getConfig"),
                    request["uuid"],
                    during_upgrade.get("data"),
                )
                during_start_sequence = self._last_sequence()
                during_publish = self.client.publish(
                    during_message.topic,
                    during_message.json(),
                    qos=MQTT_COMMAND_QOS,
                )
                during_publish.wait_for_publish(timeout=timeout)
                def during_predicate(item: dict[str, Any]) -> bool:
                    return _reply_matches(
                        item,
                        protocol.CMD_REPLY_TOPIC,
                        during_message.payload.get("serialNo"),
                        request["uuid"],
                        during_message.payload.get("cmd"),
                    )
                during_reply, during_reply_was_late = self._wait_for_with_grace(
                    during_predicate,
                    during_start_sequence,
                    timeout,
                    reply_grace,
                )
                during_reply_sequence = during_reply.get("sequence") if during_reply else None
                during_upgrade_result = {
                    "ok": True,
                    "published": {
                        "topic": during_message.topic,
                        "payload": during_message.payload,
                    },
                    "replyTopic": protocol.CMD_REPLY_TOPIC,
                    "received": [_public_message(during_reply)] if during_reply else [],
                    "lateReplyRecovered": during_reply_was_late,
                }

            expected_events = request.get("waitForEvents") or (
                [request["waitForEvent"]] if request.get("waitForEvent") else []
            )
            upgrade_failure = None
            if expected_events and command_reply_succeeded(primary_items, message.payload.get("serialNo")):
                event_timeout = max(0.1, float(request.get("eventTimeout") or timeout))
                used_sequences: set[int] = set()
                for expected in expected_events:
                    matched = self._wait_for(
                        lambda item, expected=expected: (
                            item.get("sequence") not in used_sequences
                            and (
                                _event_matches(item, request["uuid"], expected)
                                or (
                                    message.payload.get("cmd") == "upgradeFirmware"
                                    and is_upgrade_failure_event(item, request["uuid"])
                                )
                            )
                        ),
                        start_sequence,
                        event_timeout,
                    )
                    if matched is None:
                        break
                    if is_upgrade_failure_event(matched, request["uuid"]):
                        upgrade_failure = matched
                        break
                    used_sequences.add(int(matched["sequence"]))

            related = self._related_messages_since(
                start_sequence,
                request["uuid"],
                reply_topic,
                excluded_sequences={during_reply_sequence} if during_reply_sequence else set(),
            )
            return {
                "ok": True,
                "elapsedMs": int((time.time() - started) * 1000),
                "published": {"topic": message.topic, "payload": message.payload},
                "replyTopic": reply_topic,
                "primaryReply": _public_message(primary_reply) if primary_reply else None,
                "received": [_public_message(item) for item in related],
                "events": list(self.events[event_index:]),
                "duringUpgrade": during_upgrade_result,
                "mqttSessionId": self.session_id,
                "lateReplyRecovered": primary_reply_was_late,
                "replyGraceMs": int(reply_grace * 1000),
                "upgradeFailure": _public_message(upgrade_failure) if upgrade_failure else None,
            }

    def execute_concurrent(self, request: dict[str, Any], messages: list[protocol.MqttMessage]) -> dict[str, Any]:
        """Publish independent read commands together and correlate every reply.

        This deliberately does not call :meth:`execute`: that method serializes a
        command while it waits for its reply.  A concurrent query must first
        publish the whole group, then match every reply by serialNo, UUID and cmd.
        """
        if not messages:
            raise protocol.ProtocolError("MQTT 并发查询至少需要一条命令")
        serials = [str(message.payload.get("serialNo") or "") for message in messages]
        if not all(serials) or len(set(serials)) != len(serials):
            raise protocol.ProtocolError("MQTT 并发查询 serialNo 必须唯一")
        with self._command_lock:
            if self._stopped:
                raise protocol.ProtocolError("MQTT 批次会话已停止")
            timeout = max(0.1, float(request.get("timeout") or 5))
            if not self._ready.wait(timeout):
                raise protocol.ProtocolError("MQTT 批次连接或订阅尚未就绪")
            started = time.time()
            start_sequence = self._last_sequence()
            for message in messages:
                published = self.client.publish(message.topic, message.json(), qos=MQTT_COMMAND_QOS)
                published.wait_for_publish(timeout=timeout)

            deadline = time.monotonic() + timeout
            matched: dict[str, dict[str, Any]] = {}
            duplicates: list[dict[str, Any]] = []
            unrelated: list[dict[str, Any]] = []
            ignored: list[dict[str, Any]] = []
            examined_sequences: set[int] = set()
            expected = {str(message.payload["serialNo"]): message for message in messages}
            with self._condition:
                while not self._stopped and len(matched) < len(expected):
                    for item in self._messages:
                        if item["sequence"] <= start_sequence:
                            continue
                        sequence = int(item["sequence"])
                        if sequence in examined_sequences:
                            continue
                        examined_sequences.add(sequence)
                        payload = item.get("payload")
                        if (
                            item.get("topic") != protocol.CMD_REPLY_TOPIC
                            or not isinstance(payload, dict)
                            or not _uuid_matches(request["uuid"], payload.get("uuid"))
                        ):
                            continue
                        serial = str(payload.get("serialNo") or "") if isinstance(payload, dict) else ""
                        message = expected.get(serial)
                        if message is None:
                            ignored.append({**item, "diagnostic": "当前设备其他请求的回复，serialNo 不属于本次并发查询，已忽略"})
                            continue
                        if not _reply_matches(item, protocol.CMD_REPLY_TOPIC, serial, request["uuid"], message.payload.get("cmd")):
                            unrelated.append({**item, "diagnostic": "serialNo 命中，但 UUID、cmd 或 code 不符合预期"})
                            continue
                        if serial in matched:
                            duplicates.append({**item, "diagnostic": "同一 serialNo 收到重复回复"})
                        else:
                            matched[serial] = item
                    if len(matched) == len(expected):
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self._condition.wait(min(0.1, remaining))

            result_items = []
            elapsed_ms = int((time.time() - started) * 1000)
            for index, message in enumerate(messages, start=1):
                serial = str(message.payload["serialNo"])
                reply = matched.get(serial)
                reply_code = str((reply or {}).get("payload", {}).get("code") or "")
                failure_reason = ""
                if reply is None:
                    failure_reason = f"等待 {timeout:g} 秒后，未收到 serialNo={serial}、cmd={message.payload.get('cmd')} 的匹配回复"
                elif reply_code != protocol.SUCCESS_CODE:
                    failure_reason = f"设备回复 code={reply_code or '缺失'}，期望 {protocol.SUCCESS_CODE}"
                result_items.append({
                    "index": index,
                    "serialNo": serial,
                    "cmd": message.payload.get("cmd"),
                    "data": message.payload.get("data"),
                    "sent": {"topic": message.topic, "payload": message.payload},
                    "expectedReply": {"topic": protocol.CMD_REPLY_TOPIC, "uuid": request["uuid"], "serialNo": serial, "cmd": message.payload.get("cmd"), "code": protocol.SUCCESS_CODE},
                    "ok": bool(reply and reply_code == protocol.SUCCESS_CODE),
                    "replyCode": reply_code,
                    "reply": _public_message(reply) if reply else None,
                    "elapsedMs": elapsed_ms,
                    "failureReason": failure_reason,
                })
            missing = [item["serialNo"] for item in result_items if item["reply"] is None]
            failed_results = [item for item in result_items if not item["ok"]]
            failure_reasons = [item["failureReason"] for item in failed_results if item["failureReason"]]
            if duplicates:
                failure_reasons.append(f"收到 {len(duplicates)} 条重复回复")
            if unrelated:
                failure_reasons.append(f"收到 {len(unrelated)} 条当前设备的未匹配回复；详见异常应答明细")
            return {
                "ok": not failed_results and not duplicates and not unrelated,
                "elapsedMs": elapsed_ms,
                "mqttSessionId": self.session_id,
                "published": [{"topic": message.topic, "payload": message.payload} for message in messages],
                "results": result_items,
                "summary": {
                    "requested": len(messages), "received": len(matched), "missing": len(missing),
                    "duplicate": len(duplicates), "unrelated": len(unrelated), "crossed": 0,
                },
                "missingSerialNos": missing,
                "failureReasons": failure_reasons,
                "duplicateReplies": [_public_message(item) for item in duplicates],
                "unrelatedReplies": [_public_message(item) for item in unrelated],
                "ignoredReplies": [_public_message(item) for item in ignored],
            }

    def _last_sequence(self) -> int:
        with self._condition:
            return self._next_sequence - 1

    def _wait_for(
        self,
        predicate: Callable[[dict[str, Any]], bool],
        after_sequence: int,
        timeout: float,
    ) -> dict[str, Any] | None:
        deadline = time.monotonic() + timeout
        with self._condition:
            while not self._stopped:
                for item in self._messages:
                    if item["sequence"] > after_sequence and predicate(item):
                        return item
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._condition.wait(min(0.2, remaining))
        return None

    @staticmethod
    def _reply_grace_seconds(request: dict[str, Any], timeout: float) -> float:
        configured = request.get("replyGrace")
        if configured is not None:
            return max(0.0, min(MQTT_REPLY_GRACE_MAX_SECONDS, float(configured)))
        return min(MQTT_REPLY_GRACE_MAX_SECONDS, max(1.0, timeout * 0.2))

    def _wait_for_with_grace(
        self,
        predicate: Callable[[dict[str, Any]], bool],
        after_sequence: int,
        timeout: float,
        reply_grace: float,
    ) -> tuple[dict[str, Any] | None, bool]:
        matched = self._wait_for(predicate, after_sequence, timeout)
        if matched is not None or reply_grace <= 0:
            return matched, False
        late_match = self._wait_for(predicate, after_sequence, reply_grace)
        return late_match, late_match is not None

    def _related_messages_since(
        self,
        after_sequence: int,
        device_uuid: str,
        reply_topic: str,
        excluded_sequences: set[int],
    ) -> list[dict[str, Any]]:
        with self._condition:
            return [
                item
                for item in self._messages
                if item["sequence"] > after_sequence
                and item["sequence"] not in excluded_sequences
                and (
                    item.get("topic") == reply_topic
                    or (
                        item.get("topic") == protocol.EVENT_TOPIC
                        and isinstance(item.get("payload"), dict)
                        and _uuid_matches(device_uuid, item["payload"].get("uuid"))
                    )
                )
            ]

    def stop(self) -> None:
        with self._condition:
            if self._stopped:
                return
            self._stopped = True
            self._ready.set()
            self._condition.notify_all()
        try:
            self.client.loop_stop()
        except Exception:
            pass
        try:
            self.client.disconnect()
        except Exception:
            pass


def start_mqtt_batch_session(
    request: dict[str, Any],
    mqtt_module: Any,
) -> dict[str, Any]:
    session = MqttBatchSession(request, mqtt_module)
    with MQTT_BATCH_SESSIONS_LOCK:
        MQTT_BATCH_SESSIONS[session.session_id] = session
    return {
        "ok": True,
        "status": "ready",
        "sessionId": session.session_id,
        "subscriptions": sorted(session._subscribed_topics),
        "events": list(session.events),
    }


def stop_mqtt_batch_session(request: dict[str, Any]) -> dict[str, Any]:
    session_id = str(request.get("sessionId") or "")
    with MQTT_BATCH_SESSIONS_LOCK:
        session = MQTT_BATCH_SESSIONS.pop(session_id, None)
    if session:
        session.stop()
    return {"ok": True, "sessionId": session_id, "stopped": bool(session)}


def run_mqtt_case(
    request: dict[str, Any],
    message: protocol.MqttMessage,
    mqtt_module: Any,
    *, reply_topic=None,
) -> dict[str, Any]:
    session_id = str(request.get("mqttSessionId") or "")
    if session_id:
        with MQTT_BATCH_SESSIONS_LOCK:
            session = MQTT_BATCH_SESSIONS.get(session_id)
        if not session:
            raise protocol.ProtocolError("MQTT 批次会话不存在或已停止")
        return session.execute(request, message, **({'reply_topic': reply_topic} if reply_topic else {}))

    session = MqttBatchSession(request, mqtt_module)
    try:
        return session.execute(request, message, **({'reply_topic': reply_topic} if reply_topic else {}))
    finally:
        session.stop()


def run_mqtt_concurrent_queries(
    request: dict[str, Any],
    messages: list[protocol.MqttMessage],
    mqtt_module: Any,
) -> dict[str, Any]:
    session_id = str(request.get("mqttSessionId") or "")
    if session_id:
        with MQTT_BATCH_SESSIONS_LOCK:
            session = MQTT_BATCH_SESSIONS.get(session_id)
        if not session:
            raise protocol.ProtocolError("MQTT 批次会话不存在或已停止")
        return session.execute_concurrent(request, messages)
    session = MqttBatchSession(request, mqtt_module)
    try:
        return session.execute_concurrent(request, messages)
    finally:
        session.stop()


def _reply_matches(
    item: dict[str, Any],
    reply_topic: str,
    serial_no: str | None,
    device_uuid: str,
    cmd: str | None,
) -> bool:
    payload = item.get("payload")
    return (
        item.get("topic") == reply_topic
        and not item.get("retain")
        and isinstance(payload, dict)
        and serial_matches(serial_no, payload.get("serialNo"))
        and _uuid_matches(device_uuid, payload.get("uuid"))
        and payload.get("cmd") == cmd
        and "code" in payload
    )


def _event_matches(item: dict[str, Any], device_uuid: str, expected: dict[str, Any]) -> bool:
    payload = item.get("payload")
    return (
        item.get("topic") == protocol.EVENT_TOPIC
        and not item.get("retain")
        and isinstance(payload, dict)
        and _uuid_matches(device_uuid, payload.get("uuid"))
        and payload.get("cmd") == expected.get("cmd")
        and event_data_matches(payload.get("data"), expected.get("data"))
    )


def _uuid_matches(expected: Any, actual: Any) -> bool:
    if expected is None or actual is None:
        return False
    return str(expected).strip().lower() == str(actual).strip().lower()


def _public_message(item: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in item.items()
        if key != "sequence"
    }

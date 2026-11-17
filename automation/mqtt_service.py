from __future__ import annotations

import json
import queue
import threading
import time
from typing import Any

import mqtt_protocol as protocol
from automation.device_profile_service import mqtt_case_eligibility, run_mqtt_case_with_profile as execute_mqtt_case_with_profile
from automation.device_profiles import DeviceProfileCatalog
from automation.mqtt_runtime import run_mqtt_case as execute_mqtt_case, run_mqtt_concurrent_queries, start_mqtt_batch_session, stop_mqtt_batch_session

LISTEN_SESSIONS: dict[str, "ListenSession"] = {}
LISTEN_SESSIONS_LOCK = threading.Lock()

def run_mqtt_case_with_profile(request: dict[str, Any], *, protocol_catalog_document: dict[str, Any] | None = None,
                               custom_case_catalog: dict[str, Any] | None = None,
                               profile_catalog: DeviceProfileCatalog | None = None,
                               generated_case_document=None, legacy_executor=None, network_provider=None, mqtt_addresses_provider=None) -> dict[str, Any]:
    if str(request.get('caseId', '')).startswith('draft.case.'):
        from automation.imported_mqtt_execution import run_case
        documents = _generated_context(protocol_catalog_document, generated_case_document, profile_catalog)
        return run_case(request, *documents, execute=lambda body, message, topic:
                        execute_mqtt_case(body, message, import_paho(), reply_topic=topic),
                        network_provider=network_provider, mqtt_addresses_provider=mqtt_addresses_provider)
    return execute_mqtt_case_with_profile(request, legacy_executor or run_mqtt_case,
                                          protocol_catalog_document=protocol_catalog_document,
                                          custom_case_catalog=custom_case_catalog, profile_catalog=profile_catalog)

def build_message(request: dict[str, Any]) -> protocol.MqttMessage:
    direction = request.get("direction", "command")
    device_uuid = request["uuid"]
    cmd = request["cmd"]
    data = request.get("data")
    if request.get("customCommand"):
        if direction != "command":
            raise protocol.ProtocolError("自定义 MQTT 用例目前只支持平台下发指令")
        if not isinstance(cmd, str) or not cmd.strip() or len(cmd) > 64:
            raise protocol.ProtocolError("自定义 MQTT cmd 必须是 1~64 位非空字符串")
        payload = protocol.build_message(cmd.strip(), device_uuid, data)
        return protocol.MqttMessage(protocol.command_topic(device_uuid), payload)
    if request.get("allowInvalid"):
        payload = protocol.build_message(cmd, device_uuid, data)
        if direction == "command":
            return protocol.MqttMessage(protocol.command_topic(device_uuid), payload)
        if direction == "event":
            return protocol.MqttMessage(protocol.EVENT_TOPIC, payload)
    if direction == "command":
        return protocol.cmd_request(cmd, device_uuid, data)
    if direction == "event":
        return protocol.event_report(cmd, device_uuid, data)
    raise protocol.ProtocolError("消息方向必须是 command 或 event")


def _generated_context(document=None, drafts=None, profiles=None):
    from automation.protocol_catalog_service import local_api
    from automation.generated_case_draft_service import local_api as draft_api
    from automation.device_profiles import load_device_profile_catalog
    if document is None:
        document = local_api('list')
    if drafts is None:
        drafts = draft_api('list', protocol_document=document)
    if profiles is None:
        profiles = load_device_profile_catalog(strict=True)
    return document, drafts, profiles


def build_published_message(request: dict[str, Any], document=None, *, generated_case_document=None, profile_catalog=None,
                            network_provider=None, mqtt_addresses_provider=None) -> protocol.MqttMessage:
    """Offline preview of the same published operation; this does not authorize sending."""
    from automation.feature_execution import operation_for_case, materialize
    from automation.protocol_catalog_service import local_api
    if str(request.get('caseId', '')).startswith('draft.case.'):
        from automation.imported_mqtt_execution import prepare_case
        return prepare_case(request, *_generated_context(document, generated_case_document, profile_catalog),
                            network_provider=network_provider, mqtt_addresses_provider=mqtt_addresses_provider)[1]
    clean = {key: value for key, value in request.items() if key not in {"_publishedRequestTopic", "_publishedResponseTopic"}}
    if document is None:
        document = local_api("list")
    selected = operation_for_case(document, str(request.get("modelId") or ""), "mqtt", request.get("caseId"))
    if selected and selected["changed"]:
        row, definition = selected["operation"], selected["release"]["definition"]
        payload = row["request"]
        clean.update(cmd=payload["cmd"], data=materialize(payload.get("data"), clean))
        message = build_message(clean)
        topic = materialize(row.get("requestTopic") or definition.get("requestTopic"), clean)
        return protocol.MqttMessage(topic, message.payload)
    return build_message(clean)


def run_mqtt_case(request: dict[str, Any]) -> dict[str, Any]:
    message = build_message(request)
    return execute_mqtt_case(request, message, import_paho())


def run_mqtt_concurrent_query(request: dict[str, Any], *, protocol_catalog_document: dict[str, Any] | None = None,
                              profile_catalog: DeviceProfileCatalog | None = None) -> dict[str, Any]:
    """Run safe read requests together; no state-changing MQTT command allowed."""
    raw_queries = request.get("queries") or [
        {"caseId": "getConfig.doorInfo", "cmd": "getConfig", "data": "doorInfo"},
        {"caseId": "getPermission", "cmd": "getPermission", "data": {"page": 0, "size": 5}},
    ]
    if not isinstance(raw_queries, list) or not raw_queries:
        raise protocol.ProtocolError("并发查询参数无效")
    messages = []
    from automation.protocol_catalog_service import local_api
    from automation.feature_execution import require_builtin_review
    feature_document = protocol_catalog_document if protocol_catalog_document is not None else local_api("list")
    for query in raw_queries:
        if not isinstance(query, dict):
            raise protocol.ProtocolError("并发查询项必须是对象")
        case_id = str(query.get("caseId") or "").strip()
        eligibility = mqtt_case_eligibility({**request, "caseId": case_id}, protocol_catalog_document=protocol_catalog_document,
                                            profile_catalog=profile_catalog)
        if not eligibility.get("sendAllowed"):
            return {"ok": False, "error": "；".join(eligibility.get("reasons") or []), "eligibility": eligibility}
        try:
            require_builtin_review(feature_document, eligibility["modelId"], "mqtt", case_id)
        except ValueError as exc:
            return {"ok": False, "sent": False, "status": "blocked", "error": str(exc), "eligibility": eligibility}
        cmd = str(query.get("cmd") or "")
        if cmd not in {"getConfig", "getPermission"}:
            raise protocol.ProtocolError("并发查询只允许 getConfig 或 getPermission")
        messages.append(protocol.cmd_request(cmd, request["uuid"], query.get("data")))
    return run_mqtt_concurrent_queries(request, messages, import_paho())


def run_mqtt_listen(request: dict[str, Any]) -> dict[str, Any]:
    broker = request.get("broker") or {}
    host = broker.get("host")
    if not host:
        raise protocol.ProtocolError("请填写 MQTT Host")

    mqtt = import_paho()
    port = int(broker.get("port") or 1883)
    keepalive = int(broker.get("keepalive") or 30)
    timeout = float(request.get("timeout") or 5)
    client_id = broker.get("clientId") or f"mqtt-listen-{protocol.serial_no()}"
    username = broker.get("username") or None
    password = broker.get("password") or None
    topic = request.get("topic") or protocol.EVENT_TOPIC
    received: queue.Queue[dict[str, Any]] = queue.Queue()
    events: list[dict[str, Any]] = []
    subscribed = threading.Event()

    def on_connect(client, userdata, flags, reason_code, properties=None):
        events.append({"type": "connect", "reason": str(reason_code)})
        client.subscribe(topic, qos=0)

    def on_subscribe(client, userdata, mid, reason_codes, properties=None):
        events.append({"type": "subscribe", "mid": mid})
        subscribed.set()

    def on_message(client, userdata, mqtt_message):
        raw = mqtt_message.payload.decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = raw
        received.put({"topic": mqtt_message.topic, "payload": payload, "raw": raw})

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    if username:
        client.username_pw_set(username, password)
    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_message = on_message

    started = time.time()
    try:
        client.connect(host, port, keepalive=keepalive)
        client.loop_start()
        if not subscribed.wait(timeout=min(timeout, 2)):
            events.append({"type": "subscribeTimeout", "message": "订阅确认超时，仍继续监听"})
        replies = collect_messages(received, timeout)
    finally:
        client.loop_stop()
        client.disconnect()

    return {
        "ok": True,
        "elapsedMs": int((time.time() - started) * 1000),
        "listenTopic": topic,
        "received": replies,
        "events": events,
    }


class ListenSession:
    def __init__(self, request: dict[str, Any], *, event_drafts=None, authorize_reply=None, topics=None) -> None:
        broker = request.get("broker") or {}
        host = broker.get("host")
        if not host:
            raise protocol.ProtocolError("请填写 MQTT Host")
        self.session_id = protocol.serial_no()
        self.topic = request.get("topic") or protocol.EVENT_TOPIC
        self.event_drafts = event_drafts or []
        self.device_uuid = str(request.get('uuid') or '')
        self.reply_enabled = request.get('replyToEvents') is True
        self.authorize_reply = authorize_reply
        self.seen_events = set()
        self.topics = topics or list(dict.fromkeys(d['listenTopic'] for d in self.event_drafts)) or [self.topic]
        self.topic = '、'.join(self.topics)
        self.events: list[dict[str, Any]] = []
        self.messages: queue.Queue[dict[str, Any]] = queue.Queue()
        self.started = time.time()
        mqtt = import_paho()
        client_id = broker.get("clientId") or f"mqtt-live-{self.session_id}"
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
        username = broker.get("username") or None
        password = broker.get("password") or None
        if username:
            self.client.username_pw_set(username, password)
        self.client.on_connect = self.on_connect
        self.client.on_subscribe = self.on_subscribe
        self.client.on_message = self.on_message
        self.client.connect(host, int(broker.get("port") or 1883), keepalive=int(broker.get("keepalive") or 30))
        self.client.loop_start()

    def on_connect(self, client, userdata, flags, reason_code, properties=None):
        self.events.append({"type": "connect", "reason": str(reason_code)})
        client.subscribe([(topic, 0) for topic in self.topics])

    def on_subscribe(self, client, userdata, mid, reason_codes, properties=None):
        self.events.append({"type": "subscribe", "mid": mid})

    def on_message(self, client, userdata, mqtt_message):
        raw = mqtt_message.payload.decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = raw
        message = {"topic": mqtt_message.topic, "payload": payload, "raw": raw, 'retained': bool(getattr(mqtt_message, 'retain', False))}
        if self.event_drafts:
            from automation.imported_mqtt_events import handle_event
            def publish(*args, **kwargs):
                if self.authorize_reply:
                    self.authorize_reply()
                return client.publish(*args, **kwargs)
            message = handle_event(message, self.event_drafts, self.device_uuid, self.reply_enabled, publish, self.seen_events)
            if message is None:
                return
        self.messages.put(message)

    def poll(self) -> list[dict[str, Any]]:
        items = []
        while True:
            try:
                items.append(self.messages.get_nowait())
            except queue.Empty:
                return items

    def stop(self) -> None:
        self.client.loop_stop()
        self.client.disconnect()


def start_listen_session(request: dict[str, Any], *, context_provider=None, session_factory=None) -> dict[str, Any]:
    factory = session_factory or ListenSession
    if request.get('eventCaseIds') is not None:
        from automation.imported_mqtt_events import prepare_events
        provider = context_provider or _generated_context
        context = provider()
        drafts = prepare_events(request, *context)
        def authorize_reply():
            current = provider()
            if current[0].get('revision') != context[0].get('revision') or current[1].get('revision') != context[1].get('revision'):
                raise ValueError('协议或用例已修改，请重新开始监听')
            prepare_events(request, *current)
        session = factory(request, event_drafts=drafts, authorize_reply=authorize_reply)
    else:
        session = factory(request)
    with LISTEN_SESSIONS_LOCK:
        LISTEN_SESSIONS[session.session_id] = session
    time.sleep(0.35)
    return {
        "ok": True,
        "sessionId": session.session_id,
        "listenTopic": session.topic,
        "events": session.events,
    }


def poll_listen_session(request: dict[str, Any]) -> dict[str, Any]:
    session_id = request.get("sessionId")
    with LISTEN_SESSIONS_LOCK:
        session = LISTEN_SESSIONS.get(session_id)
    if not session:
        return {"ok": False, "error": "监听会话不存在或已停止"}
    return {
        "ok": True,
        "sessionId": session.session_id,
        "listenTopic": session.topic,
        "elapsedMs": int((time.time() - session.started) * 1000),
        "received": session.poll(),
        "events": session.events,
    }


def stop_listen_session(request: dict[str, Any]) -> dict[str, Any]:
    session_id = request.get("sessionId")
    with LISTEN_SESSIONS_LOCK:
        session = LISTEN_SESSIONS.pop(session_id, None)
    if session:
        session.stop()
    return {"ok": True}


def collect_messages(messages: queue.Queue[dict[str, Any]], timeout: float) -> list[dict[str, Any]]:
    deadline = time.time() + timeout
    items = []
    while time.time() < deadline:
        try:
            items.append(messages.get(timeout=0.2))
        except queue.Empty:
            if items:
                break
    return items


def import_paho():
    try:
        import paho.mqtt.client as mqtt
    except ImportError as exc:
        raise protocol.ProtocolError("缺少 paho-mqtt 依赖，请先运行：pip install -r requirements.txt") from exc
    return mqtt

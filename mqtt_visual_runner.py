from __future__ import annotations

import argparse
import json
import mimetypes
import queue
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import mqtt_protocol as protocol
from automation.ble_runtime import (
    ble_session_status,
    build_ble_message,
    connect_ble_session,
    disconnect_ble_session,
    poll_ble_listen_session,
    run_ble_visual_case,
    scan_ble_devices,
)
from automation.cases import (
    BLE_PRESETS,
    COMMAND_PRESETS,
    is_dangerous_ble_preset,
    list_ble_cases,
    list_cases,
)
from automation.ble_profiles import ble_firmware_profiles_payload
from automation.physical_runtime import (
    physical_session_status,
    start_shared_physical_mqtt_listener,
    start_mqtt_physical_session,
    start_mqtt_password_door_session,
    stop_physical_session,
)
from automation.reporting import (
    REPORT_ROOT,
    save_report,
)


ROOT = Path(__file__).resolve().parent
WEB_ROOT = ROOT / "web"
LISTEN_SESSIONS: dict[str, "ListenSession"] = {}
LISTEN_SESSIONS_LOCK = threading.Lock()


def static_content_type(path: Path) -> str:
    if path.suffix.lower() in {".js", ".mjs"}:
        return "text/javascript; charset=utf-8"
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if content_type.startswith("text/"):
        return f"{content_type}; charset=utf-8"
    return content_type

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


def run_mqtt_case(request: dict[str, Any]) -> dict[str, Any]:
    message = build_message(request)
    broker = request.get("broker") or {}
    host = broker.get("host")
    if not host:
        raise protocol.ProtocolError("请填写 MQTT Host")

    mqtt = import_paho()
    port = int(broker.get("port") or 1883)
    keepalive = int(broker.get("keepalive") or 30)
    timeout = float(request.get("timeout") or 5)
    client_id = broker.get("clientId") or f"mqtt-visual-{protocol.serial_no()}"
    username = broker.get("username") or None
    password = broker.get("password") or None
    reply_topic = protocol.CMD_REPLY_TOPIC if request.get("direction", "command") == "command" else protocol.event_reply_topic(request["uuid"])
    received: queue.Queue[dict[str, Any]] = queue.Queue()
    events: list[dict[str, Any]] = []

    def on_connect(client, userdata, flags, reason_code, properties=None):
        events.append({"type": "connect", "reason": str(reason_code)})
        client.subscribe(reply_topic, qos=0)
        if request.get("waitForEvent") or request.get("waitForEvents"):
            client.subscribe(protocol.EVENT_TOPIC, qos=0)

    def on_message(client, userdata, mqtt_message):
        raw = mqtt_message.payload.decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = raw
        received.put(
            {
                "topic": mqtt_message.topic,
                "payload": payload,
                "raw": raw,
                "retain": bool(getattr(mqtt_message, "retain", False)),
            }
        )

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    if username:
        client.username_pw_set(username, password)
    client.on_connect = on_connect
    client.on_message = on_message

    started = time.time()
    try:
        client.connect(host, port, keepalive=keepalive)
        client.loop_start()
        time.sleep(0.25)
        publish_info = client.publish(message.topic, message.json(), qos=0)
        publish_info.wait_for_publish(timeout=timeout)
        replies = collect_command_replies(received, timeout, message.payload.get("serialNo"))
        during_upgrade_result = None
        during_upgrade = request.get("duringUpgrade")
        if during_upgrade and command_reply_succeeded(replies, message.payload.get("serialNo")):
            during_message = protocol.cmd_request(
                str(during_upgrade.get("cmd") or "getConfig"),
                request["uuid"],
                during_upgrade.get("data"),
            )
            during_publish = client.publish(during_message.topic, during_message.json(), qos=0)
            during_publish.wait_for_publish(timeout=timeout)
            during_replies = collect_command_replies(received, timeout, during_message.payload.get("serialNo"))
            replies.extend(
                item
                for item in during_replies
                if item.get("topic") == protocol.EVENT_TOPIC and item not in replies
            )
            during_upgrade_result = {
                "ok": True,
                "published": {"topic": during_message.topic, "payload": during_message.payload},
                "replyTopic": protocol.CMD_REPLY_TOPIC,
                "received": during_replies,
            }
        expected_events = request.get("waitForEvents") or ([request["waitForEvent"]] if request.get("waitForEvent") else [])
        if expected_events and command_reply_succeeded(replies, message.payload.get("serialNo")) and not contains_expected_events(replies, request["uuid"], expected_events):
            replies.extend(
                collect_expected_events(
                    received,
                    float(request.get("eventTimeout") or timeout),
                    request["uuid"],
                    expected_events,
                    existing_items=replies,
                )
            )
    finally:
        client.loop_stop()
        client.disconnect()

    return {
        "ok": True,
        "elapsedMs": int((time.time() - started) * 1000),
        "published": {"topic": message.topic, "payload": message.payload},
        "replyTopic": reply_topic,
        "received": replies,
        "events": events,
        "duringUpgrade": during_upgrade_result,
    }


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
    def __init__(self, request: dict[str, Any]) -> None:
        broker = request.get("broker") or {}
        host = broker.get("host")
        if not host:
            raise protocol.ProtocolError("请填写 MQTT Host")
        self.session_id = protocol.serial_no()
        self.topic = request.get("topic") or protocol.EVENT_TOPIC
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
        client.subscribe(self.topic, qos=0)

    def on_subscribe(self, client, userdata, mid, reason_codes, properties=None):
        self.events.append({"type": "subscribe", "mid": mid})

    def on_message(self, client, userdata, mqtt_message):
        raw = mqtt_message.payload.decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = raw
        self.messages.put({"topic": mqtt_message.topic, "payload": payload, "raw": raw})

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


def start_listen_session(request: dict[str, Any]) -> dict[str, Any]:
    session = ListenSession(request)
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


def collect_command_replies(messages: queue.Queue[dict[str, Any]], timeout: float, serial_no: str | None) -> list[dict[str, Any]]:
    deadline = time.time() + timeout
    items = []
    while time.time() < deadline:
        try:
            item = messages.get(timeout=0.2)
        except queue.Empty:
            continue
        items.append(item)
        payload = item.get("payload")
        if (
            serial_no
            and isinstance(payload, dict)
            and serial_matches(serial_no, payload.get("serialNo"))
            and "code" in payload
        ):
            break
    return items


def command_reply_succeeded(items: list[dict[str, Any]], serial_no: str | None) -> bool:
    return any(
        isinstance(item.get("payload"), dict)
        and serial_matches(serial_no, item["payload"].get("serialNo"))
        and item["payload"].get("code") == protocol.SUCCESS_CODE
        for item in items
    )


def contains_expected_event(items: list[dict[str, Any]], device_uuid: str, expected: dict[str, Any]) -> bool:
    return any(
        item.get("topic") == protocol.EVENT_TOPIC
        and not item.get("retain")
        and isinstance(item.get("payload"), dict)
        and item["payload"].get("uuid") == device_uuid
        and item["payload"].get("cmd") == expected.get("cmd")
        and event_data_matches(item["payload"].get("data"), expected.get("data"))
        for item in items
    )


def contains_expected_events(items: list[dict[str, Any]], device_uuid: str, expected_events: list[dict[str, Any]]) -> bool:
    return all(contains_expected_event(items, device_uuid, expected) for expected in expected_events)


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


def collect_expected_event(messages: queue.Queue[dict[str, Any]], timeout: float, device_uuid: str, expected: dict[str, Any]) -> list[dict[str, Any]]:
    return collect_expected_events(messages, timeout, device_uuid, [expected])


def collect_expected_events(
    messages: queue.Queue[dict[str, Any]],
    timeout: float,
    device_uuid: str,
    expected_events: list[dict[str, Any]],
    existing_items: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    deadline = time.time() + timeout
    items: list[dict[str, Any]] = []
    observed = list(existing_items or [])
    while time.time() < deadline:
        try:
            item = messages.get(timeout=0.2)
        except queue.Empty:
            continue
        items.append(item)
        observed.append(item)
        if contains_expected_events(observed, device_uuid, expected_events):
            break
    return items


def serial_matches(request_serial: str | None, reply_serial: Any) -> bool:
    return protocol.serial_matches(request_serial, reply_serial)


def import_paho():
    try:
        import paho.mqtt.client as mqtt
    except ImportError as exc:
        raise protocol.ProtocolError("缺少 paho-mqtt 依赖，请先运行：pip install -r requirements.txt") from exc
    return mqtt


class Handler(BaseHTTPRequestHandler):
    server_version = "MqttVisualRunner/1.0"

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/presets":
            cases = list_cases()
            safe_batch = [item["id"] for item in cases if item["defaultSelected"]]
            self.write_json({"presets": COMMAND_PRESETS, "safeBatch": safe_batch, "cases": cases})
            return
        if parsed.path == "/api/ble/presets":
            safe_batch = [key for key, value in BLE_PRESETS.items() if not is_dangerous_ble_preset(key, value) and not value.get("allowInvalid")]
            self.write_json({
                "presets": BLE_PRESETS,
                "safeBatch": safe_batch,
                "cases": list_ble_cases(),
                "firmwareProfiles": ble_firmware_profiles_payload(),
            })
            return
        if parsed.path.startswith("/reports/"):
            self.serve_file(REPORT_ROOT, parsed.path.removeprefix("/reports/"))
            return
        path = "index.html" if parsed.path in {"", "/"} else parsed.path.lstrip("/")
        self.serve_static(path)

    def do_POST(self) -> None:
        try:
            body = self.read_json()
            if self.path == "/api/build":
                message = build_message(body)
                self.write_json({"ok": True, "topic": message.topic, "payload": message.payload, "json": message.json()})
                return
            if self.path == "/api/ble/build":
                self.write_json(build_ble_message(body))
                return
            if self.path == "/api/ble/connect":
                self.write_json(connect_ble_session(body))
                return
            if self.path == "/api/ble/scan":
                self.write_json(scan_ble_devices(body))
                return
            if self.path == "/api/ble/disconnect":
                self.write_json(disconnect_ble_session(body))
                return
            if self.path == "/api/ble/status":
                self.write_json(ble_session_status(body))
                return
            if self.path == "/api/ble/listen/poll":
                self.write_json(poll_ble_listen_session(body))
                return
            if self.path == "/api/run":
                self.write_json(run_mqtt_case(body))
                return
            if self.path == "/api/ble/run":
                self.write_json(run_ble_visual_case(body))
                return
            if self.path == "/api/listen":
                self.write_json(run_mqtt_listen(body))
                return
            if self.path == "/api/listen/start":
                self.write_json(start_listen_session(body))
                return
            if self.path == "/api/listen/poll":
                self.write_json(poll_listen_session(body))
                return
            if self.path == "/api/listen/stop":
                self.write_json(stop_listen_session(body))
                return
            if self.path == "/api/physical/mqtt/password-door/start":
                self.write_json(start_mqtt_password_door_session(body))
                return
            if self.path == "/api/physical/mqtt/start":
                self.write_json(start_mqtt_physical_session(body))
                return
            if self.path == "/api/physical/mqtt/listener/start":
                self.write_json(start_shared_physical_mqtt_listener(body))
                return
            if self.path == "/api/physical/status":
                self.write_json(physical_session_status(body))
                return
            if self.path == "/api/physical/stop":
                self.write_json(stop_physical_session(body))
                return
            if self.path == "/api/report":
                self.write_json(save_report(body))
                return
            self.write_json({"ok": False, "error": "接口不存在"}, status=404)
        except Exception as exc:
            self.write_json({"ok": False, "error": str(exc)}, status=400)

    def serve_static(self, relative_path: str) -> None:
        self.serve_file(WEB_ROOT, relative_path)

    def serve_file(self, root: Path, relative_path: str) -> None:
        target = (root / relative_path).resolve()
        if not target.is_relative_to(root.resolve()) or not target.is_file():
            self.send_error(404)
            return
        content_type = static_content_type(target)
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def write_json(self, payload: dict[str, Any], status: int = 200) -> None:
        data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt: str, *args: Any) -> None:
        print("[%s] %s" % (self.log_date_time_string(), fmt % args))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MQTT protocol visual test runner")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8765, type=int)
    return parser.parse_args()



def main() -> None:
    args = parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"MQTT visual runner: http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        threading.Thread(target=server.shutdown, daemon=True).start()


if __name__ == "__main__":
    main()

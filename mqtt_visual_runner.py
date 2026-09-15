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
from urllib.parse import unquote, urlparse

import mqtt_protocol as protocol
from automation.ble_runtime import (
    ble_session_status,
    build_ble_message,
    connect_ble_session,
    disconnect_ble_session,
    poll_ble_listen_session,
    run_ble_visual_case_with_profile,
    scan_ble_devices,
)
from automation.cases import (
    BLE_PRESETS,
    SUPPORTED_BLE_CASE_IDS,
    COMMAND_PRESETS,
    is_dangerous_ble_preset,
    list_ble_cases,
    list_cases,
)
from automation.device_profile_service import (
    DEVICE_PROFILE_PUBLISH_PATH,
    device_profile_catalog_payload as service_device_profile_catalog_payload,
    preview_device_profile as service_preview_device_profile,
    publish_device_profile as service_publish_device_profile,
    run_mqtt_case_with_profile as execute_mqtt_case_with_profile,
    save_device_profile_draft as service_save_device_profile_draft,
    start_physical_case_with_profile,
)
from automation.mqtt_runtime import (
    command_reply_succeeded,
    contains_expected_event,
    contains_expected_events,
    event_data_matches,
    run_mqtt_case as execute_mqtt_case,
    run_mqtt_concurrent_queries,
    serial_matches,
    start_mqtt_batch_session,
    stop_mqtt_batch_session,
)
from automation.ble_profiles import ble_firmware_profiles_payload
from automation.configuration import browser_configuration, load_configuration
from automation.physical_runtime import (
    physical_session_status,
    start_shared_physical_mqtt_listener,
    start_mqtt_physical_session,
    start_mqtt_password_door_session,
    stop_physical_session,
)
from automation.device_profile_service import mqtt_case_eligibility
from automation.performance_reporting import save_performance_report
from automation.performance_aggregate_report import generate_performance_aggregate_report
from automation.ble_offline_import import import_ble_record, generate_ble_offline_report
from automation.ble_performance_runtime import (
    ble_performance_connection_status,
    connect_ble_performance,
    disconnect_ble_performance,
    poll_ble_performance,
    start_ble_performance,
    stop_ble_performance,
)
from automation.performance_runtime import (
    poll_wifi_performance,
    start_wifi_performance,
    stop_wifi_performance,
)
from automation.wifi_multi_device_runtime import (
    poll_wifi_multi_device,
    start_wifi_multi_device,
    stop_wifi_multi_device,
)
from automation.ble_concurrency_runtime import start_ble_concurrency, poll_ble_concurrency, stop_ble_concurrency
from automation.ble_multi_device_runtime import (
    poll_ble_multi_device,
    start_ble_multi_device,
    stop_ble_multi_device,
)
from automation.consistency_runtime import list_consistency_cases, poll_consistency_session, start_consistency_session
from automation.advanced_runtime import run_integrated_advanced_case
from automation.serial_support import list_serial_ports
from automation.reporting import (
    REPORT_ROOT,
    save_report,
)
from automation.service_logging import (
    SERVICE_LOG_PATH,
    SERVICE_LOGGER,
    configure_service_logging,
)
from automation.runtime_paths import is_frozen, resource_path
from automation.embedded_mqtt_broker import (
    EMBEDDED_BROKER,
    clear_embedded_broker_trace,
    embedded_broker_status,
    poll_embedded_broker_events,
    start_embedded_broker,
    stop_embedded_broker,
)
from automation.custom_case_catalog import load_custom_case_catalog, save_custom_case_catalog
ROOT = resource_path()
WEB_ROOT = resource_path("web")
LISTEN_SESSIONS: dict[str, "ListenSession"] = {}
LISTEN_SESSIONS_LOCK = threading.Lock()
APP_CONFIGURATION = load_configuration()


def static_content_type(path: Path) -> str:
    if path.suffix.lower() in {".js", ".mjs"}:
        return "text/javascript; charset=utf-8"
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if content_type.startswith("text/"):
        return f"{content_type}; charset=utf-8"
    return content_type


def run_mqtt_case_with_profile(request: dict[str, Any]) -> dict[str, Any]:
    return execute_mqtt_case_with_profile(request, run_mqtt_case)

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
    return execute_mqtt_case(request, message, import_paho())


def run_mqtt_concurrent_query(request: dict[str, Any]) -> dict[str, Any]:
    """Run safe read requests together; no state-changing MQTT command allowed."""
    raw_queries = request.get("queries") or [
        {"caseId": "getConfig.doorInfo", "cmd": "getConfig", "data": "doorInfo"},
        {"caseId": "getPermission", "cmd": "getPermission", "data": {"page": 0, "size": 5}},
    ]
    if not isinstance(raw_queries, list) or not raw_queries:
        raise protocol.ProtocolError("并发查询参数无效")
    messages = []
    for query in raw_queries:
        if not isinstance(query, dict):
            raise protocol.ProtocolError("并发查询项必须是对象")
        case_id = str(query.get("caseId") or "").strip()
        eligibility = mqtt_case_eligibility({**request, "caseId": case_id})
        if not eligibility.get("sendAllowed"):
            return {"ok": False, "error": "；".join(eligibility.get("reasons") or []), "eligibility": eligibility}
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
        if parsed.path == "/api/config":
            self.write_json(browser_configuration(APP_CONFIGURATION))
            return
        if parsed.path == "/api/device-profiles":
            self.write_json(service_device_profile_catalog_payload())
            return
        if parsed.path == "/api/presets":
            cases = list_cases()
            safe_batch = [item["id"] for item in cases if item["defaultSelected"]]
            self.write_json({"presets": COMMAND_PRESETS, "safeBatch": safe_batch, "cases": cases})
            return
        if parsed.path == "/api/ble/presets":
            presets = {key: BLE_PRESETS[key] for key in SUPPORTED_BLE_CASE_IDS}
            safe_batch = [key for key, value in presets.items() if not is_dangerous_ble_preset(key, value) and not value.get("allowInvalid")]
            self.write_json({
                "presets": presets,
                "safeBatch": safe_batch,
                "cases": list_ble_cases(),
                "firmwareProfiles": ble_firmware_profiles_payload(),
            })
            return
        if parsed.path == "/api/consistency/cases":
            self.write_json({"ok": True, "cases": list_consistency_cases()})
            return
        if parsed.path.startswith("/reports/"):
            self.serve_file(REPORT_ROOT, unquote(parsed.path.removeprefix("/reports/")))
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
            if self.path == "/api/device-profiles/preview":
                self.write_json(service_preview_device_profile(body))
                return
            if self.path == "/api/device-profiles/drafts":
                self.write_json(service_save_device_profile_draft(body))
                return
            publish_match = DEVICE_PROFILE_PUBLISH_PATH.fullmatch(
                urlparse(self.path).path
            )
            if publish_match:
                self.write_json(
                    service_publish_device_profile(publish_match.group(1), body)
                )
                return
            if self.path == "/api/run":
                self.write_json(run_mqtt_case_with_profile(body))
                return
            if self.path == "/api/custom-cases/load":
                self.write_json(load_custom_case_catalog(body))
                return
            if self.path == "/api/custom-cases/save":
                self.write_json(save_custom_case_catalog(body))
                return
            if self.path == "/api/mqtt/concurrent-query":
                self.write_json(run_mqtt_concurrent_query(body))
                return
            if self.path == "/api/embedded-broker/start":
                self.write_json(start_embedded_broker(body))
                return
            if self.path == "/api/embedded-broker/stop":
                self.write_json(stop_embedded_broker(body))
                return
            if self.path == "/api/embedded-broker/status":
                self.write_json(embedded_broker_status(body))
                return
            if self.path == "/api/embedded-broker/events":
                self.write_json(poll_embedded_broker_events(body))
                return
            if self.path == "/api/embedded-broker/trace/clear":
                self.write_json(clear_embedded_broker_trace(body))
                return
            if self.path == "/api/mqtt/session/start":
                self.write_json(start_mqtt_batch_session(body, import_paho()))
                return
            if self.path == "/api/mqtt/session/stop":
                self.write_json(stop_mqtt_batch_session(body))
                return
            if self.path == "/api/ble/run":
                self.write_json(run_ble_visual_case_with_profile(body))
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
                self.write_json(
                    start_physical_case_with_profile(
                        body,
                        start_mqtt_password_door_session,
                    )
                )
                return
            if self.path == "/api/physical/mqtt/start":
                self.write_json(
                    start_physical_case_with_profile(
                        body,
                        start_mqtt_physical_session,
                    )
                )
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
            if self.path == "/api/performance/wifi/start":
                self.write_json(start_wifi_performance(body))
                return
            if self.path == "/api/performance/wifi-multi/start":
                self.write_json(start_wifi_multi_device(body))
                return
            if self.path == "/api/consistency/start":
                self.write_json(start_consistency_session(body))
                return
            if self.path == "/api/consistency/poll":
                self.write_json(poll_consistency_session(body))
                return
            if self.path == "/api/advanced/run-case":
                self.write_json(run_integrated_advanced_case(body, run_mqtt_case_with_profile))
                return
            if self.path == "/api/performance/ports":
                self.write_json(list_serial_ports())
                return
            if self.path == "/api/performance/wifi/poll":
                self.write_json(poll_wifi_performance(body))
                return
            if self.path == "/api/performance/wifi/stop":
                self.write_json(stop_wifi_performance(body))
                return
            if self.path == "/api/performance/wifi-multi/poll":
                self.write_json(poll_wifi_multi_device(body))
                return
            if self.path == "/api/performance/wifi-multi/stop":
                self.write_json(stop_wifi_multi_device(body))
                return
            if self.path == "/api/performance/ble/start":
                self.write_json(start_ble_performance(body))
                return
            if self.path == "/api/performance/ble-concurrency/start":
                self.write_json(start_ble_concurrency(body))
                return
            if self.path == "/api/performance/ble-concurrency/poll":
                self.write_json(poll_ble_concurrency(body))
                return
            if self.path == "/api/performance/ble-concurrency/stop":
                self.write_json(stop_ble_concurrency(body))
                return
            if self.path == "/api/performance/ble-multi/start":
                self.write_json(start_ble_multi_device(body))
                return
            if self.path == "/api/performance/ble-multi/poll":
                self.write_json(poll_ble_multi_device(body))
                return
            if self.path == "/api/performance/ble-multi/stop":
                self.write_json(stop_ble_multi_device(body))
                return
            if self.path == "/api/performance/ble/connect":
                self.write_json(connect_ble_performance(body))
                return
            if self.path == "/api/performance/ble/disconnect":
                self.write_json(disconnect_ble_performance(body))
                return
            if self.path == "/api/performance/ble/status":
                self.write_json(ble_performance_connection_status(body))
                return
            if self.path == "/api/performance/ble/poll":
                self.write_json(poll_ble_performance(body))
                return
            if self.path == "/api/performance/ble/stop":
                self.write_json(stop_ble_performance(body))
                return
            if self.path in ("/api/performance/ble/import", "/api/performance/report", "/api/performance/ble/offline-report", "/api/performance/aggregate-report"):
                handler = {"/api/performance/ble/import": import_ble_record, "/api/performance/report": save_performance_report, "/api/performance/ble/offline-report": generate_ble_offline_report, "/api/performance/aggregate-report": generate_performance_aggregate_report}[self.path]
                self.write_json(handler(body))
                return
            if self.path == "/api/report":
                self.write_json(save_report(body))
                return
            self.write_json({"ok": False, "error": "接口不存在"}, status=404)
        except Exception as exc:
            SERVICE_LOGGER.warning("接口执行失败 | path=%s | error=%s", self.path, exc)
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
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if self.path in ("/api/performance/ble/import", "/api/performance/ble/offline-report", "/api/performance/aggregate-report") and length > 100 * 1024 * 1024:
            self.close_connection = True
            raise protocol.ProtocolError("离线文件请求过大")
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
        SERVICE_LOGGER.info("%s | %s", self.address_string(), fmt % args)


class ServiceHttpServer(ThreadingHTTPServer):
    def handle_error(self, request: Any, client_address: Any) -> None:
        SERVICE_LOGGER.exception("HTTP 处理线程异常 | client=%s", client_address)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    pre_parser = argparse.ArgumentParser(add_help=False)
    pre_parser.add_argument("--environment", default=None)
    pre_parser.add_argument("--config", default=None)
    selected, _ = pre_parser.parse_known_args(argv)
    loaded = load_configuration(
        environment=selected.environment,
        override_path=selected.config,
    )
    server_config = loaded["values"]["server"]
    parser = argparse.ArgumentParser(description="MQTT protocol visual test runner")
    parser.add_argument("--environment", default=selected.environment)
    parser.add_argument("--config", default=selected.config)
    parser.add_argument("--host", default=str(server_config.get("host") or "127.0.0.1"))
    parser.add_argument("--port", default=int(server_config.get("port") or 8765), type=int)
    args = parser.parse_args(argv)
    args.loaded_configuration = loaded
    return args



def run_desktop_window(address: str) -> None:
    """Host the visual panel in the EXE's native WebView window."""
    try:
        import webview
    except ImportError as exc:
        raise RuntimeError("缺少桌面窗口组件 pywebview") from exc
    window = webview.create_window(
        "智能锁测试平台",
        address,
        width=1440,
        height=960,
        min_size=(1100, 720),
    )
    webview.start(gui="edgechromium", debug=False)
def main() -> None:
    global APP_CONFIGURATION
    args = parse_args()
    APP_CONFIGURATION = args.loaded_configuration
    configure_service_logging()
    server = ServiceHttpServer((args.host, args.port), Handler)
    SERVICE_LOGGER.info(
        "服务启动 | address=http://%s:%s | environment=%s | log=%s",
        args.host,
        args.port,
        APP_CONFIGURATION["environment"],
        SERVICE_LOG_PATH,
    )
    if is_frozen():
        service_thread = threading.Thread(
            target=server.serve_forever,
            name="SmartLockLocalService",
            daemon=True,
        )
        service_thread.start()
        try:
            run_desktop_window(f"http://{args.host}:{args.port}")
        finally:
            EMBEDDED_BROKER.stop()
            server.shutdown()
            server.server_close()
            SERVICE_LOGGER.info("桌面窗口关闭，服务停止")
        return
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        SERVICE_LOGGER.info("收到终止信号")
    except BaseException:
        SERVICE_LOGGER.exception("服务因未捕获异常退出"); raise
    finally:
        EMBEDDED_BROKER.stop()
        server.server_close()
        SERVICE_LOGGER.info("服务停止 | address=http://%s:%s", args.host, args.port)
if __name__ == "__main__":
    main()

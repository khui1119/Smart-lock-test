from __future__ import annotations

import argparse
import json
import secrets
import sys
import mimetypes
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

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
    save_device_profile_draft as service_save_device_profile_draft,
)
from automation.mqtt_service import (
    build_message,
    import_paho,
    poll_listen_session,
    run_mqtt_case_with_profile as service_run_mqtt_case_with_profile,
    run_mqtt_concurrent_query,
    run_mqtt_listen,
    start_listen_session,
    start_mqtt_batch_session,
    stop_listen_session,
    stop_mqtt_batch_session,
)
from automation.mqtt_runtime import (
    command_reply_succeeded,
    contains_expected_event,
    contains_expected_events,
    event_data_matches,
    run_mqtt_case as execute_mqtt_case,
    serial_matches,
)
from automation.ble_profiles import ble_firmware_profiles_payload
from automation.configuration import browser_configuration, load_configuration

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
from automation.cloud_protocol import BRIDGE_MQTT_PATH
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
APP_CONFIGURATION = load_configuration()


def run_mqtt_case(request: dict[str, Any]) -> dict[str, Any]:
    """Compatibility wrapper that keeps local test injection on this module."""
    return execute_mqtt_case(request, build_message(request), import_paho())


def run_mqtt_case_with_profile(request: dict[str, Any]) -> dict[str, Any]:
    return service_run_mqtt_case_with_profile(request, legacy_executor=run_mqtt_case)


def static_content_type(path: Path) -> str:
    if path.suffix.lower() in {".js", ".mjs"}:
        return "text/javascript; charset=utf-8"
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if content_type.startswith("text/"):
        return f"{content_type}; charset=utf-8"
    return content_type


class Handler(BaseHTTPRequestHandler):
    server_version = "MqttVisualRunner/1.0"

    def authorized_executor(self) -> bool:
        token = getattr(getattr(self, "server", None), "executor_token", None)
        if token and not secrets.compare_digest(self.headers.get("X-Smartlock-Executor", ""), token):
            self.write_json({"ok": False, "error": "执行端接口需要认证"}, status=403)
            return False
        return True

    def do_GET(self) -> None:
        if not Handler.authorized_executor(self):
            return
        parsed = urlparse(self.path)
        if parsed.path.startswith('/api/management/'):
            from automation.management_queries import local_query
            try:
                self.write_json(local_query(parsed.path.removeprefix('/api/management/'),
                                            {key: values[0] for key, values in parse_qs(parsed.query).items()}))
            except ValueError as exc:
                self.write_json({'ok': False, 'error': str(exc)}, status=400)
            return
        if parsed.path == "/api/config":
            self.write_json(browser_configuration(APP_CONFIGURATION))
            return
        if parsed.path == "/api/device-profiles":
            self.write_json(service_device_profile_catalog_payload())
            return
        if parsed.path == "/api/protocol-catalog":
            from automation.protocol_catalog_service import local_api
            try:
                self.write_json(local_api("list"))
            except ValueError as exc:
                self.write_json({"ok": False, "error": str(exc)}, status=400)
            return
        if parsed.path == "/api/generated-case-drafts":
            from automation.generated_case_draft_service import local_api
            try:
                self.write_json(local_api("list", {key: values[0] for key, values in parse_qs(parsed.query, keep_blank_values=True).items()}))
            except ValueError as exc:
                self.write_json({"ok": False, "error": str(exc)}, status=400)
            return
        if parsed.path == "/api/builtin-case-overrides":
            from automation.builtin_case_overrides import list_drafts
            self.write_json(list_drafts())
            return
        if parsed.path == "/api/presets":
            cases = list_cases()
            from automation.feature_execution import decorate_cases
            from automation.protocol_catalog_service import local_api
            model_id = parse_qs(parsed.query).get("modelId", [""])[0]
            presets, cases = decorate_cases(local_api("list"), model_id, "mqtt", COMMAND_PRESETS, cases)
            safe_batch = [item["id"] for item in cases if item["defaultSelected"] and not item.get("needsProtocolReview")]
            self.write_json({"presets": presets, "safeBatch": safe_batch, "cases": cases})
            return
        if parsed.path == "/api/ble/presets":
            presets = BLE_PRESETS
            model_id = parse_qs(parsed.query).get("modelId", ["002"])[0]
            cases = list_ble_cases(model_id)
            from automation.feature_execution import decorate_cases
            from automation.protocol_catalog_service import local_api
            presets, cases = decorate_cases(local_api("list"), model_id, "ble", presets, cases)
            safe_batch = [item["id"] for item in cases if item["defaultSelected"] and item["direction"] != "event" and not item.get("needsProtocolReview")]
            self.write_json({
                "presets": presets,
                "safeBatch": safe_batch,
                "cases": cases,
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
        if not Handler.authorized_executor(self):
            return
        try:
            body = self.read_json()
            if self.path == BRIDGE_MQTT_PATH:
                if not getattr(self.server, 'executor_token', None):
                    self.write_json({'ok': False, 'error': 'MQTT 传输仅供已授权设备桥使用'}, status=403)
                    return
                from automation.mqtt_bridge_transport import bridge_transport
                self.write_json(bridge_transport(body))
                return
            if self.path.startswith("/api/online-protocol/"):
                from automation.online_protocol_document import online_api
                # Only the local platform page may open a native login window.
                origin = urlparse(self.headers.get("Origin", ""))
                if (self.client_address[0] not in {"127.0.0.1", "::1"}
                        or origin.scheme not in {"http", "https"}
                        or origin.hostname not in {"localhost", "127.0.0.1", "::1"}
                        or origin.netloc != self.headers.get("Host")
                        or self.headers.get_content_type() != "application/json"):
                    self.write_json({"ok": False, "error": "在线文档导入仅允许在本机测试平台使用。"}, 403)
                    return
                self.write_json(online_api(self.path.removeprefix("/api/online-protocol/"), body))
                return
            if self.path == "/api/build":
                from automation.mqtt_service import build_published_message
                message = build_published_message(body)
                self.write_json({"ok": True, "topic": message.topic, "payload": message.payload, "json": message.json()})
                return
            if self.path == "/api/ble/build":
                self.write_json(build_ble_message(body))
                return
            if self.path == "/api/network/static-config":
                from automation.local_network import static_network_settings
                self.write_json({"ok": True, "network": static_network_settings(str(body.get("host") or ""))})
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
            if self.path.startswith("/api/protocol-catalog/"):
                from automation.protocol_catalog_service import local_api
                self.write_json(local_api(self.path.removeprefix("/api/protocol-catalog/"), body))
                return
            if self.path.startswith("/api/generated-case-drafts/"):
                from automation.generated_case_draft_service import local_api
                self.write_json(local_api(self.path.removeprefix("/api/generated-case-drafts/"), body))
                return
            if self.path == "/api/builtin-case-overrides/save":
                from automation.builtin_case_overrides import save_draft
                self.write_json(save_draft(body))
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
                body["_trustedCloudCatalog"] = bool(
                    getattr(self.server, "executor_token", None)
                    and isinstance(body.get("_cloudCustomCaseCatalog"), dict)
                )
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
        if self.path.startswith("/api/online-protocol/") and length > 4096:
            self.close_connection = True
            raise protocol.ProtocolError("在线文档请求过大")
        if self.path == "/api/protocol-catalog/preview-document" and length > 3 * 1024 * 1024:
            self.close_connection = True
            raise protocol.ProtocolError("协议文档预览请求超过 3 MiB")
        if self.path.startswith(("/api/protocol-catalog/", "/api/generated-case-drafts/")) and self.path != "/api/protocol-catalog/preview-document" and length > 2 * 1024 * 1024:
            self.close_connection = True
            raise protocol.ProtocolError("协议或用例草稿请求超过 2 MiB")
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
    if len(sys.argv) == 3 and sys.argv[1] == "--online-document-window":
        from automation.online_protocol_document import run_document_window
        run_document_window(sys.argv[2])
        return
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

"""Small, dependency-free boundary shared by the hub and Windows executor."""
from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

VERSION = 5
BRIDGE_MQTT_PATH = '/api/mqtt/bridge-transport'
MAX_BODY = 150 * 1024 * 1024
MAX_REPORT_BYTES = 100 * 1024 * 1024
REPORT_ROUTES = frozenset({
    "/api/report", "/api/performance/report", "/api/performance/ble/import",
    "/api/performance/ble/offline-report", "/api/performance/aggregate-report",
})
# An executor can access only the existing application API, never arbitrary local URLs.
GET_ROUTES = frozenset({
    "/api/config", "/api/device-profiles", "/api/presets", "/api/ble/presets",
    "/api/consistency/cases",
})
POST_ROUTES = frozenset({
    BRIDGE_MQTT_PATH,
    "/api/network/static-config",
    "/api/build", "/api/run", "/api/listen", "/api/listen/start",
    "/api/listen/poll", "/api/listen/stop", "/api/ble/build", "/api/ble/run",
    "/api/ble/connect", "/api/ble/scan", "/api/ble/disconnect", "/api/ble/status",
    "/api/ble/listen/poll", "/api/device-profiles/preview", "/api/device-profiles/drafts",
    "/api/custom-cases/load", "/api/custom-cases/save", "/api/mqtt/concurrent-query",
    "/api/mqtt/session/start", "/api/mqtt/session/stop", "/api/consistency/start",
    "/api/consistency/poll", "/api/advanced/run-case", "/api/performance/ports",
    *REPORT_ROUTES,
    *(f"/api/embedded-broker/{suffix}" for suffix in ("start", "stop", "status", "events", "trace/clear")),
    *(f"/api/performance/{kind}/{action}" for kind in ("wifi", "wifi-multi", "ble-concurrency", "ble-multi")
      for action in ("start", "poll", "stop")),
    *(f"/api/performance/ble/{action}" for action in ("start", "poll", "stop", "connect", "disconnect", "status")),
})


def allowed_request(method: str, path: str) -> bool:
    if not isinstance(path, str) or urlsplit(path).query or "\\" in path:
        return False
    if method == "GET":
        return path in GET_ROUTES
    return method == "POST" and (path in POST_ROUTES or bool(
        re.fullmatch(r"/api/device-profiles/[A-Za-z0-9_-]{1,80}/publish", path)
    ))


def json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")


def safe_report_path(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or "\\" in relative or "\x00" in relative:
        raise ValueError("无效报告路径")
    target = (root / relative).resolve()
    if not target.is_relative_to(root.resolve()) or target == root.resolve():
        raise ValueError("无效报告路径")
    return target


def collect_report_files(payload: dict, root: Path, job_id: str) -> tuple[dict, list[dict]]:
    """Upload only files explicitly returned by a report API and inside REPORT_ROOT."""
    files: dict[str, dict] = {}
    mapping: dict[str, str] = {}
    total = 0

    def visit(value):
        nonlocal total
        if isinstance(value, dict):
            return {key: visit(item) for key, item in value.items()}
        if isinstance(value, list):
            return [visit(item) for item in value]
        if not isinstance(value, str):
            return value
        if value.startswith("/reports/"):
            path = safe_report_path(root, unquote(value[len("/reports/"):]))
        else:
            path = Path(value)
            if not path.is_absolute():
                return value
            path = path.resolve()
            if not path.is_relative_to(root.resolve()):
                return value
        if not path.is_file():
            raise ValueError("报告文件不存在，云端未保存")
        key = str(path)
        if key not in mapping:
            relative = job_id + "/" + path.relative_to(root.resolve()).as_posix()
            total += path.stat().st_size
            if total > MAX_REPORT_BYTES:
                raise ValueError("报告总大小超过 100 MiB，保留在本机")
            files[relative] = {"name": relative, "data": base64.b64encode(path.read_bytes()).decode("ascii")}
            mapping[key] = "/reports/" + quote(relative)
        return mapping[key]

    return visit(payload), list(files.values())

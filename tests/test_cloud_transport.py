"""Exercise HTTP boundaries and the real loopback executor without device I/O."""
import base64
import gzip
import concurrent.futures
import http.client
import http.cookiejar
import json
import threading
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from pathlib import Path

import pytest

import windows_executor as executor
from automation.cloud_hub import Hub, HubServer
from automation.cloud_protocol import VERSION, allowed_request, collect_report_files, json_bytes

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def cloud(tmp_path):
    hub = Hub(tmp_path, request_timeout=2)
    hub.add_user("alice", "synthetic-test-password")
    hub.add_user("bob", "synthetic-other-password")
    hub.add_user("admin", "synthetic-admin-password", role="admin")
    server = HubServer(("127.0.0.1", 0), hub, ROOT / "web")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield hub, f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()
    thread.join()
    hub.db.close()


def browser():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def browser_without_redirects():
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


def call(client, url, body=None, headers=None):
    headers = {"Content-Type": "application/json", "X-Smartlock-Request": "1", **(headers or {})}
    request = urllib.request.Request(url, None if body is None else json_bytes(body), headers)
    try:
        response = client.open(request, timeout=4)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        return response.status, response.read(), response.headers


def login(client, url, name="alice"):
    password = {"alice": "synthetic-test-password", "bob": "synthetic-other-password", "admin": "synthetic-admin-password"}[name]
    return call(client, url + "/cloud/login", {"username": name, "password": password})


def test_catalog_compression_negotiation_and_authentication(cloud):
    _, url = cloud
    client = browser()
    status, _, headers = call(client, url + "/api/device-profiles", headers={"Accept-Encoding": "gzip"})
    assert status == 401
    assert headers.get("Content-Encoding") is None
    login(client, url)
    status, plain, _ = call(client, url + "/api/device-profiles")
    assert status == 200 and len(plain) > 1024
    for accept in ("gzip", "br, gzip;q=0.8", "*"):
        status, packed, headers = call(client, url + "/api/device-profiles", headers={"Accept-Encoding": accept})
        assert status == 200
        assert headers["Content-Encoding"] == "gzip"
        assert headers["Vary"] == "Accept-Encoding"
        assert headers["Cache-Control"] == "no-store"
        assert int(headers["Content-Length"]) == len(packed)
        assert gzip.decompress(packed) == plain
        assert len(packed) < len(plain)
    for accept in ("identity", "gzip;q=0, *;q=1", "gzip;q=invalid"):
        _, body, headers = call(client, url + "/api/device-profiles", headers={"Accept-Encoding": accept})
        assert headers.get("Content-Encoding") is None
        assert body == plain


def test_cloud_binding_is_stored_but_bridge_runs_remain_blocked(cloud):
    from test_protocol_binding_gates import _bound_document

    hub, url = cloud
    admin = browser()
    login(admin, url, "admin")
    assert call(admin, url + "/api/protocol-catalog/bind", {"revision": 0, "modelId": "001"})[0] == 400
    with hub.cv:
        hub.content.put(0, "protocol-catalog", _bound_document("ble"))
    for path in ("/api/ble/run", "/api/consistency/start", "/api/advanced/run-case"):
        status, payload, _ = call(admin, url + path, {})
        assert status == 409
        assert "设备桥尚未接入版本门禁" in json.loads(payload)["error"]
    stored = json.loads(call(admin, url + "/api/protocol-catalog")[1])
    binding = stored["catalog"]["bindings"][0]
    assert call(admin, url + "/api/protocol-catalog/unbind", {
        "revision": stored["revision"], "modelId": binding["modelId"], "transport": "ble",
    })[0] == 200
    stored = json.loads(call(admin, url + "/api/protocol-catalog")[1])
    assert call(admin, url + "/api/protocol-catalog/bind", {
        "revision": stored["revision"], "modelId": binding["modelId"],
        "reference": binding["reference"], "supportedFeatures": {},
    })[0] == 200


def test_cloud_generated_case_drafts_are_account_scoped_and_never_forwarded(cloud):
    from test_protocol_binding_gates import _bound_document

    hub, url = cloud
    protocol = _bound_document("mqtt")
    with hub.cv:
        hub.content.put(0, "protocol-catalog", protocol)
    alice, bob = browser(), browser()
    login(alice, url)
    login(bob, url, "bob")
    reference = protocol["catalog"]["published"][0]
    selected = {key: reference[key] for key in ("adapterId", "transport", "version")}
    status, payload, _ = call(alice, url + "/api/generated-case-drafts/generate", {"revision": 0, "reference": selected, "modelId": "001"})
    assert status == 200
    generated = json.loads(payload)
    assert len(generated["drafts"]) == 1 and generated["drafts"][0]["executable"] is False
    assert json.loads(call(bob, url + "/api/generated-case-drafts")[1])["drafts"] == []
    assert json.loads(call(alice, url + "/api/generated-case-drafts")[1])["drafts"] == generated["drafts"]
    invalid = {**generated["drafts"][0], "executable": True}
    assert call(alice, url + "/api/generated-case-drafts/save", {"revision": 1, "draft": invalid})[0] == 400


def test_cloud_mqtt_execution_blocks_an_existing_protocol_binding(cloud):
    from test_protocol_binding_gates import _bound_document

    hub, url = cloud
    with hub.cv:
        hub.content.put(0, "protocol-catalog", _bound_document("mqtt"))
    alice = browser()
    login(alice, url)
    status, payload, _ = call(alice, url + "/api/run", {
        "caseId": "getConfig.sysInfo", "modelId": "001", "uuid": "offline-id",
        "cmd": "getConfig", "data": "sysInfo",
    })
    result = json.loads(payload)
    assert status == 200 and result["sent"] is False
    assert result["eligibility"]["source"] == "protocol-binding"


@pytest.mark.parametrize("path", ["/api/run", "/api/mqtt/concurrent-query"])
def test_cloud_mqtt_uses_persisted_profiles_before_transport(cloud, monkeypatch, path):
    from copy import deepcopy
    from automation import device_profile_service, mqtt_service

    hub, url = cloud
    document = deepcopy(hub.content.profiles())
    published = next(item["published"] for item in document["profiles"] if item["profileId"] == "001")
    published["version"] = "987"
    supported = deepcopy(document)
    capability = "configuration.system.read"
    published["capabilityOverrides"][capability] = "unsupported"
    published["finalCapabilities"][capability] = "unsupported"
    hub.content.put(0, "profiles", document)
    sent = []

    def execute(*args):
        sent.append(args)
        return {"ok": True, "received": []}

    monkeypatch.setattr(device_profile_service, "load_device_profile_catalog",
                        lambda **kwargs: pytest.fail("cloud must not load filesystem profiles"))
    monkeypatch.setattr(mqtt_service, "run_mqtt_case", execute)
    monkeypatch.setattr(mqtt_service, "run_mqtt_concurrent_queries", execute)
    monkeypatch.setattr(mqtt_service, "import_paho", lambda: object())
    client = browser()
    login(client, url)
    body = {"caseId": "getConfig.sysInfo", "modelId": "001", "uuid": "offline-id",
            "cmd": "getConfig", "data": "sysInfo", "requiredCapabilities": [],
            "queries": [{"caseId": "getConfig.sysInfo", "cmd": "getConfig", "data": "sysInfo"}]}
    status, payload, _ = call(client, url + path, body)
    blocked = json.loads(payload)
    assert status == 200 and blocked["ok"] is False
    assert blocked["eligibility"]["status"] == "not-supported"
    assert blocked["eligibility"]["profileVersion"] == "987"
    assert sent == []

    hub.content.put(0, "profiles", supported)
    status, payload, _ = call(client, url + path, body)
    allowed = json.loads(payload)
    assert status == 200 and allowed["ok"] is True and len(sent) == 1
    if path == "/api/run":
        assert allowed["profileEvidence"]["profile"]["version"] == "987"
    assert hub.content.profiles() == supported


def test_http_auth_csrf_and_cookie_flags(cloud):
    hub, url = cloud
    client = browser()
    assert call(client, url + "/api/config")[0] == 401
    assert call(client, url + "/cloud/login", {}, {"X-Smartlock-Request": ""})[0] == 403
    assert call(client, url + "/cloud/login", {}, {"Origin": "http://another.example"})[0] == 403
    status, payload, headers = login(client, url)
    assert status == 200
    assert json.loads(payload)["role"] == "user"
    assert "HttpOnly" in headers["Set-Cookie"] and "SameSite=Strict" in headers["Set-Cookie"]
    assert call(client, url + "/cloud/status")[0] == 200
    with client.open(url + "/", timeout=4) as response:
        assert response.geturl() == url + "/platform"
    assert call(client, url + "/cloud/logout", {})[0] == 200
    assert call(client, url + "/cloud/status")[0] == 401
    status, _, headers = call(browser_without_redirects(), url + "/platform")
    assert status == 302 and headers["Location"] == "/"


def test_static_assets_reuse_http_connection_and_cache_non_html(cloud):
    _, url = cloud
    target = urlsplit(url)
    connection = http.client.HTTPConnection(target.hostname, target.port, timeout=4)
    try:
        connection.request("GET", "/health")
        health = connection.getresponse()
        assert health.status == 200 and health.version == 11
        health.read()
        first_socket = connection.sock
        connection.request("GET", "/cloud-ui.mjs")
        asset = connection.getresponse()
        assert asset.status == 200 and asset.version == 11
        assert asset.getheader("Cache-Control") == "private, max-age=300"
        asset.read()
        assert connection.sock is first_socket
    finally:
        connection.close()


def test_cloud_mqtt_runs_without_bridge_and_sessions_are_account_scoped(cloud, monkeypatch):
    from automation import mqtt_service
    hub, url = cloud
    alice, bob = browser(), browser()
    login(alice, url)
    login(bob, url, "bob")
    status, payload, _ = call(alice, url + "/api/build", {"uuid": "114C27", "cmd": "getConfig", "data": "sysInfo"})
    assert status == 200 and json.loads(payload)["topic"].endswith("/114C27")
    assert call(browser(), url + "/downloads/DeviceTestBridge.exe")[0] == 401

    monkeypatch.setattr(mqtt_service, "start_mqtt_batch_session", lambda body, mqtt: {"ok": True, "sessionId": "session-a", "status": "ready"})
    monkeypatch.setattr(mqtt_service, "import_paho", lambda: object())
    monkeypatch.setattr(mqtt_service, "stop_mqtt_batch_session", lambda body: {"ok": True, "sessionId": body["sessionId"], "stopped": True})
    assert call(alice, url + "/api/mqtt/session/start", {})[0] == 200
    other = json.loads(call(bob, url + "/api/mqtt/session/stop", {"sessionId": "session-a"})[1])
    assert other["stopped"] is False
    owner = json.loads(call(alice, url + "/api/mqtt/session/stop", {"sessionId": "session-a"})[1])
    assert owner["stopped"] is True


def test_http_dispatch_and_reports_are_bound_to_account(cloud):
    hub, url = cloud
    alice, bob = browser(), browser()
    login(alice, url)
    login(bob, url, "bob")
    pair = json.loads(call(alice, url + "/cloud/pair", {})[1])["code"]
    _, enrolled = executor.request_json(url + "/bridge/enroll", {"code": pair, "name": "lab-pc", "version": VERSION})
    token, boot = enrolled["token"], "a" * 32
    hub.poll(token, boot, wait=0)
    state = json.loads(call(alice, url + "/cloud/status")[1])
    assert b"SMARTLOCK_STORAGE_SCOPE" in call(alice, url + "/platform")[1]
    assert call(alice, url + "/api/config")[0] == 200
    assert call(bob, url + "/api/report", {})[0] == 200
    with concurrent.futures.ThreadPoolExecutor() as pool:
        pending = pool.submit(call, alice, url + "/api/ble/status", {}, {"X-Smartlock-Binding": state["binding"]})
        job = hub.poll(token, boot, wait=1)["job"]
        assert job["path"] == "/api/ble/status"
        result = {"status": 200, "body": {"ok": True, "connected": False}}
        assert executor.request_json(url + "/bridge/result", {
            "version": VERSION, "boot": boot, "id": job["id"], "result": result,
            "files": [],
        }, token)[0] == 200
        assert pending.result()[0] == 200
    relative = "synthetic/report.html"
    target = hub.root / "reports" / "1" / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"<h1>synthetic</h1>")
    for extension in ("htm", "md", "txt", "json", "csv", "log", "png", "jpg", "jpeg", "gif", "svg", "pdf"):
        (target.parent / f"preview.{extension}").write_bytes(b"preview")
    reports = json.loads(call(alice, url + "/cloud/reports")[1])["files"]
    listed = next(item for item in reports if item["path"] == relative)
    assert listed["previewable"] is True and listed["size"] == len(b"<h1>synthetic</h1>")
    assert all(item["previewable"] for item in reports if item["name"].startswith("preview."))
    assert listed["downloadUrl"].endswith("?download=1")
    status, data, headers = call(alice, url + "/reports/" + relative)
    assert status == 200 and data == b"<h1>synthetic</h1>"
    assert headers["Content-Disposition"] == "inline"
    markdown_path = "synthetic/preview.md"
    status, body, _ = call(alice, url + "/cloud/reports/markdown?path=" + markdown_path)
    document = json.loads(body)
    assert status == 200 and document["content"] == "preview" and document["revision"]
    updated = "# edited\n<script>alert(1)</script>"
    status, body, _ = call(alice, url + "/cloud/reports/markdown", {"path": markdown_path, "content": updated, "revision": document["revision"]})
    assert status == 200 and (target.parent / "preview.md").read_text(encoding="utf-8") == updated
    status, _, _ = call(alice, url + "/cloud/reports/markdown", {"path": markdown_path, "content": "stale", "revision": document["revision"]})
    assert status == 409
    bob_markdown = hub.root / "reports" / "2" / "admin-edit.md"
    bob_markdown.parent.mkdir(parents=True, exist_ok=True)
    bob_markdown.write_text("# Bob", encoding="utf-8")
    assert call(alice, url + "/cloud/reports/markdown?path=admin-edit.md&user=2")[0] == 403
    admin = browser()
    login(admin, url, "admin")
    status, body, _ = call(admin, url + "/cloud/reports/markdown?path=admin-edit.md&user=2")
    admin_document = json.loads(body)
    assert status == 200 and admin_document["content"] == "# Bob"
    status, _, _ = call(admin, url + "/cloud/reports/markdown", {
        "path": "admin-edit.md", "user": 2, "content": "# 管理员已编辑", "revision": admin_document["revision"],
    })
    assert status == 200 and bob_markdown.read_text(encoding="utf-8") == "# 管理员已编辑"
    assert call(alice, url + "/cloud/reports/markdown?path=../admin-edit.md")[0] == 400
    assert call(alice, url + "/cloud/reports/markdown?path=synthetic/preview.txt")[0] == 400
    assert "sandbox" in headers["Content-Security-Policy"]
    status, data, headers = call(alice, url + "/reports/synthetic/preview.log")
    assert status == 200 and data == b"preview"
    assert headers["Content-Type"] == "text/plain; charset=utf-8"
    assert headers["Content-Disposition"] == "inline"
    status, data, headers = call(alice, url + "/reports/synthetic/preview.md")
    assert status == 200 and data == updated.encode()
    assert headers["Content-Type"] == "text/plain; charset=utf-8"
    assert headers["Content-Disposition"] == "inline"
    status, data, headers = call(alice, url + "/reports/" + relative + "?download=1")
    assert status == 200 and data == b"<h1>synthetic</h1>" and headers["Content-Disposition"].startswith("attachment;")
    assert call(bob, url + "/reports/" + relative)[0] == 404
    assert call(bob, url + "/cloud/reports/delete", {"path": relative})[0] == 404
    assert call(alice, url + "/reports/%2e%2e/hub.sqlite3")[0] == 400
    assert call(alice, url + "/cloud/reports/delete", {"path": "../hub.sqlite3"})[0] == 400
    assert call(alice, url + "/cloud/reports/delete", {"path": relative})[0] == 200
    assert call(alice, url + "/reports/" + relative)[0] == 404
    assert call(alice, url + "/api/physical/mqtt/start", {}, {"X-Smartlock-Binding": state["binding"]})[0] == 404


def test_executor_does_not_repeat_device_request_after_transport_failure(monkeypatch, tmp_path):
    attempts = []
    def fail(*args, **kwargs):
        attempts.append(args)
        raise OSError("synthetic local disconnect")
    monkeypatch.setattr(executor, "request_json", fail)
    result = executor.execute_job({"id": "1" * 32, "method": "POST", "path": "/api/run", "body": {}}, "http://127.0.0.1:1", "test", tmp_path)
    assert len(attempts) == 1 and result["result"]["status"] == 502
    with pytest.raises(ValueError):
        executor.execute_job({"id": "1" * 32, "method": "POST", "path": "http://other/api/run", "body": {}}, "http://127.0.0.1:1", "test", tmp_path)
    assert len(attempts) == 1


def test_device_bridge_uri_validation():
    cloud, code = executor.parse_connect_uri(
        "devicetest://connect?server=http%3A%2F%2F192.0.2.1%3A8766&code=A1B2C3D4E5F6"
    )
    assert cloud == "http://192.0.2.1:8766" and code == "A1B2C3D4E5F6"
    for value in (
        "https://example.test/connect?server=http://127.0.0.1&code=A1B2C3D4E5F6",
        "devicetest://connect?server=http://user@example.test&code=A1B2C3D4E5F6",
        "devicetest://connect?server=http://:password@example.test&code=A1B2C3D4E5F6",
        "devicetest://connect?server=http://example.test/path&code=A1B2C3D4E5F6",
        "devicetest://connect?server=http://example.test&code=bad",
    ):
        with pytest.raises(ValueError):
            executor.parse_connect_uri(value)


def test_report_upload_preserves_same_names_in_different_directories(tmp_path):
    for folder, text in (("a", "first"), ("b", "second")):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "report.html").write_text(text)
    value, files = collect_report_files({"html": str(tmp_path / "a/report.html"), "other": str(tmp_path / "b/report.html")}, tmp_path, "1" * 32)
    assert value["html"] != value["other"] and len(files) == 2
    assert {base64.b64decode(item["data"]) for item in files} == {b"first", b"second"}


def test_runner_local_api_requires_executor_token():
    import mqtt_visual_runner as runner
    server = runner.ServiceHttpServer(("127.0.0.1", 0), runner.Handler)
    server.executor_token = "synthetic-loopback-token"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        assert executor.request_json(url + "/api/presets")[0] == 403
        status, result = executor.request_json(url + "/api/presets", executor_token=server.executor_token)
        assert status == 200 and result["cases"]
        assert all(not item.get("physicalScenario") and item["suites"] == ["protocol"] for item in result["cases"])
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_relay_allowlist_matches_existing_protocol_routes():
    import ast
    tree = ast.parse((ROOT / "mqtt_visual_runner.py").read_text(encoding="utf-8"))
    handler = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Handler")
    for method in handler.body:
        if isinstance(method, ast.FunctionDef) and method.name in {"do_GET", "do_POST"}:
            for node in ast.walk(method):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith("/api/"):
                    # Catalogs are cloud-owned; native document login is local-only.
                    if node.value.startswith(("/api/protocol-catalog", "/api/generated-case-drafts", "/api/builtin-case-overrides", "/api/online-protocol/", "/api/management/")):
                        continue
                    assert allowed_request(method.name[3:], node.value), node.value
    assert allowed_request("POST", "/api/device-profiles/001/publish")
    assert not allowed_request("POST", "/api/physical/mqtt/start")
    for action in ("start", "poll", "cancel"):
        assert not allowed_request("POST", f"/api/online-protocol/{action}")

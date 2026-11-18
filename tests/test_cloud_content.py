import base64
import hashlib
import json
import threading
from pathlib import Path

import pytest
from automation.cloud_hub import Hub, HubError, HubServer
from automation.cloud_protocol import VERSION
from test_cloud_transport import browser, call

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def content_cloud(tmp_path):
    hub = Hub(tmp_path)
    for name, role in (("admin", "admin"), ("alice", "user"), ("bob", "user")):
        hub.add_user(name, "synthetic-test-password", role)
    server = HubServer(("127.0.0.1", 0), hub, ROOT / "web")
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    url = f"http://127.0.0.1:{server.server_port}"
    clients = {}
    for name in ("admin", "alice", "bob"):
        client = browser()
        assert call(client, url + "/cloud/login", {"username": name, "password": "synthetic-test-password"})[0] == 200
        clients[name] = client
    yield hub, url, clients
    server.shutdown(); server.server_close(); worker.join(); hub.db.close()


def test_private_config_admin_access_version_fence_and_repair(content_cloud):
    hub, url, clients = content_cloud
    a, b, admin = (clients[n] for n in ("alice", "bob", "admin"))
    body = {"key": "cloud-2:connection", "value": "synthetic-device-secret", "version": 0}
    assert call(a, url + "/cloud/preferences", body)[0] == 200
    assert call(a, url + "/cloud/preferences", body)[0] == 409
    assert json.loads(call(b, url + "/cloud/preferences")[1])["preferences"] == {}
    assert call(b, url + "/cloud/preferences?user=2")[0] == 403
    assert json.loads(call(admin, url + "/cloud/preferences?user=2")[1])["preferences"][body["key"]] == body["value"]
    assert call(a, url + "/cloud/preferences", {**body, "version": 1}, {"X-Smartlock-Account": "3"})[0] == 409
    raw = hub.db.execute("SELECT payload FROM cloud_documents WHERE owner=2").fetchone()["payload"]
    assert "synthetic-device-secret" not in raw
    scope = hub.status(2)["scope"]
    code = hub.pairing(2); hub.enroll(code, "replacement-computer", VERSION)
    assert hub.status(2)["scope"] == scope
    assert hub.content.preferences(2)["preferences"][body["key"]] == body["value"]
    assert body["value"].encode() in call(a, url + "/platform")[1]
    assert body["value"].encode() not in call(b, url + "/platform")[1]


def test_public_and_personal_catalogs_and_role_boundaries(content_cloud):
    hub, url, clients = content_cloud
    case = {"id": "custom.mqtt.shared", "title": "shared", "cmd": "getConfig", "expectedCode": "000000"}
    payload = {"protocol": "mqtt", "catalog": {"cases": [case], "hiddenCaseIds": []}, "version": 0}
    assert call(clients["alice"], url + "/cloud/public-cases", payload)[0] == 403
    assert call(clients["admin"], url + "/cloud/public-cases", payload)[0] == 200
    assert call(clients["admin"], url + "/cloud/public-cases", payload)[0] == 409
    private = {**case, "id": "custom.mqtt.private", "title": "private"}
    assert call(clients["alice"], url + "/api/custom-cases/save", {**payload, "catalog": {"cases": [case, private]}})[0] == 200
    result = json.loads(call(clients["alice"], url + "/api/custom-cases/load", {"protocol": "mqtt"})[1])
    assert [c["id"] for c in result["personalCatalog"]["cases"]] == [private["id"]]
    assert len(result["catalog"]["cases"]) == 2
    other = json.loads(call(clients["bob"], url + "/api/custom-cases/load", {"protocol": "mqtt"})[1])
    assert [c["id"] for c in other["catalog"]["cases"]] == [case["id"]]
    assert call(clients["alice"], url + "/api/device-profiles/drafts", {})[0] == 403
    assert call(clients["alice"], url + "/cloud/users")[0] == 403
    assert call(clients["admin"], url + "/cloud/users", {"name": "new", "password": "synthetic-long-pass"})[0] == 200


def test_admin_can_manage_roles_and_reset_passwords_without_removing_last_admin(content_cloud):
    _, url, clients = content_cloud
    admin, alice = clients["admin"], clients["alice"]
    status, payload, _ = call(admin, url + "/cloud/users", {
        "action": "update", "id": 2, "role": "admin", "password": "new-password"
    })
    assert status == 200
    assert next(item for item in json.loads(payload)["users"] if item["id"] == 2)["role"] == "admin"
    status, payload, _ = call(admin, url + "/cloud/users", {"action": "update", "id": 2, "name": "alice-renamed"})
    assert status == 200
    assert next(item for item in json.loads(payload)["users"] if item["id"] == 2)["name"] == "alice-renamed"
    assert call(alice, url + "/cloud/status")[0] == 401
    replacement = browser()
    assert call(replacement, url + "/cloud/login", {"username": "alice-renamed", "password": "new-password"})[0] == 200
    assert call(admin, url + "/cloud/users", {"action": "update", "id": 1, "role": "user"})[0] == 409
    assert call(admin, url + "/cloud/users", {"action": "update", "id": 3, "password": ""})[0] == 400


def test_system_admin_is_protected_and_other_users_can_be_deleted(content_cloud):
    hub, url, clients = content_cloud
    admin = clients["admin"]
    users = json.loads(call(admin, url + "/cloud/users")[1])["users"]
    assert next(item for item in users if item["name"] == "admin")["system"] is True
    assert call(admin, url + "/cloud/users", {"action": "delete", "id": 1})[0] == 409
    assert call(admin, url + "/cloud/users", {"action": "update", "id": 1, "name": "root"})[0] == 409
    assert call(admin, url + "/cloud/users", {"name": "Admin", "password": "pass", "role": "admin"})[0] == 400
    assert call(admin, url + "/cloud/users", {"action": "delete", "id": 3})[0] == 200
    assert hub.db.execute("SELECT id FROM users WHERE id=?", (3,)).fetchone() is None
    assert call(clients["bob"], url + "/cloud/status")[0] == 401


def test_cloud_resources_and_large_documents_are_encrypted_and_persistent(content_cloud):
    hub, url, clients = content_cloud
    raw = b"synthetic-firmware-content"
    resource = {"fileType": 0, "name": "firmware.bin", "md5": hashlib.md5(raw).hexdigest(), "data": base64.b64encode(raw).decode()}
    assert call(clients["alice"], url + "/cloud/resources", resource)[0] == 200
    result = json.loads(call(clients["alice"], url + "/cloud/resources")[1])
    assert base64.b64decode(result["resources"][0]["data"]) == raw
    assert json.loads(call(clients["bob"], url + "/cloud/resources")[1])["resources"] == []
    assert raw not in next((hub.root / "resources/2").glob("*.bin")).read_bytes()
    with hub.cv:
        hub.content.put(2, "large-test", {"value": "x" * 600000})
        assert len(hub.db.execute("SELECT payload FROM cloud_documents WHERE owner=? AND name=?", (2, "large-test")).fetchone()["payload"]) < 1000
        assert hub.content.get(2, "large-test")["value"] == "x" * 600000
    assert call(clients["alice"], url + "/cloud/resources/delete", {"fileType": 0})[0] == 200
    assert json.loads(call(clients["alice"], url + "/cloud/resources")[1])["resources"] == []


def test_restart_keeps_account_and_configuration_and_missing_key_fails(tmp_path):
    hub = Hub(tmp_path)
    hub.add_user("alice", "synthetic-test-password")
    hub.content.put(1, "preferences", {"key": {"version": 1, "value": "saved"}})
    hub.db.close()
    restarted = Hub(tmp_path)
    assert restarted.user_for_session(restarted.login("alice", "synthetic-test-password")) == 1
    assert restarted.content.preferences(1)["preferences"] == {"key": "saved"}
    restarted.db.close()
    (tmp_path / "master.key").unlink()
    with pytest.raises(RuntimeError, match="密钥缺失"):
        Hub(tmp_path)


def test_failed_snapshot_persistence_never_queues_device_request(tmp_path, monkeypatch):
    import time
    hub = Hub(tmp_path)
    hub.add_user("alice", "synthetic-test-password")
    agent = hub.enroll(hub.pairing(1), "test-pc", VERSION)
    hub.online[agent["agentId"]] = ("a" * 32, time.time())
    def fail(*args): raise OSError("simulated storage failure")
    monkeypatch.setattr(hub.content, "put", fail)
    try:
        with pytest.raises(OSError): hub.dispatch(1, hub.status(1)["binding"], "POST", "/api/run", {})
        assert not hub.jobs
    finally: hub.db.close()


def test_public_profile_draft_persists_in_cloud_without_executor(content_cloud):
    hub, url, clients = content_cloud
    catalog = json.loads(call(clients["admin"], url + "/api/device-profiles")[1])
    template = catalog["templates"][0]
    draft = {"modelId": "CLOUD_DEMO", "displayName": "Cloud demo", "templateId": template["profileId"], "templateVersion": template["version"], "manufacturerId": 65000, "capabilityOverrides": {}}
    status, payload, _ = call(clients["admin"], url + "/api/device-profiles/drafts", {"draft": draft})
    assert status == 200, payload
    assert json.loads(payload)["profile"]["modelId"] == "CLOUD_DEMO"
    assert any(record["profileId"] == "CLOUD_DEMO" for record in hub.content.profiles()["profiles"])
    other = json.loads(call(clients["alice"], url + "/api/device-profiles")[1])
    assert any(record["modelId"] == "CLOUD_DEMO" for record in other["profiles"])


def test_executor_uses_cloud_profile_snapshot_without_device_io(tmp_path, monkeypatch):
    import windows_executor
    snapshot = json.loads((ROOT / "profiles/device_profiles.json").read_text(encoding="utf-8"))
    target = tmp_path / "profiles/device_profiles.json"
    def request(*args, **kwargs):
        assert json.loads(target.read_text(encoding="utf-8")) == snapshot
        return 200, {"ok": True}
    monkeypatch.setattr(windows_executor, "request_json", request)
    job = {"id": "a" * 32, "method": "GET", "path": "/api/presets", "body": {}, "cloudContext": {"profiles": snapshot}}
    assert windows_executor.execute_job(job, "http://127.0.0.1:1", "synthetic", tmp_path / "reports", target)["result"]["status"] == 200


def test_protocol_catalog_is_cloud_owned_and_admin_only(content_cloud):
    hub, url, clients = content_cloud
    admin, alice = clients["admin"], clients["alice"]
    initial = json.loads(call(alice, url + "/api/protocol-catalog")[1])
    assert {row["transport"] for row in initial["builtinChoices"]} == {"mqtt", "ble"}
    assert all(row["reference"]["kind"] == "builtin" for row in initial["builtinChoices"])
    assert initial["revision"] == 0
    assert [item["transport"] for item in initial["builtins"]] == ["mqtt", "ble"]
    body = {"revision": 0, "targetModelId": "001", "sourceReference": "manual:sample", "fields": {}, "fieldEvidence": {}}
    assert call(alice, url + "/api/protocol-catalog/import", body)[0] == 403
    status, payload, _ = call(admin, url + "/api/protocol-catalog/import", body)
    assert status == 200
    draft_id = json.loads(payload)["draftId"]
    assert hub.content.get(0, "protocol-catalog")["catalog"]["drafts"][0]["draftId"] == draft_id
    assert call(admin, url + "/api/protocol-catalog/import", body)[0] == 409
    assert call(admin, url + "/api/protocol-catalog/preview-document", {
        "sourceReference": "private.md", "documentText": "# 海外锁 MQTT 协议文档 V2.0.9",
    })[0] == 403
    assert json.loads(call(alice, url + "/api/protocol-catalog")[1])["revision"] == 1


def test_feature_definition_read_is_authenticated_but_save_remains_admin_only(content_cloud):
    hub, url, clients = content_cloud
    body = {"modelId": "002", "transport": "mqtt", "featureId": "configuration.sound",
            "source": {"kind": "builtin", "adapterId": "overseas-lock-mqtt"}}
    status, payload, _ = call(clients["alice"], url + "/api/protocol-catalog/feature-definition", body)
    assert status == 200
    definition = json.loads(payload)["definition"]
    assert definition["requestTopic"] == "access_device/v1/cmd/{uuid}"
    sound_variants = [item for item in definition["operationVariants"]
                      if isinstance(item.get("request"), dict) and
                      isinstance(item["request"].get("data"), dict) and
                      "sound" in item["request"]["data"].get("doorInfo", {})]
    assert {item["request"]["data"]["doorInfo"]["sound"] for item in sound_variants} == {0, 1}
    assert all(item["expectedResponse"]["code"] == "000000" for item in sound_variants)
    assert call(browser(), url + "/api/protocol-catalog/feature-definition", body)[0] == 401
    assert call(clients["alice"], url + "/api/protocol-catalog/save-feature-draft", {
        **body, "revision": 0, "definition": definition})[0] == 403
    assert hub.content.protocol_api("list", {})["revision"] == 0


def test_recycle_purge_is_admin_only_and_persisted(content_cloud):
    hub, url, clients = content_cloud
    endpoint = url + '/api/protocol-catalog'
    _, raw, _ = call(clients['admin'], endpoint+'/recycle', {'revision':0, 'confirmed':True,
        'kind':'case','modelId':'001','transport':'mqtt','itemId':'getConfig.sysInfo','label':'配置'})
    deleted = json.loads(raw)
    entry_id = deleted['catalog']['recycleBin'][0]['id']
    body = {'revision':deleted['revision'],'id':entry_id,'confirmed':True}
    assert call(clients['alice'], endpoint+'/purge', body)[0] == 403
    code, raw, _ = call(clients['admin'], endpoint+'/purge', body)
    purged = json.loads(raw)
    assert code == 200 and purged['catalog']['recycleBin'][0]['permanent']
    body['revision'] = purged['revision']
    assert call(clients['admin'], endpoint+'/restore', body)[0] != 200
    assert json.loads(call(clients['admin'], endpoint)[1])['catalog']['recycleBin'][0]['permanent']


@pytest.mark.parametrize('action', ['preview', 'drafts', '001/publish'])
@pytest.mark.parametrize('permanent', [False, True])
def test_profile_recycle_error_is_actionable_and_does_not_write(content_cloud, action, permanent):
    hub, url, clients = content_cloud
    document = hub.content.protocol_api('recycle', {'revision': 0, 'confirmed': True,
        'kind': 'model', 'modelId': '001', 'label': '001'})
    if permanent:
        document = hub.content.protocol_api('purge', {'revision': document['revision'], 'confirmed': True,
            'id': document['catalog']['recycleBin'][0]['id']})
    before = hub.content.profiles()
    code, raw, _ = call(clients['admin'], url + '/api/device-profiles/' + action, {'draft': {
        'modelId': '001', 'templateId': 'BLANK_PROFILE', 'templateVersion': '1', 'protocolTypes': ['mqtt']}})
    assert code == 400
    error = json.loads(raw)['error']
    assert ('彻底删除' if permanent else '回收站，请先恢复') in error
    assert error != '请求格式无效'
    assert hub.content.profiles() == before


def test_profile_validation_errors_keep_the_reason_but_unknown_errors_stay_redacted(content_cloud, monkeypatch):
    hub, url, clients = content_cloud
    endpoint = url + '/api/device-profiles/preview'
    code, raw, _ = call(clients['admin'], endpoint, {'draft': {'modelId': 'NEW',
        'templateId': 'BLANK_PROFILE', 'templateVersion': '1', 'protocolTypes': []}})
    assert code == 400 and json.loads(raw)['error'] == '至少选择一个协议类型'
    def invalid(*args):
        raise ValueError('synthetic-private-internal-detail')
    monkeypatch.setattr(hub.content, 'profile_api', invalid)
    code, raw, _ = call(clients['admin'], endpoint, {})
    assert code == 400 and json.loads(raw)['error'] == '请求格式无效'


@pytest.mark.parametrize('action', ['reset-model', 'delete-protocol', 'clear-protocols'])
def test_protocol_destructive_actions_require_admin_confirmation_and_current_revision(content_cloud, action):
    hub, url, clients = content_cloud
    endpoint = url + '/api/protocol-catalog/' + action
    body = {'revision': 0, 'modelId': '001', 'transport': 'mqtt'}
    assert call(clients['alice'], endpoint, body)[0] == 403
    assert call(clients['admin'], endpoint, body)[0] == 400
    assert call(clients['admin'], endpoint, {**body, 'revision': -1, 'confirmed': True})[0] == 409
    assert hub.content.protocol_api('list', {})['revision'] == 0

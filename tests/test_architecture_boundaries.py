from pathlib import Path

from mqtt_visual_runner import static_content_type


ROOT = Path(__file__).resolve().parents[1]


def test_runner_remains_an_orchestration_entrypoint():
    runner = (ROOT / "mqtt_visual_runner.py").read_text(encoding="utf-8")

    assert "class BleConnectionSession" not in runner
    assert "def save_report" not in runner
    assert "COMMAND_PRESETS:" not in runner
    assert "from automation.ble_runtime import" in runner
    assert "from automation.cases import" in runner
    assert "from automation.reporting import" in runner
    assert len(runner.splitlines()) < 700


def test_frontend_loads_pure_rule_modules():
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")

    assert 'from "./domain.mjs"' in app
    assert 'from "./crypto.mjs"' in app
    assert 'from "./ble-domain.mjs"' in app
    assert 'from "./ble-workflows.mjs"' in app
    assert 'from "./persistence.mjs"' in app
    assert 'from "./case-dependencies.mjs"' in app
    assert 'from "./mqtt-case-catalog.mjs"' in app
    assert 'from "./automation-judgement.mjs"' in app
    assert 'from "./ble-plain-format.mjs"' in app
    assert '<script type="module" src="/app.js"></script>' in index
    assert '<script type="module" src="/performance.mjs"></script>' in index
    assert "function firmwareVersionFromUrl" not in app
    assert "function md5Bytes" not in app
    assert "function buildBlePreparationRequests" not in app
    assert "function buildBleVerificationRequests" not in app
    assert "function buildBleRestorationRequests" not in app
    assert "function readMqttCaseCatalog" not in app
    assert "function resolveCaseExecutionPlan" not in app
    assert (ROOT / "web" / "ble-plain-format.mjs").is_file()
    assert (ROOT / "automation" / "advanced_runtime.py").is_file()


def test_large_runtime_files_keep_extracted_boundaries():
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    physical_runtime = (ROOT / "automation" / "physical_runtime.py").read_text(encoding="utf-8")

    assert len(app.splitlines()) < 5850
    assert len(physical_runtime.splitlines()) < 2300
    assert "class RobotHttpClient" not in physical_runtime


def test_advanced_automation_uses_existing_protocol_pages():
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert 'id="advancedTab"' not in index
    assert 'id="advancedWorkspace"' not in index
    assert "/api/advanced/run-case" in app
    assert not (ROOT / "web" / "advanced-automation.mjs").exists()
    assert len(app.splitlines()) < 5850


def test_consistency_page_reuses_protocol_automation_layout():
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    styles = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
    assert 'class="performance-form-grid consistency-form-grid"' in index
    assert 'class="consistency-layout"' in index
    assert 'id="consistencyCaseList" class="case-list"' in index
    assert 'id="consistencyResults" class="result-list"' in index
    assert 'id="consistencyLog" class="event-log"' in index
    assert "grid-template-columns: minmax(300px, .9fr) minmax(0, 2fr)" in styles
    assert 'id="consistencyOpenTimeoutSeconds"' in index
    assert index.count('data-shared-ble-connection') == 3
    assert 'src="/shared-ble-connection.mjs"' in index
    shared_ble = (ROOT / "web" / "shared-ble-connection.mjs").read_text(encoding="utf-8")
    shared_parameters = (ROOT / "web" / "shared-connection-parameters.mjs").read_text(encoding="utf-8")
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert 'scanSn: values.keyword' in shared_ble
    assert 'matchedDevice: status.matchedDevice || null, profile: status.profile || null' in shared_ble
    assert 'window.addEventListener("ble-automation-connection-change"' not in shared_ble
    assert 'window.addEventListener("shared-ble-connection-sync-request"' in shared_ble
    assert 'window.addEventListener("shared-ble-connection-change", syncSharedBleConnection)' in app
    assert 'readMqttConnection("protocol")' in app
    assert 'readMqttConnection("consistency")' in (ROOT / "web" / "consistency.mjs").read_text(encoding="utf-8")
    assert 'readMqttConnection("mqtt-blocking")' in (ROOT / "web" / "performance.mjs").read_text(encoding="utf-8")
    assert 'BLE_FIELD_SELECTORS' in shared_parameters

    mqtt_grid_start = index.index('aria-label="MQTT 连接参数"')
    mqtt_grid_end = index.index('</div>', mqtt_grid_start)
    assert 'consistencyOpenTimeoutSeconds' not in index[mqtt_grid_start:mqtt_grid_end]
    assert index.index('id="consistencyOpenTimeoutSeconds"') > mqtt_grid_end

    for field_ids in (
        ("host", "port", "username", "password", "uuid", "mqttDeviceProfile", "timeout"),
        ("consistencyBroker", "consistencyBrokerPort", "consistencyUsername", "consistencyPassword", "consistencyUuid", "consistencyDeviceProfile", "consistencyTimeout"),
        ("wifiBlockingBroker", "wifiBlockingBrokerPort", "wifiBlockingUsername", "wifiBlockingPassword", "wifiBlockingUuid"),
        ("wifiMqttBroker", "wifiMqttBrokerPort", "wifiMqttUsername", "wifiMqttPassword", "wifiMqttUuid"),
        ("wifiStabilityBroker", "wifiStabilityBrokerPort", "wifiStabilityUsername", "wifiStabilityPassword", "wifiStabilityUuid"),
    ):
        positions = [index.index(f'id="{field_id}"') for field_id in field_ids]
        assert positions == sorted(positions)
    assert index.index('id="timeout"') < index.index('id="mqttPermissionCapacity"')
    assert '密码目标容量（0=本次跳过，允许实际容量更大）<input id="mqttPermissionCapacity" type="number" min="0" max="500" value="300"' in index
    assert "fields.mqttPermissionCapacity," not in app[app.index("function persistentPageFields()"):app.index("async function loadServerConfiguration()")]


def test_device_profile_is_the_only_runtime_capability_source():
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")

    assert "supportsType2" not in app
    assert "004_FP 设备不支持" not in app
    assert "bleCaseSupportedForDevice" not in app
    assert "caseId: baseRequest.caseId" in app
    assert "modelId: baseRequest.modelId" in app
    assert "profileEvidence: result.profileEvidence" in app
    assert (ROOT / "automation" / "robot_client.py").is_file()
    assert (ROOT / "automation" / "case_templates.py").is_file()
    assert len((ROOT / "automation" / "cases.py").read_text(encoding="utf-8").splitlines()) < 100
    assert (ROOT / "automation" / "case_definitions.py").is_file()


def test_javascript_modules_have_browser_compatible_mime_types():
    assert static_content_type(Path("app.js")) == "text/javascript; charset=utf-8"
    assert static_content_type(Path("domain.mjs")) == "text/javascript; charset=utf-8"
    assert static_content_type(Path("ble-domain.mjs")) == "text/javascript; charset=utf-8"
    assert static_content_type(Path("ble-workflows.mjs")) == "text/javascript; charset=utf-8"
    assert static_content_type(Path("persistence.mjs")) == "text/javascript; charset=utf-8"
    assert static_content_type(Path("case-dependencies.mjs")) == "text/javascript; charset=utf-8"
    assert static_content_type(Path("mqtt-case-catalog.mjs")) == "text/javascript; charset=utf-8"
    assert static_content_type(Path("performance.mjs")) == "text/javascript; charset=utf-8"
    assert static_content_type(Path("shared-connection-parameters.mjs")) == "text/javascript; charset=utf-8"

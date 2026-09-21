from pathlib import Path


WEB_ROOT = Path(__file__).resolve().parents[1] / "web"
APP_JS = (WEB_ROOT / "app.js").read_text(encoding="utf-8")
PERSISTENCE_JS = (WEB_ROOT / "persistence.mjs").read_text(encoding="utf-8")


def test_page_configuration_survives_refresh():
    assert (
        'const PAGE_CONFIG_STORAGE_KEY = scopedStorageKey("protocolAutomationPageConfigV1")'
        in PERSISTENCE_JS
    )
    for field in {
        "fields.uuid",
        "fields.firmwareReconnectTimeout",
        "fields.firmwareType0Url",
        "fields.firmwareType0Md5",
        "fields.firmwareType1Url",
        "fields.firmwareType1Md5",
        "fields.firmwareType2Url",
        "fields.firmwareType2Md5",
        "fields.wifiSsid",
        "fields.wifiPassword",
        "fields.bleMqttHost",
        "fields.bleMqttPort",
        "fields.bleMqttUsername",
        "fields.bleMqttPassword",
        "fields.bleMqttQos",
        "fields.bleMqttKeepAlive",
        "fields.bleMqttTls",
    }:
        assert field in APP_JS

    assert "(window.SMARTLOCK_STORAGE || window.localStorage).setItem(pageConfigStorageKey()" in PERSISTENCE_JS
    assert "(window.SMARTLOCK_STORAGE || window.localStorage).getItem(pageConfigStorageKey())" in PERSISTENCE_JS
    assert "setPageConfigScope" in PERSISTENCE_JS
    assert APP_JS.index("restorePersistentFields(persistentPageFields());") < APP_JS.index(
        "await Promise.all([deviceProfileManager.load(), loadCases()]);"
    )


def test_ble_resource_file_content_survives_refresh():
    assert (
        "window.indexedDB.open(BLE_RESOURCE_DB_NAME, BLE_RESOURCE_DB_VERSION)"
        in PERSISTENCE_JS
    )
    assert (
        'database.createObjectStore(BLE_RESOURCE_STORE_NAME, { keyPath: "fileType" })'
        in PERSISTENCE_JS
    )
    assert "bytes: resource.bytes" in PERSISTENCE_JS
    assert "expectedVersion: resource.expectedVersion" in PERSISTENCE_JS
    assert "await saveBleResourceRecord(state.bleResources[fileType])" in APP_JS
    assert "if (!file) return;" in APP_JS
    assert "const resourceRestore = restoreBleResources().then" in APP_JS
    assert APP_JS.index("const resourceRestore = restoreBleResources().then") < APP_JS.index(
        "await Promise.all([deviceProfileManager.load(), loadCases()]);"
    )

import json
from pathlib import Path

import pytest

from automation import configuration
from automation.connection_parameters import (
    DEFAULT_BLE_AUTH_KEY,
    normalize_ble_connection,
    normalize_mqtt_connection,
)
import mqtt_protocol
from mqtt_visual_runner import parse_args


ROOT = Path(__file__).resolve().parents[1]


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def test_default_configuration_is_valid_and_maps_to_page_fields():
    loaded = configuration.load_configuration(environment="", override_path="")
    browser = configuration.browser_configuration(loaded)

    assert loaded["environment"] == "default"
    assert browser["fields"]["host"] == "127.0.0.1"
    assert browser["fields"]["port"] == 1883
    assert "robotBaseUrl" not in browser["fields"]
    assert browser["runtime"] == {
        "mqttKeepalive": 30,
        "mqttSessionReadyTimeout": 10,
        "bleScanTimeout": 8,
    }
    assert browser["fields"]["bleAuthKey"] == DEFAULT_BLE_AUTH_KEY
    assert [item["key"] for item in browser["parameterSchema"]["mqtt"]] == [
        "host", "port", "username", "password", "uuid", "modelId", "timeout",
    ]
    assert [item["key"] for item in browser["parameterSchema"]["ble"]] == [
        "keyword", "address", "authKey", "timeout",
    ]


def test_connection_parameter_normalizers_share_defaults_and_validation():
    mqtt = normalize_mqtt_connection({"host": " broker.local ", "port": "1884", "uuid": " lock-1 ", "password": " pass word "})
    ble = normalize_ble_connection({"snSearch": " LOCK001 ", "authKey": " secret "})

    assert mqtt["host"] == "broker.local"
    assert mqtt["port"] == 1884
    assert mqtt["uuid"] == "lock-1"
    assert mqtt["password"] == " pass word "
    assert ble["scanSn"] == "LOCK001"
    assert ble["authKey"] == "secret"
    assert ble["timeout"] == 8
    assert ble["scanTimeout"] == 8

    with pytest.raises(mqtt_protocol.ProtocolError, match="MQTT 连接参数必须是对象"):
        normalize_mqtt_connection([])
    with pytest.raises(mqtt_protocol.ProtocolError, match="MQTT 端口"):
        normalize_mqtt_connection({"port": []})
    with pytest.raises(mqtt_protocol.ProtocolError, match="设备 SN/名称"):
        normalize_ble_connection({})
    assert normalize_ble_connection({"snSearch": "LOCK001", "authKey": ""})["authKey"] == DEFAULT_BLE_AUTH_KEY


def test_environment_and_local_configuration_merge_in_priority_order(tmp_path, monkeypatch):
    config_root = tmp_path / "config"
    default_path = config_root / "default.json"
    local_path = config_root / "local.json"
    base = configuration.read_json_object(configuration.DEFAULT_CONFIG_PATH, required=True)
    write_json(default_path, base)
    write_json(config_root / "environments" / "lab.json", {
        "mqtt": {"host": "10.0.0.10", "timeout": 20},
        "robot": {"eventTimeout": 40},
    })
    write_json(local_path, {
        "mqtt": {"host": "10.0.0.20", "password": "local-secret"},
        "ble": {"network": {"wifiSsid": "Lab-WiFi"}},
    })
    monkeypatch.setattr(configuration, "CONFIG_ROOT", config_root)
    monkeypatch.setattr(configuration, "DEFAULT_CONFIG_PATH", default_path)
    monkeypatch.setattr(configuration, "LOCAL_CONFIG_PATH", local_path)

    loaded = configuration.load_configuration(environment="lab")
    values = loaded["values"]

    assert values["mqtt"]["host"] == "10.0.0.20"
    assert values["mqtt"]["timeout"] == 20
    assert values["mqtt"]["password"] == "local-secret"
    assert values["robot"]["eventTimeout"] == 40
    assert values["ble"]["network"]["wifiSsid"] == "Lab-WiFi"
    assert len(loaded["sources"]) == 3


def test_invalid_environment_name_and_port_are_rejected(tmp_path):
    with pytest.raises(configuration.ConfigurationError, match="环境名"):
        configuration.environment_config_path("../secret")

    invalid = configuration.read_json_object(configuration.DEFAULT_CONFIG_PATH, required=True)
    invalid["mqtt"]["port"] = 70000
    invalid_path = tmp_path / "invalid.json"
    write_json(invalid_path, invalid)
    with pytest.raises(configuration.ConfigurationError, match="mqtt.port"):
        configuration.load_configuration(environment="", override_path=invalid_path)


def test_runner_cli_uses_configured_server_defaults(tmp_path):
    configured = configuration.read_json_object(configuration.DEFAULT_CONFIG_PATH, required=True)
    configured["server"] = {"host": "127.0.0.2", "port": 9876}
    config_path = tmp_path / "runner.json"
    write_json(config_path, configured)

    args = parse_args(["--config", str(config_path)])

    assert args.host == "127.0.0.2"
    assert args.port == 9876
    assert args.loaded_configuration["values"]["mqtt"]["port"] == 1883


def test_frontend_loads_server_config_before_browser_saved_values():
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    persistence = (ROOT / "web" / "persistence.mjs").read_text(encoding="utf-8")

    assert 'await loadServerConfiguration();' in app
    assert app.index("await loadServerConfiguration();") < app.index(
        "restorePersistentFields(persistentPageFields());"
    )
    assert 'fetch("/api/config")' in app
    assert 'runtimeNumber("bleScanTimeout", 8)' in app
    assert 'runtimeNumber("mqttKeepalive", 30)' in app
    assert 'setPageConfigScope(data.environment || "default")' in app
    assert "function pageConfigStorageKey()" in persistence
    assert "`${PAGE_CONFIG_STORAGE_KEY}:${pageConfigScope}`" in persistence


def test_sensitive_local_configuration_is_ignored_by_git():
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    example = json.loads((ROOT / "config" / "local.example.json").read_text(encoding="utf-8"))

    assert "config/local.json" in gitignore
    assert "config/environments/*.json" in gitignore
    assert example["mqtt"]["password"]

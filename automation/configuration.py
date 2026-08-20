from __future__ import annotations

import copy
import json
import os
import re
from pathlib import Path
from typing import Any

from automation.connection_parameters import connection_parameter_schema
from automation.runtime_paths import data_path, resource_path, seed_data_file


CONFIG_ROOT = data_path("config")
DEFAULT_CONFIG_PATH = seed_data_file("config", "default.json")
LOCAL_CONFIG_PATH = CONFIG_ROOT / "local.json"
ENVIRONMENT_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")


class ConfigurationError(ValueError):
    pass


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def read_json_object(path: Path, *, required: bool = False) -> dict[str, Any]:
    if not path.is_file():
        if required:
            raise ConfigurationError(f"配置文件不存在：{path}")
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigurationError(f"配置文件 JSON 格式错误：{path}（{exc.msg}）") from exc
    if not isinstance(value, dict):
        raise ConfigurationError(f"配置文件根节点必须是对象：{path}")
    return value


def environment_config_path(environment: str) -> Path | None:
    name = str(environment or "").strip()
    if not name:
        return None
    if not ENVIRONMENT_NAME_PATTERN.fullmatch(name):
        raise ConfigurationError("配置环境名只允许字母、数字、下划线和短横线")
    return CONFIG_ROOT / "environments" / f"{name}.json"


def load_configuration(
    *,
    environment: str | None = None,
    override_path: str | Path | None = None,
) -> dict[str, Any]:
    selected_environment = str(
        environment if environment is not None else os.getenv("AUTOMATION_ENV", "")
    ).strip()
    explicit_override = override_path is not None
    selected_override = override_path if explicit_override else os.getenv("AUTOMATION_CONFIG", "")

    config = read_json_object(DEFAULT_CONFIG_PATH, required=True)
    sources = [str(DEFAULT_CONFIG_PATH)]

    environment_path = environment_config_path(selected_environment)
    if environment_path is not None:
        config = deep_merge(config, read_json_object(environment_path, required=True))
        sources.append(str(environment_path))

    local_path = Path(selected_override).expanduser() if selected_override else (None if explicit_override else LOCAL_CONFIG_PATH)
    if local_path is not None and local_path.is_file():
        config = deep_merge(config, read_json_object(local_path, required=True))
        sources.append(str(local_path.resolve()))
    elif selected_override:
        raise ConfigurationError(f"配置文件不存在：{local_path}")

    validate_configuration(config)
    return {
        "environment": selected_environment or "default",
        "sources": sources,
        "values": config,
    }


def validate_configuration(config: dict[str, Any]) -> None:
    for section in ("server", "mqtt", "ble", "robot", "firmware"):
        if not isinstance(config.get(section), dict):
            raise ConfigurationError(f"配置项 {section} 必须是对象")

    _validate_port(config["server"].get("port"), "server.port")
    _validate_port(config["mqtt"].get("port"), "mqtt.port")
    _validate_port(config["ble"].get("mqtt", {}).get("port"), "ble.mqtt.port")

    for path, value in (
        ("mqtt.timeout", config["mqtt"].get("timeout")),
        ("mqtt.keepalive", config["mqtt"].get("keepalive")),
        ("ble.timeout", config["ble"].get("timeout")),
        ("ble.scanTimeout", config["ble"].get("scanTimeout")),
        ("robot.eventTimeout", config["robot"].get("eventTimeout")),
        ("robot.stepTimeout", config["robot"].get("stepTimeout")),
        ("robot.workflowTimeout", config["robot"].get("workflowTimeout")),
        ("firmware.reconnectTimeout", config["firmware"].get("reconnectTimeout")),
    ):
        if not isinstance(value, (int, float)) or value <= 0:
            raise ConfigurationError(f"配置项 {path} 必须是大于 0 的数字")


def _validate_port(value: Any, path: str) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 65535:
        raise ConfigurationError(f"配置项 {path} 必须是 1~65535 的整数")


def browser_configuration(loaded: dict[str, Any]) -> dict[str, Any]:
    config = loaded["values"]
    mqtt = config["mqtt"]
    ble = config["ble"]
    ble_network = ble["network"]
    ble_mqtt = ble["mqtt"]
    robot = config["robot"]
    firmware = config["firmware"]
    fields = {
        "host": mqtt.get("host", ""),
        "port": mqtt.get("port", 1883),
        "username": mqtt.get("username", ""),
        "password": mqtt.get("password", ""),
        "uuid": mqtt.get("uuid", ""),
        "timeout": mqtt.get("timeout", 15),
        "firmwareReconnectTimeout": firmware.get("reconnectTimeout", 300),
        "firmwareType0Url": firmware.get("type0", {}).get("url", ""),
        "firmwareType0Md5": firmware.get("type0", {}).get("md5", ""),
        "firmwareType1Url": firmware.get("type1", {}).get("url", ""),
        "firmwareType1Md5": firmware.get("type1", {}).get("md5", ""),
        "firmwareType2Url": firmware.get("type2", {}).get("url", ""),
        "firmwareType2Md5": firmware.get("type2", {}).get("md5", ""),
        "wifiSsid": ble_network.get("wifiSsid", ""),
        "wifiPassword": ble_network.get("wifiPassword", ""),
        "bleMqttHost": ble_mqtt.get("host", ""),
        "bleMqttPort": ble_mqtt.get("port", 1883),
        "bleMqttUsername": ble_mqtt.get("username", ""),
        "bleMqttPassword": ble_mqtt.get("password", ""),
        "bleMqttQos": ble_mqtt.get("qos", 0),
        "bleMqttKeepAlive": ble_mqtt.get("keepAlive", 60),
        "bleMqttTls": ble_mqtt.get("tls", 0),
        "bleSearchSn": ble.get("searchSn", ""),
        "bleAuthKey": ble.get("authKey", ""),
        "bleTimeout": ble.get("timeout", 5),
        "robotBaseUrl": robot.get("baseUrl", ""),
        "robotOpenWorkflow": robot.get("openWorkflow", ""),
        "robotCloseWorkflow": robot.get("closeWorkflow", ""),
        "robotEventTimeout": robot.get("eventTimeout", 30),
        "robotStepTimeout": robot.get("stepTimeout", 45),
        "robotWorkflowTimeout": robot.get("workflowTimeout", 180),
    }
    return {
        "environment": loaded["environment"],
        "fields": fields,
        "parameterSchema": connection_parameter_schema(),
        "runtime": {
            "mqttKeepalive": mqtt.get("keepalive", 30),
            "mqttSessionReadyTimeout": mqtt.get("sessionReadyTimeout", 10),
            "bleScanTimeout": ble.get("scanTimeout", 8),
        },
    }

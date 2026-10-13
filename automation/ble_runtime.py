from __future__ import annotations

import queue
import threading
import time
from hashlib import md5
from typing import Any, Callable

import ble_protocol
import mqtt_protocol as protocol
from automation.connection_parameters import normalize_ble_connection
from automation.ble_case_data import materialize_ble_test_passwords
from automation.cases import BLE_PRESETS, BLE_RESOURCE_FILE_TYPES, SUPPORTED_BLE_CASE_IDS, ble_case_ids_for_model
from automation.ble_profiles import BLE_MANUFACTURER_MODELS, ble_firmware_target, normalize_ble_device_id
from automation.device_profiles import ProfileError, load_device_profile_catalog
from automation.custom_case_catalog import matching_custom_case


BLE_SESSIONS: dict[str, "BleConnectionSession"] = {}
BLE_SESSIONS_LOCK = threading.Lock()
BLE_SCAN_CACHE: dict[str, Any] = {}
BLE_SCAN_SUMMARIES: dict[str, dict[str, Any]] = {}
BLE_SCAN_CACHE_LOCK = threading.Lock()
DEFAULT_BLE_SCAN_TIMEOUT = 8.0
DEFAULT_BLE_SUBDEVICE_RECOVERY_DELAY = 5.0


def ble_connect_wait_timeout(command_timeout: float) -> float:
    return max(float(command_timeout) * 3 + 5, 20)


def custom_ble_preset_for_request(case_id: str, request: dict[str, Any]) -> dict[str, Any] | None:
    raw = request.get("customBlePreset")
    if not str(case_id or "").startswith("custom.ble.") or not isinstance(raw, dict):
        return None
    requested_model = str(request.get("modelId") or "").strip()
    cloud_catalog = request.get("_cloudCustomCaseCatalog") if request.get("_trustedCloudCatalog") is True else None
    if isinstance(cloud_catalog, dict):
        saved = next((item for item in cloud_catalog.get("cases", [])
                      if item.get("id") == case_id and item.get("modelId") == requested_model
                      and requested_model and case_id not in (cloud_catalog.get("hiddenCaseIds") or [])), None)
    else:
        saved = matching_custom_case("ble", case_id, requested_model) if requested_model else None
    if saved is None:
        return None
    command_value = raw.get("command")
    if command_value is None:
        raise ble_protocol.ProtocolError("BLE 自定义命令字必须是 00~FF HEX")
    try:
        command_raw = str(command_value).strip().lower().removeprefix("0x")
        command = int(command_raw, 16) if isinstance(command_value, str) else int(command_value)
    except (TypeError, ValueError) as exc:
        raise ble_protocol.ProtocolError("BLE 自定义命令字必须是 00~FF HEX") from exc
    if not 0 <= command <= 0xFF:
        raise ble_protocol.ProtocolError("BLE 自定义命令字必须是 00~FF HEX")
    data_hex = normalize_hex_string(str(raw.get("dataHex") or ""))
    expected_data_hex = normalize_hex_string(str(raw.get("expectedDataHex") or ""))
    try:
        bytes.fromhex(data_hex)
        bytes.fromhex(expected_data_hex)
    except ValueError as exc:
        raise ble_protocol.ProtocolError("BLE 自定义 dataHex 和预期回复 dataHex 必须是偶数位 HEX") from exc
    expected_status = str(raw.get("expectedStatus") or "0x00").strip()
    try:
        status = int(expected_status.lower().removeprefix("0x"), 16)
    except ValueError as exc:
        raise ble_protocol.ProtocolError("BLE 自定义预期 status 必须是 00~FF HEX") from exc
    if not 0 <= status <= 0xFF:
        raise ble_protocol.ProtocolError("BLE 自定义预期 status 必须是 00~FF HEX")
    # Authorize only saved requests/steps; capability claims come from the catalog.
    steps = saved.get("workflowSteps", []) if saved["caseType"] == "workflow" else [saved]
    if not any(
        command == step["command"]
        and data_hex == step["dataHex"]
        and f"0x{status:02X}" == step["expectedStatus"]
        and expected_data_hex == step["expectedDataHex"]
        for step in steps
    ):
        raise ble_protocol.ProtocolError("BLE 请求与已保存的自定义用例不一致，请刷新用例目录")
    capabilities = saved.get("requiredCapabilities") or []
    return {
        "command": command,
        "dataHex": data_hex,
        "expectedStatus": f"0x{status:02X}",
        "expectedDataHex": expected_data_hex,
        "requiredCapabilities": list(dict.fromkeys(capabilities)),
        "customCommand": True,
        "modelId": saved["modelId"],
    }


def ble_request_case_ids(request: dict[str, Any]) -> frozenset[str]:
    with BLE_SESSIONS_LOCK:
        session = BLE_SESSIONS.get(request.get("sessionId"))
    if session is not None:
        try:
            resolution = load_device_profile_catalog(strict=True).resolve_manufacturer(
                getattr(session, "manufacturer_id", None)
            )
            model_id = resolution.profile.model_id if resolution.profile else ""
        except ProfileError:
            model_id = ""
    else:
        # Offline frame previews may select a model; execution still requires
        # the actual session manufacturer and capability checks below.
        model_id = str(request.get("modelId") or "")
    return ble_case_ids_for_model(model_id)


def ble_preset_for_request(case_id: str, request: dict[str, Any]) -> dict[str, Any] | None:
    if case_id not in ble_request_case_ids(request):
        return custom_ble_preset_for_request(case_id, request)
    preset = BLE_PRESETS.get(case_id)
    if not preset:
        return None
    preset = dict(preset)
    if case_id == "config.openTimeout20s" and request.get("openTimeoutSeconds") is not None:
        seconds = int(request["openTimeoutSeconds"])
        if not 1 <= seconds <= 65535:
            raise ble_protocol.ProtocolError("开门超时时间必须为 1~65535 秒")
        preset["tlv"] = [{"tag": 0x15, "valueHex": seconds.to_bytes(2, "little").hex().upper()}]
    if case_id == "config.setTime" and request.get("systemTime") is not None:
        stamp = request["systemTime"]
        if not isinstance(stamp, int) or isinstance(stamp, bool) or not 0 <= stamp < 2**40:
            raise ble_protocol.ProtocolError("系统时间必须是有效整数时间戳")
        preset["tlv"] = [{"tag": 0x06, "valueHex": stamp.to_bytes(5, "little").hex().upper()}]
    if "permissionCode" in request and case_id in {"whitelist.addPassword", "whitelist.deletePassword", "whitelist.queryPassword", "whitelist.queryPrimaryAnyType"} | {f"whitelist.addPassword.{kind}" for kind in ("effectiveTime", "count", "period", "period2", "period3", "week", "combined")}:
        from automation.ble_case_data import ble_query_credential
        from automation.consistency_protocol import permission_ble_data
        code = str(request["permissionCode"])
        if len(code) != 6 or not code.isascii() or not code.isdigit():
            raise ble_protocol.ProtocolError("权限测试密码必须是 6 位数字")
        if case_id.startswith("whitelist.addPassword"):
            data = request.get("permissionData") or {"code": code, "type": 0, "repeat": 0}
            if data.get("code") != code:
                raise ble_protocol.ProtocolError("权限数据与测试密码不一致")
            variant = case_id.removeprefix("whitelist.addPassword").lstrip(".")
            expected_repeat = {"": 0, "effectiveTime": 0, "count": 16, "period": 2, "period2": 4, "period3": 8, "week": 1, "combined": 31}[variant]
            if data.get("repeat") != expected_repeat or (bool(data.get("beginTime") or data.get("endTime")) != (variant in {"effectiveTime", "combined"})):
                raise ble_protocol.ProtocolError("权限规则与所选用例类型不一致")
            preset["dataHex"] = permission_ble_data(data)
        elif case_id == "whitelist.deletePassword":
            preset["dataHex"] = "0006" + code.encode("ascii").hex().upper()
        else:
            preset["dataHex"] = ble_query_credential(code, 0xFF if case_id == "whitelist.queryPrimaryAnyType" else 0)
    preset = materialize_ble_test_passwords(preset, request)
    if case_id == "config.setBleAdvertise":
        minimum = request.get("bleAdvertiseMin", 1000)
        maximum = request.get("bleAdvertiseMax", 2000)
        if not isinstance(minimum, int) or isinstance(minimum, bool) or not isinstance(maximum, int) or isinstance(maximum, bool):
            raise ble_protocol.ProtocolError("广播间隔必须为整数")
        if not 1 <= minimum <= 65535 or not 1 <= maximum <= 65535 or minimum > maximum:
            raise ble_protocol.ProtocolError("广播间隔必须为 1~65535，且最小值不能大于最大值")
        preset["tlv"] = [{"tag": 0x08, "valueHex": minimum.to_bytes(2, "little").hex().upper() + maximum.to_bytes(2, "little").hex().upper()}]
    if case_id == "net.configWifiMqtt":
        preset["tlv"] = build_ble_net_mqtt_tlv(request.get("netMqtt") or {})
    if preset.get("requiresDeviceSn"):
        device_sn = str(request.get("uuid") or "").strip()
        if case_id in {"bind.bindApp", "bind.unbindApp", "appBinding.bind", "appBinding.unbind"}:
            with BLE_SESSIONS_LOCK:
                session = BLE_SESSIONS.get(request.get("sessionId"))
            matched = getattr(session, "connection_metadata", {}).get("matchedDevice", {})
            device_sn = str(matched.get("sn") or device_sn).strip()
        sn_error = "绑定/解绑要求当前设备 SN 为 6 位 ASCII 字符" if case_id.startswith(("bind.", "appBinding.")) else "设备重启/重置要求设备 UUID/SN 为 6 位 ASCII 字符"
        try:
            device_sn_bytes = device_sn.encode("ascii")
        except UnicodeEncodeError as exc:
            raise ble_protocol.ProtocolError(sn_error) from exc
        if len(device_sn_bytes) != 6:
            raise ble_protocol.ProtocolError(sn_error)
        preset["tlv"] = [
            *list(preset.get("tlv") or []),
            {"tag": 0x02, "valueHex": device_sn_bytes.hex().upper()},
        ]
    if case_id == "bind.bindApp":
        target_sn = str(request.get("bleBindingTargetSn") or "").strip().upper()
        if len(target_sn) != 6 or any(char not in "0123456789ABCDEF" for char in target_sn):
            raise ble_protocol.ProtocolError("绑定目标 SN 必须为 6 位十六进制字符，保留前导零")
        target_data = target_sn.encode("ascii") + bytes.fromhex("D85F77" + target_sn)
        preset["tlv"].append({"tag": 0x03, "valueHex": target_data.hex().upper()})
    if preset.get("resourceFlow"):
        return preset
    from automation.feature_execution import prepare_ble_preset
    from automation.protocol_catalog_service import local_api
    document = request.get("_serverFeatureDocument")
    if document is None:
        document = request.get("_cloudProtocolCatalog") if request.get("_trustedCloudCatalog") else None
    if document is None:
        document = local_api("list")
    with BLE_SESSIONS_LOCK:
        session = BLE_SESSIONS.get(request.get("sessionId"))
    model_id = str(request.get("modelId") or "")
    if session is not None:
        resolution = load_device_profile_catalog(strict=True).resolve_manufacturer(getattr(session, "manufacturer_id", None))
        model_id = resolution.profile.model_id if resolution.profile else ""
    return prepare_ble_preset(preset, request, document, model_id)


def build_ble_net_mqtt_tlv(config: dict[str, Any]) -> list[dict[str, Any]]:
    ssid = str(config.get("wifiSsid") or "").strip()
    mqtt_host = str(config.get("mqttHost") or "").strip()
    if not ssid:
        raise ble_protocol.ProtocolError("配置 WiFi/MQTT 前请填写 WiFi SSID")
    if not mqtt_host:
        raise ble_protocol.ProtocolError("配置 WiFi/MQTT 前请填写 MQTT 地址")
    port = max(1, min(65535, int(config.get("mqttPort") or 1883)))
    keep_alive = max(1, min(65535, int(config.get("keepAlive") or 60)))
    return [
        {"tag": 0x01, "value": 0x00},
        {"tag": 0x02, "value": ssid},
        {"tag": 0x03, "value": str(config.get("wifiPassword") or "")},
        {"tag": 0x04, "value": 0x00},
        {"tag": 0x05, "value": mqtt_host},
        {"tag": 0x06, "valueHex": port.to_bytes(2, "little").hex().upper()},
        {"tag": 0x08, "value": str(config.get("mqttUsername") or "")},
        {"tag": 0x09, "value": str(config.get("mqttPassword") or "")},
        {"tag": 0x0A, "value": int(config.get("qos") or 0)},
        {"tag": 0x0B, "valueHex": keep_alive.to_bytes(2, "little").hex().upper()},
        {"tag": 0x0C, "value": int(config.get("tls") or 0)},
    ]


def ble_resource_wire_file_type(file_type: int) -> int:
    logical_type = int(file_type)
    return {0: 0x01, 1: 0x00}.get(logical_type, logical_type)


def build_ble_resource_tlv(preset: dict[str, Any], resource: dict[str, Any]) -> list[dict[str, Any]]:
    file_type = int(resource["fileType"]) if "fileType" in resource else 0
    if file_type not in BLE_RESOURCE_FILE_TYPES:
        raise ble_protocol.ProtocolError("资源文件类型必须是 0~8")
    if file_type == 1:
        raise ble_protocol.ProtocolError("BLE 不支持升级 WiFi 固件，请使用 MQTT 升级")
    wire_file_type = ble_resource_wire_file_type(file_type)
    size = max(0, int(resource.get("size") or 0))
    md5_hex = normalize_hex_string(str(resource.get("md5") or ""))
    if size <= 0:
        raise ble_protocol.ProtocolError("资源传输开始需要选择对应文件")
    if len(md5_hex) != 32:
        raise ble_protocol.ProtocolError("资源文件 MD5 必须是 16 字节")
    return [
        {"tag": 0x01, "value": wire_file_type},
        {"tag": 0x02, "valueHex": size.to_bytes(4, "little").hex()},
        {"tag": 0x03, "valueHex": md5_hex},
    ]


def build_ble_resource_chunks(resource: dict[str, Any], chunk_size: int = 128) -> list[dict[str, Any]]:
    file_hex = normalize_hex_string(str(resource.get("fileHex") or ""))
    if not file_hex:
        raise ble_protocol.ProtocolError("资源传输需要选择对应资源文件")
    if len(file_hex) % 2:
        raise ble_protocol.ProtocolError("资源文件 HEX 长度必须为偶数")
    try:
        file_bytes = bytes.fromhex(file_hex)
    except ValueError as exc:
        raise ble_protocol.ProtocolError("资源文件 HEX 包含非法字符") from exc
    if not file_bytes:
        raise ble_protocol.ProtocolError("资源文件不能为空")
    if chunk_size < 1 or chunk_size > 128:
        raise ble_protocol.ProtocolError("Windows BLE 单包资源数据不能超过 128 字节")
    return [
        {"packetNo": packet_no, "chunkHex": file_bytes[offset : offset + chunk_size].hex().upper()}
        for packet_no, offset in enumerate(range(0, len(file_bytes), chunk_size))
    ]


def build_ble_resource_flow_frames(preset: dict[str, Any], resource: dict[str, Any], ble_config: dict[str, Any]) -> list[tuple[str, ble_protocol.BleFrame, bool]]:
    if "fileType" in preset:
        file_type = int(preset["fileType"])
    elif "fileType" in resource:
        file_type = int(resource["fileType"])
    else:
        file_type = 0
    merged = dict(resource)
    merged["fileType"] = file_type
    chunks = build_ble_resource_chunks(merged, 128)
    size = int(merged.get("size") or 0)
    md5_hex = normalize_hex_string(str(merged.get("md5") or ""))
    if size <= 0:
        raise ble_protocol.ProtocolError("资源传输需要资源文件大小")
    if len(md5_hex) != 32:
        raise ble_protocol.ProtocolError("资源文件 MD5 必须是 16 字节")

    frames: list[tuple[str, ble_protocol.BleFrame, bool]] = []
    start_preset = {
        "command": 0xA4,
        "tlv": build_ble_resource_tlv({}, {"fileType": file_type, "size": size, "md5": md5_hex}),
    }
    frames.append(("A4 开始传输", ble_protocol.build_case_request(start_preset, ble_config), True))
    for index, chunk in enumerate(chunks):
        wait_reply = index == len(chunks) - 1
        data_hex = chunk["packetNo"].to_bytes(2, "little").hex() + chunk["chunkHex"]
        push_preset = {"command": 0xA5, "dataHex": data_hex}
        frames.append((f"A5 发送数据包 #{chunk['packetNo']}", ble_protocol.build_case_request(push_preset, ble_config), wait_reply))
    frames.append(("A6 结束校验", ble_protocol.build_case_request({"command": 0xA6, "dataHex": ""}, ble_config), True))
    return frames


def validate_ble_resource_consistency(resource: dict[str, Any]) -> None:
    """Validate metadata against bytes for offline-only negative cases.

    Normal resource flow preserves supplied A4 metadata verbatim because it may
    reference a file that is not retained in memory by the caller.
    """
    chunks = build_ble_resource_chunks(resource, 128)
    file_bytes = b"".join(bytes.fromhex(chunk["chunkHex"]) for chunk in chunks)
    declared_size = int(resource.get("size") or 0)
    if declared_size != len(file_bytes):
        raise ble_protocol.ProtocolError(
            f"资源文件大小与分包数据不一致：声明 {declared_size} 字节，实际 {len(file_bytes)} 字节"
        )
    declared_md5 = normalize_hex_string(str(resource.get("md5") or ""))
    if declared_md5 != md5(file_bytes).hexdigest().upper():
        raise ble_protocol.ProtocolError("资源文件 MD5 与分包数据不一致")


def ble_resource_version_query_preset(file_type: int, device_type: str = "") -> dict[str, Any] | None:
    target = ble_firmware_target(file_type, device_type)
    if not target:
        return None
    return {
        "command": 0x01,
        "dataHex": target.version_data_hex,
        "versionTag": target.version_tag,
        "versionName": f"{target.label}版本",
    }


def ble_resource_requires_reconnect(file_type: int, device_type: str = "") -> bool:
    target = ble_firmware_target(file_type, device_type)
    return bool(target and target.reconnect_after_upgrade)


def normalize_hex_string(value: str) -> str:
    return "".join(ch for ch in value if ch not in " \n\r\t_-:").upper()


def build_ble_message(request: dict[str, Any]) -> dict[str, Any]:
    case_id = request.get("caseId") or request.get("id")
    preset = ble_preset_for_request(case_id, request)
    if not preset:
        raise ble_protocol.ProtocolError("BLE 测试项不受支持")
    if preset.get("resourceFlow"):
        frames = build_ble_resource_flow_frames(preset, request.get("resource") or {}, request.get("ble") or {})
        first_frame = frames[0][1]
        return {
            "ok": True,
            "topic": "BLE GATT Write",
            "payload": {
                **ble_protocol.frame_summary(first_frame),
                "resourceFlow": True,
                "fileType": preset.get("fileType"),
                "steps": [
                    {"label": label, "waitReply": wait_reply, "payload": ble_protocol.frame_summary(frame)}
                    for label, frame, wait_reply in frames
                ],
            },
            "json": first_frame.hex,
        }
    frame = ble_protocol.build_case_request(preset, request.get("ble") or {})
    result = {"ok": True, "topic": "BLE GATT Write", "payload": ble_protocol.frame_summary(frame), "json": frame.hex}
    if "testPasswords" in request:
        result["testPasswords"] = request["testPasswords"]
    return result


def scan_ble_devices(request: dict[str, Any]) -> dict[str, Any]:
    import asyncio

    return asyncio.run(scan_ble_devices_async(request))


async def scan_ble_devices_async(request: dict[str, Any]) -> dict[str, Any]:
    bleak = ble_protocol.import_bleak()
    keyword = normalize_ble_keyword(request.get("sn") or request.get("keyword") or "")
    timeout = max(DEFAULT_BLE_SCAN_TIMEOUT, float(request.get("timeout") or DEFAULT_BLE_SCAN_TIMEOUT))
    discovered = await bleak.BleakScanner.discover(timeout=timeout, return_adv=True)
    devices = []
    values = discovered.values() if isinstance(discovered, dict) else discovered
    for item in values:
        device, adv = item if isinstance(item, tuple) else (item, None)
        summary = summarize_ble_device(device, adv)
        cache_ble_device(summary.get("address"), device, summary)
        haystack = normalize_ble_keyword(" ".join(str(value) for value in summary.values() if value is not None))
        summary["matched"] = bool(keyword and keyword in haystack)
        if (not keyword or summary["matched"]) and summary.get("isKoodle"):
            devices.append(summary)
    devices.sort(key=lambda item: (not item.get("matched"), -(item.get("rssi") or -999)))
    return {"ok": True, "keyword": request.get("sn") or request.get("keyword") or "", "devices": devices}


def cache_ble_device(
    address: str | None,
    device: Any,
    summary: dict[str, Any] | None = None,
) -> None:
    if not address or device is None:
        return
    with BLE_SCAN_CACHE_LOCK:
        BLE_SCAN_CACHE[str(address)] = device
        if isinstance(summary, dict):
            BLE_SCAN_SUMMARIES[str(address)] = dict(summary)


def cached_ble_device(address: str) -> Any:
    if not address:
        return None
    with BLE_SCAN_CACHE_LOCK:
        return BLE_SCAN_CACHE.get(str(address))


def cached_ble_summary(address: str | None) -> dict[str, Any]:
    if not address:
        return {}
    with BLE_SCAN_CACHE_LOCK:
        return dict(BLE_SCAN_SUMMARIES.get(str(address)) or {})


def summarize_ble_device(device: Any, adv: Any) -> dict[str, Any]:
    name = getattr(device, "name", "") or getattr(adv, "local_name", "") or ""
    metadata = getattr(device, "metadata", {}) or {}
    manufacturer_data = getattr(adv, "manufacturer_data", None) or metadata.get("manufacturer_data") or {}
    service_data = getattr(adv, "service_data", None) or metadata.get("service_data") or {}
    service_uuids = getattr(adv, "service_uuids", None) or metadata.get("uuids") or []
    smartlock = parse_smartlock_manufacturer_data(manufacturer_data)
    return {
        "address": getattr(device, "address", ""),
        "name": name,
        "rssi": getattr(adv, "rssi", None) if adv is not None else getattr(device, "rssi", None),
        "details": str(getattr(device, "details", "")),
        "manufacturerData": encode_ble_data_map(manufacturer_data),
        "serviceData": encode_ble_data_map(service_data),
        "serviceUuids": list(service_uuids or []),
        **smartlock,
    }


def parse_smartlock_manufacturer_data(manufacturer_data: Any) -> dict[str, Any]:
    result = {
        "isKoodle": False,
        "isSmartLock": False,
        "sn": "",
        "deviceType": "other",
        "manufacturerId": None,
        "protocolVersion": "0x00",
    }
    if not isinstance(manufacturer_data, dict):
        return result
    raw = None
    for key, value in manufacturer_data.items():
        try:
            company_id = int(key)
        except (TypeError, ValueError):
            continue
        if company_id == 0x0FAA:
            raw = bytes(value)
            break
    if not raw or len(raw) < 8:
        return result | {"isKoodle": bool(raw)}
    model = raw[0] | (raw[1] << 8)
    try:
        resolution = load_device_profile_catalog(strict=True).resolve_manufacturer(model)
    except ProfileError:
        resolution = None
    if resolution is None or resolution.blocked or resolution.profile is None:
        return result | {
            "isKoodle": True,
            "manufacturerId": model,
            "manufacturerRawHex": raw.hex().upper(),
        }
    legacy_model = BLE_MANUFACTURER_MODELS.get(model)
    device_type = legacy_model[0] if legacy_model else resolution.profile.model_id
    version = legacy_model[1] if legacy_model else 0
    return {
        "isKoodle": True,
        "isSmartLock": True,
        "sn": raw[2:8].decode("ascii", errors="replace"),
        "deviceType": device_type,
        "manufacturerId": model,
        "protocolVersion": f"0x{version:02X}",
        "manufacturerRawHex": raw.hex().upper(),
    }


def encode_ble_data_map(data: Any) -> dict[str, str]:
    if not isinstance(data, dict):
        return {}
    encoded = {}
    for key, value in data.items():
        raw = bytes(value) if isinstance(value, (bytes, bytearray)) else str(value).encode("utf-8", errors="ignore")
        encoded[str(key)] = raw.hex().upper()
    return encoded


def normalize_ble_keyword(value: str) -> str:
    return "".join(ch for ch in str(value).upper() if ch not in " \n\r\t_-:")


def parse_auth_key(value: str) -> bytes:
    cleaned = str(value or "").strip()
    if not cleaned:
        return b""
    compact = "".join(ch for ch in cleaned if ch not in " \n\r\t_-:,{}")
    if len(compact) == 32:
        try:
            return bytes.fromhex(compact)
        except ValueError:
            pass
    raw = cleaned.encode("utf-8")
    if len(raw) != 16:
        raise ble_protocol.ProtocolError("认证秘钥必须是 16 字节 HEX 或 16 位文本")
    return raw


def choose_write_uuid(candidates: list[tuple[str, set[str]]]) -> str:
    for uuid, properties in candidates:
        if "write-without-response" in properties:
            return uuid
    return candidates[0][0]


def normalize_uuid(value: Any) -> str:
    return str(value).strip("{}").lower()


def resolve_ble_address_from_sn(config: dict[str, Any]) -> dict[str, Any]:
    keyword = config.get("scanSn") or config.get("snSearch") or ""
    target_label = str(config.get("targetLabel") or "SN/名称")
    if not keyword:
        config = dict(config)
        if config.get("address"):
            address = str(config["address"])
            device = cached_ble_device(address)
            matched = cached_ble_summary(address)
            if not matched:
                scan_result = scan_ble_devices({
                    "timeout": config.get("scanTimeout") or DEFAULT_BLE_SCAN_TIMEOUT,
                })
                devices = scan_result.get("devices") or []
                matched = next(
                    (
                        item for item in devices
                        if str(item.get("address") or "").casefold() == address.casefold()
                    ),
                    None,
                )
                if matched:
                    config["address"] = matched["address"]
                    device = cached_ble_device(matched["address"])
            config["device"] = device
            config["matchedDevice"] = matched
        else:
            config.pop("matchedDevice", None)
        config.pop("deviceType", None)
        return config
    scan_result = scan_ble_devices({"sn": keyword, "timeout": config.get("scanTimeout") or DEFAULT_BLE_SCAN_TIMEOUT})
    devices = scan_result.get("devices") or []
    matched = next((item for item in devices if item.get("matched")), None)
    if not matched:
        current = config.get("address")
        if current:
            matched = next((item for item in devices if item.get("address") == current), None)
        if not matched:
            raise ble_protocol.ProtocolError(f"未扫描到与{target_label} {keyword} 匹配的 BLE 设备")
    config = dict(config)
    config["address"] = matched["address"]
    config["matchedDevice"] = matched
    config["device"] = cached_ble_device(matched["address"])
    return config


class BleConnectionSession:
    def __init__(self, config: dict[str, Any]) -> None:
        self.session_id = protocol.serial_no()
        self.config = config
        self.address = config.get("address") or ""
        self.device = config.get("device")
        self.scan_sn = config.get("scanSn") or config.get("snSearch") or ""
        matched_device = config.get("matchedDevice") if isinstance(config.get("matchedDevice"), dict) else {}
        self.connection_metadata = {"matchedDevice": dict(matched_device)} if matched_device else {}
        self.device_type = str(matched_device.get("deviceType") or "")
        self.manufacturer_id = matched_device.get("manufacturerId")
        self.auth_key = parse_auth_key(config.get("authKey") or "")
        self.write_uuid = config.get("writeUuid") or ""
        self.notify_uuid = config.get("notifyUuid") or self.write_uuid
        self.notify_candidates: list[tuple[str, set[str]]] = []
        self.subscribed_notify_uuids: list[str] = []
        self.write_with_response = False
        self.authenticated = False
        self.timeout = float(config.get("timeout") or 8)
        self.auth_timeout = float(config.get("authTimeout") or self.timeout)
        self.messages: queue.Queue[bytes] = queue.Queue()
        self.event_messages: queue.Queue[dict[str, Any]] = queue.Queue()
        self._notify_buffer = b""
        self._event_notify_buffer = b""
        self.events: list[dict[str, Any]] = []
        self.keepalive_interval = 15
        self.keepalive_frame = bytes.fromhex("55AA0F0700000030FF0000FFC7")
        self.keepalive_task = None
        self.last_write_at = 0.0
        self.last_keepalive_at = 0.0
        self.keepalive_error = ""
        self.command_lock = threading.Lock()
        self.loop = None
        self.client = None
        self.thread = threading.Thread(target=self._thread_main, daemon=True)
        self.ready = threading.Event()
        self.thread.start()
        if not self.ready.wait(timeout=2):
            raise ble_protocol.ProtocolError("BLE 会话线程启动超时")
        try:
            self._submit(
                self._connect(),
                wait_timeout=ble_connect_wait_timeout(self.timeout),
            )
        except Exception:
            if self.loop:
                try:
                    self._submit(self._disconnect(), wait_timeout=max(self.timeout + 2, 5))
                except Exception:
                    pass
                self.loop.call_soon_threadsafe(self.loop.stop)
            raise

    def _thread_main(self) -> None:
        import asyncio

        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.ready.set()
        self.loop.run_forever()

    def _submit(self, coroutine, wait_timeout: float | None = None):
        import asyncio
        import concurrent.futures

        future = asyncio.run_coroutine_threadsafe(coroutine, self.loop)
        timeout = wait_timeout or max(self.timeout + 2, 5)
        try:
            return future.result(timeout=timeout)
        except concurrent.futures.TimeoutError as exc:
            future.cancel()
            raise ble_protocol.ProtocolError(f"BLE 操作等待 {timeout:g} 秒超时") from exc

    async def _connect(self) -> None:
        bleak = ble_protocol.import_bleak()
        if not self.address:
            raise ble_protocol.ProtocolError("请填写 BLE 设备地址")
        await self._connect_client(bleak)
        await self._resolve_characteristics()
        await self._start_notify_with_fallback()
        self.events.append({"type": "connect", "address": self.address, "writeUuid": self.write_uuid, "notifyUuid": self.notify_uuid})
        await self._authenticate()

    async def _connect_client(self, bleak: Any) -> None:
        target = self.device or cached_ble_device(self.address) or self.address
        try:
            self.client = bleak.BleakClient(target, timeout=self.timeout)
            await self.client.connect()
        except Exception as exc:
            message = str(exc)
            if "was not found" not in message and "not found" not in message.lower():
                raise
            self.events.append({"type": "connectRetry", "reason": message})
            await self._refresh_device_for_connect(bleak)
            target = self.device or self.address
            self.client = bleak.BleakClient(target, timeout=self.timeout)
            await self.client.connect()

    async def _refresh_device_for_connect(self, bleak: Any) -> None:
        keyword = normalize_ble_keyword(self.scan_sn)
        timeout = max(DEFAULT_BLE_SCAN_TIMEOUT, self.timeout)
        discovered = await bleak.BleakScanner.discover(timeout=timeout, return_adv=True)
        values = discovered.values() if isinstance(discovered, dict) else discovered
        fallback = None
        for item in values:
            device, adv = item if isinstance(item, tuple) else (item, None)
            summary = summarize_ble_device(device, adv)
            cache_ble_device(summary.get("address"), device)
            if summary.get("address") == self.address:
                fallback = device
            haystack = normalize_ble_keyword(" ".join(str(value) for value in summary.values() if value is not None))
            if keyword and keyword in haystack and summary.get("isSmartLock"):
                self.address = summary.get("address") or self.address
                self.device = device
                return
        if fallback is not None:
            self.device = fallback
            return
        raise ble_protocol.ProtocolError(f"重新扫描后仍未找到 BLE 设备：{self.scan_sn or self.address}")

    async def _resolve_characteristics(self) -> None:
        services = await self._get_services()
        write_candidates = []
        notify_candidates = []
        for service in services:
            service_uuid = normalize_uuid(getattr(service, "uuid", ""))
            if service_uuid != ble_protocol.SMARTLOCK_SERVICE_UUID:
                continue
            for char in getattr(service, "characteristics", []) or []:
                properties = {str(item).lower() for item in getattr(char, "properties", []) or []}
                uuid = normalize_uuid(getattr(char, "uuid", ""))
                if not uuid or uuid not in ble_protocol.SMARTLOCK_CHAR_UUIDS:
                    continue
                if "write" in properties or "write-without-response" in properties:
                    write_candidates.append((uuid, properties))
                if "notify" in properties or "indicate" in properties:
                    notify_candidates.append((uuid, properties))
        if not self.write_uuid and write_candidates:
            self.write_uuid = choose_write_uuid(write_candidates)
        props = next((properties for uuid, properties in write_candidates if uuid == self.write_uuid), set())
        self.write_with_response = "write-without-response" not in props and "write" in props
        self.notify_candidates = list(notify_candidates)
        if self.notify_uuid:
            configured = next(
                ((uuid, properties) for uuid, properties in self.notify_candidates if uuid == self.notify_uuid),
                (self.notify_uuid, set()),
            )
            self.notify_candidates = [configured, *[
                item for item in self.notify_candidates if item[0] != self.notify_uuid
            ]]
        if not self.notify_uuid and notify_candidates:
            self.notify_uuid = notify_candidates[0][0]
        if not self.write_uuid:
            raise ble_protocol.ProtocolError("未找到 SmartLock TX 特征 00010001/00010002")
        if not self.notify_uuid:
            raise ble_protocol.ProtocolError("未找到 SmartLock RX 通知特征 00010001/00010002")

    async def _start_notify_with_fallback(self) -> None:
        import asyncio

        candidates = self.notify_candidates or [(self.notify_uuid, set())]
        errors = []
        subscribed = []
        for uuid, _properties in candidates:
            try:
                await self.client.start_notify(uuid, self._on_notify)
                subscribed.append(uuid)
            except Exception as exc:
                errors.append(f"{uuid}: {exc}")
                self.events.append({"type": "notify", "uuid": uuid, "status": "failed", "error": str(exc)})
        if not subscribed:
            raise ble_protocol.ProtocolError("启动 BLE 通知失败：" + "；".join(errors))
        self.subscribed_notify_uuids = subscribed
        self.notify_uuid = subscribed[0]
        # WinRT may finish start_notify just before the peer has applied the
        # CCCD write. Give notifications a short settle window before auth.
        await asyncio.sleep(0.15)

    async def _authenticate(self) -> None:
        import asyncio

        if not self.auth_key:
            raise ble_protocol.ProtocolError("请填写认证秘钥")
        random_resp = await self._write_raw_and_wait(ble_protocol.smartlock_auth_get_random_frame(), self.auth_timeout)
        random_packet = ble_protocol.parse_response(random_resp, ble_protocol.HEADER_55AA)
        if random_packet.command != 0x07 or random_packet.status != 0x00:
            raise ble_protocol.ProtocolError(f"获取认证随机数失败：{random_packet.as_dict()}")
        auth_resp = await self._write_raw_and_wait(ble_protocol.smartlock_auth_frame(random_packet.data, self.auth_key), self.auth_timeout)
        auth_packet = ble_protocol.parse_response(auth_resp, ble_protocol.HEADER_55AA)
        if auth_packet.command != 0x08 or auth_packet.status != 0x00:
            raise ble_protocol.ProtocolError(f"认证失败：{auth_packet.as_dict()}")
        self.authenticated = True
        self.keepalive_error = ""
        self.events.append({"type": "auth", "status": "ok"})
        self.keepalive_task = asyncio.create_task(self._keepalive_loop())

    async def _get_services(self):
        if hasattr(self.client, "get_services"):
            return await self.client.get_services()
        return self.client.services

    def _on_notify(self, sender: int, data: bytearray) -> None:
        sender_uuid = normalize_uuid(getattr(sender, "uuid", ""))
        if sender_uuid in getattr(self, "subscribed_notify_uuids", []):
            self.notify_uuid = sender_uuid
        fragment = bytes(data)
        self._notify_buffer += fragment
        response_frames, self._notify_buffer = split_ble_notify_frames([self._notify_buffer])
        for raw in response_frames:
            self.messages.put(raw)
        self._event_notify_buffer += fragment
        frames, self._event_notify_buffer = split_ble_notify_frames([self._event_notify_buffer])
        for raw in frames:
            try:
                response = ble_protocol.parse_outer_response(raw)
            except ble_protocol.ProtocolError:
                continue
            if response.command not in {0x16, 0x70}:
                continue
            payload = response.as_dict()
            payload["outerRawHex"] = ble_protocol.bytes_to_hex(raw)
            payload["outerBcc"] = ble_protocol.byte_hex(raw[-1])
            self.event_messages.put(
                {
                    "topic": self.notify_uuid,
                    "payload": payload,
                    "receivedAt": time.time(),
                }
            )

    def write_and_wait(
        self,
        frame: ble_protocol.BleFrame,
        timeout: float,
        completion_predicate: Callable[[list[bytes]], bool] | None = None,
    ) -> dict[str, Any]:
        result = self.write_and_collect(frame, timeout, completion_predicate)
        return {
            "ok": True,
            "elapsedMs": result["elapsedMs"],
            "published": result["published"],
            "replyTopic": result["replyTopic"],
            "received": result["received"],
            "events": self.events,
        }

    def write_and_collect(
        self,
        frame: ble_protocol.BleFrame,
        timeout: float,
        completion_predicate: Callable[[list[bytes]], bool] | None = None,
    ) -> dict[str, Any]:
        with self.command_lock:
            return self._write_and_collect_unlocked(frame, timeout, completion_predicate)

    def _write_and_collect_unlocked(
        self,
        frame: ble_protocol.BleFrame,
        timeout: float,
        completion_predicate: Callable[[list[bytes]], bool] | None = None,
        drain_messages: bool = True,
    ) -> dict[str, Any]:
        if drain_messages:
            self._drain_messages()
        started = time.time()
        self._submit(self._write(frame))
        raw_messages = collect_ble_messages(self.messages, timeout, completion_predicate)
        return self._collected_result(frame, started, raw_messages)

    def write_and_collect_with_keepalive(
        self,
        frame: ble_protocol.BleFrame,
        timeout: float,
        completion_predicate: Callable[[list[bytes]], bool] | None = None,
    ) -> dict[str, Any]:
        # Network provisioning can take up to 60 seconds. Hold the command lock
        # only for the write so the 15-second BLE heartbeat remains active while
        # network status notifications are collected.
        with self.command_lock:
            self._drain_messages()
            started = time.time()
            self._submit(self._write(frame))
        raw_messages = collect_ble_messages(self.messages, timeout, completion_predicate)
        return self._collected_result(frame, started, raw_messages)

    def _collected_result(
        self,
        frame: ble_protocol.BleFrame,
        started: float,
        raw_messages: list[bytes],
    ) -> dict[str, Any]:
        parsed = []
        for item in coalesce_ble_notify_frames(raw_messages):
            try:
                response = ble_protocol.parse_outer_response(item)
                payload = response.as_dict()
                payload["outerRawHex"] = ble_protocol.bytes_to_hex(item)
                payload["outerBcc"] = ble_protocol.byte_hex(item[-1])
                parsed.append(payload)
            except ble_protocol.ProtocolError as exc:
                parsed.append({"rawHex": ble_protocol.bytes_to_hex(item), "error": str(exc)})
        return {
            "elapsedMs": int((time.time() - started) * 1000),
            "published": {"topic": f"BLE GATT Write {self.write_uuid}", "payload": ble_protocol.frame_summary(frame)},
            "replyTopic": f"BLE Notify {self.notify_uuid}",
            "received": [{"topic": self.notify_uuid, "payload": item} for item in parsed],
        }

    def run_resource_flow(self, preset: dict[str, Any], resource: dict[str, Any], ble_config: dict[str, Any], timeout: float) -> dict[str, Any]:
        frames = build_ble_resource_flow_frames(preset, resource, ble_config)
        file_type = int(preset["fileType"]) if "fileType" in preset else int(resource.get("fileType") or 0)
        version_preset = ble_resource_version_query_preset(file_type, self.device_type)
        reconnect_required = ble_resource_requires_reconnect(file_type, self.device_type)
        expected_version = str(resource.get("expectedVersion") or "").strip()
        reconnect_timeout = float(resource.get("reconnectTimeout") or 90)
        resource_metadata = {
            "name": str(resource.get("name") or ""),
            "fileType": file_type,
            "size": int(resource.get("size") or 0),
            "md5": str(resource.get("md5") or "").upper(),
            "expectedVersion": expected_version,
        }
        communication_recovery_delay = max(
            0.0,
            float(
                resource.get("communicationRecoveryDelay")
                if resource.get("communicationRecoveryDelay") is not None
                else DEFAULT_BLE_SUBDEVICE_RECOVERY_DELAY
            ),
        )
        started = time.time()
        steps = []
        received = []
        first_published = None
        recovery_failure = False

        def flow_result(ok: bool, error: str = "") -> dict[str, Any]:
            result = {
                "ok": ok,
                "error": error,
                "elapsedMs": int((time.time() - started) * 1000),
                "published": first_published or {"topic": f"BLE GATT Write {self.write_uuid}", "payload": {}},
                "replyTopic": f"BLE Notify {self.notify_uuid}",
                "received": received,
                "events": self.events,
                "steps": steps,
                "resourceMetadata": resource_metadata,
            }
            if not ok and recovery_failure:
                result.update({"stopBatch": True, "errorCode": "FIRMWARE_COMMUNICATION_NOT_RECOVERED"})
            return result

        if file_type in {0, 2} and not ble_firmware_target(file_type, self.device_type):
            return flow_result(False, f"设备 {self.device_type or '未知'} 不支持 type={file_type} 固件升级")
        if version_preset and not expected_version:
            return flow_result(False, f"{version_preset['versionName']}固件文件名中未识别到版本号")

        try:
            if version_preset:
                before_result = self._query_resource_version(version_preset, timeout)
                steps.append({
                    "label": f"升级前查询{version_preset['versionName']}",
                    "waitReply": True,
                    "status": "ok",
                    "version": before_result["version"],
                    "sentFrame": before_result["result"]["published"]["payload"],
                    "received": before_result["result"]["received"],
                    "elapsedMs": before_result["result"]["elapsedMs"],
                })
                received.extend(dict(message, stage=steps[-1]["label"]) for message in before_result["result"]["received"])
                if before_result["version"] == expected_version:
                    first_published = before_result["result"]["published"]
                    steps[-1]["status"] = "already_current"
                    steps[-1]["expectedVersion"] = expected_version
                    result = flow_result(True)
                    result.update({
                        "upgradeSkipped": True,
                        "mainRequestExecuted": False,
                        "currentVersion": before_result["version"],
                        "expectedVersion": expected_version,
                    })
                    return result

            push_interval_ms = default_ble_resource_push_interval_ms(file_type)
            with self.command_lock:
                # A heartbeat may have released the lock just before its notify arrived.
                # Let that tail response arrive, then clear it once before the atomic flow.
                time.sleep(0.1)
                self._drain_messages()
                for label, frame, wait_reply in frames:
                    is_push = frame.command == 0xA5
                    step_timeout = timeout if wait_reply else min(push_interval_ms / 1000.0, timeout)
                    predicate = lambda items, command=frame.command: ble_command_response_received(items, command)
                    step_result = self._write_and_collect_unlocked(
                        frame,
                        step_timeout,
                        predicate,
                        drain_messages=False,
                    )
                    if first_published is None:
                        first_published = step_result["published"]
                    messages = step_result["received"]
                    matching = ble_matching_command_messages(messages, frame.command)
                    firmware_reboot_step = bool(version_preset and reconnect_required and frame.command == 0xA6)
                    step_error = ""
                    if wait_reply and not matching and not firmware_reboot_step:
                        step_error = f"资源传输步骤无应答：{label}"
                    failed_payload = next(
                        (
                            message.get("payload")
                            for message in matching
                            if isinstance(message.get("payload"), dict)
                            and message["payload"].get("status") not in (None, "0x00")
                        ),
                        None,
                    )
                    if failed_payload:
                        status_text = str(failed_payload.get("statusText") or "")
                        suffix = f"（{status_text}）" if status_text else ""
                        step_error = f"资源传输步骤失败：{label} status={failed_payload.get('status')}{suffix}"
                    status = (
                        "failed"
                        if step_error
                        else "wait_reboot"
                        if wait_reply and not matching and firmware_reboot_step
                        else "ok"
                    )
                    steps.append({
                        "label": label,
                        "waitReply": wait_reply,
                        "status": status,
                        "sentFrame": step_result["published"]["payload"],
                        "received": messages,
                        "elapsedMs": step_result["elapsedMs"],
                        **({"error": step_error} if step_error else {}),
                    })
                    for message in messages:
                        copied = dict(message)
                        copied["stage"] = label
                        received.append(copied)
                    if step_error:
                        return flow_result(False, step_error)
                    if frame.command == 0xA4:
                        push_interval_ms = ble_resource_push_interval_ms(messages, file_type)
                        steps[-1]["pushIntervalMs"] = push_interval_ms
                    if is_push:
                        remaining_delay = push_interval_ms / 1000.0 - (step_result["elapsedMs"] / 1000.0)
                        if remaining_delay > 0:
                            time.sleep(remaining_delay)

            if version_preset and reconnect_required:
                reconnect_started = time.time()
                self.reconnect_after_device_restart(reconnect_timeout, "升级")
                steps.append({
                    "label": "升级后重新扫描连接并认证",
                    "waitReply": True,
                    "status": "ok",
                    "elapsedMs": int((time.time() - reconnect_started) * 1000),
                    "events": self.events,
                })
            elif version_preset and file_type == 2 and communication_recovery_delay > 0:
                recovery_started = time.time()
                time.sleep(communication_recovery_delay)
                steps.append({
                    "label": "0x02 升级后等待设备恢复通讯",
                    "waitReply": False,
                    "status": "ok",
                    "delayMs": int(communication_recovery_delay * 1000),
                    "elapsedMs": int((time.time() - recovery_started) * 1000),
                })
            if version_preset:
                if file_type == 2 and normalize_ble_device_id(self.device_type) == "002":
                    try:
                        after_result = self._wait_resource_version_ready(
                            version_preset, expected_version, timeout,
                            float(resource.get("communicationRecoveryTimeout") or reconnect_timeout),
                        )
                    except Exception:
                        recovery_failure = True
                        raise
                else:
                    after_result = self._query_resource_version(version_preset, timeout)
                actual_version = after_result["version"]
                version_status = "ok" if actual_version == expected_version else "mismatch"
                steps.append({
                    "label": f"升级后查询{version_preset['versionName']}",
                    "waitReply": True,
                    "status": version_status,
                    "expectedVersion": expected_version,
                    "actualVersion": actual_version,
                    "sentFrame": after_result["result"]["published"]["payload"],
                    "received": after_result["result"]["received"],
                    "elapsedMs": after_result["result"]["elapsedMs"],
                })
                received.extend(dict(message, stage=steps[-1]["label"]) for message in after_result["result"]["received"])
                if actual_version != expected_version:
                    return flow_result(False, f"{version_preset['versionName']}升级闭环失败：期望 {expected_version}，实际 {actual_version}")
            return flow_result(True)
        except Exception as exc:
            return flow_result(False, str(exc))

    def _query_resource_version(self, version_preset: dict[str, Any], timeout: float) -> dict[str, Any]:
        frame = ble_protocol.build_case_request(version_preset, {"headerMode": "none"})
        result = self.write_and_collect(frame, timeout)
        version = ble_version_from_result(result, version_preset["versionTag"])
        if not version:
            raise ble_protocol.ProtocolError(f"未查询到{version_preset['versionName']}")
        return {"version": version, "result": result}

    def reconnect_after_device_restart(self, timeout: float, action_name: str) -> None:
        deadline = time.time() + max(timeout, self.timeout)
        last_error = ""
        self._submit(self._disconnect_client_only(action_name), wait_timeout=max(self.timeout + 2, 5))
        while time.time() < deadline:
            try:
                self._submit(self._reconnect(action_name), wait_timeout=max(self.timeout + DEFAULT_BLE_SCAN_TIMEOUT + 5, 15))
                return
            except Exception as exc:
                last_error = str(exc)
                time.sleep(2)
        raise ble_protocol.ProtocolError(f"{action_name}后重新连接设备失败：{last_error}")

    def reconnect_after_upgrade(self, timeout: float) -> None:
        self.reconnect_after_device_restart(timeout, "升级")

    def _wait_resource_version_ready(
        self, version_preset: dict[str, Any], expected_version: str,
        query_timeout: float, recovery_timeout: float,
    ) -> dict[str, Any]:
        """Poll only the rear version while its MCU recovers; keep BLE connected."""
        deadline = time.monotonic() + max(float(recovery_timeout), 0.1)
        last_error = "未收到后锁版本回复"
        while time.monotonic() < deadline:
            try:
                result = self._query_resource_version(
                    version_preset, min(query_timeout, max(deadline - time.monotonic(), 0.1)),
                )
                if result["version"] == expected_version:
                    return result
                last_error = f"期望 {expected_version}，当前版本 {result['version']}"
            except Exception as exc:
                last_error = str(exc)
            self.events.append({"type": "firmwareCommunicationWait", "message": last_error})
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(min(2.0, remaining))
        raise ble_protocol.ProtocolError(f"后锁升级后等待通讯恢复及目标版本超时：{last_error}")

    async def _write(self, frame: ble_protocol.BleFrame) -> None:
        await self._write_raw(ble_protocol.build_outer_transparent(frame.raw), response=self.write_with_response)

    async def _disconnect_client_only(self, action_name: str = "升级") -> None:
        if self.keepalive_task:
            self.keepalive_task.cancel()
            self.keepalive_task = None
        if self.client is not None:
            for uuid in getattr(self, "subscribed_notify_uuids", []) or [self.notify_uuid]:
                try:
                    await self.client.stop_notify(uuid)
                except Exception:
                    pass
            try:
                await self.client.disconnect()
            except Exception:
                pass
        self.client = None
        self.subscribed_notify_uuids = []
        self.authenticated = False
        self.events.append({"type": "reconnectDisconnect", "reason": action_name})

    async def _reconnect(self, action_name: str = "升级") -> None:
        bleak = ble_protocol.import_bleak()
        await self._refresh_device_for_connect(bleak)
        await self._connect_client(bleak)
        await self._resolve_characteristics()
        await self._start_notify_with_fallback()
        self.events.append({"type": "reconnect", "reason": action_name, "address": self.address, "writeUuid": self.write_uuid, "notifyUuid": self.notify_uuid})
        await self._authenticate()

    async def _write_raw_and_wait(self, data: bytes, timeout: float) -> bytes:
        import asyncio

        self._drain_messages()
        await self._write_raw(data, response=self.write_with_response)
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                return self.messages.get_nowait()
            except queue.Empty:
                await asyncio.sleep(0.05)
        raise ble_protocol.ProtocolError("BLE 认证等待应答超时")

    async def _write_raw(self, data: bytes, response: bool = False) -> None:
        import asyncio

        chunk_size = max(20, int(getattr(self.client, "mtu_size", 23) or 23) - 3)
        for offset in range(0, len(data), chunk_size):
            await self.client.write_gatt_char(self.write_uuid, data[offset : offset + chunk_size], response=response)
            await asyncio.sleep(0.01)
        self.last_write_at = time.monotonic()

    async def _keepalive_loop(self) -> None:
        import asyncio

        while True:
            await asyncio.sleep(self.keepalive_interval)
            while True:
                connected_attr = getattr(self.client, "is_connected", False) if self.client is not None else False
                connected = connected_attr() if callable(connected_attr) else bool(connected_attr)
                if not connected:
                    self.keepalive_error = "BLE 连接已断开"
                    return
                if not self.command_lock.acquire(blocking=False):
                    # A business command owns the link. Retry shortly after it completes instead
                    # of skipping a full 15-second heartbeat period.
                    await asyncio.sleep(0.25)
                    continue
                try:
                    await self._write_raw(self.keepalive_frame, response=self.write_with_response)
                    self.last_keepalive_at = time.monotonic()
                    self.keepalive_error = ""
                    self.events.append({"type": "keepalive", "status": "ok"})
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.keepalive_error = str(exc)
                    self.events.append({"type": "keepalive", "status": "failed", "error": str(exc)})
                    return
                finally:
                    self.command_lock.release()
                break

    def ensure_healthy(self) -> None:
        connected_attr = getattr(self.client, "is_connected", False) if self.client is not None else False
        connected = connected_attr() if callable(connected_attr) else bool(connected_attr)
        if not connected:
            raise ble_protocol.ProtocolError("BLE 连接已断开")
        if not self.authenticated:
            raise ble_protocol.ProtocolError("BLE 会话未认证")
        if self.keepalive_error:
            raise ble_protocol.ProtocolError(f"BLE 心跳失败：{self.keepalive_error}")

    def _drain_messages(self) -> None:
        self._notify_buffer = b""
        while True:
            try:
                self.messages.get_nowait()
            except queue.Empty:
                return

    def status(self) -> dict[str, Any]:
        connected = False
        if self.client is not None:
            connected_attr = getattr(self.client, "is_connected", False)
            connected = connected_attr() if callable(connected_attr) else bool(connected_attr)
        return {
            "ok": True,
            "sessionId": self.session_id,
            "connected": connected,
            "address": self.address,
            "deviceType": self.device_type,
            "manufacturerId": self.manufacturer_id,
            "writeUuid": self.write_uuid,
            "notifyUuid": self.notify_uuid,
            "authenticated": self.authenticated,
            "heartbeatIntervalSeconds": self.keepalive_interval,
            "heartbeatHealthy": not bool(self.keepalive_error),
            "heartbeatError": self.keepalive_error,
            "events": self.events,
        }

    def poll(self) -> list[dict[str, Any]]:
        raw_messages = []
        while True:
            try:
                raw_messages.append(self.messages.get_nowait())
            except queue.Empty:
                break
        parsed = []
        for item in coalesce_ble_notify_frames(raw_messages):
            try:
                response = ble_protocol.parse_outer_response(item)
                payload = response.as_dict()
                payload["outerRawHex"] = ble_protocol.bytes_to_hex(item)
                payload["outerBcc"] = ble_protocol.byte_hex(item[-1])
                parsed.append({"topic": self.notify_uuid, "payload": payload})
            except ble_protocol.ProtocolError as exc:
                parsed.append({"topic": self.notify_uuid, "payload": {"rawHex": ble_protocol.bytes_to_hex(item), "error": str(exc)}})
        return parsed

    def poll_events(self) -> list[dict[str, Any]]:
        events = []
        while True:
            try:
                events.append(self.event_messages.get_nowait())
            except queue.Empty:
                return events

    def clear_events(self) -> None:
        while True:
            try:
                self.event_messages.get_nowait()
            except queue.Empty:
                return

    def stop(self) -> None:
        try:
            self._submit(self._disconnect())
        finally:
            if self.loop:
                self.loop.call_soon_threadsafe(self.loop.stop)

    async def _disconnect(self) -> None:
        import asyncio

        if self.keepalive_task is not None:
            self.keepalive_task.cancel()
            try:
                await self.keepalive_task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
            self.keepalive_task = None
        if self.client is not None:
            for uuid in getattr(self, "subscribed_notify_uuids", []) or [self.notify_uuid]:
                try:
                    await self.client.stop_notify(uuid)
                except Exception:
                    pass
            await self.client.disconnect()
            self.events.append({"type": "disconnect"})
        self.subscribed_notify_uuids = []


def connect_ble_session(request: dict[str, Any]) -> dict[str, Any]:
    config = resolve_ble_address_from_sn(normalize_ble_connection(request.get("ble") or request))
    session = None
    try:
        session = BleConnectionSession(config)
    except Exception:
        if session:
            session.stop()
        raise
    with BLE_SESSIONS_LOCK:
        BLE_SESSIONS[session.session_id] = session
    status = session.status()
    if config.get("matchedDevice"):
        status["matchedDevice"] = config["matchedDevice"]
    try:
        resolution = load_device_profile_catalog(strict=True).resolve_manufacturer(
            session.manufacturer_id
        )
        status["profileResolution"] = resolution.to_dict()
        if resolution.profile:
            status["profile"] = {
                "profileId": resolution.profile.profile_id,
                **resolution.profile.to_dict(),
                "profileVersion": resolution.profile.version,
                "lifecycleStatus": resolution.profile.status.value,
                "capabilities": {
                    capability: capability_status.value
                    for capability, capability_status
                    in resolution.profile.capabilities.items()
                },
                "manufacturerIds": [resolution.profile.manufacturer_id],
                "deviceAliases": list(resolution.profile.aliases),
            }
    except ProfileError as exc:
        status["profileResolution"] = {
            "status": "blocked",
            "source": "manufacturerId",
            "lookupValue": session.manufacturer_id,
            "profile": None,
            "reason": str(exc),
            "candidates": [],
        }
    session.connection_metadata.update({
        key: status[key]
        for key in ("profile", "profileResolution")
        if key in status
    })
    return status


def disconnect_ble_session(request: dict[str, Any]) -> dict[str, Any]:
    session_id = request.get("sessionId")
    with BLE_SESSIONS_LOCK:
        session = BLE_SESSIONS.pop(session_id, None)
    if session:
        session.stop()
    return {"ok": True}


def ble_session_status(request: dict[str, Any]) -> dict[str, Any]:
    session_id = request.get("sessionId")
    with BLE_SESSIONS_LOCK:
        session = BLE_SESSIONS.get(session_id)
    if not session:
        return {"ok": False, "connected": False, "error": "BLE 未连接"}
    return session.status() | dict(getattr(session, "connection_metadata", {}))


def require_ble_session(session_id: str) -> BleConnectionSession:
    with BLE_SESSIONS_LOCK:
        session = BLE_SESSIONS.get(str(session_id or ""))
    if not session:
        raise ble_protocol.ProtocolError("批次 BLE 会话不存在或已结束")
    status = session.status()
    if not status.get("connected"):
        raise ble_protocol.ProtocolError("批次 BLE 连接已断开")
    if not status.get("authenticated"):
        raise ble_protocol.ProtocolError("批次 BLE 会话未认证")
    if status.get("heartbeatHealthy") is False:
        raise ble_protocol.ProtocolError(f"批次 BLE 心跳失败：{status.get('heartbeatError') or '未知错误'}")
    return session


def poll_ble_listen_session(request: dict[str, Any]) -> dict[str, Any]:
    session_id = request.get("sessionId")
    with BLE_SESSIONS_LOCK:
        session = BLE_SESSIONS.get(session_id)
    if not session:
        return {"ok": False, "error": "BLE 未连接"}
    return {
        "ok": True,
        "sessionId": session.session_id,
        "listenTopic": f"BLE Notify {session.notify_uuid}",
        "received": session.poll(),
        "events": session.events,
    }


def ble_case_eligibility(request: dict[str, Any]) -> dict[str, Any]:
    case_id = str(request.get("caseId") or "").strip()
    preset = BLE_PRESETS.get(case_id) if case_id in ble_request_case_ids(request) else None
    custom_error = ""
    if preset is None:
        try:
            preset = custom_ble_preset_for_request(case_id, request)
        except (ble_protocol.ProtocolError, protocol.ProtocolError) as exc:
            custom_error = str(exc)
    if not preset:
        return {
            "status": "blocked",
            "sendAllowed": False,
            "modelId": "",
            "profileVersion": "",
            "source": "server-allowlist",
            "requiredCapabilities": [],
            "capabilityDecisions": [],
            "reasons": [custom_error or "BLE 测试项不受支持或未保存，未发送设备命令"],
        }
    required = list(preset.get("requiredCapabilities") or [])
    session_id = str(request.get("sessionId") or "")
    with BLE_SESSIONS_LOCK:
        session = BLE_SESSIONS.get(session_id)
    manufacturer_id = getattr(session, "manufacturer_id", None) if session else None
    try:
        catalog = load_device_profile_catalog(strict=True)
        resolution = catalog.resolve_manufacturer(manufacturer_id)
    except ProfileError as exc:
        return {
            "status": "blocked",
            "sendAllowed": False,
            "modelId": "",
            "profileVersion": "",
            "source": "broadcast",
            "manufacturerId": manufacturer_id,
            "requiredCapabilities": required,
            "capabilityDecisions": [],
            "reasons": [str(exc)],
        }
    if resolution.blocked or resolution.profile is None:
        return {
            "status": "blocked",
            "sendAllowed": False,
            "modelId": "",
            "profileVersion": "",
            "source": "broadcast",
            "manufacturerId": manufacturer_id,
            "requiredCapabilities": required,
            "capabilityDecisions": [],
            "reasons": [resolution.reason or "广播未识别到有效的已发布型号"],
            "profileEvidence": resolution.to_dict(),
        }
    declared_types = getattr(resolution.profile, "protocol_types", None)
    if declared_types is not None and "ble" not in declared_types:
        return {
            "status": "blocked", "sendAllowed": False,
            "modelId": resolution.profile.model_id, "profileVersion": resolution.profile.version,
            "source": "profile-protocol-types", "manufacturerId": manufacturer_id,
            "requiredCapabilities": required, "capabilityDecisions": [],
            "reasons": ["当前型号未关联 BLE 协议类型；未发送设备命令"],
            "profileEvidence": resolution.to_dict(),
        }
    if str(case_id).startswith("custom.ble.") and preset.get("modelId") != resolution.profile.model_id:
        return {
            "status": "blocked", "sendAllowed": False, "modelId": resolution.profile.model_id,
            "profileVersion": resolution.profile.version, "source": "manual-case-model",
            "requiredCapabilities": required, "capabilityDecisions": [],
            "reasons": ["BLE 手动用例型号未分配或与当前设备型号不匹配；未发送设备命令"],
            "profileEvidence": resolution.to_dict(),
        }
    from automation.protocol_catalog_service import explicit_binding_for_model
    try:
        binding = explicit_binding_for_model(resolution.profile.model_id, "ble")
    except (OSError, ValueError) as exc:
        binding = {"error": str(exc)}
    if binding:
        return {
            "status": "blocked", "sendAllowed": False,
            "modelId": resolution.profile.model_id, "profileVersion": resolution.profile.version,
            "source": "protocol-binding", "manufacturerId": manufacturer_id,
            "requiredCapabilities": required, "capabilityDecisions": [],
            "protocolReference": binding,
            "reasons": ["型号已关联新的 BLE 协议版本，但对应适配器尚未接入；未发送设备命令"
                        if "error" not in binding else "协议目录读取失败；未发送设备命令"],
            "profileEvidence": resolution.to_dict(),
        }
    from automation.feature_execution import effective_profile
    from automation.protocol_catalog_service import local_api
    document = request.get("_cloudProtocolCatalog") if request.get("_trustedCloudCatalog") else None
    if document is None:
        document = local_api("list")
    decision = catalog.evaluate_required_capabilities(
        effective_profile(document, resolution.profile, "ble"),
        required,
    )
    status = (
        "allowed"
        if decision.outcome == "supported"
        else decision.outcome
    )
    return {
        "status": status,
        "sendAllowed": decision.allows_execution,
        "modelId": resolution.profile.model_id,
        "profileVersion": resolution.profile.version,
        "source": "broadcast",
        "manufacturerId": manufacturer_id,
        "requiredCapabilities": required,
        "resultStatuses": list(decision.result_statuses),
        "capabilityDecisions": decision.to_dict()["evidence"],
        "reasons": [decision.reason] if decision.reason else [],
        "profileEvidence": resolution.to_dict(),
    }


def run_ble_visual_case_with_profile(request: dict[str, Any]) -> dict[str, Any]:
    request = {key: value for key, value in request.items() if key != "_serverFeatureDocument"}
    eligibility = ble_case_eligibility(request)
    if not eligibility["sendAllowed"]:
        eligibility.setdefault(
            "resultStatuses",
            [eligibility.get("status") or "blocked"],
        )
        reasons = [
            str(reason)
            for reason in eligibility.get("reasons") or []
            if reason
        ]
        return {
            "ok": False,
            "sent": False,
            "status": eligibility.get("status") or "blocked",
            "error": "；".join(reasons) or "型号能力门禁阻止发送",
            "received": [],
            "eligibility": eligibility,
            "profileEvidence": eligibility.get("profileEvidence") or {},
        }
    from automation.feature_execution import operation_for_case, attach_revision_result, require_builtin_review, pinned_operation
    from automation.protocol_catalog_service import local_api
    document = request.get("_cloudProtocolCatalog") if request.get("_trustedCloudCatalog") else None
    if document is None:
        document = local_api("list")
    try:
        require_builtin_review(document, eligibility["modelId"], "ble", request.get("caseId"))
    except ValueError as exc:
        return {"ok": False, "sent": False, "status": "blocked", "error": str(exc), "received": [], "eligibility": eligibility}
    selected = operation_for_case(document, eligibility["modelId"], "ble", request.get("caseId"))
    if selected and selected["release"]["definition"].get("supportStatus") != "supported":
        return {"ok": False, "sent": False, "status": "not-supported", "error": "已发布协议将此功能标为不支持", "received": [], "eligibility": eligibility}
    try:
        selected = pinned_operation(document, eligibility["modelId"], "ble", request, selected)
    except ValueError as exc:
        return {"ok": False, "sent": False, "status": "blocked", "error": str(exc), "received": [], "eligibility": eligibility}
    request["_serverFeatureDocument"] = document
    result = run_ble_visual_case(request)
    attach_revision_result(result, selected, request, "ble")
    result["eligibility"] = eligibility
    result["profileEvidence"] = eligibility.get("profileEvidence") or {}
    return result


def run_ble_visual_case(request: dict[str, Any]) -> dict[str, Any]:
    case_id = request.get("caseId") or request.get("id")
    preset = ble_preset_for_request(case_id, request)
    if not preset:
        raise ble_protocol.ProtocolError("BLE 测试项不存在")
    if preset.get("offlineOnly"):
        error_case = preset.get("resourceErrorCase")
        if not isinstance(error_case, dict):
            return {
                "ok": False,
                "sent": False,
                "status": "protocol-pending",
                "error": "NFC 协议命令和 TLV 尚未定义，未发送设备命令",
                "received": [],
            }
        try:
            chunk_size = int(error_case.get("chunkSize") or 128)
            if chunk_size != 128:
                build_ble_resource_chunks(error_case["resource"], chunk_size)
            else:
                build_ble_resource_flow_frames(
                    {"command": 0xA4, "resourceFlow": True, "fileType": error_case["resource"]["fileType"]},
                    error_case["resource"],
                    request.get("ble") or {},
                )
                validate_ble_resource_consistency(error_case["resource"])
        except ble_protocol.ProtocolError as exc:
            expected = str(error_case.get("errorContains") or "")
            if expected and expected not in str(exc):
                raise
            return {
                "ok": True,
                "sent": False,
                "status": "offline-validated",
                "error": "",
                "received": [],
                "validation": {"expectedError": str(exc), "transport": "offline"},
            }
        raise ble_protocol.ProtocolError("资源异常用例未触发预期本地校验错误")
    frame = ble_protocol.build_case_request(preset, request.get("ble") or {})
    session_id = request.get("sessionId")
    with BLE_SESSIONS_LOCK:
        session = BLE_SESSIONS.get(session_id)
    if not session:
        raise ble_protocol.ProtocolError("BLE 未连接，请先连接设备")
    reconnect_timeout = float(request.get("autoReconnectTimeout") or 30)
    try:
        connection_recovery = ensure_ble_session_with_reconnect(session, reconnect_timeout)
    except Exception as exc:
        error = str(exc) or "BLE 自动重连失败"
        return {
            "ok": False,
            "error": error,
            "errorCode": "BLE_AUTO_RECONNECT_FAILED",
            "stopBatch": True,
            "elapsedMs": 0,
            "published": {"topic": f"BLE GATT Write {getattr(session, 'write_uuid', '')}", "payload": {}},
            "replyTopic": f"BLE Notify {getattr(session, 'notify_uuid', '')}",
            "received": [],
            "events": getattr(session, "events", []),
            "connectionRecovery": {
                "status": "failed",
                "error": error,
            },
        }
    if preset.get("resourceFlow"):
        result = session.run_resource_flow(preset, request.get("resource") or {}, request.get("ble") or {}, float(request.get("timeout") or 5))
        if connection_recovery:
            result["connectionRecovery"] = connection_recovery
        return result
    timeout = float(request.get("timeout") or 5)
    wait_for_mqtt = case_id == "net.configWifiMqtt"
    if wait_for_mqtt:
        timeout = max(timeout, float(preset.get("networkConnectTimeout") or 60))
    result = (
        session.write_and_collect_with_keepalive(frame, timeout, ble_network_config_terminal_received)
        if wait_for_mqtt
        else session.write_and_wait(frame, timeout)
    )
    if wait_for_mqtt:
        result = dict(result, ok=True, events=session.events)
        result["received"] = ble_filter_network_config_messages(result.get("received") or [])
        progress = []
        for message in result.get("received") or []:
            payload = message.get("payload") if isinstance(message, dict) else None
            event = payload.get("networkEvent") if isinstance(payload, dict) else None
            if isinstance(event, dict):
                progress.append(event)
        result["networkProgress"] = progress
        last_network_event = progress[-1] if progress else {}
        if not last_network_event.get("mqttConnected"):
            result["ok"] = False
            if last_network_event:
                code = str(last_network_event.get("code") or "")
                text = str(last_network_event.get("text") or code or "未知网络状态")
                prefix = "设备最后上报" if code in {"0xF0", "0xF1", "0xF2"} else f"{int(timeout)} 秒内连接未完成；设备最后上报"
                result["error"] = f"{prefix}：{text}{f'（{code}）' if code else ''}，未执行配置回查"
            else:
                result["error"] = f"{int(timeout)} 秒内未收到网络状态上报，未执行配置回查"
    if preset.get("reconnectAfterCommand"):
        command_messages = ble_matching_command_messages(result.get("received") or [], int(preset["command"]))
        successful_reply = next(
            (
                message
                for message in command_messages
                if str((message.get("payload") or {}).get("status") or "").upper() == "0X00"
            ),
            None,
        )
        if not successful_reply:
            return result
        reconnect_started = time.time()
        try:
            session.reconnect_after_device_restart(
                float(preset.get("reconnectTimeout") or 90),
                str(preset.get("title") or "设备重启"),
            )
        except Exception as exc:
            result["ok"] = False
            result["error"] = str(exc) or "设备重启后重新连接认证失败"
            result["errorCode"] = "BLE_RECONNECT_AFTER_REBOOT_FAILED"
            result["events"] = session.events
            return result
        result["steps"] = [
            {
                "label": "设备重启后重新扫描连接并认证",
                "status": "ok",
                "elapsedMs": int((time.time() - reconnect_started) * 1000),
            }
        ]
        result["events"] = session.events
    if connection_recovery:
        result["connectionRecovery"] = connection_recovery
    return result


def ensure_ble_session_with_reconnect(session: Any, timeout: float = 30) -> dict[str, Any] | None:
    ensure_healthy = getattr(session, "ensure_healthy", None)
    if not callable(ensure_healthy):
        return None
    try:
        ensure_healthy()
        return None
    except Exception as exc:
        original_error = str(exc) or "BLE 会话异常"
    reconnect = getattr(session, "reconnect_after_device_restart", None)
    if not callable(reconnect):
        raise ble_protocol.ProtocolError(f"BLE 自动重连失败：{original_error}；当前会话不支持重连")
    started = time.time()
    try:
        reconnect(max(float(timeout), 5), "自动恢复")
        ensure_healthy()
    except Exception as exc:
        reconnect_error = str(exc) or "未知重连错误"
        raise ble_protocol.ProtocolError(
            f"BLE 自动重连失败：原始状态={original_error}；重连结果={reconnect_error}"
        ) from exc
    return {
        "status": "ok",
        "reason": original_error,
        "elapsedMs": int((time.time() - started) * 1000),
        "address": str(getattr(session, "address", "") or ""),
    }


def default_ble_resource_push_interval_ms(file_type: int) -> int:
    return 40 if int(file_type) in {0, 1, 2} else 25


def ble_resource_push_interval_ms(messages: list[dict[str, Any]], file_type: int) -> int:
    fallback = default_ble_resource_push_interval_ms(file_type)
    for message in messages:
        payload = message.get("payload") if isinstance(message, dict) else None
        if not isinstance(payload, dict) or payload.get("command") != "0xA4" or payload.get("status") != "0x00":
            continue
        for item in payload.get("tlv") or []:
            if str(item.get("tag") or "").upper() != "0X04":
                continue
            try:
                raw = bytes.fromhex(str(item.get("valueHex") or "").replace(" ", ""))
            except ValueError:
                continue
            if len(raw) != 2:
                continue
            interval = int.from_bytes(raw, "little")
            if interval > 0:
                return min(interval, 5000)
    return fallback


def ble_matching_command_messages(messages: list[dict[str, Any]], command: int) -> list[dict[str, Any]]:
    expected = f"0x{int(command):02X}".upper()
    exact = []
    generic = []
    for message in messages:
        payload = message.get("payload") if isinstance(message, dict) else None
        if not isinstance(payload, dict):
            continue
        actual = str(payload.get("command") or "").upper()
        if actual == expected:
            exact.append(message)
        elif actual == "0XFF":
            generic.append(message)
    return exact or generic


def ble_command_response_received(raw_messages: list[bytes], command: int) -> bool:
    expected = int(command)
    frames, _remainder = split_ble_notify_frames(raw_messages)
    for item in frames:
        try:
            response = ble_protocol.parse_outer_response(item)
        except ble_protocol.ProtocolError:
            continue
        if response.command in {expected, 0xFF}:
            return True
    return False


def collect_ble_messages(
    messages: queue.Queue[bytes],
    timeout: float,
    completion_predicate: Callable[[list[bytes]], bool] | None = None,
    quiet_period: float = 0.15,
) -> list[bytes]:
    deadline = time.time() + timeout
    items: list[bytes] = []
    last_received_at = 0.0
    while time.time() < deadline:
        try:
            wait_time = min(0.1, max(0.001, deadline - time.time()))
            items.append(messages.get(timeout=wait_time))
            last_received_at = time.time()
            if completion_predicate and completion_predicate(items):
                return items
        except queue.Empty:
            frames, remainder = split_ble_notify_frames(items)
            if (
                items
                and not completion_predicate
                and frames
                and not remainder
                and time.time() - last_received_at >= quiet_period
            ):
                return items
    return items


def split_ble_notify_frames(raw_messages: list[bytes]) -> tuple[list[bytes], bytes]:
    frames: list[bytes] = []
    buffer = b""
    for item in raw_messages:
        buffer += bytes(item)
        while True:
            start = buffer.find(ble_protocol.HEADER_55AA)
            if start < 0:
                # Preserve a possible split header (0x55 in one ATT Notify,
                # 0xAA in the next) instead of discarding it as noise.
                buffer = buffer[-1:] if buffer.endswith(ble_protocol.HEADER_55AA[:1]) else b""
                break
            if start > 0:
                buffer = buffer[start:]
            # The documented unbound reply omits both response status bytes.
            # Recognize only its exact, checksum-valid frame, including fragments.
            short_reply = ble_protocol.BLE_SHORT_UNBOUND_REPLY
            if buffer.startswith(short_reply):
                frames.append(buffer[:len(short_reply)])
                buffer = buffer[len(short_reply):]
                continue
            if short_reply.startswith(buffer):
                break
            if len(buffer) < 6:
                break
            data_len = int.from_bytes(buffer[4:6], "little")
            frame_len = 2 + 1 + 1 + 2 + data_len + 1
            if len(buffer) < frame_len:
                break
            frames.append(buffer[:frame_len])
            buffer = buffer[frame_len:]
    return frames, buffer


def coalesce_ble_notify_frames(raw_messages: list[bytes]) -> list[bytes]:
    frames, buffer = split_ble_notify_frames(raw_messages)
    if buffer:
        frames.append(buffer)
    return frames or raw_messages


def ble_network_config_terminal_received(raw_messages: list[bytes]) -> bool:
    frames, _remainder = split_ble_notify_frames(raw_messages)
    last_event: dict[str, Any] = {}
    for item in frames:
        try:
            payload = ble_protocol.parse_outer_response(item).as_dict()
        except ble_protocol.ProtocolError:
            continue
        event = payload.get("networkEvent")
        if isinstance(event, dict):
            last_event = event
    return last_event.get("code") in {"0x07", "0xF0", "0xF1", "0xF2"}


def ble_filter_network_config_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    command_indexes = []
    network_indexes = []
    for index, message in enumerate(messages):
        payload = message.get("payload") if isinstance(message, dict) else None
        if not isinstance(payload, dict):
            continue
        if payload.get("command") == "0x17":
            command_indexes.append(index)
        if isinstance(payload.get("networkEvent"), dict):
            network_indexes.append(index)
    selected = set(command_indexes)
    if network_indexes:
        selected.add(network_indexes[-1])
    return [message for index, message in enumerate(messages) if index in selected]


def ble_version_from_result(result: dict[str, Any], tag: str) -> str:
    expected = str(tag).upper()
    for message in result.get("received") or []:
        payload = message.get("payload") if isinstance(message, dict) else None
        if not isinstance(payload, dict):
            continue
        for item in payload.get("tlv") or []:
            if str(item.get("tag") or "").upper() != expected:
                continue
            text = str(item.get("valueText") or "").strip("\x00 \r\n\t")
            if text:
                return text
            raw_hex = str(item.get("valueHex") or "").replace(" ", "")
            try:
                return bytes.fromhex(raw_hex).decode("utf-8", errors="ignore").strip("\x00 \r\n\t")
            except ValueError:
                return ""
    return ""

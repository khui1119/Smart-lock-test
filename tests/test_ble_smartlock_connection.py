from pathlib import Path

import asyncio
import queue
import threading
import time
import pytest

import ble_protocol
from automation import ble_runtime
from automation import reporting
from automation.cases import (
    BLE_PRESETS,
    ble_firmware_resource_label,
    ble_firmware_resource_supported,
    list_ble_cases,
)


def test_smartlock_manufacturer_data_extracts_sn_and_type():
    data = {0x0FAA: bytes.fromhex("040031313443323700")}

    parsed = ble_runtime.parse_smartlock_manufacturer_data(data)

    assert parsed["isKoodle"] is True
    assert parsed["isSmartLock"] is True
    assert parsed["deviceType"] == "L002"
    assert parsed["protocolVersion"] == "0x30"
    assert parsed["sn"] == "114C27"


def test_auth_key_defaults_accept_hex_string():
    assert ble_runtime.parse_auth_key("01234567890123456789012345678901") == bytes.fromhex("01234567890123456789012345678901")


@pytest.mark.parametrize("minimum, maximum, expected", [(1, 65535, "0100FFFF"), (1234, 5678, "D2042E16")])
def test_ble_advertise_interval_builds_dynamic_little_endian_tlv(minimum, maximum, expected):
    preset = ble_runtime.ble_preset_for_request(
        "config.setBleAdvertise",
        {"bleAdvertiseMin": minimum, "bleAdvertiseMax": maximum},
    )
    assert preset["tlv"] == [{"tag": 0x08, "valueHex": expected}]


@pytest.mark.parametrize("params", [
    {"bleAdvertiseMin": 0, "bleAdvertiseMax": 2},
    {"bleAdvertiseMin": 2, "bleAdvertiseMax": 1},
    {"bleAdvertiseMin": 1.5, "bleAdvertiseMax": 2},
])
def test_ble_advertise_interval_rejects_invalid_values(params):
    with pytest.raises(ble_protocol.ProtocolError):
        ble_runtime.ble_preset_for_request("config.setBleAdvertise", params)


def test_ble_keepalive_retries_immediately_when_business_command_temporarily_owns_lock():
    class RetryLock:
        def __init__(self):
            self.calls = 0

        def acquire(self, blocking=False):
            self.calls += 1
            return self.calls > 1

        def release(self):
            return None

    class Client:
        def __init__(self):
            self.is_connected = True
            self.mtu_size = 23
            self.writes = []

        async def write_gatt_char(self, uuid, data, response=False):
            self.writes.append((uuid, bytes(data), response))
            self.is_connected = False

    session = ble_runtime.BleConnectionSession.__new__(ble_runtime.BleConnectionSession)
    session.keepalive_interval = 0
    session.keepalive_frame = bytes.fromhex("55AA0F0700000030FF0000FFC7")
    session.client = Client()
    session.command_lock = RetryLock()
    session.write_with_response = False
    session.write_uuid = "write"
    session.events = []
    session.keepalive_error = ""
    session.last_write_at = 0.0
    session.last_keepalive_at = 0.0

    asyncio.run(session._keepalive_loop())

    assert session.command_lock.calls == 2
    assert session.client.writes == [("write", session.keepalive_frame, False)]
    assert session.events == [{"type": "keepalive", "status": "ok"}]


def test_ble_notify_events_survive_command_reply_queue_consumption():
    session = ble_runtime.BleConnectionSession.__new__(ble_runtime.BleConnectionSession)
    session.messages = queue.Queue()
    session.event_messages = queue.Queue()
    session._notify_buffer = b""
    session._event_notify_buffer = b""
    session.notify_uuid = "notify"
    inner = ble_protocol.build_response(
        0x70,
        status=0,
        data=ble_protocol.tlv(0x05, 0x01),
        header=b"",
    )
    outer = ble_protocol.build_response(
        ble_protocol.OUTER_BLE_CMD,
        status=0,
        data=ble_protocol.OUTER_P3_TRANSPARENT + inner,
        header=ble_protocol.HEADER_55AA,
    )

    session._on_notify(0, bytearray(outer[:8]))
    assert session.poll_events() == []
    assert session.messages.empty()
    session._on_notify(0, bytearray(outer[8:]))

    event = session.poll_events()
    assert len(event) == 1
    assert event[0]["payload"]["command"] == "0x70"
    assert event[0]["payload"]["tlv"][0]["tag"] == "0x05"
    assert event[0]["payload"]["tlv"][0]["valueHex"] == "01"
    assert session.messages.qsize() == 1
    assert session.messages.get_nowait() == outer


def test_ble_notify_reassembles_header_split_across_notifications():
    session = ble_runtime.BleConnectionSession.__new__(ble_runtime.BleConnectionSession)
    session.messages = queue.Queue()
    session.event_messages = queue.Queue()
    session._notify_buffer = b""
    session._event_notify_buffer = b""
    session.notify_uuid = "notify"
    response = ble_protocol.build_response(
        0x07,
        status=0,
        data=bytes(range(16)),
        header=ble_protocol.HEADER_55AA,
    )

    session._on_notify(0, bytearray(response[:1]))
    assert session.messages.empty()
    session._on_notify(0, bytearray(response[1:]))

    assert session.messages.get_nowait() == response
    assert session.messages.empty()


def test_ble_notify_queues_multiple_complete_responses_without_cross_packet_mixup():
    session = ble_runtime.BleConnectionSession.__new__(ble_runtime.BleConnectionSession)
    session.messages = queue.Queue()
    session.event_messages = queue.Queue()
    session._notify_buffer = b""
    session._event_notify_buffer = b""
    session.notify_uuid = "notify"
    first = ble_protocol.build_response(0x07, status=0, data=bytes(range(16)), header=ble_protocol.HEADER_55AA)
    second = ble_protocol.build_response(0x08, status=0, data=b"", header=ble_protocol.HEADER_55AA)

    session._on_notify(0, bytearray(first + second))

    assert session.messages.get_nowait() == first
    assert session.messages.get_nowait() == second
    assert session.messages.empty()


def test_ble_characteristic_discovery_corrects_write_uuid_used_as_notify_uuid():
    class Characteristic:
        def __init__(self, uuid, properties):
            self.uuid = uuid
            self.properties = properties

    class Service:
        uuid = ble_protocol.SMARTLOCK_SERVICE_UUID
        characteristics = [
            Characteristic("00010001-e985-b7e8-b186-e5a49ae5bca6", ["write-without-response"]),
            Characteristic("00010002-e985-b7e8-b186-e5a49ae5bca6", ["notify"]),
        ]

    async def services():
        return [Service()]

    session = ble_runtime.BleConnectionSession.__new__(ble_runtime.BleConnectionSession)
    session.write_uuid = "00010001-e985-b7e8-b186-e5a49ae5bca6"
    session.notify_uuid = session.write_uuid
    session.notify_candidates = []
    session.write_with_response = True
    session._get_services = services

    asyncio.run(session._resolve_characteristics())

    assert session.write_with_response is False
    assert [uuid for uuid, _properties in session.notify_candidates] == [
        "00010001-e985-b7e8-b186-e5a49ae5bca6",
        "00010002-e985-b7e8-b186-e5a49ae5bca6",
    ]


def test_ble_notify_subscription_tries_all_candidates_before_authentication():
    class Client:
        def __init__(self):
            self.started = []

        async def start_notify(self, uuid, callback):
            self.started.append(uuid)
            if uuid == "wrong-write-char":
                raise RuntimeError("not notifiable")

    session = ble_runtime.BleConnectionSession.__new__(ble_runtime.BleConnectionSession)
    session.client = Client()
    session.notify_uuid = "wrong-write-char"
    session.notify_candidates = [("wrong-write-char", set()), ("actual-notify-char", {"notify"})]
    session.subscribed_notify_uuids = []
    session.events = []

    asyncio.run(session._start_notify_with_fallback())

    assert session.client.started == ["wrong-write-char", "actual-notify-char"]
    assert session.subscribed_notify_uuids == ["actual-notify-char"]
    assert session.notify_uuid == "actual-notify-char"


@pytest.mark.skip(reason="旧 BLE 目录已由确认协议白名单替代")
def test_ble_case_metadata_matches_mqtt_style_partitions():
    cases = {case["id"]: case for case in list_ble_cases()}

    assert cases["config.soundOn"]["direction"] == "command"
    assert cases["config.soundOn"]["dangerous"] is False
    assert cases["config.soundOn"]["defaultSelected"] is True
    assert "devInfo.querySubVersion2" in cases
    assert "config.queryOpenTimeout" in cases
    assert "net.queryWifiMqtt" in cases
    assert "wifi.listStrong" not in cases
    assert cases["resource.type0.full"]["dangerous"] is True
    assert cases["resource.type0.full"]["requiredCapabilities"] == [
        "firmware.main.upgrade"
    ]
    assert cases["resource.type2.full"]["requiredCapabilities"] == ["resource.type2"]
    assert cases["resource.type8.full"]["cmd"] == "0xA4"
    assert "resource.type9.full" not in cases
    assert "resource.type10.full" not in cases
    assert "resource.type11.full" not in cases
    assert cases["restore.reboot"]["dangerous"] is True
    assert cases["restore.reboot"]["runOrder"] < cases["restore.factoryConfig"]["runOrder"]
    assert max(
        case["runOrder"]
        for case in cases.values()
        if case["id"] not in {"restore.reboot", "restore.factoryConfig"}
    ) < cases["restore.reboot"]["runOrder"]
    for digit in range(10):
        physical = cases[f"control.oneKeyUnlock.digit{digit}.physical"]
        assert physical["physicalScenario"] == "mqttBleOneKeyUnlock"
        assert physical["defaultSelected"] is False
        assert physical["dangerous"] is False
        assert physical["suites"] == ["full"]
    assert cases["control.unlock"]["suites"] == ["protocol"]
    assert cases["control.lock"]["suites"] == ["protocol"]
    assert cases["control.door.physical"]["suites"] == ["full"]
    assert cases["whitelist.addPassword"]["suites"] == ["protocol"]
    assert cases["whitelist.addPassword.physical"]["suites"] == ["full"]
    assert cases["config.soundOn"]["suites"] == ["protocol", "full"]
    assert cases["event.any"]["direction"] == "event"
    assert cases["event.any"]["cmd"] == "*"


@pytest.mark.skip(reason="旧 BLE 扩展查询已删除")
def test_ble_catalog_adds_mqtt_style_query_and_boundary_coverage():
    cases = {case["id"]: case for case in list_ble_cases()}
    expected = {
        "devInfo.queryStateSummary": ("设备信息", "0x01", "查询设备状态汇总"),
        "devInfo.queryFirmwareSummary": ("设备信息", "0x01", "查询固件版本汇总"),
        "devInfo.queryIdentitySummary": ("设备信息", "0x01", "查询设备身份汇总"),
        "config.querySwitches": ("设备配置", "0x07", "查询开关配置汇总"),
        "config.queryTimeSettings": ("设备配置", "0x07", "查询时间配置汇总"),
        "config.querySecuritySettings": ("设备配置", "0x07", "查询安全配置汇总"),
        "config.queryMotionSettings": ("设备配置", "0x07", "查询开落锁配置汇总"),
        "config.queryAllSettings": ("设备配置", "0x07", "查询全部设备配置"),
        "whitelist.queryAllPasswords": ("白名单", "0x13", "查询全部密码白名单"),
        "whitelist.queryPrimaryAnyType": ("白名单", "0x13", "按凭证查询全部类型白名单"),
        "whitelist.queryPasswordNotFound": ("白名单", "0x13", "查询不存在密码白名单"),
        "access.queryPasswordRecords": ("通行记录", "0x14", "按密码查询通行记录"),
        "access.queryPasswordNamedRecords": ("通行记录", "0x14", "按密码和用户名查询通行记录"),
        "access.queryTimeRangeRecords": ("通行记录", "0x14", "按时间范围查询通行记录"),
    }

    for case_id, (category, cmd, title) in expected.items():
        assert cases[case_id]["category"] == category
        assert cases[case_id]["cmd"] == cmd
        assert cases[case_id]["title"] == title
        assert cases[case_id]["suites"] == ["protocol", "full"]

    assert len(cases) >= 105
    assert cases["whitelist.queryPasswordNotFound"]["allowInvalid"] is True


@pytest.mark.skip(reason="旧 BLE 扩展查询已删除")
def test_ble_query_expansion_payloads_match_v12_document_shapes():
    def payload(case_id: str) -> str:
        return ble_runtime.build_ble_message({"caseId": case_id, "ble": {"headerMode": "none"}})["payload"]["dataHex"]

    assert payload("devInfo.queryStateSummary") == "01 00 04 00 05 00 06 00 0D 00"
    assert payload("devInfo.queryFirmwareSummary") == "02 00 08 00 09 00 10 00"
    assert payload("config.querySwitches") == "02 00 03 00 04 00 05 00 14 00"
    assert payload("config.queryAllSettings") == "01 00 02 00 03 00 04 00 05 00 06 00 07 00 08 00 14 00 15 00"
    assert payload("whitelist.queryAllPasswords") == "00 00 00 00"
    assert payload("whitelist.queryPrimaryAnyType") == "00 00 FF 06 31 32 33 34 35 36"
    assert payload("whitelist.queryPasswordNotFound") == "00 00 00 06 30 30 30 30 30 30"
    assert payload("access.queryPasswordRecords") == "00 00 00 06 31 32 33 34 35 36 00 00 00 00 00 00 00 00 00 00 00"
    assert payload("access.queryPasswordNamedRecords") == "00 00 00 06 31 32 33 34 35 36 04 54 65 73 74 00 00 00 00 00 00 00 00 00 00"
    assert payload("access.queryTimeRangeRecords") == "00 00 FF 00 00 00 C7 A5 65 00 00 4C 88 67 00"


def test_ble_resource_file_inputs_cover_firmware_audio_and_cert_types():
    index_html = (Path(__file__).resolve().parents[1] / "web" / "index.html").read_text(encoding="utf-8")
    app_js = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")

    for file_type in range(9):
        assert f'data-ble-resource-file="{file_type}"' in index_html
        assert f'data-ble-resource-file-trigger="{file_type}"' in index_html
        assert f'data-ble-resource-file-name="{file_type}"' in index_html
    for file_type in range(9, 12):
        assert f'data-ble-resource-file="{file_type}"' not in index_html
    assert 'class="ble-resource-file-input"' in index_html
    assert '<label>0x03 开机音频' not in index_html
    assert "button.dataset.bleResourceFileTrigger" in app_js
    assert "input?.click()" in app_js
    assert "updateBleResourceFileName(fileType, file.name)" in app_js
    assert 'id="wifiSsid"' in index_html
    assert 'id="wifiPassword"' in index_html
    assert 'id="bleResourceType0Version"' not in index_html
    assert 'id="bleResourceType2Version"' not in index_html
    assert 'data-ble-resource-version="0"' in index_html
    assert 'data-ble-resource-version="1"' in index_html
    assert 'data-ble-resource-version="2"' in index_html
    assert "firmwareVersionFromFilename(file.name)" in app_js
    assert 'expectedVersion: file?.expectedVersion || ""' in app_js


def test_ble_connection_and_execution_status_are_placed_with_related_controls():
    root = Path(__file__).resolve().parents[1]
    index_html = (root / "web" / "index.html").read_text(encoding="utf-8")
    app_js = (root / "web" / "app.js").read_text(encoding="utf-8")
    styles = (root / "web" / "styles.css").read_text(encoding="utf-8")

    topbar = index_html.split('<header class="topbar">', 1)[1].split("</header>", 1)[0]
    runbar = index_html.split('<div class="runbar">', 1)[1].split("</div>", 1)[0]
    connection_title = index_html.split('class="subsection-title ble-connection-title"', 1)[1].split(
        '<div class="ble-connection-fields">', 1
    )[0]

    assert 'id="status"' not in topbar
    assert 'id="status"' in runbar
    assert 'id="bleConnectionStatus"' in connection_title
    assert "setBleConnectionStatus" in app_js
    assert "run-status" in styles
    assert "ble-connection-status" in styles


@pytest.mark.skip(reason="旧 BLE 写入用例已删除")
def test_ble_state_changing_cases_expose_closure_pacing_metadata():
    cases = {case["id"]: case for case in list_ble_cases()}

    assert cases["control.unlock"]["verificationDelayMs"] == 1000
    assert cases["control.lock"]["verificationDelayMs"] == 1000
    assert cases["config.soundOn"]["verificationDelayMs"] >= 500
    assert cases["net.configWifiMqtt"]["verificationDelayMs"] >= 1000
    assert BLE_PRESETS["net.configWifiMqtt"]["networkConnectTimeout"] == 60
    assert cases["control.unlock"]["postDelayMs"] >= 1000
    for removed_id in [
        "bind.unbindAll",
        "bind.registerPassword",
        "calibrate.readLockedPosition",
        "calibrate.readUnlockedPosition",
        "control.cancel",
        "control.queryResult",
        "whitelist.addBluetooth",
        "whitelist.addFingerprint",
        "whitelist.deleteAll",
        "whitelist.queryAll",
        "whitelist.queryBluetooth",
        "whitelist.queryFingerprint",
        "restore.voltageCompensation",
        "restore.currentCompensation",
        "access.queryBluetoothRecords",
        "net.configMqttHost",
    ]:
        assert removed_id not in cases


@pytest.mark.skip(reason="BLE 物理闭环用例已删除")
def test_ble_physical_cases_cover_remote_password_configuration_and_digits():
    cases = {case["id"]: case for case in list_ble_cases()}
    expected = {
        "control.door.physical": ("bleRemoteDoor", "远程控制"),
        "whitelist.addPassword.physical": ("mqttPasswordDoor", "白名单"),
        "whitelist.deletePassword.physical": ("mqttPasswordRejected", "白名单"),
        "config.autoLockOn.physical": ("mqttAutoLock", "设备配置"),
        "config.autoLockOff.physical": ("mqttAutoLock", "设备配置"),
        "config.keyboardOff.physical": ("mqttPasswordSilent", "设备配置"),
        "config.keyboardOn.physical": ("mqttPasswordDoor", "设备配置"),
        "config.openTimeout15s.physical": ("mqttOpenTimeout", "设备配置"),
    }
    for case_id, (scenario, category) in expected.items():
        assert cases[case_id]["physicalScenario"] == scenario
        assert cases[case_id]["category"] == category
        assert cases[case_id]["defaultSelected"] is False
        assert cases[case_id]["dangerous"] is False
    assert all(case["category"] != "机械臂物理闭环" for case in cases.values())
    digit_orders = [cases[f"control.oneKeyUnlock.digit{digit}.physical"]["runOrder"] for digit in range(10)]
    assert digit_orders == sorted(digit_orders)
    assert cases["control.lock"]["runOrder"] < digit_orders[0]
    following_order = min(
        case["runOrder"]
        for case in cases.values()
        if case["runOrder"] > cases["control.lock"]["runOrder"]
        and not case.get("physicalScenario")
    )
    assert digit_orders[-1] < following_order
    assert all(
        cases[f"control.oneKeyUnlock.digit{digit}.physical"]["category"] == "远程控制"
        for digit in range(10)
    )


def test_ble_frontend_defines_closure_for_state_changing_operations():
    app_js = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")
    workflows_js = (Path(__file__).resolve().parents[1] / "web" / "ble-workflows.mjs").read_text(encoding="utf-8")
    runtime_py = (Path(__file__).resolve().parents[1] / "automation" / "ble_runtime.py").read_text(encoding="utf-8")

    for case_id in [
        "control.unlock",
        "control.lock",
        "config.setTime",
            "config.setTimezoneEast8",
            "whitelist.replacePassword",
            "net.configWifiMqtt",
        ]:
        assert f'"{case_id}"' in workflows_js

    assert '"wifi.scanOn"' not in workflows_js
    assert '"wifi.scanOff"' not in workflows_js

    assert "bleTlvExists" in workflows_js
    assert "bleTlvContains" in workflows_js
    assert "MQTT 连接成功后查询确认 WiFi/MQTT 配置" in workflows_js
    assert "bleMqttConnected" not in workflows_js
    assert "bleWifiListEmpty" not in workflows_js
    ble_domain_js = (Path(__file__).resolve().parents[1] / "web" / "ble-domain.mjs").read_text(encoding="utf-8")
    assert "bleWifiListEmpty" in ble_domain_js
    assert "ble_network_config_terminal_received" in runtime_py
    assert "runVerificationRequestWithPolling" in app_js
    assert "judgeBleVerificationPayloads" in app_js
    assert "normalizeHexText" in app_js
    assert "0x00|0x1F" in workflows_js
    assert "0x00|0x13|0x21" in workflows_js
    assert "0x00|0x13|0x26" in workflows_js
    assert "calibrate.readUnlockedPosition" not in workflows_js
    assert "calibrate.readLockedPosition" not in workflows_js
    assert "verificationDelayMs" in app_js
    assert "if (!mqttUpgradeCheck && Number(verification.timeoutMs || 0) <= 0) return result;" in app_js
    assert "继续只读查询" in app_js


def test_ble_frontend_leaves_each_switch_case_at_its_verified_target_state():
    app_js = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")
    workflows_js = (Path(__file__).resolve().parents[1] / "web" / "ble-workflows.mjs").read_text(encoding="utf-8")

    assert "buildBleRestorationRequests" in app_js
    assert "result.restorations" in app_js
    assert "judgeRestorations" in app_js
    assert "payload.restorations" in app_js
    assert "RESTORATION_SPECS" not in workflows_js


@pytest.mark.skip(reason="旧 BLE 开关组合已删除")
def test_ble_switch_pairs_run_off_before_on():
    cases = {item["id"]: item for item in list_ble_cases()}
    pairs = [
        ("config.soundOff", "config.soundOn"),
        ("config.autoUnlockOff", "config.autoUnlockOn"),
        ("config.autoLockOff", "config.autoLockOn"),
        ("config.keyboardOff", "config.keyboardOn"),
        ("config.alertsOff", "config.alertsOn"),
        ("config.autoLockOff.physical", "config.autoLockOn.physical"),
        ("config.keyboardOff.physical", "config.keyboardOn.physical"),
    ]

    for off_case, on_case in pairs:
        assert cases[off_case]["runOrder"] < cases[on_case]["runOrder"]
        assert off_case in cases[on_case]["dependencies"]

    assert cases["control.lock"]["dependencies"] == ["control.unlock"]


def test_ble_wifi_scan_and_network_configuration_follow_safe_sequence():
    cases = {case["id"]: case for case in list_ble_cases("002")}
    ordered = ["wifi.scanOn", "wifi.list", "wifi.scanOff", "net.configWifiMqtt"]

    assert [cases[case_id]["runOrder"] for case_id in ordered] == sorted(
        cases[case_id]["runOrder"] for case_id in ordered
    )
    assert cases["wifi.list"]["dependencies"] == ["wifi.scanOn"]
    assert cases["wifi.scanOff"]["dependencies"] == ["wifi.list"]
    assert cases["net.configWifiMqtt"]["dependencies"] == ["wifi.scanOff"]
    assert cases["wifi.scanOn"]["postDelayMs"] >= 2000


@pytest.mark.skip(reason="旧 BLE 全流程依赖已删除")
def test_ble_dependencies_never_cross_automation_suites():
    cases = {item["id"]: item for item in list_ble_cases()}

    for item in cases.values():
        for dependency_id in item["dependencies"]:
            assert set(item["suites"]).issubset(cases[dependency_id]["suites"]), (
                item["id"],
                dependency_id,
            )

    assert cases["config.autoLockOn"]["dependencies"] == ["config.autoLockOff"]
    assert cases["config.keyboardOn"]["dependencies"] == ["config.keyboardOff"]
    assert cases["config.autoLockOn.physical"]["dependencies"] == ["config.autoLockOff.physical"]
    assert cases["config.keyboardOn.physical"]["dependencies"] == ["config.keyboardOff.physical"]


def test_ble_resource_start_uses_fast_update_start_metadata():
    tlv = ble_runtime.build_ble_resource_tlv(
        {},
        {"fileType": 3, "size": 1025, "md5": "00112233445566778899AABBCCDDEEFF"},
    )
    frame = ble_protocol.build_case_request({"command": 0xA4, "tlv": tlv}, {"headerMode": "none"})

    assert frame.command == 0xA4
    assert ble_protocol.bytes_to_hex(frame.data) == "01 01 03 02 04 01 04 00 00 03 10 00 11 22 33 44 55 66 77 88 99 AA BB CC DD EE FF"


def test_ble_resource_push_uses_fast_update_packet_no_and_chunk():
    frame = ble_protocol.build_case_request({"command": 0xA5, "dataHex": "0200AABBCC"}, {"headerMode": "none"})

    assert frame.command == 0xA5
    assert ble_protocol.bytes_to_hex(frame.data) == "02 00 AA BB CC"


def test_ble_resource_packet_rejects_windows_oversized_chunk():
    try:
        ble_runtime.build_ble_resource_chunks({"fileHex": "AA" * 129}, 129)
    except ble_protocol.ProtocolError as exc:
        assert "128" in str(exc)
    else:
        raise AssertionError("oversized BLE resource packet should be rejected")


@pytest.mark.parametrize(
    "case_id",
    [
        "resource.error.a4.empty_file",
        "resource.error.a4.invalid_md5",
        "resource.error.a5.oversized_chunk",
        "resource.error.a6.size_mismatch",
        "resource.error.a6.md5_mismatch",
    ],
)
@pytest.mark.skip(reason="BLE 资源异常用例已删除")
def test_ble_resource_error_cases_validate_offline_without_a_device(case_id):
    result = ble_runtime.run_ble_visual_case({"caseId": case_id, "ble": {"headerMode": "none"}})

    assert result["ok"] is True
    assert result["sent"] is False
    assert result["status"] == "offline-validated"


def test_ble_resource_full_flow_builds_fast_update_frames_and_auto_packets():
    resource = {
        "fileType": 3,
        "size": 130,
        "md5": "00112233445566778899AABBCCDDEEFF",
        "fileHex": "AA" * 130,
    }
    preset = {"command": 0xA4, "resourceFlow": True, "fileType": 3}

    frames = ble_runtime.build_ble_resource_flow_frames(preset, resource, {"headerMode": "none"})

    assert [label for label, _, _ in frames] == [
        "A4 开始传输",
        "A5 发送数据包 #0",
        "A5 发送数据包 #1",
        "A6 结束校验",
    ]
    assert [frame.command for _, frame, _ in frames] == [0xA4, 0xA5, 0xA5, 0xA6]
    assert [wait_reply for _, _, wait_reply in frames] == [True, False, True, True]
    assert frames[1][1].data == bytes.fromhex("00 00") + bytes.fromhex("AA" * 128)
    assert frames[2][1].data == bytes.fromhex("01 00 AA AA")


def test_ble_resource_push_interval_uses_a4_reply_and_safe_defaults():
    messages = [{
        "payload": {
            "command": "0xA4",
            "status": "0x00",
            "tlv": [{"tag": "0x04", "valueHex": "28 00"}],
        },
    }]

    assert ble_runtime.ble_resource_push_interval_ms(messages, 2) == 40
    assert ble_runtime.default_ble_resource_push_interval_ms(0) == 40
    assert ble_runtime.default_ble_resource_push_interval_ms(2) == 40
    assert ble_runtime.default_ble_resource_push_interval_ms(3) == 25


def test_ble_resource_reply_matching_ignores_events_and_prefers_exact_command():
    event = {"payload": {"command": "0x70", "status": "0x00"}}
    generic = {"payload": {"command": "0xFF", "status": "0xAE"}}
    exact = {"payload": {"command": "0xA5", "status": "0x00"}}

    assert ble_runtime.ble_matching_command_messages([event], 0xA5) == []
    assert ble_runtime.ble_matching_command_messages([event, generic, exact], 0xA5) == [exact]
    assert ble_runtime.ble_matching_command_messages([event, generic], 0xA5) == [generic]


def test_ble_resource_flow_is_atomic_and_middle_a5_may_have_no_reply(monkeypatch):
    session = ble_runtime.BleConnectionSession.__new__(ble_runtime.BleConnectionSession)
    session.command_lock = threading.Lock()
    session.device_type = "L002"
    session.write_uuid = "write"
    session.notify_uuid = "notify"
    session.events = []
    session.drain_calls = 0
    calls = []

    def drain():
        session.drain_calls += 1

    def message(command, status="0x00", raw="RX"):
        return {
            "topic": "notify",
            "payload": {
                "command": command,
                "status": status,
                "outerRawHex": raw,
                **({"tlv": [{"tag": "0x04", "valueHex": "28 00"}]} if command == "0xA4" else {}),
            },
        }

    replies = [
        [message("0xA4", raw="A4_RX")],
        [],
        [message("0xA5", raw="A5_LAST_RX")],
        [message("0xA6", raw="A6_RX")],
    ]

    def write_and_collect(frame, timeout, completion_predicate=None, drain_messages=True):
        calls.append({
            "command": frame.command,
            "locked": session.command_lock.locked(),
            "drainMessages": drain_messages,
            "timeout": timeout,
        })
        received = replies[len(calls) - 1]
        return {
            "elapsedMs": 5,
            "published": {"topic": "write", "payload": ble_protocol.frame_summary(frame)},
            "replyTopic": "notify",
            "received": received,
        }

    session._drain_messages = drain
    session._write_and_collect_unlocked = write_and_collect
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)

    result = session.run_resource_flow(
        {"command": 0xA4, "resourceFlow": True, "fileType": 3},
        {
            "fileType": 3,
            "size": 130,
            "md5": "00112233445566778899AABBCCDDEEFF",
            "fileHex": "AA" * 130,
        },
        {"headerMode": "none"},
        1,
    )

    assert result["ok"] is True
    assert [item["command"] for item in calls] == [0xA4, 0xA5, 0xA5, 0xA6]
    assert all(item["locked"] for item in calls)
    assert all(item["drainMessages"] is False for item in calls)
    assert session.drain_calls == 1
    assert result["steps"][1]["status"] == "ok"
    assert result["steps"][1]["received"] == []
    assert result["steps"][0]["pushIntervalMs"] == 40


def test_ble_resource_flow_returns_failed_step_raw_reply_and_elapsed_time(monkeypatch):
    session = ble_runtime.BleConnectionSession.__new__(ble_runtime.BleConnectionSession)
    session.command_lock = threading.Lock()
    session.device_type = "L002"
    session.write_uuid = "write"
    session.notify_uuid = "notify"
    session.events = []
    calls = 0

    def write_and_collect(frame, timeout, completion_predicate=None, drain_messages=True):
        nonlocal calls
        calls += 1
        payload = (
            {
                "command": "0xA4",
                "status": "0x00",
                "outerRawHex": "A4_RX",
                "tlv": [{"tag": "0x04", "valueHex": "28 00"}],
            }
            if calls == 1
            else {
                "command": "0xFF",
                "status": "0xAE",
                "statusText": "设备升级中",
                "outerRawHex": "55 AA AE",
            }
        )
        return {
            "elapsedMs": 7,
            "published": {"topic": "write", "payload": ble_protocol.frame_summary(frame)},
            "replyTopic": "notify",
            "received": [{"topic": "notify", "payload": payload}],
        }

    session._drain_messages = lambda: None
    session._write_and_collect_unlocked = write_and_collect
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)

    result = session.run_resource_flow(
        {"command": 0xA4, "resourceFlow": True, "fileType": 3},
        {
            "fileType": 3,
            "size": 130,
            "md5": "00112233445566778899AABBCCDDEEFF",
            "fileHex": "AA" * 130,
        },
        {"headerMode": "none"},
        1,
    )

    assert result["ok"] is False
    assert "A5 发送数据包 #0" in result["error"]
    assert "status=0xAE（设备升级中）" in result["error"]
    assert result["elapsedMs"] >= 0
    assert result["steps"][-1]["status"] == "failed"
    assert result["steps"][-1]["received"][0]["payload"]["outerRawHex"] == "55 AA AE"
    assert result["steps"][-1]["elapsedMs"] == 7


def test_type_zero_firmware_slot_writes_protocol_type_one():
    resource = {
        "fileType": 0,
        "size": 1,
        "md5": "00112233445566778899AABBCCDDEEFF",
        "fileHex": "AA",
    }
    frames = ble_runtime.build_ble_resource_flow_frames(
        BLE_PRESETS["resource.type0.full"],
        resource,
        {"headerMode": "none"},
    )

    assert frames[0][1].command == 0xA4
    assert ble_protocol.decode_tlv(frames[0][1].data)[0] == {
        "tag": "0x01",
        "length": 1,
        "valueHex": "01",
        "valueText": "\x01",
    }


def test_wifi_firmware_slot_writes_protocol_type_zero():
    resource = {
        "fileType": 1,
        "size": 1,
        "md5": "00112233445566778899AABBCCDDEEFF",
        "fileHex": "AA",
    }
    frames = ble_runtime.build_ble_resource_flow_frames(
        BLE_PRESETS["resource.type1.full"],
        resource,
        {"headerMode": "none"},
    )

    assert ble_protocol.decode_tlv(frames[0][1].data)[0]["valueHex"] == "00"


def test_front_lock_a4_frame_maps_ui_type_zero_to_wire_type_one():
    frames = ble_runtime.build_ble_resource_flow_frames(
        BLE_PRESETS["resource.type0.full"],
        {
            "fileType": 0,
            "size": 179076,
            "md5": "EFD0DC6A222AD4B1DF7BDA9DAFD66B8D",
            "fileHex": "AA",
        },
        {"headerMode": "none"},
    )

    assert frames[0][1].hex == (
        "A4 1B 00 01 01 01 02 04 84 BB 02 00 03 10 "
        "EF D0 DC 6A 22 2A D4 B1 DF 7B DA 9D AF D6 6B 8D 0E"
    )


def test_ble_firmware_resource_flow_defines_version_closure_and_reconnect():
    assert ble_runtime.ble_resource_version_query_preset(0, "L001") == {
        "command": 0x01,
        "dataHex": "0200",
        "versionTag": "0x02",
        "versionName": "蓝牙固件版本",
    }
    assert ble_runtime.ble_resource_version_query_preset(2, "L002") == {
        "command": 0x01,
        "dataHex": "0800",
        "versionTag": "0x08",
        "versionName": "后锁固件版本",
    }
    assert ble_runtime.ble_resource_version_query_preset(1, "L002") == {
        "command": 0x01,
        "dataHex": "0900",
        "versionTag": "0x09",
        "versionName": "WiFi 固件版本",
    }
    assert ble_runtime.ble_resource_version_query_preset(2, "L001") == {
        "command": 0x01,
        "dataHex": "0900",
        "versionTag": "0x09",
        "versionName": "英飞凌固件版本",
    }
    app_js = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")
    runtime_py = (Path(__file__).resolve().parents[1] / "automation" / "ble_runtime.py").read_text(encoding="utf-8")
    assert "reconnect_after_upgrade" in runtime_py
    assert "升级后重新扫描连接并认证" in runtime_py
    assert "firmwareVersionFromFilename(file.name)" in app_js
    assert "bleResourceExpectedVersion" not in app_js
    assert "bleResourceType0Version" not in app_js
    assert "bleResourceType2Version" not in app_js


@pytest.mark.parametrize(
    ("file_type", "a6_has_reply", "expected_reconnects", "waits_for_recovery"),
    [
        (0, False, [(90.0, "升级")], False),
        (2, True, [(90.0, "升级")], True),
    ],
)
def test_firmware_upgrade_waits_for_model_specific_reboot(
    monkeypatch,
    file_type,
    a6_has_reply,
    expected_reconnects,
    waits_for_recovery,
):
    session = ble_runtime.BleConnectionSession.__new__(ble_runtime.BleConnectionSession)
    session.command_lock = threading.Lock()
    session.device_type = "L002"
    session.write_uuid = "write"
    session.notify_uuid = "notify"
    session.events = []
    session._drain_messages = lambda: None
    restart_waits = []
    session.wait_for_device_restart_disconnect = lambda timeout: restart_waits.append(timeout)
    reconnects = []
    sleep_calls = []
    versions = iter(["2.0.37", "2.0.38"])

    def write_and_collect(frame, _timeout, completion_predicate=None, drain_messages=True):
        received = (
            []
            if frame.command == 0xA6 and not a6_has_reply
            else [{
                "topic": "notify",
                "payload": {"command": f"0x{frame.command:02X}", "status": "0x00"},
            }]
        )
        return {
            "elapsedMs": 5,
            "published": {"topic": "write", "payload": ble_protocol.frame_summary(frame)},
            "replyTopic": "notify",
            "received": received,
        }

    def query_version(_preset, _timeout):
        version = next(versions)
        return {
            "version": version,
            "result": {
                "published": {"payload": {"rawHex": "VERSION_TX"}},
                "received": [{"topic": "notify", "payload": {"version": version}}],
                "elapsedMs": 5,
            },
        }

    session._write_and_collect_unlocked = write_and_collect
    session._query_resource_version = query_version
    session.reconnect_after_device_restart = lambda *args: reconnects.append(args)
    monkeypatch.setattr(time, "sleep", lambda seconds: sleep_calls.append(seconds))

    result = session.run_resource_flow(
        {"command": 0xA4, "resourceFlow": True, "fileType": file_type},
        {
            "fileType": file_type,
            "size": 1,
            "md5": "00112233445566778899AABBCCDDEEFF",
            "fileHex": "AA",
            "expectedVersion": "2.0.38",
            "communicationRecoveryDelay": 5,
        },
        {"headerMode": "none"},
        1,
    )

    assert result["ok"] is True
    assert reconnects == expected_reconnects
    recovery_steps = [
        step for step in result["steps"]
        if step["label"] == "升级后等待后锁实际重启断开"
    ]
    assert bool(recovery_steps) is waits_for_recovery
    if waits_for_recovery:
        assert restart_waits == [90.0]
        assert 5 not in sleep_calls
    else:
        assert any(step["label"] == "升级后重新扫描连接并认证" for step in result["steps"])
    assert result["steps"][-1]["actualVersion"] == "2.0.38"


def test_firmware_upgrade_skips_a4_when_device_already_has_target_version():
    session = ble_runtime.BleConnectionSession.__new__(ble_runtime.BleConnectionSession)
    session.command_lock = threading.Lock()
    session.device_type = "L002"
    session.write_uuid = "write"
    session.notify_uuid = "notify"
    session.events = []

    session._query_resource_version = lambda _preset, _timeout: {
        "version": "K002_V20_2.0.26",
        "result": {
            "published": {"topic": "write", "payload": {"command": "0x01", "rawHex": "VERSION_TX"}},
            "received": [{"topic": "notify", "payload": {"command": "0x01", "status": "0x00"}}],
            "elapsedMs": 5,
        },
    }
    session._write_and_collect_unlocked = lambda *_args, **_kwargs: pytest.fail("相同版本不应发送 A4")
    session._drain_messages = lambda: pytest.fail("相同版本不应进入资源传输")

    result = session.run_resource_flow(
        {"command": 0xA4, "resourceFlow": True, "fileType": 0},
        {
            "name": "Release_K002_V20_V2.0.26_1784702292.bin",
            "fileType": 0,
            "size": 163332,
            "md5": "8A116268D5BCB73323CDFA11F1E11BB2",
            "fileHex": "AA",
            "expectedVersion": "K002_V20_2.0.26",
        },
        {"headerMode": "none"},
        1,
    )

    assert result["ok"] is True
    assert result["upgradeSkipped"] is True
    assert result["currentVersion"] == "K002_V20_2.0.26"
    assert result["steps"][-1]["status"] == "already_current"
    assert result["resourceMetadata"] == {
        "name": "Release_K002_V20_V2.0.26_1784702292.bin",
        "fileType": 0,
        "size": 163332,
        "md5": "8A116268D5BCB73323CDFA11F1E11BB2",
        "expectedVersion": "K002_V20_2.0.26",
    }


def test_ble_firmware_types_follow_connected_device_id():
    assert ble_firmware_resource_label(0, "L001") == "蓝牙固件"
    assert ble_firmware_resource_label(1, "L001") == "WiFi 固件"
    assert ble_firmware_resource_label(2, "001") == "英飞凌固件"
    assert ble_firmware_resource_label(0, "K004") == "蓝牙固件"
    assert ble_firmware_resource_label(2, "K004") == "英触摸固件"
    assert ble_firmware_resource_label(0, "L002") == "前锁固件"
    assert ble_firmware_resource_label(1, "L002") == "WiFi 固件"
    assert ble_firmware_resource_label(2, "002") == "后锁固件"
    assert ble_firmware_resource_label(0, "K004_FP") == "蓝牙固件"
    assert ble_firmware_resource_supported(2, "K004_FP") is False
    assert ble_firmware_resource_supported(2, "L002") is True
    assert ble_runtime.ble_resource_requires_reconnect(0) is True
    assert ble_runtime.ble_resource_requires_reconnect(2) is False


@pytest.mark.skip(reason="BLE 重启用例已删除")
def test_ble_reboot_reconnects_same_session_after_command(monkeypatch):
    class FakeSession:
        def __init__(self):
            self.events = []
            self.reconnects = []

        def write_and_wait(self, frame, timeout):
            return {
                "ok": True,
                "elapsedMs": 10,
                "published": {"topic": "BLE GATT Write", "payload": ble_protocol.frame_summary(frame)},
                "replyTopic": "BLE Notify",
                "received": [{"topic": "BLE Notify", "payload": {"command": "0xB0", "status": "0x00"}}],
            }

        def reconnect_after_device_restart(self, timeout, action_name):
            self.reconnects.append((timeout, action_name))

    session = FakeSession()
    with ble_runtime.BLE_SESSIONS_LOCK:
        ble_runtime.BLE_SESSIONS["reboot-session"] = session
    try:
        result = ble_runtime.run_ble_visual_case({
            "caseId": "restore.reboot",
            "uuid": "123456",
            "sessionId": "reboot-session",
            "timeout": 1,
            "ble": {"headerMode": "none"},
        })
    finally:
        with ble_runtime.BLE_SESSIONS_LOCK:
            ble_runtime.BLE_SESSIONS.pop("reboot-session", None)

    assert session.reconnects == [(90.0, "设备重启")]
    assert result["steps"][0]["label"] == "设备重启后重新扫描连接并认证"
    assert BLE_PRESETS["restore.reboot"]["reconnectAfterCommand"] is True


@pytest.mark.parametrize(
    ("case_id", "expected_raw"),
    [
        (
            "restore.factoryConfig",
            "55 AA 0F 12 00 00 00 30 B0 0B 00 01 01 01 02 06 31 32 33 34 35 36 B9 D2",
        ),
        (
            "restore.reboot",
            "55 AA 0F 12 00 00 00 30 B0 0B 00 01 01 02 02 06 31 32 33 34 35 36 BA D2",
        ),
    ],
)
@pytest.mark.skip(reason="BLE 恢复与重启用例已删除")
def test_ble_restore_commands_include_device_sn(case_id, expected_raw):
    built = ble_runtime.build_ble_message({
        "caseId": case_id,
        "uuid": "123456",
        "ble": {"headerMode": "none"},
    })

    assert built["payload"]["rawHex"] == expected_raw


@pytest.mark.skip(reason="BLE 重启用例已删除")
def test_ble_reboot_packet_error_does_not_trigger_reconnect():
    class FakeSession:
        def __init__(self):
            self.events = []
            self.reconnects = []

        def write_and_wait(self, frame, timeout):
            return {
                "ok": True,
                "elapsedMs": 10,
                "published": {"topic": "BLE GATT Write", "payload": ble_protocol.frame_summary(frame)},
                "replyTopic": "BLE Notify",
                "received": [{
                    "topic": "BLE Notify",
                    "payload": {"command": "0xB0", "status": "0x01", "statusText": "数据包错误"},
                }],
            }

        def reconnect_after_device_restart(self, timeout, action_name):
            self.reconnects.append((timeout, action_name))

    session = FakeSession()
    with ble_runtime.BLE_SESSIONS_LOCK:
        ble_runtime.BLE_SESSIONS["failed-reboot-session"] = session
    try:
        result = ble_runtime.run_ble_visual_case({
            "caseId": "restore.reboot",
            "uuid": "123456",
            "sessionId": "failed-reboot-session",
            "timeout": 1,
            "ble": {"headerMode": "none"},
        })
    finally:
        with ble_runtime.BLE_SESSIONS_LOCK:
            ble_runtime.BLE_SESSIONS.pop("failed-reboot-session", None)

    assert session.reconnects == []
    assert result["received"][0]["payload"]["status"] == "0x01"


@pytest.mark.parametrize("mqtt_connected", [True, False])
def test_ble_wifi_mqtt_config_waits_for_terminal_event_before_query(mqtt_connected):
    class FakeSession:
        manufacturer_id = 4
        def __init__(self):
            self.events = []
            self.timeout = 0
            self.predicate = None

        def write_and_collect_with_keepalive(self, frame, timeout, completion_predicate):
            self.timeout = timeout
            self.predicate = completion_predicate
            progress = [{
                "topic": "BLE Notify",
                "payload": {
                    "command": "0x70",
                    "status": "0x00",
                    "networkEvent": {
                        "code": "0x07" if mqtt_connected else "0x04",
                        "text": "MQTT连接成功" if mqtt_connected else "网络连接成功，已成功分配ip",
                        "mqttConnected": mqtt_connected,
                    },
                },
            }]
            return {
                "ok": True,
                "elapsedMs": 10,
                "published": {"topic": "BLE GATT Write", "payload": ble_protocol.frame_summary(frame)},
                "replyTopic": "BLE Notify",
                "received": progress,
            }

    session = FakeSession()
    with ble_runtime.BLE_SESSIONS_LOCK:
        ble_runtime.BLE_SESSIONS["net-session"] = session
    try:
        result = ble_runtime.run_ble_visual_case({
            "caseId": "net.configWifiMqtt",
            "sessionId": "net-session",
            "timeout": 1,
            "ble": {"headerMode": "none"},
            "netMqtt": {"wifiSsid": "LAB", "mqttHost": "192.168.1.20"},
        })
    finally:
        with ble_runtime.BLE_SESSIONS_LOCK:
            ble_runtime.BLE_SESSIONS.pop("net-session", None)

    assert session.timeout == 60
    assert session.predicate is ble_runtime.ble_network_config_terminal_received
    assert result["ok"] is mqtt_connected
    if not mqtt_connected:
        assert "设备最后上报：网络连接成功，已成功分配ip（0x04）" in result["error"]


def test_ble_wifi_mqtt_config_uses_last_terminal_network_event():
    class FakeSession:
        manufacturer_id = 4
        events = []

        def write_and_collect_with_keepalive(self, frame, timeout, completion_predicate):
            return {
                "ok": True,
                "elapsedMs": 10,
                "published": {"topic": "BLE GATT Write", "payload": ble_protocol.frame_summary(frame)},
                "replyTopic": "BLE Notify",
                "received": [
                    {"topic": "BLE Notify", "payload": {"command": "0x17", "status": "0x00"}},
                    {
                        "topic": "BLE Notify",
                        "payload": {
                            "command": "0x70",
                            "status": "0x00",
                            "networkEvent": {
                                "code": "0xF1",
                                "text": "网络连接超时",
                                "mqttConnected": False,
                            },
                        },
                    },
                    {"topic": "BLE Notify", "payload": {"command": "0xFF", "status": "0x03"}},
                ],
            }

    with ble_runtime.BLE_SESSIONS_LOCK:
        ble_runtime.BLE_SESSIONS["net-terminal-session"] = FakeSession()
    try:
        result = ble_runtime.run_ble_visual_case({
            "caseId": "net.configWifiMqtt",
            "sessionId": "net-terminal-session",
            "timeout": 1,
            "ble": {"headerMode": "none"},
            "netMqtt": {"wifiSsid": "LAB", "mqttHost": "192.168.1.20"},
        })
    finally:
        with ble_runtime.BLE_SESSIONS_LOCK:
            ble_runtime.BLE_SESSIONS.pop("net-terminal-session", None)

    assert result["ok"] is False
    assert result["error"] == "设备最后上报：网络连接超时（0xF1），未执行配置回查"
    assert [message["payload"]["command"] for message in result["received"]] == ["0x17", "0x70"]
    assert result["networkProgress"] == [{
        "code": "0xF1",
        "text": "网络连接超时",
        "mqttConnected": False,
    }]
    failure_inner = ble_protocol.build_response(0x70, 0, ble_protocol.tlv(0x01, 0xF1), b"")
    failure_outer = ble_protocol.build_response(
        0x0F,
        0,
        ble_protocol.OUTER_P3_TRANSPARENT + failure_inner,
        ble_protocol.HEADER_55AA,
    )
    rendered = reporting.render_ble_frame_exchange_text({
        "name": "配置 WiFi 和 MQTT",
        "sent": {"payload": {"rawHex": "CONFIG_TX"}},
        "received": [{
            "payload": {
                **ble_protocol.parse_outer_response(failure_outer).as_dict(),
                "outerRawHex": ble_protocol.bytes_to_hex(failure_outer),
            },
        }],
    })
    assert "设备上报网络连接超时（code=0xF1）" in rendered


def test_ble_network_config_wait_releases_command_lock_for_keepalive(monkeypatch):
    session = ble_runtime.BleConnectionSession.__new__(ble_runtime.BleConnectionSession)
    session.command_lock = threading.Lock()
    session.messages = queue.Queue()
    session.write_uuid = "write"
    session.notify_uuid = "notify"
    lock_states = []
    session._drain_messages = lambda: None
    session._write = lambda _frame: None
    session._submit = lambda _coroutine: lock_states.append(("write", session.command_lock.locked()))

    def collect(_messages, _timeout, _predicate):
        lock_states.append(("collect", session.command_lock.locked()))
        return []

    monkeypatch.setattr(ble_runtime, "collect_ble_messages", collect)
    frame = ble_protocol.build_case_request({"command": 0x17, "dataHex": "010100"}, {"headerMode": "none"})

    session.write_and_collect_with_keepalive(frame, 60, ble_runtime.ble_network_config_terminal_received)

    assert lock_states == [("write", True), ("collect", False)]


def test_ble_network_config_filters_only_pre_success_status_events():
    def message(code, command="0x70"):
        payload = {"command": command, "status": "0x00"}
        if command == "0x70":
            payload["networkEvent"] = {
                "code": code,
                "text": code,
                "mqttConnected": code == "0x07",
            }
        return {"topic": "notify", "payload": payload}

    messages = [
        message("", "0x17"),
        message("0x05"),
        message("0x02"),
        message("0x71"),
        message("0x77"),
        message("0x07"),
    ]
    filtered = ble_runtime.ble_filter_network_config_messages(messages)

    assert [item["payload"]["command"] for item in filtered] == ["0x17", "0x70"]
    assert filtered[-1]["payload"]["networkEvent"]["code"] == "0x07"
    failure_messages = [message("", "0x17"), message("0x02"), message("0xF2"), message("", "0xFF")]
    filtered_failure = ble_runtime.ble_filter_network_config_messages(failure_messages)
    assert [item["payload"]["command"] for item in filtered_failure] == ["0x17", "0x70"]
    assert filtered_failure[-1]["payload"]["networkEvent"]["code"] == "0xF2"


def test_ble_network_config_completion_uses_terminal_network_status():
    def network_frame(code):
        inner = ble_protocol.build_response(0x70, 0, ble_protocol.tlv(0x01, code), b"")
        return ble_protocol.build_response(
            0x0F,
            0,
            ble_protocol.OUTER_P3_TRANSPARENT + inner,
            ble_protocol.HEADER_55AA,
        )

    assert ble_runtime.ble_network_config_terminal_received([network_frame(0x04)]) is False
    assert ble_runtime.ble_network_config_terminal_received([network_frame(0x07)]) is True
    assert ble_runtime.ble_network_config_terminal_received([network_frame(0xF1)]) is True


def test_ble_version_from_result_reads_tlv_text():
    result = {
        "received": [{
            "payload": {
                "tlv": [{"tag": "0x02", "valueHex": "31 2E 32 2E 33", "valueText": "1.2.3"}],
            },
        }],
    }

    assert ble_runtime.ble_version_from_result(result, "0x02") == "1.2.3"


def test_ble_response_decodes_wifi_list_and_network_state():
    wifi_data = bytes([
        11,
        0xD8, 0x5F, 0x77, 0xEA, 0x8B, 0xD8,
        0xC4,
        0x03,
        *b"QA1",
    ])
    wifi = ble_protocol.build_response(0x1A, 0, wifi_data, b"")
    wifi_payload = ble_protocol.parse_response(wifi, b"").as_dict()

    assert wifi_payload["wifiList"] == [{
        "ssid": "QA1",
        "bssid": "D8:5F:77:EA:8B:D8",
        "rssi": -60,
        "security": 3,
        "securityText": "WPA2_PSK",
        "rawHex": "0B D8 5F 77 EA 8B D8 C4 03 51 41 31",
    }]

    network_data = ble_protocol.tlv(0x04, bytes([0x07]) + bytes([192, 168, 1, 10]) + bytes([255, 255, 255, 0]) + bytes([192, 168, 1, 1]) + bytes([8, 8, 8, 8]) + bytes([1, 1, 1, 1]))
    network = ble_protocol.build_response(0x01, 0, network_data, b"")
    network_payload = ble_protocol.parse_response(network, b"").as_dict()

    assert network_payload["networkState"]["mqttConnected"] is True
    assert network_payload["networkState"]["code"] == "0x07"
    assert network_payload["networkState"]["text"] == "MQTT连接成功"
    assert network_payload["networkState"]["ip"] == "192.168.1.10"

    event = ble_protocol.build_response(0x70, 0, ble_protocol.tlv(0x01, 0x07), b"")
    event_payload = ble_protocol.parse_response(event, b"").as_dict()

    assert event_payload["networkEvent"] == {
        "code": "0x07",
        "text": "MQTT连接成功",
        "wifiConnected": True,
        "mqttConnected": True,
    }


@pytest.mark.skip(reason="旧 BLE 协议项已删除")
def test_ble_presets_match_v12_document_payload_shapes():
    assert ble_runtime.build_ble_message({"caseId": "devInfo.queryBattery", "ble": {"headerMode": "none"}})["payload"]["dataHex"] == "0B 00"
    assert ble_runtime.build_ble_message({"caseId": "config.queryAlerts", "ble": {"headerMode": "none"}})["payload"]["dataHex"] == "16 00"
    assert ble_runtime.build_ble_message({"caseId": "wifi.scanOn", "ble": {"headerMode": "none"}})["payload"]["dataHex"] == "01"
    assert ble_runtime.build_ble_message({"caseId": "access.queryRecords", "ble": {"headerMode": "none"}})["payload"]["dataHex"] == "00 00 FF 00 00 00 00 00 00 00 00 00 00 00 00"
    assert ble_runtime.build_ble_message({"caseId": "whitelist.queryPassword", "ble": {"headerMode": "none"}})["payload"]["dataHex"] == "00 00 00 06 31 32 33 34 35 36"
    add_password = ble_runtime.build_ble_message({"caseId": "whitelist.addPassword", "ble": {"headerMode": "none"}})["payload"]["dataHex"]
    assert add_password.startswith("00 00 00 00 00 00 00 00 00 00 00")
    assert "00 00 06 31 32 33 34 35 36" in add_password
    update_password = ble_runtime.build_ble_message({"caseId": "whitelist.updatePassword", "ble": {"headerMode": "none"}})["payload"]["dataHex"]
    assert "31 32 33 34 35 36" in update_password
    assert "03 55 70 64" in update_password
    replace_password = ble_runtime.build_ble_message({"caseId": "whitelist.replacePassword", "ble": {"headerMode": "none"}})["payload"]["dataHex"]
    assert replace_password.startswith("06 31 32 33 34 35 36")
    assert "31 33 35 37 39 30" in replace_password


def test_custom_ble_case_builds_and_runs_only_from_validated_request_preset(monkeypatch, tmp_path):
    from automation import custom_case_catalog
    monkeypatch.setattr(custom_case_catalog, "CATALOG_PATH", tmp_path / "custom_cases.json")
    request = {
        "caseId": "custom.ble.nfc",
        "sessionId": "custom-session",
        "timeout": 1,
        "ble": {"headerMode": "none"},
        "customBlePreset": {
            "command": 0x10,
            "dataHex": "0104AABBCCDD",
            "expectedStatus": "0x00",
            "expectedDataHex": "00FF",
            "requiredCapabilities": ["credential.nfc"],
        },
    }
    custom_case_catalog.save_custom_case_catalog({"protocol": "ble", "catalog": {"cases": [
        {"id": request["caseId"], "title": "离线构帧", **request["customBlePreset"]},
    ]}})
    built = ble_runtime.build_ble_message(request)
    assert built["payload"]["command"] == "0x10"
    assert built["payload"]["dataHex"] == "01 04 AA BB CC DD"

    class FakeSession:
        events = []

        def write_and_wait(self, frame, timeout):
            return {
                "ok": True,
                "elapsedMs": 8,
                "published": {"topic": "BLE GATT Write", "payload": ble_protocol.frame_summary(frame)},
                "replyTopic": "BLE Notify",
                "received": [{"topic": "BLE Notify", "payload": {"command": "0x10", "status": "0x00", "dataHex": "00 FF"}}],
            }

    with ble_runtime.BLE_SESSIONS_LOCK:
        ble_runtime.BLE_SESSIONS["custom-session"] = FakeSession()
    try:
        result = ble_runtime.run_ble_visual_case(request)
    finally:
        with ble_runtime.BLE_SESSIONS_LOCK:
            ble_runtime.BLE_SESSIONS.pop("custom-session", None)

    assert result["ok"] is True
    assert result["published"]["payload"]["command"] == "0x10"


def test_custom_ble_case_rejects_invalid_hex_before_device_write(monkeypatch, tmp_path):
    from automation import custom_case_catalog
    monkeypatch.setattr(custom_case_catalog, "CATALOG_PATH", tmp_path / "custom_cases.json")
    custom_case_catalog.save_custom_case_catalog({"protocol": "ble", "catalog": {"cases": [
        {"id": "custom.ble.bad", "title": "离线 HEX 校验", "command": "10"},
    ]}})
    with pytest.raises(ble_protocol.ProtocolError, match="偶数位 HEX"):
        ble_runtime.build_ble_message({
            "caseId": "custom.ble.bad",
            "ble": {"headerMode": "none"},
            "customBlePreset": {"command": "10", "dataHex": "ABC"},
        })


@pytest.mark.skip(reason="BLE 密码权限用例已删除")
def test_ble_password_whitelist_limit_variants_are_explicit_cases():
    cases = {case["id"]: case for case in list_ble_cases()}
    expected = {
        "whitelist.addPassword.effectiveTime": ("246801", "新增生效时间密码权限"),
        "whitelist.addPassword.count": ("246802", "新增次数生效密码权限"),
        "whitelist.addPassword.period": ("246803", "新增时段1生效密码权限"),
        "whitelist.addPassword.period2": ("246804", "新增时段2生效密码权限"),
        "whitelist.addPassword.period3": ("246805", "新增时段3生效密码权限"),
        "whitelist.addPassword.week": ("246806", "新增周重复密码权限"),
        "whitelist.addPassword.combined": ("246807", "新增全部周期组合密码权限"),
    }

    for case_id, (password, title) in expected.items():
        assert case_id in cases
        assert cases[case_id]["category"] == "白名单"
        assert cases[case_id]["title"] == title
        assert cases[case_id]["suites"] == ["protocol", "full"]
        payload = ble_runtime.build_ble_message({"caseId": case_id, "ble": {"headerMode": "none"}})["payload"]["dataHex"]
        query = ble_runtime.build_ble_message({"caseId": f"{case_id}.query", "ble": {"headerMode": "none"}})["payload"]["dataHex"]
        assert password.encode().hex(" ").upper() in payload
        assert password.encode().hex(" ").upper() in query

    effective_time = ble_runtime.build_ble_message({"caseId": "whitelist.addPassword.effectiveTime", "ble": {"headerMode": "none"}})["payload"]["dataHex"].replace(" ", "")
    count = ble_runtime.build_ble_message({"caseId": "whitelist.addPassword.count", "ble": {"headerMode": "none"}})["payload"]["dataHex"].replace(" ", "")
    period = ble_runtime.build_ble_message({"caseId": "whitelist.addPassword.period", "ble": {"headerMode": "none"}})["payload"]["dataHex"].replace(" ", "")
    period2 = ble_runtime.build_ble_message({"caseId": "whitelist.addPassword.period2", "ble": {"headerMode": "none"}})["payload"]["dataHex"].replace(" ", "")
    period3 = ble_runtime.build_ble_message({"caseId": "whitelist.addPassword.period3", "ble": {"headerMode": "none"}})["payload"]["dataHex"].replace(" ", "")
    week = ble_runtime.build_ble_message({"caseId": "whitelist.addPassword.week", "ble": {"headerMode": "none"}})["payload"]["dataHex"].replace(" ", "")
    combined = ble_runtime.build_ble_message({"caseId": "whitelist.addPassword.combined", "ble": {"headerMode": "none"}})["payload"]["dataHex"].replace(" ", "")

    assert effective_time.startswith("00C7A56500004C88670000000000000000")
    assert count[58:64] == "030010"
    assert period[20:34] == "0080700020FD00"
    assert period[62:64] == "02"
    assert period2[32:46] == "00B09A00C0A800"
    assert period2[62:64] == "04"
    assert period3[44:58] == "0020FD00300B01"
    assert period3[62:64] == "08"
    assert week[20:22] == "2A"
    assert week[62:64] == "01"
    assert combined.startswith("00C7A56500004C8867002A80700020FD00")
    assert combined[58:62] == "0300"
    assert combined[62:64] == "1F"


def test_ble_wifi_mqtt_config_uses_request_values():
    built = ble_runtime.build_ble_message({
        "modelId": "002",
        "caseId": "net.configWifiMqtt",
        "ble": {"headerMode": "none"},
        "netMqtt": {
            "wifiSsid": "LAB-WIFI",
            "wifiPassword": "wifi-pass",
            "mqttHost": "192.168.1.20",
            "mqttPort": 1884,
            "mqttUsername": "u1",
            "mqttPassword": "p1",
            "keepAlive": 45,
        },
    })["payload"]["dataHex"]

    assert "08 4C 41 42 2D 57 49 46 49" in built
    assert "0C 31 39 32 2E 31 36 38 2E 31 2E 32 30" in built
    assert "02 5C 07" in built
    assert "02 2D 00" in built


def test_ble_notify_fragments_are_coalesced_before_bcc_parse():
    inner = ble_protocol.build_response(0x1A, 0, bytes.fromhex("01 02 03 04 05 06 07 08 09"), b"")
    outer = ble_protocol.build_response(
        0x0F,
        0,
        ble_protocol.OUTER_P3_TRANSPARENT + inner,
        ble_protocol.HEADER_55AA,
    )
    chunks = [outer[:8], outer[8:15], outer[15:]]

    assert ble_runtime.coalesce_ble_notify_frames(chunks) == [outer]


def test_ble_message_collection_waits_for_delayed_notify_fragments():
    inner = ble_protocol.build_response(0x1A, 0, bytes(range(96)), b"")
    outer = ble_protocol.build_response(
        0x0F,
        0,
        ble_protocol.OUTER_P3_TRANSPARENT + inner,
        ble_protocol.HEADER_55AA,
    )
    messages: queue.Queue[bytes] = queue.Queue()
    messages.put(outer[:40])

    def publish_tail():
        time.sleep(0.04)
        messages.put(outer[40:80])
        time.sleep(0.04)
        messages.put(outer[80:])

    publisher = threading.Thread(target=publish_tail)
    publisher.start()
    collected = ble_runtime.collect_ble_messages(messages, 1)
    publisher.join()

    assert ble_runtime.coalesce_ble_notify_frames(collected) == [outer]


def test_ble_message_collection_waits_until_terminal_network_event():
    accepted_inner = ble_protocol.build_response(0x17, 0, ble_protocol.tlv(0x02, "LAB"), b"")
    wifi_inner = ble_protocol.build_response(0x70, 0, ble_protocol.tlv(0x01, 0x04), b"")
    mqtt_inner = ble_protocol.build_response(0x70, 0, ble_protocol.tlv(0x01, 0x07), b"")
    frames = [
        ble_protocol.build_response(0x0F, 0, ble_protocol.OUTER_P3_TRANSPARENT + inner, ble_protocol.HEADER_55AA)
        for inner in (accepted_inner, wifi_inner, mqtt_inner)
    ]
    messages: queue.Queue[bytes] = queue.Queue()
    messages.put(frames[0])

    def publish_progress():
        time.sleep(0.03)
        messages.put(frames[1])
        time.sleep(0.03)
        messages.put(frames[2])

    publisher = threading.Thread(target=publish_progress)
    publisher.start()
    collected = ble_runtime.collect_ble_messages(messages, 1, ble_runtime.ble_network_config_terminal_received)
    publisher.join()

    assert ble_runtime.coalesce_ble_notify_frames(collected) == frames
    assert ble_runtime.ble_network_config_terminal_received(collected) is True


def test_ble_report_lists_all_closure_frames_and_no_reply():
    record = {
        "sent": {
            "payload": {
                "rawHex": "MAIN_TX",
                "preparations": [{"label": "prepare", "sentFrame": "PREP_TX", "receivedFrame": "PREP_RX"}],
                "verifications": [{"label": "verify", "sentFrame": "VERIFY_TX", "receivedFrame": ""}],
            }
        },
        "received": [{"payload": {"outerRawHex": "MAIN_RX", "rawHex": "INNER_RX", "tlv": []}}],
    }

    assert reporting.ble_sent_frame(record) == "PREP_TX | MAIN_TX | VERIFY_TX"
    assert reporting.ble_reply_frame(record) == "PREP_RX | MAIN_RX | 无"
    exchange = reporting.render_ble_frame_exchange_text(record)
    assert "完整发送帧: PREP_TX" in exchange
    assert "完整返回帧: 无" in exchange
    assert "解析：平台向设备发送prepare指令" in exchange


def test_ble_report_reply_meaning_includes_plain_device_version():
    reply_inner = ble_protocol.build_response(
        0x01,
        0,
        ble_protocol.tlv(0x02, "K002_V20_2.0.26"),
        b"",
    )
    reply_outer = ble_protocol.build_response(
        0x0F,
        0,
        ble_protocol.OUTER_P3_TRANSPARENT + reply_inner,
        ble_protocol.HEADER_55AA,
    )
    record = {
        "name": "查询设备版本",
        "sent": {"payload": {"rawHex": "55 AA 0F 07 00 00 00 30 01 02 00 02 00 01 C9"}},
        "received": [{
            "payload": {
                **ble_protocol.parse_outer_response(reply_outer).as_dict(),
                "outerRawHex": ble_protocol.bytes_to_hex(reply_outer),
            },
        }],
    }

    rendered = reporting.render_ble_frame_exchange_text(record)

    assert "设备版本：K002_V20_2.0.26" in rendered
    assert "设备返回查询设备版本成功（status=0x00）" in rendered


def test_ble_report_reply_meaning_shows_binding_state_without_numeric_tlv_noise():
    reply_inner = ble_protocol.build_response(
        0x01,
        0,
        ble_protocol.tlv(0x05, 0x00),
        b"",
    )
    reply_outer = ble_protocol.build_response(
        0x0F,
        0,
        ble_protocol.OUTER_P3_TRANSPARENT + reply_inner,
        ble_protocol.HEADER_55AA,
    )
    record = {
        "name": "查询绑定状态",
        "sent": {"payload": {"rawHex": "55 AA 0F 09 00 00 00 30 01 02 00 05 00 06 C9"}},
        "received": [{
            "payload": {
                **ble_protocol.parse_outer_response(reply_outer).as_dict(),
                "outerRawHex": ble_protocol.bytes_to_hex(reply_outer),
            },
        }],
    }

    rendered = reporting.render_ble_frame_exchange_text(record)

    assert "绑定状态：未绑定" in rendered
    assert "0x05: 十进制 0" not in rendered
    assert "0x05：十进制 0" not in rendered


def test_ble_report_marks_command_supported_when_business_success_follows_generic_error():
    generic_error = ble_protocol.build_response(0xFF, 0x03, b"", b"")
    door_data = ble_protocol.tlv(0x0D, bytes.fromhex("0000000000"))
    business_success = ble_protocol.build_response(0x01, 0x00, door_data, b"")
    replies = [
        ble_protocol.build_response(
            0x0F,
            0x00,
            ble_protocol.OUTER_P3_TRANSPARENT + inner,
            ble_protocol.HEADER_55AA,
        )
        for inner in (generic_error, business_success)
    ]
    record = {
        "name": "查询门状态",
        "sent": {"payload": {"rawHex": "DOOR_TX"}},
        "received": [
            {
                "payload": {
                    **ble_protocol.parse_outer_response(reply).as_dict(),
                    "outerRawHex": ble_protocol.bytes_to_hex(reply),
                },
            }
            for reply in replies
        ],
    }

    rendered = reporting.render_ble_frame_exchange_text(record)

    assert "设备返回查询门状态成功（status=0x00）；门状态：门已关" in rendered
    assert "通用状态" not in rendered


def test_ble_report_includes_physical_action_frames_and_deduplicates_main_request():
    unlock_tx = "55 AA 0F 0A 00 00 00 30 06 03 00 01 01 01 04 CA"
    unlock_rx = "55 AA 0F 00 0B 00 00 00 30 06 00 03 00 01 01 01 04 CB"
    lock_tx = "55 AA 0F 0A 00 00 00 30 06 03 00 01 01 02 07 CA"
    lock_rx = "55 AA 0F 00 0B 00 00 00 30 06 00 03 00 01 01 02 07 CB"
    record = {
        "name": "远程开关门",
        "sent": {"payload": {"rawHex": unlock_tx}},
        "received": [{
            "actions": [
                {
                    "kind": "ble",
                    "name": "BLE 远程开锁",
                    "payload": {"rawHex": unlock_tx},
                    "received": [{"payload": {"outerRawHex": unlock_rx}}],
                },
                {
                    "kind": "ble",
                    "name": "BLE 远程关锁",
                    "payload": {"rawHex": lock_tx},
                    "received": [{"payload": {"outerRawHex": lock_rx}}],
                },
            ]
        }],
    }

    exchanges = reporting.ble_frame_exchanges(record)
    assert [item["sent"] for item in exchanges] == [unlock_tx, lock_tx]
    rendered = reporting.render_ble_frame_exchange_text(record)
    assert "发送远程开锁" in rendered
    assert "设备返回远程开锁成功（status=0x00）" in rendered
    assert "发送远程关锁" in rendered
    assert f"完整返回帧: {lock_rx}" in rendered


def test_ble_report_renders_every_resource_step_without_duplicate_main_frame():
    record = {
        "name": "资源传输完整流程",
        "sent": {
            "payload": {
                "rawHex": "A4_TX",
                "steps": [
                    {
                        "label": "A4 开始传输",
                        "waitReply": True,
                        "status": "ok",
                        "sentFrame": {"rawHex": "A4_TX"},
                        "received": [{"payload": {"outerRawHex": "A4_RX"}}],
                        "elapsedMs": 12,
                        "pushIntervalMs": 40,
                    },
                    {
                        "label": "A5 发送数据包 #0",
                        "waitReply": False,
                        "status": "failed",
                        "sentFrame": {"rawHex": "A5_TX"},
                        "received": [{
                            "payload": {
                                "command": "0xFF",
                                "status": "0xAE",
                                "statusText": "设备升级中",
                                "outerRawHex": "A5_RX_AE",
                            },
                        }],
                        "elapsedMs": 38,
                        "error": "资源传输步骤失败：A5 发送数据包 #0 status=0xAE（设备升级中）",
                    },
                ],
            },
        },
        "received": [],
    }

    exchanges = reporting.ble_frame_exchanges(record)
    rendered = reporting.render_ble_frame_exchange_text(record)

    assert [item["sent"] for item in exchanges] == ["A4_TX", "A5_TX"]
    assert rendered.count("完整发送帧: A4_TX") == 1
    assert "完整返回帧: A5_RX_AE" in rendered
    assert "status=0xAE" in rendered
    assert "设备升级中" in rendered
    assert "耗时=38ms" not in rendered
    assert "设备要求最小推送间隔=40ms" not in rendered


def test_ble_connect_rescans_when_sn_is_provided_even_with_stale_address(monkeypatch):
    calls = []

    def fake_scan(request):
        calls.append(request)
        return {"devices": [{"matched": True, "address": "D8:5F:77:EA:8B:D8", "isSmartLock": True, "sn": "114C27"}]}

    monkeypatch.setattr(ble_runtime, "scan_ble_devices", fake_scan)

    resolved = ble_runtime.resolve_ble_address_from_sn({"address": "OLD", "scanSn": "114C27", "scanTimeout": 8})

    assert calls
    assert resolved["address"] == "D8:5F:77:EA:8B:D8"
    assert resolved["matchedDevice"]["sn"] == "114C27"


def test_physical_ble_scan_error_names_device_uuid(monkeypatch):
    monkeypatch.setattr(ble_runtime, "scan_ble_devices", lambda _request: {"devices": []})

    with pytest.raises(ble_protocol.ProtocolError, match="未扫描到与设备 UUID 114C27 匹配"):
        ble_runtime.resolve_ble_address_from_sn({"scanSn": "114C27", "targetLabel": "设备 UUID"})


def test_require_ble_session_returns_only_connected_authenticated_healthy_session():
    class FakeSharedSession:
        def status(self):
            return {
                "connected": True,
                "authenticated": True,
                "heartbeatHealthy": True,
            }

    session = FakeSharedSession()
    with ble_runtime.BLE_SESSIONS_LOCK:
        ble_runtime.BLE_SESSIONS["shared-session"] = session
    try:
        assert ble_runtime.require_ble_session("shared-session") is session
    finally:
        with ble_runtime.BLE_SESSIONS_LOCK:
            ble_runtime.BLE_SESSIONS.pop("shared-session", None)


def test_ble_session_auto_reconnects_before_command_and_rechecks_health():
    class RecoverableSession:
        def __init__(self):
            self.health_checks = 0
            self.reconnects = []
            self.address = "D8:5F:77:EA:8B:D8"

        def ensure_healthy(self):
            self.health_checks += 1
            if self.health_checks == 1:
                raise ble_protocol.ProtocolError("BLE 连接已断开")

        def reconnect_after_device_restart(self, timeout, action_name):
            self.reconnects.append((timeout, action_name))

    session = RecoverableSession()

    recovery = ble_runtime.ensure_ble_session_with_reconnect(session, 30)

    assert session.health_checks == 2
    assert session.reconnects == [(30.0, "自动恢复")]
    assert recovery["status"] == "ok"
    assert recovery["reason"] == "BLE 连接已断开"
    assert recovery["address"] == "D8:5F:77:EA:8B:D8"


def test_ble_auto_reconnect_failure_returns_stop_batch_result():
    class BrokenSession:
        write_uuid = "write"
        notify_uuid = "notify"
        events = []

        def ensure_healthy(self):
            raise ble_protocol.ProtocolError("BLE 连接已断开")

        def reconnect_after_device_restart(self, timeout, action_name):
            raise ble_protocol.ProtocolError("重新扫描后仍未找到设备")

    with ble_runtime.BLE_SESSIONS_LOCK:
        ble_runtime.BLE_SESSIONS["broken-session"] = BrokenSession()
    try:
        result = ble_runtime.run_ble_visual_case({
            "caseId": "config.soundOn",
            "sessionId": "broken-session",
            "timeout": 1,
            "ble": {"headerMode": "none"},
        })
    finally:
        with ble_runtime.BLE_SESSIONS_LOCK:
            ble_runtime.BLE_SESSIONS.pop("broken-session", None)

    assert result["ok"] is False
    assert result["stopBatch"] is True
    assert result["errorCode"] == "BLE_AUTO_RECONNECT_FAILED"
    assert "BLE 自动重连失败" in result["error"]
    assert "BLE 连接已断开" in result["error"]
    assert "重新扫描后仍未找到设备" in result["error"]


def test_ble_report_includes_successful_auto_reconnect_step():
    record = {
        "name": "查询设备状态",
        "sent": {
            "payload": {
                "rawHex": "MAIN_TX",
                "connectionRecovery": {
                    "status": "ok",
                    "reason": "BLE 心跳失败：连接超时",
                    "elapsedMs": 1234,
                    "address": "D8:5F:77:EA:8B:D8",
                },
            },
        },
        "received": [],
    }

    rendered = reporting.render_ble_frame_exchange_text(record)

    assert "BLE 自动重连" in rendered
    assert "重新扫描、连接、订阅 Notify 并认证" in rendered
    assert "耗时=1234ms" not in rendered
    assert "完整发送帧: MAIN_TX" in rendered


def test_require_ble_session_rejects_missing_batch_session():
    with pytest.raises(ble_protocol.ProtocolError, match="批次 BLE 会话不存在"):
        ble_runtime.require_ble_session("missing-session")


def test_ble_connect_uses_cached_scanned_device_without_sn(monkeypatch):
    device = object()
    summary = {
        "address": "D8:5F:77:EA:8B:D8",
        "deviceType": "L002",
        "manufacturerId": 4,
    }
    ble_runtime.cache_ble_device("D8:5F:77:EA:8B:D8", device, summary)
    monkeypatch.setattr(
        ble_runtime,
        "scan_ble_devices",
        lambda _request: (_ for _ in ()).throw(AssertionError("unexpected scan")),
    )

    resolved = ble_runtime.resolve_ble_address_from_sn({"address": "D8:5F:77:EA:8B:D8"})

    assert resolved["device"] is device
    assert resolved["matchedDevice"] == summary


def test_ble_connect_rescans_stored_address_when_scan_cache_is_empty(monkeypatch):
    address = "D8:5F:77:EA:8B:D8"
    with ble_runtime.BLE_SCAN_CACHE_LOCK:
        ble_runtime.BLE_SCAN_CACHE.pop(address, None)
        ble_runtime.BLE_SCAN_SUMMARIES.pop(address, None)
    calls = []

    def fake_scan(request):
        calls.append(request)
        return {
            "devices": [{
                "address": address.lower(),
                "deviceType": "L002",
                "manufacturerId": 4,
                "isSmartLock": True,
            }]
        }

    monkeypatch.setattr(ble_runtime, "scan_ble_devices", fake_scan)

    resolved = ble_runtime.resolve_ble_address_from_sn({"address": address, "scanTimeout": 8})

    assert calls == [{"timeout": 8}]
    assert resolved["address"] == address.lower()
    assert resolved["matchedDevice"]["manufacturerId"] == 4


def test_ble_session_status_preserves_detected_model_metadata():
    class FakeSession:
        connection_metadata = {
            "matchedDevice": {"address": "D8:5F:77:EA:8B:D8", "manufacturerId": 4},
            "profile": {"modelId": "002", "manufacturerIds": [4]},
        }

        def status(self):
            return {"ok": True, "connected": True, "authenticated": True}

    with ble_runtime.BLE_SESSIONS_LOCK:
        ble_runtime.BLE_SESSIONS["model-session"] = FakeSession()
    try:
        status = ble_runtime.ble_session_status({"sessionId": "model-session"})
    finally:
        with ble_runtime.BLE_SESSIONS_LOCK:
            ble_runtime.BLE_SESSIONS.pop("model-session", None)

    assert status["matchedDevice"]["manufacturerId"] == 4
    assert status["profile"]["modelId"] == "002"


def test_ble_initial_connect_wait_covers_connect_and_two_step_authentication():
    assert ble_runtime.ble_connect_wait_timeout(5) == 20
    assert ble_runtime.ble_connect_wait_timeout(8) == 29

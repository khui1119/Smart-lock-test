from pathlib import Path

import mqtt_visual_runner as runner


def test_smartlock_manufacturer_data_extracts_sn_and_type():
    data = {0x0FAA: bytes.fromhex("040031313443323700")}

    parsed = runner.parse_smartlock_manufacturer_data(data)

    assert parsed["isKoodle"] is True
    assert parsed["isSmartLock"] is True
    assert parsed["deviceType"] == "L002"
    assert parsed["protocolVersion"] == "0x30"
    assert parsed["sn"] == "114C27"


def test_auth_key_defaults_accept_hex_string():
    assert runner.parse_auth_key("01234567890123456789012345678901") == bytes.fromhex("01234567890123456789012345678901")


def test_ble_case_metadata_matches_mqtt_style_partitions():
    cases = {case["id"]: case for case in runner.list_ble_cases()}

    assert cases["config.soundOn"]["direction"] == "command"
    assert cases["config.soundOn"]["dangerous"] is False
    assert cases["config.soundOn"]["defaultSelected"] is True
    assert "devInfo.querySubVersion2" in cases
    assert "config.queryOpenTimeout" in cases
    assert "net.queryWifiMqtt" in cases
    assert "wifi.listStrong" in cases
    assert cases["resource.type1.full"]["dangerous"] is True
    assert cases["resource.type8.full"]["cmd"] == "0xA3"
    assert cases["restore.reboot"]["dangerous"] is True
    assert cases["event.any"]["direction"] == "event"
    assert cases["event.any"]["cmd"] == "*"


def test_ble_state_changing_cases_expose_closure_pacing_metadata():
    cases = {case["id"]: case for case in runner.list_ble_cases()}

    assert cases["control.unlock"]["verificationDelayMs"] >= 5000
    assert cases["control.lock"]["verificationDelayMs"] >= 5000
    assert cases["whitelist.deleteAll"]["verificationDelayMs"] >= 8000
    assert cases["config.soundOn"]["verificationDelayMs"] >= 500
    assert cases["net.configWifiMqtt"]["verificationDelayMs"] >= 1000
    assert cases["control.unlock"]["postDelayMs"] >= 500


def test_ble_frontend_defines_closure_for_state_changing_operations():
    app_js = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")

    for case_id in [
        "control.unlock",
        "control.lock",
        "config.setTime",
        "config.setTimezoneEast8",
        "whitelist.addBluetooth",
        "whitelist.deleteAll",
        "whitelist.replacePassword",
        "net.configWifiMqtt",
        "net.configMqttHost",
        "wifi.scanOn",
        "wifi.scanOff",
    ]:
        assert f'"{case_id}"' in app_js

    assert "bleTlvExists" in app_js
    assert "bleTlvContains" in app_js
    assert "verificationDelayMs" in app_js


def test_ble_frontend_restores_disabled_features_after_negative_switch_cases():
    app_js = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")

    expected_restore_pairs = {
        "config.soundOff": "config.soundOn",
        "config.autoUnlockOff": "config.autoUnlockOn",
        "config.autoLockOff": "config.autoLockOn",
        "config.keyboardOff": "config.keyboardOn",
        "config.alertsOff": "config.alertsOn",
        "wifi.scanOff": "wifi.scanOn",
    }

    assert "buildBleRestorationRequests" in app_js
    assert "result.restorations" in app_js
    assert "judgeRestorations" in app_js
    assert "后置恢复" in app_js
    for disabled_case, restore_case in expected_restore_pairs.items():
        assert f'"{disabled_case}"' in app_js
        assert f'restoreId: "{restore_case}"' in app_js


def test_ble_resource_init_uses_control_word_and_uploaded_file_metadata():
    tlv = runner.build_ble_resource_tlv(
        {"control": 1},
        {"control": 1, "fileType": 3, "size": 1025, "md5": "00112233445566778899AABBCCDDEEFF"},
    )
    frame = runner.ble_protocol.build_case_request({"command": 0xA3, "tlv": tlv}, {"headerMode": "none"})

    assert frame.command == 0xA3
    assert runner.ble_protocol.bytes_to_hex(frame.data) == "01 01 03 02 01 01 03 04 01 04 00 00 04 10 00 11 22 33 44 55 66 77 88 99 AA BB CC DD EE FF"


def test_ble_resource_packet_uses_control_word_packet_no_and_128_byte_chunk():
    tlv = runner.build_ble_resource_tlv(
        {"control": 2},
        {"control": 2, "fileType": 3, "packetNo": 2, "chunkHex": "AABBCC"},
    )
    frame = runner.ble_protocol.build_case_request({"command": 0xA3, "tlv": tlv}, {"headerMode": "none"})

    assert runner.ble_protocol.bytes_to_hex(frame.data) == "01 01 03 02 01 02 05 02 02 00 06 03 AA BB CC"


def test_ble_resource_query_resume_does_not_require_file():
    tlv = runner.build_ble_resource_tlv({"control": 0}, {"control": 0, "fileType": 8})
    frame = runner.ble_protocol.build_case_request({"command": 0xA3, "tlv": tlv}, {"headerMode": "none"})

    assert runner.ble_protocol.bytes_to_hex(frame.data) == "01 01 08 02 01 00"


def test_ble_resource_packet_rejects_windows_oversized_chunk():
    try:
        runner.build_ble_resource_tlv(
            {"control": 2},
            {"control": 2, "fileType": 3, "packetNo": 0, "chunkHex": "AA" * 129},
        )
    except runner.ble_protocol.ProtocolError as exc:
        assert "128" in str(exc)
    else:
        raise AssertionError("oversized BLE resource packet should be rejected")


def test_ble_resource_full_flow_builds_all_control_words_and_auto_packets():
    resource = {
        "fileType": 3,
        "size": 130,
        "md5": "00112233445566778899AABBCCDDEEFF",
        "fileHex": "AA" * 130,
    }
    preset = {"command": 0xA3, "resourceFlow": True, "fileType": 3}

    frames = runner.build_ble_resource_flow_frames(preset, resource, {"headerMode": "none"})

    assert [label for label, _, _ in frames] == [
        "0 查询续传点",
        "1 初始化",
        "2 发送数据包 #0",
        "2 发送数据包 #1",
        "3 结束校验",
    ]
    assert [wait_reply for _, _, wait_reply in frames] == [True, True, False, True, True]
    assert frames[2][1].data == bytes.fromhex("01 01 03 02 01 02 05 02 00 00 06 80") + bytes.fromhex("AA" * 128)
    assert frames[3][1].data == bytes.fromhex("01 01 03 02 01 02 05 02 01 00 06 02 AA AA")


def test_ble_presets_match_v12_document_payload_shapes():
    assert runner.build_ble_message({"caseId": "devInfo.queryBattery", "ble": {"headerMode": "none"}})["payload"]["dataHex"] == "0B 00"
    assert runner.build_ble_message({"caseId": "config.queryAlerts", "ble": {"headerMode": "none"}})["payload"]["dataHex"] == "14 00"
    assert runner.build_ble_message({"caseId": "wifi.scanOn", "ble": {"headerMode": "none"}})["payload"]["dataHex"] == "01"
    assert runner.build_ble_message({"caseId": "access.queryRecords", "ble": {"headerMode": "none"}})["payload"]["dataHex"] == "00 00 FF 00 00 00 00 00 00 00 00 00 00 00 00"
    assert runner.build_ble_message({"caseId": "whitelist.queryPassword", "ble": {"headerMode": "none"}})["payload"]["dataHex"] == "00 00 00 06 31 32 33 34 35 36"
    add_password = runner.build_ble_message({"caseId": "whitelist.addPassword", "ble": {"headerMode": "none"}})["payload"]["dataHex"]
    assert add_password.startswith("00 00 00 00 00 00 00 00 00 00 00")
    assert "00 00 06 31 32 33 34 35 36" in add_password


def test_ble_connect_rescans_when_sn_is_provided_even_with_stale_address(monkeypatch):
    calls = []

    def fake_scan(request):
        calls.append(request)
        return {"devices": [{"matched": True, "address": "D8:5F:77:EA:8B:D8", "isSmartLock": True, "sn": "114C27"}]}

    monkeypatch.setattr(runner, "scan_ble_devices", fake_scan)

    resolved = runner.resolve_ble_address_from_sn({"address": "OLD", "scanSn": "114C27", "scanTimeout": 8})

    assert calls
    assert resolved["address"] == "D8:5F:77:EA:8B:D8"
    assert resolved["matchedDevice"]["sn"] == "114C27"


def test_ble_connect_uses_cached_scanned_device_without_sn():
    device = object()
    runner.cache_ble_device("D8:5F:77:EA:8B:D8", device)

    resolved = runner.resolve_ble_address_from_sn({"address": "D8:5F:77:EA:8B:D8"})

    assert resolved["device"] is device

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
    assert cases["resource.transferStart"]["dangerous"] is True
    assert cases["restore.reboot"]["dangerous"] is True
    assert cases["event.any"]["direction"] == "event"
    assert cases["event.any"]["cmd"] == "*"


def test_ble_resource_request_uses_uploaded_file_metadata():
    request = {
        "caseId": "resource.transferStart",
        "resource": {"size": 1025, "chunkHex": "AABB"},
        "ble": {"headerMode": "none"},
    }

    built = runner.build_ble_message(request)

    assert built["ok"] is True
    assert built["payload"]["dataHex"] == "01 01 01 02 04 00 00 04 01"


def test_ble_resource_packet_uses_uploaded_first_chunk():
    request = {
        "caseId": "resource.pushPacket0",
        "resource": {"size": 1025, "chunkHex": "AABBCC"},
        "ble": {"headerMode": "none"},
    }

    built = runner.build_ble_message(request)

    assert built["payload"]["dataHex"] == "01 02 00 00 02 03 AA BB CC"

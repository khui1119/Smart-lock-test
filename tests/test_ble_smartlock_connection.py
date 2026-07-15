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
    assert cases["resource.init"]["dangerous"] is True
    assert cases["restore.reboot"]["dangerous"] is True
    assert cases["event.any"]["direction"] == "event"
    assert cases["event.any"]["cmd"] == "*"


def test_ble_resource_init_uses_control_word_and_uploaded_file_metadata():
    request = {
        "caseId": "resource.init",
        "resource": {"control": 1, "fileType": 3, "size": 1025, "md5": "00112233445566778899AABBCCDDEEFF"},
        "ble": {"headerMode": "none"},
    }

    built = runner.build_ble_message(request)

    assert built["ok"] is True
    assert built["payload"]["command"] == "0xA3"
    assert built["payload"]["dataHex"] == "01 01 03 02 01 01 03 04 01 04 00 00 04 10 00 11 22 33 44 55 66 77 88 99 AA BB CC DD EE FF"


def test_ble_resource_packet_uses_control_word_packet_no_and_128_byte_chunk():
    request = {
        "caseId": "resource.pushPacket",
        "resource": {"control": 2, "fileType": 3, "packetNo": 2, "chunkHex": "AABBCC"},
        "ble": {"headerMode": "none"},
    }

    built = runner.build_ble_message(request)

    assert built["payload"]["dataHex"] == "01 01 03 02 01 02 05 02 02 00 06 03 AA BB CC"


def test_ble_resource_query_resume_does_not_require_file():
    built = runner.build_ble_message({
        "caseId": "resource.queryResume",
        "resource": {"control": 0, "fileType": 8},
        "ble": {"headerMode": "none"},
    })

    assert built["payload"]["dataHex"] == "01 01 08 02 01 00"


def test_ble_resource_packet_rejects_windows_oversized_chunk():
    try:
        runner.build_ble_message({
            "caseId": "resource.pushPacket",
            "resource": {"control": 2, "fileType": 3, "packetNo": 0, "chunkHex": "AA" * 129},
            "ble": {"headerMode": "none"},
        })
    except runner.ble_protocol.ProtocolError as exc:
        assert "128" in str(exc)
    else:
        raise AssertionError("oversized BLE resource packet should be rejected")

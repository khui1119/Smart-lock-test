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

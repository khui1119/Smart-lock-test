from automation import consistency_runtime


def test_consistency_switch_reader_extracts_tlv_value():
    result = {"received": [{"payload": {"tlv": [{"tag": "0x02", "valueHex": "01"}]}}]}

    assert consistency_runtime._ble_switch_value(result, "0x02") == 1


def test_consistency_mqtt_reader_extracts_door_configuration():
    result = {"received": [{"payload": {"data": {"doorInfo": {"sound": 1}}}}]}

    assert consistency_runtime._mqtt_value(result, "doorInfo", "sound") == 1

from automation.case_templates import build_ble_switch_cases, build_mqtt_alarm_cases


def test_ble_switch_template_builds_off_before_on_pair():
    cases = build_ble_switch_cases(
        [{"name": "keyboard", "tag": 0x05, "offTitle": "禁用键盘", "onTitle": "启用键盘"}]
    )

    assert cases["config.keyboardOff"]["tlv"] == [{"tag": 0x05, "value": 0}]
    assert cases["config.keyboardOff"]["orderBeforeCaseId"] == "config.keyboardOn"
    assert cases["config.keyboardOn"]["tlv"] == [{"tag": 0x05, "value": 1}]


def test_mqtt_alarm_template_keeps_exact_match_data():
    cases = build_mqtt_alarm_cases(
        {"doorClosed": {"type": 0, "value": "0"}, "openTimeout": {"type": 3}}
    )

    assert cases["event.alarm.doorClosed"]["data"] == {"type": 0, "value": "0"}
    assert cases["event.alarm.openTimeout"] == {
        "direction": "event",
        "cmd": "alarm",
        "data": {"type": 3},
    }

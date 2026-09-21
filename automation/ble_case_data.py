from __future__ import annotations


# Six-byte role placeholders, resolved before building a device request.
BLE_PASSWORD_PRIMARY = "{main}"
BLE_PASSWORD_UPDATED = "{edit}"
BLE_PASSWORD_REPLACED = "{repl}"
BLE_PASSWORD_EFFECTIVE_TIME = "{time}"
BLE_PASSWORD_COUNT = "{cont}"
BLE_PASSWORD_PERIOD = "{per1}"
BLE_PASSWORD_PERIOD_2 = "{per2}"
BLE_PASSWORD_PERIOD_3 = "{per3}"
BLE_PASSWORD_WEEK = "{week}"
BLE_PASSWORD_COMBINED = "{comb}"
BLE_PASSWORD_NOT_FOUND = "{none}"

BLE_TEST_PASSWORD_TOKENS = {
    "primary": BLE_PASSWORD_PRIMARY,
    "updated": BLE_PASSWORD_UPDATED,
    "replaced": BLE_PASSWORD_REPLACED,
    "effectiveTime": BLE_PASSWORD_EFFECTIVE_TIME,
    "count": BLE_PASSWORD_COUNT,
    "period": BLE_PASSWORD_PERIOD,
    "period2": BLE_PASSWORD_PERIOD_2,
    "period3": BLE_PASSWORD_PERIOD_3,
    "week": BLE_PASSWORD_WEEK,
    "combined": BLE_PASSWORD_COMBINED,
    "notFound": BLE_PASSWORD_NOT_FOUND,
}


def materialize_ble_test_passwords(preset: dict, request: dict) -> dict:
    """Resolve only built-in credential placeholders; never alter caller data."""
    from random import SystemRandom
    from ble_protocol import ProtocolError

    data_hex = preset.get("dataHex", "")
    roles = [role for role, token in BLE_TEST_PASSWORD_TOKENS.items() if hex_text(token) in data_hex]
    if not roles:
        return preset
    if "testPasswords" not in request:
        codes = SystemRandom().sample(range(100000, 1000000), len(BLE_TEST_PASSWORD_TOKENS))
        request["testPasswords"] = dict(zip(BLE_TEST_PASSWORD_TOKENS, map(str, codes)))
    passwords = request["testPasswords"]
    if not isinstance(passwords, dict) or set(passwords) != set(BLE_TEST_PASSWORD_TOKENS):
        raise ProtocolError("本轮 BLE 测试密码配置不完整，请重新开始测试")
    values = list(passwords.values())
    if any(not isinstance(value, str) or len(value) != 6 or not value.isascii() or not value.isdigit() for value in values):
        raise ProtocolError("权限测试密码必须是 6 位数字")
    if len(set(values)) != len(values):
        raise ProtocolError("本轮不同用途的测试密码不能重复")
    for role in roles:
        data_hex = data_hex.replace(hex_text(BLE_TEST_PASSWORD_TOKENS[role]), hex_text(passwords[role]))
    return {**preset, "dataHex": data_hex}


def hex_text(value: str) -> str:
    return value.encode("utf-8").hex().upper()


def ble_whitelist_record(
    credential: str,
    credential_type: int = 0,
    source: int = 0,
    name: str = "",
    begin_time_hex: str = "0000000000",
    end_time_hex: str = "0000000000",
    week_repeat: int = 0,
    period1_hex: str = "000000000000",
    period2_hex: str = "000000000000",
    period3_hex: str = "000000000000",
    count: int = 0,
    cycle_enabled: int = 0,
) -> str:
    credential_hex = hex_text(credential)
    name_hex = hex_text(name)
    return (
        begin_time_hex
        + end_time_hex
        + f"{week_repeat:02X}"
        + period1_hex
        + period2_hex
        + period3_hex
        + int(count).to_bytes(2, "little").hex().upper()
        + f"{cycle_enabled:02X}"
        + f"{credential_type:02X}"
        + f"{source:02X}"
        + f"{len(bytes.fromhex(credential_hex)):02X}{credential_hex}"
        + f"{len(bytes.fromhex(name_hex)):02X}{name_hex}"
    )


def ble_query_credential(credential: str = "", credential_type: int = 0xFF) -> str:
    credential_hex = hex_text(credential)
    return f"0000{credential_type:02X}{len(bytes.fromhex(credential_hex)):02X}{credential_hex}"


def ble_access_record_filter(
    credential: str = "",
    credential_type: int = 0xFF,
    name: str = "",
    begin_time_hex: str = "0000000000",
    end_time_hex: str = "0000000000",
) -> str:
    credential_hex = hex_text(credential)
    name_hex = hex_text(name)
    return (
        f"0000{credential_type:02X}{len(bytes.fromhex(credential_hex)):02X}{credential_hex}"
        f"{len(bytes.fromhex(name_hex)):02X}{name_hex}"
        + begin_time_hex
        + end_time_hex
    )

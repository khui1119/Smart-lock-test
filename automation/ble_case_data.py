from __future__ import annotations


BLE_PASSWORD_PRIMARY = "123456"
BLE_PASSWORD_UPDATED = "654321"
BLE_PASSWORD_REPLACED = "135790"
BLE_PASSWORD_EFFECTIVE_TIME = "246801"
BLE_PASSWORD_COUNT = "246802"
BLE_PASSWORD_PERIOD = "246803"
BLE_PASSWORD_PERIOD_2 = "246804"
BLE_PASSWORD_PERIOD_3 = "246805"
BLE_PASSWORD_WEEK = "246806"
BLE_PASSWORD_COMBINED = "246807"
BLE_PHYSICAL_PASSWORD = "123456"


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

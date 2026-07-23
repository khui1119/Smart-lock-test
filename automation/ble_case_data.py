from __future__ import annotations


BLE_PASSWORD_PRIMARY = "TESTPWD001"
BLE_PASSWORD_UPDATED = "TESTPWD002"
BLE_PASSWORD_REPLACED = "TESTPWD003"
BLE_PHYSICAL_PASSWORD = "123456"


def hex_text(value: str) -> str:
    return value.encode("utf-8").hex().upper()


def ble_whitelist_record(
    credential: str,
    credential_type: int = 0,
    source: int = 0,
    name: str = "",
) -> str:
    credential_hex = hex_text(credential)
    name_hex = hex_text(name)
    return (
        "0000000000"  # 生效时间：任意
        "0000000000"  # 失效时间：任意
        "00"  # 周重复：不限制
        "000000000000"  # 时段1：任意
        "000000000000"  # 时段2：任意
        "000000000000"  # 时段3：任意
        "0000"  # 次数：不限
        "00"  # 循环使能：不启用
        f"{credential_type:02X}"
        f"{source:02X}"
        f"{len(bytes.fromhex(credential_hex)):02X}{credential_hex}"
        f"{len(bytes.fromhex(name_hex)):02X}{name_hex}"
    )


def ble_query_credential(credential: str = "", credential_type: int = 0xFF) -> str:
    credential_hex = hex_text(credential)
    return f"0000{credential_type:02X}{len(bytes.fromhex(credential_hex)):02X}{credential_hex}"


def ble_access_record_filter(
    credential: str = "",
    credential_type: int = 0xFF,
    name: str = "",
) -> str:
    credential_hex = hex_text(credential)
    name_hex = hex_text(name)
    return (
        f"0000{credential_type:02X}{len(bytes.fromhex(credential_hex)):02X}{credential_hex}"
        f"{len(bytes.fromhex(name_hex)):02X}{name_hex}"
        "0000000000"
        "0000000000"
    )

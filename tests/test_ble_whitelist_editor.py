import json
import shutil
import subprocess
from pathlib import Path

import pytest

from automation.ble_case_data import BLE_PASSWORD_PRIMARY, BLE_TEST_PASSWORD_TOKENS, ble_whitelist_record, hex_text
from automation.case_definitions import BLE_PRESETS
from automation.feature_protocol_definitions import _ble_variant


ROOT = Path(__file__).resolve().parents[1]


def _template(raw):
    for role, token in BLE_TEST_PASSWORD_TOKENS.items():
        raw = raw.replace(hex_text(token), "${testPassword." + role + ".hex}")
    return raw


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is required")
def test_whitelist_form_codec_preserves_real_python_builder_payloads():
    fixtures = []
    for case_id, preset in BLE_PRESETS.items():
        if not case_id.startswith("whitelist.") or preset.get("allowInvalid") or preset.get("caseVariant") == "abnormal":
            continue
        if preset.get("command") not in {0x10, 0x11, 0x12, 0x13, 0x18}:
            continue
        fixtures.append({"id": case_id, "request": _ble_variant(case_id, preset)["request"]})
    fields = dict(week_repeat=0xAA, period1_hex="80700020FD00", period2_hex="B09A00C0A800", count=3, cycle_enabled=0xE2)
    request = {"commandHex": "0x10", "dataHex": _template(ble_whitelist_record(BLE_PASSWORD_PRIMARY, 0x00, 0x92, "测试者", **fields)), "extra": {"preserve": True}}
    expected = {**request, "dataHex": _template(ble_whitelist_record(BLE_PASSWORD_PRIMARY, 0x00, 0x92, "验证", **fields))}
    fixtures.append({"id": "unknown flags and disabled period preserved", "request": request, "changes": {"username": "验证"}, "expected": expected})
    literal_fields = {**fields, "period1_hex": "14820020FD00"}
    literal_request = {"commandHex": "0x12", "dataHex": ble_whitelist_record("123456", name="名字", **fields)}
    literal_expected = {"commandHex": "0x12", "dataHex": ble_whitelist_record("654321", name="名字", **literal_fields)}
    fixtures.append({"id": "edited literal credential and period", "request": literal_request, "changes": {"credentialValue": "654321", "periods": [[33300, 64800], [39600, 43200], [0, 0]]}, "expected": literal_expected})
    assert len(fixtures) >= 15
    result = subprocess.run(["node", "web/ble-whitelist-editor.test.mjs", "--fixtures"], cwd=ROOT, input=json.dumps(fixtures), capture_output=True, text=True, encoding="utf-8", check=False)
    assert result.returncode == 0, result.stdout + result.stderr

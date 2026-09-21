"""Offline checks from the browser's batch values to actual BLE frame data."""
import json
import re
import subprocess
from pathlib import Path

import pytest

from automation.ble_case_data import BLE_TEST_PASSWORD_TOKENS, hex_text
from automation.ble_runtime import ble_preset_for_request, build_ble_message
from automation.cases import BLE_PRESETS
from ble_protocol import ProtocolError

ROOT = Path(__file__).resolve().parents[1]


def browser_batch():
    script = """
import {createBleTestPasswords} from './web/test-passwords.mjs';
import {buildBleVerificationRequests, buildBlePreparationRequests} from './web/ble-workflows.mjs';
const passwords = createBleTestPasswords();
const options = {testPasswords:passwords, buildRequest:caseId=>({caseId,testPasswords:passwords})};
const verifications = ['whitelist.addPassword','whitelist.deletePassword','whitelist.replacePassword',
  ...['effectiveTime','count','period','period2','period3','week','combined'].map(k=>'whitelist.addPassword.'+k)]
  .map(id=>buildBleVerificationRequests({id},options)[0]);
const preparation = buildBlePreparationRequests({id:'whitelist.updatePassword'},options)[0];
console.log(JSON.stringify({passwords,verifications,preparation}));
"""
    result = subprocess.run(["node", "--input-type=module", "-e", script], cwd=ROOT,
                            capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(result.stdout)


def test_batch_random_values_reach_every_builtin_ble_password_frame_and_check():
    batch = browser_batch()
    passwords = batch["passwords"]
    assert set(passwords) == set(BLE_TEST_PASSWORD_TOKENS)
    assert len(set(passwords.values())) == len(passwords)
    assert all(re.fullmatch(r"[1-9][0-9]{5}", value) for value in passwords.values())
    assert passwords != browser_batch()["passwords"]
    # Every template role, including replacement old/new and access filters,
    # resolves consistently without changing permission rules or names.
    covered = set()
    for case_id, template in BLE_PRESETS.items():
        template_hex = template.get("dataHex", "")
        roles = [role for role, token in BLE_TEST_PASSWORD_TOKENS.items() if hex_text(token) in template_hex]
        if not roles:
            continue
        request = {"caseId": case_id, "modelId": "002", "testPasswords": passwords, "ble": {"headerMode": "none"}}
        actual = build_ble_message(request)["payload"]["dataHex"].replace(" ", "")
        expected = template_hex
        for role in roles:
            expected = expected.replace(hex_text(BLE_TEST_PASSWORD_TOKENS[role]), hex_text(passwords[role]))
            covered.add(role)
        assert actual == expected, case_id
        assert build_ble_message(request)["payload"]["dataHex"].replace(" ", "") == actual
        assert template["dataHex"] == template_hex
    assert covered == set(passwords)
    for verification in batch["verifications"]:
        request = {**verification["request"], "modelId": "002"}
        actual = ble_preset_for_request(request["caseId"], request)["dataHex"]
        assert hex_text(verification["expected"]["valueText"]) in actual
    preparation = batch["preparation"]
    assert preparation["confirmation"]["expected"]["valueText"] == passwords["primary"]


def test_legacy_request_generates_once_and_explicit_consistency_password_is_preserved():
    request = {"modelId": "002", "caseId": "whitelist.addPassword"}
    first = ble_preset_for_request("whitelist.addPassword", request)
    assert ble_preset_for_request("whitelist.addPassword", request) == first
    assert hex_text(request["testPasswords"]["primary"]) in first["dataHex"]
    built = build_ble_message(request)
    assert built["testPasswords"] == request["testPasswords"]
    next_request = json.loads(json.dumps({"caseId": "whitelist.queryPassword", "modelId": "002", "testPasswords": built["testPasswords"]}))
    assert hex_text(request["testPasswords"]["primary"]) in ble_preset_for_request(next_request["caseId"], next_request)["dataHex"]
    explicit = ble_preset_for_request("whitelist.addPassword", {"modelId": "002", "permissionCode": "918273"})
    assert hex_text("918273") in explicit["dataHex"]


@pytest.mark.parametrize("change", [None, {}, {"primary": "123456"}, "bad"])
def test_incomplete_batch_passwords_fail_before_frame_build(change):
    with pytest.raises(ProtocolError, match="密码配置不完整"):
        build_ble_message({"caseId": "whitelist.addPassword", "modelId": "002", "testPasswords": change})


def test_invalid_or_duplicate_passwords_are_rejected():
    passwords = {role: str(910000 + index) for index, role in enumerate(BLE_TEST_PASSWORD_TOKENS)}
    passwords["primary"] = "abcdef"
    with pytest.raises(ProtocolError, match="6 位数字"):
        build_ble_message({"caseId": "whitelist.addPassword", "modelId": "002", "testPasswords": passwords})
    passwords["primary"] = passwords["replaced"]
    with pytest.raises(ProtocolError, match="不能重复"):
        build_ble_message({"caseId": "whitelist.addPassword", "modelId": "002", "testPasswords": passwords})

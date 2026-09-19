import json
from pathlib import Path

import pytest

import ble_protocol as ble
from automation import ble_runtime
from test_ble_empty_query_results import run_judgement


SAMPLES = json.loads((Path(__file__).parent / "fixtures" / "ble_protocol_samples.json").read_text(encoding="utf-8"))


def test_sample_schema_and_provenance_boundaries():
    assert len(SAMPLES) == 8
    for sample in SAMPLES:
        assert {"id", "model", "firmware", "provenance", "operation", "params", "expected"} <= sample.keys()
        assert sample["provenance"] in {"用户实测", "synthetic"}
        assert sample["source"]
        assert sample["model"] is None or not sample["model"].startswith("SN")
        assert "verdict" in sample["expected"]
    history = next(s for s in SAMPLES if s["id"] == "broadcast-interval-history")
    assert history["expected"]["verdict"] == "unsupported-write-history-only"


@pytest.mark.parametrize("sample_id", ["query-tamper", "fingerprint-empty", "bind-old-error"])
def test_measured_replies_parse_and_match_expected(sample_id):
    sample = next(s for s in SAMPLES if s["id"] == sample_id)
    parsed = ble.parse_outer_response(sample["expected"]["replyHex"]).as_dict()
    expected = sample["expected"]["parsed"]
    assert parsed["command"] == expected["command"]
    assert parsed["status"] == expected["status"]
    if "dataHex" in expected:
        assert parsed["dataHex"] == expected["dataHex"]


def test_constructed_frames_have_length_and_bcc():
    requests = {
        "bind-sn000004": {"caseId": "bind.bindApp", "uuid": "000004", "bleBindingTargetSn": "000001", "ble": {"headerMode": "none"}},
        "unbind-sn000004": {"caseId": "bind.unbindApp", "uuid": "000004", "bleBindingTargetSn": "000004", "ble": {"headerMode": "none"}},
        "query-bind-status": {"caseId": "devInfo.queryBindStatus", "uuid": "000004", "ble": {"headerMode": "none"}},
        "query-tamper": {"caseId": "config.queryAlerts", "uuid": "000004", "ble": {"headerMode": "none"}},
    }
    for sample_id, request in requests.items():
        sample = next(s for s in SAMPLES if s["id"] == sample_id)
        raw = ble.bytes_from_hex(ble_runtime.build_ble_message(request)["payload"]["rawHex"])
        assert raw.hex().upper() == sample["expected"]["requestHex"]
        assert raw[-1] == ble.bcc(raw[:-1])
        assert raw[:3] == bytes.fromhex("55AA0F")
        assert int.from_bytes(raw[3:5], "little") == len(raw) - 6


def test_historical_unsupported_write_has_no_executable_request():
    history = next(s for s in SAMPLES if s["id"] == "broadcast-interval-history")
    assert history["expected"]["requestHex"] is None
    assert history["expected"]["replyHex"] is None


def test_config_readback_mismatch_is_classified():
    sample = next(s for s in SAMPLES if s["id"] == "synthetic-config-readback-mismatch")
    wanted = b"".join(value.to_bytes(2, "little") for value in sample["params"]["requestedRangeMs"]).hex()
    reported = b"".join(value.to_bytes(2, "little") for value in sample["params"]["reportedRangeMs"]).hex()
    verification = {"request": {"cmd": "0x07"}, "built": {"payload": {"command": "0x07"}},
                    "kind": "bleTlvEquals", "expected": {"tag": "0x08", "valueHex": wanted, "code": "0x00"},
                    "result": {"ok": True, "received": [{"payload": {"command": "0x07", "status": "0x00",
                                "tlv": [{"tag": "0x08", "valueHex": reported}]}}]}}
    verdict = run_judgement(f"judgeClosure([{json.dumps(verification)}])")
    assert verdict["passed"] is False
    assert verdict["resultCategory"] == "verification-mismatch"
    assert sample["expected"]["verdict"] == "mismatch"
    assert sample["expected"]["parsed"]["requested"] != sample["expected"]["parsed"]["reported"]


def test_production_judges_measured_empty_and_error_replies():
    parsed = {sample["id"]: ble.parse_outer_response(sample["expected"]["replyHex"]).as_dict()
              for sample in SAMPLES if sample["id"] in ("fingerprint-empty", "bind-old-error")}
    result = run_judgement("(() => {" + f"const parsed={json.dumps(parsed)};" +
        "const empty={ok:true,received:[{payload:parsed['fingerprint-empty']}]};"
        "const error={ok:true,received:[{payload:parsed['bind-old-error']}]};"
        "return {empty:judgeResult(empty,{command:'0x13'},bleExpectedCodeForCase('whitelist.queryFingerprint')),"
        "data:judgeBleCaseData({id:'whitelist.queryFingerprint'},{cmd:'0x13'},empty),"
        "error:judgeResult(error,{command:'0x02'},'0x00')};})()")
    assert result["empty"]["passed"] is True
    assert result["data"]["passed"] is True
    assert result["error"]["passed"] is False
    assert result["error"]["resultCategory"] == "device-error"


def test_production_closure_selects_matching_notification():
    result = run_judgement("(() => {const steps=buildBleVerificationRequests({id:'config.alertsOff'},{buildRequest:caseId=>({caseId,cmd:'0x07'})}); steps[0].result={ok:true,published:{payload:{command:'0x07'}},received:[{payload:{command:'0x70',status:'0x00'}},{payload:{command:'0x07',status:'0x00',tlv:[{tag:'0x16',valueHex:'00'}]}}]}; return judgeClosure(steps);})()")
    assert result["passed"] is True


def test_unrelated_notification_then_correct_reply_is_selected():
    inner = ble.build_response(0x70, 0, b"\x01\x01\x00", b"")
    unrelated = ble.build_response(0x0F, 0, ble.OUTER_P3_TRANSPARENT + inner, ble.HEADER_55AA)
    expected = next(s for s in SAMPLES if s["id"] == "query-tamper")["expected"]["replyHex"]
    notifications = [unrelated.hex(), expected]
    parsed = [ble.parse_outer_response(item).as_dict() for item in notifications]
    selected = run_judgement(f"selectBleReplyPayload({json.dumps(parsed)},'0x07',['0x00'])")
    assert selected["dataHex"] == "16 01 00"


def test_success_status_without_required_tlv_is_incomplete_reply():
    verdict = run_judgement("judgeBleCaseData({id:'config.queryAlerts',cmd:'0x07',matchData:[{tag:'0x16'}]},"
        "{cmd:'0x07'},{ok:true,received:[{payload:{command:'0x07',status:'0x00',tlv:[]}}]})")
    assert verdict["passed"] is False
    assert verdict["resultCategory"] == "malformed-reply"


@pytest.mark.parametrize("mutator", ["length", "bcc"])
def test_corrupt_length_or_bcc_is_rejected(mutator):
    raw = bytearray(ble.bytes_from_hex(next(s for s in SAMPLES if s["id"] == "query-tamper")["expected"]["replyHex"]))
    if mutator == "length":
        raw[4] ^= 1
    else:
        raw[-1] ^= 1
    with pytest.raises(ble.ProtocolError):
        ble.parse_outer_response(bytes(raw))

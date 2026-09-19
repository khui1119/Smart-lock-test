"""Offline end-to-end verdict classification and browser/report agreement."""

import json
from pathlib import Path

import pytest

from automation import reporting
from automation.result_diagnostics import RESULT_CATEGORIES, result_category, summarize_results
from test_ble_empty_query_results import run_judgement


def sample_records():
    statuses = {"passed": "成功", "skipped": "已跳过", "not-supported": "不支持", "blocked": "已阻止"}
    return [
        {"name": key, "status": statuses.get(key, "失败"), "resultCategory": key,
         "message": "离线诊断 <test>", "resultStage": "回查", "diagnosticExpected": "0x00",
         "diagnosticActual": "0x01", "received": [], "sent": {"payload": {}}, "broker": {}}
        for key in RESULT_CATEGORIES
    ]


def test_frontend_and_report_categories_and_counts_agree():
    records = sample_records() + [
        {"status": "失败", "message": "未收到回复"},
        {"status": "失败", "message": "旧报告缺乏结构化判定", "received": []},
        {"status": "成功", "resultCategory": "device-error"},
        {"status": "已跳过", "resultCategory": "no-reply"},
        {"status": "失败", "resultCategory": "passed"},
        {"status": "失败", "resultCategory": "__proto__"},
    ]
    browser = run_judgement(f"({{labels:RESULT_CATEGORIES,summary:summarizeResults({json.dumps(records)},20),categories:{json.dumps(records)}.map(resultCategory)}})")
    assert browser["labels"] == RESULT_CATEGORIES
    assert browser["summary"] == summarize_results(records, 20)
    assert browser["categories"] == [result_category(record) for record in records]
    counts = browser["summary"]["categoryCounts"]
    assert sum(counts.values()) == len(records)
    assert browser["summary"]["noReply"] == 2
    assert browser["summary"]["skipped"] == 2


@pytest.mark.parametrize("protocol", ["ble", "mqtt"])
def test_all_exports_include_diagnostics_with_recomputed_counts(tmp_path, monkeypatch, protocol):
    monkeypatch.setattr(reporting, "REPORT_ROOT", tmp_path)
    records = sample_records()
    result = reporting.save_report({"protocol": protocol, "records": records, "summary": {"failed": 999}})
    payload = json.loads(Path(result["json"]).read_text(encoding="utf-8"))
    assert payload["summary"] == summarize_results(records)
    assert [record["resultCategory"] for record in payload["records"]] == list(RESULT_CATEGORIES)
    for key in ("html", "markdown"):
        content = Path(result[key]).read_text(encoding="utf-8")
        for label in RESULT_CATEGORIES.values():
            assert label in content
        assert "判定阶段：回查" in content
        assert "预期：0x00" in content and "实际：0x01" in content
        assert "各项互斥" in content
        assert "999" not in content
    html = Path(result["html"]).read_text(encoding="utf-8")
    assert "&lt;test&gt;" in html
    assert "<test>" not in html


@pytest.mark.parametrize("reply,category", [
    ({"ok": True, "received": []}, "no-reply"),
    ({"ok": False, "error": "连接中断", "received": []}, "execution-error"),
    ({"ok": True, "received": [{"payload": {"command": "0x07", "status": "0x01"}}]}, "device-error"),
    ({"ok": True, "received": [{"raw": "invalid"}]}, "malformed-reply"),
    ({"ok": True, "received": [{"payload": {"command": "0x07", "status": "0x00", "tlv": []}}]}, "malformed-reply"),
    ({"ok": True, "received": [{"payload": {"command": "0x07", "status": "0x00", "tlv": [{"tag": "0x16", "valueHex": "01"}]}}]}, "verification-mismatch"),
])
def test_main_verification_preparation_and_cleanup_preserve_failure_cause(reply, category):
    # addRecord is the production pipeline; only presentation and device I/O are stubbed.
    setup = """
      state.records = [];
      buildSentSummary = (sent) => sent;
      buildReceivedSummary = received => received;
      maskBroker = broker => broker;
      expectedReplyTopic = () => 'BLE Notify';
      deviceProfileManager = {evaluateCase: () => ({})};
      appendResultRecord = record => state.records.push(record);
    """
    result = run_judgement("(() => {" + setup + f"const reply={json.dumps(reply)};" + """
      const verification = {label:'防拆回查', kind:'bleTlvEquals',request:{cmd:'0x07'},
        expected:{tag:'0x16',valueHex:'00',code:'0x00'},built:{payload:{command:'0x07'}},result:reply};
      const good = {ok:true,received:[{payload:{command:'0x07',status:'0x00',tlv:[{tag:'0x16',valueHex:'00'}]}}]};
      const item = {id:'config.queryAlerts',cmd:'0x07',matchData:[{tag:'0x16'}]};
      const request = {cmd:'0x07', expectedCode:'0x00'};
      const built = {payload:{command:'0x07'}};
      addRecord(item, request, built, {...good,verifications:[verification]});
      for (const stage of ['preparations','restorations']) {
        addRecord(item, request, built, {...good,[stage]:[{label:stage,built,result:good,acceptableCodes:['0x00'],confirmation:verification}]});
      }
      addRecord(item, request, built, reply);
      return state.records;
    })()""")
    assert [record["resultCategory"] for record in result[:3]] == [category] * 3
    assert all(record["status"] == "失败" for record in result[:3])
    assert all(record["resultStage"] == "防拆回查" for record in result[:3])
    # A query with an existing field passes; the same value may fail a subsequent set/readback expectation.
    assert result[-1]["resultCategory"] == ("passed" if category == "verification-mismatch" else category)


def test_negative_expected_response_and_no_reply_expected_stay_passed():
    result = run_judgement("[judgeResult({ok:true,received:[{payload:{command:'0x02',status:'0x01'}}]}, {command:'0x02'},'0x01'),judgeResult({ok:true,received:[]},{},'NO_REPLY')].map(v=>verdictFields(v))")
    assert all(verdict["resultCategory"] == "passed" for verdict in result)


def test_mqtt_code_and_transport_classification():
    result = run_judgement("(() => {state.protocol='mqtt'; RESULT_CODE_MESSAGES={}; return ["
        "judgeResult({ok:true,received:[{payload:{code:'100001'}}]},{},'000000'),"
        "judgeResult({ok:true,received:[{payload:{}}]},{},'000000'),"
        "judgeResult({ok:true,received:[]},{},'000000'),"
        "judgeResult({ok:false,error:'连接失败'},{},'000000'),"
        "judgeResult({ok:true,received:[{payload:{code:'100001'}}]},{},'100001')"
        "].map(v=>verdictFields(v));})()")
    assert [item["resultCategory"] for item in result] == [
        "device-error", "malformed-reply", "no-reply", "execution-error", "passed",
    ]


def test_not_executed_results_have_neutral_style():
    assert run_judgement("['成功','失败','已跳过','不支持','已阻止'].map(recordStatusClass)") == ["pass", "fail", "skip", "skip", "skip"]


@pytest.mark.parametrize("category,status", [("not-supported", "不支持"), ("blocked", "已阻止")])
def test_backend_gate_preserves_not_executed_status(category, status):
    result = run_judgement(f"(() => {{const v=judgeResult({{ok:false,sent:false,status:{json.dumps(category)},error:'型号门禁'}},{{}},'0x00');"
        "return {...verdictFields(v),status:verdictStatus(v)};})()")
    assert result["resultCategory"] == category
    assert result["status"] == status
    assert summarize_results([result])["failed"] == 0

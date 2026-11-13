import json
from pathlib import Path

import pytest

from automation import reporting
from automation.result_diagnostics import verification_labels, summarize_results
from test_ble_empty_query_results import run_judgement


@pytest.mark.parametrize('protocol,kind,passed,expected', [
    ({'passed': True}, 'manual', False, {'protocol': '协议应答通过', 'functional': '待人工验证'}),
    ({'passed': True}, 'config', False, {'protocol': '协议应答通过', 'functional': '失败'}),
    ({'passed': True}, 'entity', True, {'protocol': '协议应答通过', 'functional': '通过'}),
    ({'passed': False}, 'config', False, {'protocol': '协议应答未通过', 'functional': '未完成'}),
    (None, 'config', False, {'protocol': '协议应答未执行', 'functional': '未完成'}),
])
def test_browser_and_reports_keep_response_and_function_independent(protocol, kind, passed, expected):
    record = {'protocolVerdict': protocol, 'functionalVerification': {'kind': kind, 'verdict': {'passed': passed}}}
    assert verification_labels(record) == expected
    assert run_judgement(f'verificationLabels({json.dumps(record)})') == expected
    text = run_judgement(f'resultDiagnosticText({json.dumps(record)})')
    assert expected['protocol'] in text and '功能验证：' + expected['functional'] in text


def test_exported_formats_show_both_verdicts_and_do_not_count_manual_as_functional_success(tmp_path, monkeypatch):
    monkeypatch.setattr(reporting, 'REPORT_ROOT', tmp_path)
    record = {'name': '远程控制', 'status': '待人工验证', 'resultCategory': 'manual-verification',
              'received': [], 'sent': {'payload': {}}, 'broker': {},
              'protocolVerdict': {'passed': True},
              'functionalVerification': {'kind': 'manual', 'verdict': {'passed': False}}}
    result = reporting.save_report({'protocol': 'mqtt', 'records': [record]})
    for key in ('html', 'markdown'):
        content = Path(result[key]).read_text(encoding='utf-8')
        assert '协议应答通过' in content and '功能验证：待人工验证' in content
    assert summarize_results([record])['passed'] == 0
    saved = json.loads(Path(result['json']).read_text(encoding='utf-8'))['records'][0]
    assert saved['protocolVerdict']['passed'] and not saved['functionalVerification']['verdict']['passed']


def test_legacy_records_keep_their_existing_labels():
    assert verification_labels({'status': '成功'}) is None
    assert run_judgement("verificationLabels({status:'成功'})") is None
    assert '结果分类：通过' in run_judgement("resultDiagnosticText({status:'成功'})")

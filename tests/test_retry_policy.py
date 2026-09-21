import json
import subprocess
from pathlib import Path

from automation import reporting


ROOT = Path(__file__).resolve().parents[1]


def run_policy(expression: str):
    module_uri = (ROOT / "web" / "retry-policy.mjs").as_uri()
    script = f'import * as policy from {json.dumps(module_uri)}; console.log(JSON.stringify({expression}));'
    result = subprocess.run(
        ["node", "--input-type=module", "--eval", script],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return json.loads(result.stdout)


def classify(payload: dict):
    return run_policy(f"policy.classifyCaseRetry({json.dumps(payload, ensure_ascii=False)})")






def test_only_read_only_queries_retry_when_no_reply():
    mqtt_query = classify({
        "protocol": "mqtt",
        "caseId": "config.query",
        "request": {"cmd": "getConfig", "expectedCode": "000000"},
        "result": {"ok": True, "received": []},
    })
    mqtt_write = classify({
        "protocol": "mqtt",
        "caseId": "permission.add",
        "request": {"cmd": "insertPermission", "expectedCode": "000000"},
        "result": {"ok": True, "received": []},
    })
    ble_query = classify({
        "protocol": "ble",
        "caseId": "devInfo.queryVersion",
        "request": {"caseId": "devInfo.queryVersion", "expectedCode": "0x00"},
        "result": {"ok": True, "received": []},
    })

    assert mqtt_query["retry"] is True
    assert ble_query["retry"] is True
    assert mqtt_write["retry"] is False


def test_read_only_step_retry_never_repeats_write_commands():
    query = run_policy(
        "policy.shouldRetryReadOnlyStep("
        "'mqtt',{cmd:'getPermission',expectedCode:'000000'},{ok:true,received:[]},1,2)"
    )
    final_attempt = run_policy(
        "policy.shouldRetryReadOnlyStep("
        "'mqtt',{cmd:'getPermission',expectedCode:'000000'},{ok:true,received:[]},2,2)"
    )
    write = run_policy(
        "policy.shouldRetryReadOnlyStep("
        "'mqtt',{cmd:'delPermission',expectedCode:'000000'},{ok:true,received:[]},1,2)"
    )

    assert query is True
    assert final_attempt is False
    assert write is False


def test_device_reply_and_cancel_never_retry():
    replied = classify({
        "protocol": "mqtt",
        "caseId": "config.query",
        "request": {"cmd": "getConfig"},
        "result": {"ok": True, "received": [{"payload": {"code": "300010"}}]},
    })
    cancelled = classify({
        "protocol": "mqtt",
        "request": {"cmd": "getConfig"},
        "error": {"name": "AbortError", "message": "用户终止测试"},
    })

    assert replied["retry"] is False
    assert cancelled["retry"] is False
    assert cancelled["code"] == "CANCELLED"


def test_failed_fetch_retries_only_for_read_only_query():
    query = classify({
        "protocol": "mqtt",
        "caseId": "config.query",
        "request": {"cmd": "getConfig"},
        "error": {"name": "TypeError", "message": "Failed to fetch"},
    })
    write = classify({
        "protocol": "mqtt",
        "caseId": "permission.add",
        "request": {"cmd": "insertPermission"},
        "error": {"name": "TypeError", "message": "Failed to fetch"},
    })

    assert query["retry"] is True
    assert query["category"] == "local_transport"
    assert write["retry"] is False


def test_ble_report_shows_first_query_attempt_and_final_result():
    record = {
        "name": "查询设备版本",
        "status": "成功",
        "message": "第二次执行通过",
        "sent": {
            "payload": {
                "rawHex": "55 AA 0F 00 0B 00 00 00 30 06 00 03 00 01 01 02 07 CB",
                "caseRetry": {
                    "attempted": True,
                    "reason": "只读查询未收到回复",
                    "attempts": [{
                        "number": 1,
                        "built": {"payload": {"rawHex": "55 AA 0F 0A 00 00 00 30 06 03 00 01 01 02 07 CA"}},
                        "result": {"received": []},
                    }],
                    "finalAttempt": 2,
                },
            },
        },
        "received": [],
    }

    exchanges = reporting.ble_frame_exchanges(record)
    labels = [item["label"] for item in exchanges]
    meanings = [item["replyMeaning"] for item in exchanges]

    assert any("首次执行" in label for label in labels)
    assert not any("机械臂" in label for label in labels)
    assert any("自动重试最终结果" in label for label in labels)
    assert any("第 2 次执行成功" in meaning for meaning in meanings)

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


def test_physical_event_timeout_retries_only_after_confirmed_recovery():
    retryable = classify({
        "protocol": "mqtt",
        "caseId": "config.keyboardOn.physical",
        "request": {"cmd": "setConfig"},
        "result": {"physical": {
            "errorCode": "DOOR_OPEN_REPORT_TIMEOUT",
            "message": "未收到开门上报",
            "safetyRecovery": {"attempted": True, "status": "passed", "message": "已确认关门和关锁"},
        }},
    })
    blocked = classify({
        "protocol": "mqtt",
        "caseId": "config.keyboardOn.physical",
        "request": {"cmd": "setConfig"},
        "result": {"physical": {
            "errorCode": "DOOR_OPEN_REPORT_TIMEOUT",
            "safetyRecovery": {"attempted": True, "status": "failed"},
        }},
    })

    assert retryable["retry"] is True
    assert retryable["requiresPhysicalRecovery"] is True
    assert blocked["retry"] is False
    assert blocked["category"] == "physical_recovery_incomplete"

    action_transport_blocked = classify({
        "protocol": "mqtt",
        "caseId": "config.keyboardOn.physical",
        "request": {"cmd": "setConfig"},
        "result": {"physical": {
            "errorCode": "ROBOT_HTTP_ERROR",
            "safetyRecovery": {"attempted": True, "status": "action_completed"},
        }},
    })
    assert action_transport_blocked["retry"] is False


def test_setup_load_and_business_failures_never_retry():
    for code in [
        "ROBOT_NOT_SYNCED",
        "DOOR_OPEN_LOAD_EXCEEDED",
        "PASSWORD_ACCESS_REJECTED",
        "PERMISSION_RESTRICTION_BYPASSED",
        "BLE_LOCK_STATUS_MISMATCH",
    ]:
        verdict = classify({
            "protocol": "ble",
            "caseId": "whitelist.addPassword.physical",
            "request": {"caseId": "whitelist.addPassword.physical"},
            "result": {"physical": {"errorCode": code}},
        })
        assert verdict["retry"] is False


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


def test_frontend_uses_single_case_level_retry_wrapper_and_keeps_retry_in_report():
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")

    assert "runCaseWithRecoveryRetry(id, item, sharedPhysicalBatch)" in app
    assert "maxRetries: 1" in app
    assert "自动恢复机械臂状态" in app
    assert "自动重试最终结果" in app
    assert "result.caseRetry" in app
    assert "runMqttReadOnlyStepWithRetry" in app
    assert "不重发写指令" in app


def test_ble_report_shows_first_attempt_recovery_and_final_result():
    record = {
        "name": "数字 0 一键开锁",
        "status": "成功",
        "message": "第二次执行通过",
        "sent": {
            "payload": {
                "rawHex": "55 AA 0F 00 0B 00 00 00 30 06 00 03 00 01 01 02 07 CB",
                "caseRetry": {
                    "attempted": True,
                    "reason": "未收到开锁上报",
                    "attempts": [{
                        "number": 1,
                        "built": {"payload": {"rawHex": "55 AA 0F 0A 00 00 00 30 06 03 00 01 01 02 07 CA"}},
                        "result": {"received": []},
                    }],
                    "recoveries": [{
                        "status": "passed",
                        "message": "已确认关门和关锁",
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
    assert any("自动恢复机械臂状态" in label for label in labels)
    assert any("自动重试最终结果" in label for label in labels)
    assert any("第 2 次执行成功" in meaning for meaning in meanings)

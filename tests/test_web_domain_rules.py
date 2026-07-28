import json
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_domain(expression: str):
    module_uri = (ROOT / "web" / "domain.mjs").as_uri()
    script = f'import * as domain from {json.dumps(module_uri)}; console.log(JSON.stringify({expression}));'
    result = subprocess.run(
        ["node", "--input-type=module", "--eval", script],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return json.loads(result.stdout)


def run_crypto(expression: str):
    module_uri = (ROOT / "web" / "crypto.mjs").as_uri()
    script = f'import * as crypto from {json.dumps(module_uri)}; console.log(JSON.stringify({expression}));'
    result = subprocess.run(
        ["node", "--input-type=module", "--eval", script],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return json.loads(result.stdout)


def test_firmware_version_is_derived_from_real_package_names():
    values = run_domain("["
        "domain.firmwareVersionFromUrl('http://host/Debug_L001_V11_V2.3.1_1783653342.bin'),"
        "domain.firmwareVersionFromUrl('http://host/Release_L002_DB_V20_V2.0.38_1784541334.bin'),"
        "domain.firmwareVersionFromUrl('http://host/vg001_v11_lock_touch_1.0.13.zip'),"
        "domain.firmwareVersionFromUrl('http://host/lock_wifi_1.1.21.bin'),"
        "domain.firmwareVersionFromUrl('http://host/fw.bin?version=Release_L002_DB_V20_V2.0.38_1784541334')"
        "]")

    assert values == [
        "Debug_L001_V11_2.3.1",
        "L002_DB_V20_2.0.38",
        "vg001_v11_lock_touch_1.0.13",
        "lock_wifi_1.1.21",
        "L002_DB_V20_2.0.38",
    ]


def test_firmware_version_is_derived_from_uploaded_filenames():
    values = run_domain("["
        "domain.firmwareVersionFromFilename('Debug_L001_V11_V2.3.1_1783653342.bin'),"
        "domain.firmwareVersionFromFilename('C:\\\\\\\\firmware\\\\\\\\Release_L002_DB_V20_V2.0.38_1784541334.bin'),"
        "domain.firmwareVersionFromFilename('firmware_without_version.bin')"
        "]")

    assert values == [
        "Debug_L001_V11_2.3.1",
        "L002_DB_V20_2.0.38",
        "",
    ]


def test_upgrade_config_comparison_ignores_runtime_and_target_version_fields():
    changes = run_domain("domain.upgradeConfigChanges("
        "{sysInfo:{version:'old',deviceName:'lock',battery:90,sysTime:1},doorInfo:{sound:1,lockStatus:0}},"
        "{sysInfo:{version:'new',deviceName:'lock',battery:80,sysTime:2},doorInfo:{sound:1,lockStatus:1}},"
        "'sysInfo.version')")

    assert changes == []


def test_robot_preflight_failure_states_that_robot_did_not_move():
    values = run_domain("["
        "domain.physicalDidNotMove({status:'failed',phase:'preflight',errorCode:'ROBOT_NOT_SYNCED'}),"
        "domain.physicalFailureMessage({status:'failed',phase:'preflight',errorCode:'ROBOT_NOT_SYNCED',message:'机械臂尚未读取并同步坐标'}),"
        "domain.physicalDidNotMove({status:'failed',phase:'door_open',errorCode:'DOOR_OPEN_REPORT_TIMEOUT'}),"
        "domain.physicalFailureMessage({status:'failed',phase:'door_open',errorCode:'DOOR_OPEN_REPORT_TIMEOUT',message:'未收到开门上报'}),"
        "domain.physicalDidNotMove({status:'failed',phase:'ble_connect',errorCode:'BLE_CONNECT_OR_AUTH_FAILED'})"
        "]")

    assert values == [
        True,
        "机械臂未动作：机械臂尚未读取并同步坐标",
        False,
        "未收到开门上报",
        True,
    ]


def test_transient_local_fetch_error_detection_excludes_user_abort():
    values = run_domain("["
        "domain.isTransientLocalFetchError(new TypeError('Failed to fetch')),"
        "domain.isTransientLocalFetchError(new TypeError('NetworkError when attempting to fetch resource')),"
        "domain.isTransientLocalFetchError(Object.assign(new Error('signal is aborted'),{name:'AbortError'})),"
        "domain.isTransientLocalFetchError(new Error('MQTT reply timeout'))"
        "]")

    assert values == [True, True, False, False]


def test_upgrade_config_comparison_reports_stable_setting_changes():
    changes = run_domain("domain.upgradeConfigChanges("
        "{sysInfo:{deviceName:'lock'},doorInfo:{sound:1}},"
        "{sysInfo:{deviceName:'lock'},doorInfo:{sound:0}},"
        "'')")

    assert changes == ["doorInfo.sound：1 -> 0"]


def test_upgrade_failure_alarm_only_accepts_type_5_value_0_for_current_device():
    values = run_domain("["
        "domain.mqttUpgradeFailureEvent({received:[{topic:'access_device/v1/event',payload:{uuid:'LOCK1',cmd:'alarm',data:{type:5,value:'0'}}}]},{uuid:'LOCK1'})?.payload.data.value,"
        "domain.mqttUpgradeFailureEvent({received:[{topic:'access_device/v1/event',payload:{uuid:'LOCK1',cmd:'alarm',data:{type:5,value:'1'}}}]},{uuid:'LOCK1'}),"
        "domain.mqttUpgradeFailureEvent({received:[{topic:'access_device/v1/event',payload:{uuid:'OTHER',cmd:'alarm',data:{type:5,value:'0'}}}]},{uuid:'LOCK1'})"
        "]")

    assert values == ["0", None, None]


def test_permission_and_serial_helpers_cover_device_reply_shapes():
    values = run_domain("["
        "domain.permissionDataIsEmpty({codes:[]}),"
        "domain.permissionDataIsEmpty({codes:['123456']}),"
        "domain.serialMatches('abcdef123456', 'abcdef1234'),"
        "domain.serialMatches('abcdef123456', 'other')"
        "]")

    assert values == [True, False, True, False]


def test_custom_mqtt_expected_data_uses_recursive_subset_matching():
    values = run_domain("["
        "domain.jsonSubsetMismatches({state:{enabled:1,count:3},version:'1.2'}, {state:{enabled:1}}),"
        "domain.jsonSubsetMismatches({state:{enabled:0}}, {state:{enabled:1}})"
        "]")

    assert values[0] == []
    assert values[1] == ["data.state.enabled 期望 1，实际 0"]


def test_access_failure_rule_accepts_every_integer_except_zero():
    values = run_domain("["
        "domain.accessResultMatchesRule(0,'nonzero'),"
        "domain.accessResultMatchesRule(1,'nonzero'),"
        "domain.accessResultMatchesRule(2,'nonzero'),"
        "domain.accessResultMatchesRule(7,'nonzero'),"
        "domain.accessResultMatchesRule('2','nonzero'),"
        "domain.accessResultMatchesRule(2,'')"
        "]")

    assert values == [False, True, True, True, False, True]


def test_physical_timeline_hides_setup_and_uses_readable_password_input_label():
    actions = run_domain(
        "domain.physicalTimelineActions(["
        "{name:'机械臂预检',status:'passed',loadLimit:500},"
        "{name:'动态密码输入',status:'passed',elapsedMs:11514,peakLoad:336,loadLimit:null},"
        "{name:'MQTT 密码通行上报',status:'passed'}"
        "])"
    )

    assert [action["name"] for action in actions] == ["动态密码输入", "MQTT 密码通行上报"]
    assert actions[0]["reportLabel"] == "启动机械臂输入密码"
    assert actions[0]["loadLimit"] == 500


def test_remote_physical_case_uses_physical_verdict_and_does_not_double_elapsed_time():
    values = run_domain("["
        "domain.selectCaseBaseVerdict(null,{passed:true},{passed:false,message:'回复缺少 code'},true),"
        "domain.selectCaseBaseVerdict(null,{passed:true},{passed:false,message:'回复缺少 code'},false),"
        "domain.selectCaseBaseVerdict(null,{passed:false,message:'准备失败'},{passed:true},true),"
        "domain.combinedCaseElapsedMs(8729,8729,true),"
        "domain.combinedCaseElapsedMs(100,200,false)"
        "]")

    assert values == [
        {"passed": True, "code": "", "message": "主请求由机械臂物理闭环判定"},
        {"passed": False, "message": "回复缺少 code"},
        {"passed": False, "message": "准备失败"},
        8729,
        300,
    ]


def test_physical_password_preflight_queries_all_without_optional_filters():
    plan = run_domain("domain.physicalPasswordPreflightPlan(['123456','789000','123456'], 0)")

    assert plan == {
        "targetCodes": ["123456", "789000"],
        "permissionType": 0,
        "query": {"page": 0, "size": 5},
    }


def test_physical_permission_plan_uses_device_time_and_validates_every_combined_boundary():
    plan = run_domain(
        "domain.physicalPermissionValidationPlan("
        "{type:0,code:'654329',repeat:31,beginTime:1,endTime:2,weekRepeat:1,"
        "timePeriodBegin1:1,timePeriodEnd1:2,timePeriodBegin2:3,timePeriodEnd2:4,"
        "timePeriodBegin3:5,timePeriodEnd3:6,times:0},"
        "'combined',1784523900,-480)"
    )

    assert plan["deviceNow"] == 1784523900
    assert plan["weekdayIndex"] == 1
    assert plan["weekdayBit"] == 2
    assert plan["timeBasis"] == "deviceSysTimeModuloDay"
    assert plan["secondsOfDay"] == 5 * 3600 + 5 * 60
    assert [stage["id"] for stage in plan["configurations"]] == [
        "combined-active",
        "combined-recovery-after-count",
        "combined-effective-invalid",
        "combined-recovery-after-effective",
        "combined-period-invalid",
        "combined-recovery-after-period",
        "combined-week-invalid",
    ]
    active = plan["configurations"][0]
    assert [attempt["outcome"] for attempt in active["attempts"]] == [
        "success", "success", "success", "rejected",
    ]
    assert active["data"]["beginTime"] == 1784523840
    assert active["data"]["endTime"] == 1784527500
    assert active["data"]["weekRepeat"] == 2
    assert active["data"]["times"] == 3
    for number in (1, 2, 3):
        assert active["data"][f"timePeriodBegin{number}"] <= plan["secondsOfDay"]
        assert active["data"][f"timePeriodEnd{number}"] > plan["secondsOfDay"]

    effective_invalid = plan["configurations"][2]["data"]
    assert effective_invalid["beginTime"] > plan["deviceNow"]
    periods_invalid = plan["configurations"][4]["data"]
    for number in (1, 2, 3):
        assert not (
            periods_invalid[f"timePeriodBegin{number}"]
            <= plan["secondsOfDay"]
            < periods_invalid[f"timePeriodEnd{number}"]
        )
    assert plan["configurations"][6]["data"]["weekRepeat"] == 125
    outcomes = [
        attempt["outcome"]
        for stage in plan["configurations"]
        for attempt in stage["attempts"]
    ]
    assert all(left != "rejected" or right != "rejected" for left, right in zip(outcomes, outcomes[1:]))


def test_physical_count_and_individual_period_plans_cover_allowed_and_rejected_attempts():
    count = run_domain(
        "domain.physicalPermissionValidationPlan("
        "{type:0,code:'654322',repeat:16,times:3},'count',1784523900,-480)"
    )
    assert [attempt["outcome"] for attempt in count["configurations"][0]["attempts"]] == [
        "success", "success", "success", "rejected",
    ]
    assert count["configurations"][0]["data"]["times"] == 3

    for kind, repeat, number in (("period1", 2, 1), ("period2", 4, 2), ("period3", 8, 3)):
        plan = run_domain(
            "domain.physicalPermissionValidationPlan("
            f"{{type:0,code:'65432{number}',repeat:{repeat},"
            f"timePeriodBegin{number}:1,timePeriodEnd{number}:2}},"
            f"'{kind}',1784523900,-480)"
        )
        assert [stage["attempts"][0]["outcome"] for stage in plan["configurations"]] == [
            "success", "rejected",
        ]
        invalid = plan["configurations"][1]["data"]
        assert not (
            invalid[f"timePeriodBegin{number}"]
            <= plan["secondsOfDay"]
            < invalid[f"timePeriodEnd{number}"]
        )


def test_physical_effective_time_and_week_plans_each_have_positive_and_negative_stages():
    effective = run_domain(
        "domain.physicalPermissionValidationPlan("
        "{type:0,code:'654321',repeat:0,beginTime:1,endTime:2},"
        "'effectiveTime',1784523900,-480)"
    )
    assert [stage["attempts"][0]["outcome"] for stage in effective["configurations"]] == [
        "success", "rejected",
    ]
    assert effective["configurations"][0]["data"]["beginTime"] < effective["deviceNow"]
    assert effective["configurations"][1]["data"]["beginTime"] > effective["deviceNow"]

    week = run_domain(
        "domain.physicalPermissionValidationPlan("
        "{type:0,code:'654324',repeat:1,weekRepeat:127},'week',1784523900,-480)"
    )
    assert week["configurations"][0]["data"]["weekRepeat"] == 2
    assert week["configurations"][1]["data"]["weekRepeat"] == 125
    assert [stage["attempts"][0]["outcome"] for stage in week["configurations"]] == [
        "success", "rejected",
    ]


def test_physical_time_boundaries_can_be_split_into_independent_cases():
    valid = run_domain(
        "domain.physicalPermissionValidationPlan("
        "{type:0,code:'654323',repeat:2,timePeriodBegin1:1,timePeriodEnd1:2},"
        "'period1',1784523900,-480,'valid')"
    )
    invalid = run_domain(
        "domain.physicalPermissionValidationPlan("
        "{type:0,code:'654323',repeat:2,timePeriodBegin1:1,timePeriodEnd1:2},"
        "'period1',1784523900,-480,'invalid')"
    )

    assert [stage["id"] for stage in valid["configurations"]] == ["period1-active"]
    assert [stage["attempts"][0]["outcome"] for stage in valid["configurations"]] == ["success"]
    assert [stage["id"] for stage in invalid["configurations"]] == ["period1-inactive"]
    assert [stage["attempts"][0]["outcome"] for stage in invalid["configurations"]] == ["rejected"]


def test_physical_password_preflight_only_deletes_matching_existing_passwords():
    deletions = run_domain(
        "domain.physicalPasswordDeletions("
        "[{code:'111111',type:0},{code:'123456',type:0},{code:'123456',type:0},"
        "{code:'789000',type:1}],['123456','789000'],0)"
    )

    assert deletions == [{"type": 0, "code": "123456"}]


def test_shared_physical_credential_is_created_once_or_reused_when_unrestricted():
    plans = run_domain("["
        "domain.sharedPhysicalCredentialPlan([], '123456', 0),"
        "domain.sharedPhysicalCredentialPlan([{type:0,code:'123456',repeat:0}], '123456', 0)"
        "]")

    assert plans[0] == {
        "action": "create",
        "code": "123456",
        "permissionType": 0,
        "fixture": {"type": 0, "code": "123456", "repeat": 0},
        "deletions": [],
        "originalPermissions": [],
    }
    assert plans[1]["action"] == "reuse"
    assert plans[1]["deletions"] == []
    assert plans[1]["originalPermissions"] == []


def test_shared_physical_credential_window_spans_the_full_configuration_category_only():
    window = run_domain(
        "domain.sharedPhysicalCredentialWindow("
        "['config.auto','config.protocol','permission.physical'],"
        "[{id:'config.auto',category:'配置设置'},"
        "{id:'config.protocol',category:'配置设置'},"
        "{id:'permission.physical',category:'权限'}],"
        "['config.auto'])"
    )

    assert window == {
        "caseIds": ["config.auto"],
        "firstConfigurationCaseId": "config.auto",
        "lastConfigurationCaseId": "config.protocol",
    }


def test_shared_physical_credential_window_is_absent_without_selected_shared_cases():
    window = run_domain(
        "domain.sharedPhysicalCredentialWindow("
        "['config.protocol'],[{id:'config.protocol',category:'配置设置'}],['config.auto'])"
    )

    assert window is None


def test_full_flow_order_keeps_all_configuration_cases_before_permissions():
    ordered = run_domain(
        "domain.orderMqttFullFlowCaseIds("
        "['permission.early','config.late','config.early','remote'],"
        "[{id:'permission.early',category:'权限',runOrder:300},"
        "{id:'config.late',category:'配置设置',runOrder:380},"
        "{id:'config.early',category:'配置设置',runOrder:100},"
        "{id:'remote',category:'远程控制',runOrder:50}],"
        "{'配置设置':1,'权限':2,'远程控制':3})"
    )

    assert ordered == ["config.early", "config.late", "permission.early", "remote"]


def test_mqtt_order_always_puts_reboot_then_reset_at_the_end():
    ordered = run_domain(
        "domain.orderMqttFullFlowCaseIds("
        "['control.reset','upgrade','control.reboot','config'],"
        "[{id:'control.reset',category:'远程控制',runOrder:999990},"
        "{id:'upgrade',category:'远程升级',runOrder:50},"
        "{id:'control.reboot',category:'远程控制',runOrder:999980},"
        "{id:'config',category:'配置设置',runOrder:10}],"
        "{'配置设置':1,'远程控制':3,'远程升级':4},"
        "['control.reboot','control.reset'])"
    )

    assert ordered == ["config", "upgrade", "control.reboot", "control.reset"]


def test_shared_physical_credential_preserves_restricted_permission_for_restoration():
    plan = run_domain(
        "domain.sharedPhysicalCredentialPlan(["
        "{type:0,code:'123456',repeat:16,times:3,tag:'not-for-insert'}"
        "], '123456', 0)"
    )

    assert plan["action"] == "replace"
    assert plan["deletions"] == [{"type": 0, "code": "123456"}]
    assert plan["originalPermissions"] == [
        {"type": 0, "code": "123456", "repeat": 16, "times": 3}
    ]


def test_shared_physical_credential_blocks_unsafe_replacement_when_restore_fields_are_missing():
    plan = run_domain(
        "domain.sharedPhysicalCredentialPlan([{type:0,code:'123456'}], '123456', 0)"
    )

    assert plan["action"] == "blocked"
    assert "无法安全临时替换" in plan["reason"]


def test_permission_inventory_page_completion_uses_total_or_short_page():
    values = run_domain("["
        "domain.permissionInventoryPageComplete({total:8},5,0,5),"
        "domain.permissionInventoryPageComplete({total:8},3,1,5),"
        "domain.permissionInventoryPageComplete({},5,0,5),"
        "domain.permissionInventoryPageComplete({},2,1,5)"
        "]")

    assert values == [False, True, False, True]


def test_resource_md5_uses_a_known_binary_vector():
    digest = run_crypto("crypto.md5Bytes(new TextEncoder().encode('abc'))")

    assert digest == "900150983CD24FB0D6963F7D28E17F72"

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
























def test_full_flow_order_keeps_all_configuration_cases_before_permissions():
    ordered = run_domain(
        "domain.orderMqttCaseIds("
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
        "domain.orderMqttCaseIds("
        "['control.reset','upgrade','control.reboot','config'],"
        "[{id:'control.reset',category:'远程控制',runOrder:999990},"
        "{id:'upgrade',category:'远程升级',runOrder:50},"
        "{id:'control.reboot',category:'远程控制',runOrder:999980},"
        "{id:'config',category:'配置设置',runOrder:10}],"
        "{'配置设置':1,'远程控制':3,'远程升级':4},"
        "['control.reboot','control.reset'])"
    )

    assert ordered == ["config", "upgrade", "control.reboot", "control.reset"]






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

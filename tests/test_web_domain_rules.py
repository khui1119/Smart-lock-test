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
        "domain.firmwareVersionFromUrl('https://host/Debug_L001_V11_V2.3.1_1783653342.bin'),"
        "domain.firmwareVersionFromUrl('https://host/vg001_v11_lock_touch_1.0.13.zip'),"
        "domain.firmwareVersionFromUrl('https://host/lock_wifi_1.1.21.bin')"
        "]")

    assert values == [
        "Debug_L001_V11_2.3.1",
        "vg001_v11_lock_touch_1.0.13",
        "lock_wifi_1.1.21",
    ]


def test_upgrade_config_comparison_ignores_runtime_and_target_version_fields():
    changes = run_domain("domain.upgradeConfigChanges("
        "{sysInfo:{version:'old',deviceName:'lock',battery:90,sysTime:1},doorInfo:{sound:1,lockStatus:0}},"
        "{sysInfo:{version:'new',deviceName:'lock',battery:80,sysTime:2},doorInfo:{sound:1,lockStatus:1}},"
        "'sysInfo.version')")

    assert changes == []


def test_upgrade_config_comparison_reports_stable_setting_changes():
    changes = run_domain("domain.upgradeConfigChanges("
        "{sysInfo:{deviceName:'lock'},doorInfo:{sound:1}},"
        "{sysInfo:{deviceName:'lock'},doorInfo:{sound:0}},"
        "'')")

    assert changes == ["doorInfo.sound：1 -> 0"]


def test_permission_and_serial_helpers_cover_device_reply_shapes():
    values = run_domain("["
        "domain.permissionDataIsEmpty({codes:[]}),"
        "domain.permissionDataIsEmpty({codes:['123456']}),"
        "domain.serialMatches('abcdef123456', 'abcdef1234'),"
        "domain.serialMatches('abcdef123456', 'other')"
        "]")

    assert values == [True, False, True, False]


def test_physical_password_preflight_queries_all_without_optional_filters():
    plan = run_domain("domain.physicalPasswordPreflightPlan(['123456','789000','123456'], 0)")

    assert plan == {
        "targetCodes": ["123456", "789000"],
        "permissionType": 0,
        "query": {"page": 0, "size": 5},
    }


def test_physical_permission_window_is_activated_without_losing_repeat_constraints():
    active = run_domain(
        "domain.activatePhysicalPermissionData("
        "{type:0,code:'654329',repeat:31,beginTime:1,endTime:2,weekRepeat:1,"
        "timePeriodBegin1:1,timePeriodEnd1:2,timePeriodBegin2:3,timePeriodEnd2:4,"
        "timePeriodBegin3:5,timePeriodEnd3:6,times:0},200000)"
    )

    assert active == {
        "type": 0,
        "code": "654329",
        "repeat": 31,
        "beginTime": 113600,
        "endTime": 286400,
        "weekRepeat": 127,
        "timePeriodBegin1": 0,
        "timePeriodEnd1": 86400,
        "timePeriodBegin2": 0,
        "timePeriodEnd2": 86400,
        "timePeriodBegin3": 0,
        "timePeriodEnd3": 86400,
        "times": 3,
    }


def test_physical_password_preflight_only_deletes_matching_existing_passwords():
    deletions = run_domain(
        "domain.physicalPasswordDeletions("
        "[{code:'111111',type:0},{code:'123456',type:0},{code:'123456',type:0},"
        "{code:'789000',type:1}],['123456','789000'],0)"
    )

    assert deletions == [{"type": 0, "code": "123456"}]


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

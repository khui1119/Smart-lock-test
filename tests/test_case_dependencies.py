import json
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_dependencies(expression: str):
    module_uri = (ROOT / "web" / "case-dependencies.mjs").as_uri()
    script = f'import * as dependency from {json.dumps(module_uri)}; console.log(JSON.stringify({expression}));'
    result = subprocess.run(
        ["node", "--input-type=module", "--eval", script],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return json.loads(result.stdout)


def test_dependencies_are_auto_included_and_topologically_sorted():
    plan = run_dependencies(
        "dependency.resolveCaseExecutionPlan("
        "['close'],"
        "["
        "{id:'prepare',runOrder:30,dependencies:[],suites:['full']},"
        "{id:'open',runOrder:20,dependencies:['prepare'],suites:['full']},"
        "{id:'close',runOrder:10,dependencies:['open'],suites:['full']}"
        "],{activeSuite:'full'})"
    )

    assert plan == {
        "ids": ["prepare", "open", "close"],
        "autoIncluded": ["prepare", "open"],
        "errors": [],
    }


def test_missing_cross_suite_and_circular_dependencies_are_rejected():
    missing = run_dependencies(
        "dependency.resolveCaseExecutionPlan("
        "['physical'],"
        "["
        "{id:'physical',dependencies:['protocol'],suites:['full']},"
        "{id:'protocol',dependencies:[],suites:['protocol']}"
        "],{activeSuite:'full'})"
    )
    circular = run_dependencies(
        "dependency.resolveCaseExecutionPlan("
        "['a'],[{id:'a',dependencies:['b']},{id:'b',dependencies:['a']}])"
    )

    assert missing["ids"] == []
    assert "不属于当前模式" in missing["errors"][0]
    assert circular["ids"] == []
    assert "形成循环" in circular["errors"][0]


def test_failed_dependencies_are_reported_before_device_execution():
    failed = run_dependencies(
        "dependency.failedCaseDependencies("
        "{id:'close',dependencies:['open','prepare']},"
        "new Map([['open',false],['prepare',true]]))"
    )

    assert failed == ["open"]


def test_optional_cleanup_order_does_not_auto_select_clear():
    cases = "[{id:'user-delete',orderAfter:['key-clear']},{id:'key-clear'}]"
    plan = run_dependencies("dependency.resolveCaseExecutionPlan(['user-delete']," + cases + ")")
    assert plan['ids'] == ['user-delete']
    plan = run_dependencies("dependency.resolveCaseExecutionPlan(['user-delete','key-clear']," + cases + ")")
    assert plan['ids'] == ['key-clear', 'user-delete']
    failed = run_dependencies("dependency.failedCaseDependencies({orderAfter:['key-clear']}, new Map([['key-clear',false]]))")
    assert failed == ['key-clear']

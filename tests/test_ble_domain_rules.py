import json
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_ble_domain(expression: str):
    module_uri = (ROOT / "web" / "ble-domain.mjs").as_uri()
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


def test_ble_physical_cases_are_prioritized_for_display():
    ordered = run_ble_domain(
        "domain.prioritizeBlePhysicalCases(["
        "{id:'normal-a'},"
        "{id:'physical-a',physicalScenario:'mqttPasswordDoor'},"
        "{id:'normal-b'},"
        "{id:'physical-b',physicalScenario:'bleRemoteDoor'}"
        "]).map(item=>item.id)"
    )

    assert ordered == ["physical-a", "physical-b", "normal-a", "normal-b"]

"""Saved BLE custom cases: round trips, frame construction, and capability gates."""

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import ble_protocol
from automation import ble_runtime, custom_case_catalog

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def catalog_store(monkeypatch, tmp_path):
    monkeypatch.setattr(custom_case_catalog, "CATALOG_PATH", tmp_path / "cases.json")


def save_cases(cases, hidden=()):
    cases = [{"modelId": "002", **case} for case in cases]
    return custom_case_catalog.save_custom_case_catalog({
        "protocol": "ble", "catalog": {"cases": cases, "hiddenCaseIds": list(hidden)},
    })["catalog"]


def test_backend_preserves_all_byte_commands_after_save_and_reload(catalog_store):
    cases = [{"id": f"custom.ble.byte-{command}", "title": "字节往返", "command": command} for command in range(256)]
    save_cases(cases)
    loaded = custom_case_catalog.load_custom_case_catalog({"protocol": "ble"})["catalog"]
    saved_again = save_cases(loaded["cases"])
    assert [case["command"] for case in saved_again["cases"]] == list(range(256))


def test_browser_catalog_preserves_commands_in_single_and_workflow_round_trips():
    script = """
      import * as catalog from './web/ble-case-catalog.mjs';
      import * as ownership from './web/case-ownership.mjs';
      import * as categories from './web/management-categories.mjs';
      import {generatedAutomationCases} from './web/automation-case-scope.mjs';
      import fs from 'node:fs';
      import vm from 'node:vm';
      let stored = {cases:[],hiddenCaseIds:[]};
      globalThis.fetch = async (path, options) => {
        if(path.endsWith('/save')) stored = JSON.parse(options.body).catalog;
        return {ok:true,json:async()=>({ok:true,catalog:structuredClone(stored)})};
      };
      const singles=Array.from({length:256},(_,command)=>catalog.normalizeBleCase({id:`custom.ble.${command}`,title:'单条',command,suites:['protocol']}));
      const flow=catalog.normalizeBleCase({id:'custom.ble.flow',title:'闭环',caseType:'workflow',suites:['full'],workflowSteps:[
        {command:'A4',phase:'main'},{command:'FF',phase:'main'},{command:'00',phase:'cleanup'}]});
      await catalog.saveBleCaseCatalog({cases:[...singles,flow],hiddenCaseIds:['builtin.hidden']});
      await catalog.loadBleCaseCatalog();
      await catalog.saveBleCaseCatalog(catalog.readBleCaseCatalog());
      const source=fs.readFileSync('web/app.js','utf8');
      const start=source.indexOf('function applyBleCaseCatalog(');
      const end=source.indexOf('\\nfunction ',start+1);
      const context=vm.createContext({...catalog,...ownership,...categories,generatedAutomationCases,isCaseRecycled:()=>false,state:{bleSourceCases:[{id:'builtin.hidden'},{id:'builtin.visible'}],bleSourcePresets:{}},bleCaseManager:{setSourceCases:()=>{}}});
      vm.runInContext(source.slice(start,end)+';applyBleCaseCatalog();',context);
      console.log(JSON.stringify({stored,visible:context.state.cases.map(item=>item.id),preset:context.state.presets['custom.ble.164']}));
    """
    result = subprocess.run(["node", "--input-type=module", "--eval", script], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True)
    actual = json.loads(result.stdout)
    assert [item["command"] for item in actual["stored"]["cases"][:-1]] == list(range(256))
    assert [step["command"] for step in actual["stored"]["cases"][-1]["workflowSteps"]] == [0xA4, 0xFF, 0]
    assert actual["preset"]["command"] == 0xA4
    assert "builtin.hidden" not in actual["visible"]
    assert "builtin.visible" in actual["visible"] and "custom.ble.flow" in actual["visible"]


def test_saved_workflow_steps_build_with_their_own_commands(catalog_store):
    case = save_cases([{"id": "custom.ble.flow", "title": "离线闭环", "caseType": "workflow", "workflowSteps": [
        {"command": "01", "dataHex": "0500", "phase": "main"},
        {"command": "07", "dataHex": "1600", "phase": "main"},
        {"command": "13", "dataHex": "00000300", "phase": "cleanup"},
    ]}])["cases"][0]
    for step in case["workflowSteps"]:
        result = ble_runtime.build_ble_message({"caseId": case["id"], "modelId": "002", "ble": {"headerMode": "none"}, "customBlePreset": step})
        assert result["payload"]["command"] == f"0x{step['command']:02X}"
        assert result["payload"]["dataHex"].replace(" ", "") == step["dataHex"]


def test_custom_execution_uses_saved_capabilities_and_actual_device(catalog_store, monkeypatch):
    case = save_cases([{"id": "custom.ble.nfc", "title": "能力检查", "modelId": "001", "command": "10", "requiredCapabilities": ["credential.nfc"]}])["cases"][0]
    monkeypatch.setitem(ble_runtime.BLE_SESSIONS, "offline", SimpleNamespace(manufacturer_id=0x0002))
    monkeypatch.setattr(ble_runtime, "run_ble_visual_case", lambda request: pytest.fail("unsupported capability reached device transport"))
    result = ble_runtime.run_ble_visual_case_with_profile({
        "caseId": case["id"], "sessionId": "offline", "modelId": "001",
        "customBlePreset": {**case, "requiredCapabilities": []},
    })
    assert result["sent"] is False
    assert result["status"] == "not-supported"
    assert result["eligibility"]["requiredCapabilities"] == ["credential.nfc"]


@pytest.mark.parametrize("mode", ["unsaved", "hidden", "changed", "deleted"])
def test_unregistered_or_changed_custom_case_never_reaches_transport(catalog_store, monkeypatch, mode):
    case = {"id": "custom.ble.query", "title": "只读查询", "command": "07", "dataHex": "1600"}
    if mode != "unsaved":
        case = save_cases([case], [case["id"]] if mode == "hidden" else [])["cases"][0]
    if mode == "deleted":
        save_cases([])
    request = {"caseId": case["id"], "modelId": "002", "customBlePreset": {**case, "dataHex": "010101" if mode == "changed" else "1600"}}
    monkeypatch.setattr(ble_runtime, "run_ble_visual_case", lambda request: pytest.fail("blocked request reached transport"))
    assert ble_runtime.run_ble_visual_case_with_profile(request)["sent"] is False
    with pytest.raises(ble_protocol.ProtocolError):
        ble_runtime.build_ble_message(request)

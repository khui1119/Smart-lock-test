"""001 and 002 must receive their catalogs, not the compact 004-family catalog."""
import json
import subprocess
from types import SimpleNamespace

import pytest

from automation import ble_runtime
from automation.case_definitions import BLE_PRESETS, SUPPORTED_BLE_CASE_IDS, list_ble_cases
from automation.device_profile_service import device_profile_catalog_payload
from test_device_profile_domain import ROOT

EXTRA_CASES = ['whitelist.addPassword', 'whitelist.queryPassword', 'access.queryRecords',
               'net.configWifiMqtt', 'config.queryAutoLock', 'resource.type2.full']


def test_full_catalog_retains_compact_scope_metadata():
    compact = {case['id'] for case in list_ble_cases()}
    full = {case['id']: case for case in list_ble_cases('002')}
    assert compact == SUPPORTED_BLE_CASE_IDS
    assert len(full) > 100
    assert set(EXTRA_CASES) <= full.keys()
    for case_id, case in full.items():
        assert case['supportedModels'] == ([] if case_id in compact else ['002'] if case_id == 'calibrate.autoLock' else ['001', '002'])
    assert {c['id'] for c in list_ble_cases('004_FP')} == compact
    assert 'config.openTimeout20s' not in full  # internal readback request


def test_real_catalog_filtered_with_real_profiles_matches_each_model():
    cases = list_ble_cases('002')
    profiles = device_profile_catalog_payload()['profiles']
    script = """
import fs from 'node:fs';
import {evaluateCaseCapabilities} from './web/device-profile-domain.mjs';
const {cases,profiles}=JSON.parse(fs.readFileSync(0,'utf8'));
console.log(JSON.stringify(Object.fromEntries(profiles.map(profile=>[profile.modelId,
  cases.filter(item=>evaluateCaseCapabilities(item,profile).sendAllowed).map(item=>item.id)]))));
"""
    completed = subprocess.run(['node', '--input-type=module', '--eval', script],
        input=json.dumps({'cases':cases,'profiles':profiles}), cwd=ROOT,
        capture_output=True, text=True, encoding='utf-8', check=True)
    result = json.loads(completed.stdout)
    assert set(EXTRA_CASES) <= set(result['002'])
    assert 'bind.bindApp' not in result['002']
    assert set(EXTRA_CASES) <= set(result['001'])
    assert 'calibrate.autoLock' not in result['001']
    assert 'bind.bindApp' in result['001']
    for model in ('004_FP', 'K004'):
        assert set(result[model]) <= SUPPORTED_BLE_CASE_IDS
        assert not (set(EXTRA_CASES) & set(result[model]))
    assert 'config.setBleAdvertise' in result['002']
    assert 'config.setBleAdvertise' not in result['004_FP']


@pytest.mark.parametrize('model,manufacturer', [('001', 2), ('002', 4)])
@pytest.mark.parametrize('case_id', ['whitelist.queryPassword', 'access.queryRecords', 'config.queryAutoLock', 'config.openTimeout20s'])
def test_extended_build_and_execute_gate_use_actual_session(case_id, model, manufacturer, monkeypatch):
    monkeypatch.setitem(ble_runtime.BLE_SESSIONS, '002-session', SimpleNamespace(manufacturer_id=manufacturer))
    request = {'caseId':case_id,'sessionId':'002-session','modelId':'004_FP','ble':{'headerMode':'none'}}
    assert ble_runtime.ble_case_eligibility(request)['sendAllowed'] is True
    assert ble_runtime.build_ble_message(request)['ok'] is True
    monkeypatch.setattr(ble_runtime, 'run_ble_visual_case', lambda _: {'ok':True,'received':[]})
    result = ble_runtime.run_ble_visual_case_with_profile(request)
    assert result['ok'] and result['eligibility']['modelId'] == model
    monkeypatch.setitem(ble_runtime.BLE_SESSIONS, '004-session', SimpleNamespace(manufacturer_id=21))
    request.update(sessionId='004-session',modelId='002')
    assert ble_runtime.ble_case_eligibility(request)['sendAllowed'] is False
    assert ble_runtime.run_ble_visual_case_with_profile(request)['sent'] is False


def test_002_offline_preview_and_non_002_protection():
    assert ble_runtime.build_ble_message({'caseId':'whitelist.queryPassword','modelId':'002'})['ok']
    from ble_protocol import ProtocolError
    with pytest.raises(ProtocolError):
        ble_runtime.build_ble_message({'caseId':'whitelist.queryPassword','modelId':'004_FP'})


def test_restored_verification_dependencies_exist_in_002_catalog():
    from test_ble_empty_query_results import run_judgement
    ids = [case['id'] for case in list_ble_cases('002')]
    from automation.ble_case_data import BLE_TEST_PASSWORD_TOKENS
    passwords = {role: str(910000 + index) for index, role in enumerate(BLE_TEST_PASSWORD_TOKENS)}
    references = run_judgement(f'{json.dumps(ids)}.flatMap(id=>buildBleVerificationRequests({{id}},{{testPasswords:{json.dumps(passwords)},presets:{{}},buildRequest:caseId=>({{caseId}})}}).map(v=>v.request.caseId))')
    assert set(references) <= set(BLE_PRESETS)


def test_rendered_protocol_list_changes_with_real_model_catalog():
    script = r"""
import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
import {evaluateCaseCapabilities} from './web/device-profile-domain.mjs';
const {cases,profiles}=JSON.parse(fs.readFileSync(0,'utf8'));
let profile,shown=[];
const context=vm.createContext({state:{protocol:'ble',cases},fields:{caseList:{},reportCaseList:{}},activeSuite:()=> 'protocol',
 deviceProfileManager:{evaluateCase:item=>evaluateCaseCapabilities(item,profile)},
 renderCommandCaseGroups:(_,items)=>shown=items.map(x=>x.id),renderCaseGroups:()=>{},updateBleAdvertiseUi:()=>{}});
const source=fs.readFileSync('web/app.js','utf8');
for(const name of ['renderCases','caseSupportsActiveSuite','isMonitorCase']){
 const start=source.indexOf(`function ${name}(`),end=source.indexOf('\nfunction ',start+1);vm.runInContext(source.slice(start,end),context);
}
const counts={};
for(const model of ['004_FP','001','002','001','004_FP']){
 profile=profiles.find(p=>p.modelId===model);vm.runInContext('renderCases()',context);counts[model]=shown.length;
 assert.equal(shown.includes('whitelist.queryPassword'),['001','002'].includes(model));
 assert.equal(shown.includes('access.queryRecords'),['001','002'].includes(model));
 assert.equal(shown.includes('net.configWifiMqtt'),['001','002'].includes(model));
 assert.equal(shown.includes('calibrate.autoLock'),model==='002');
 assert.equal(shown.includes('bind.bindApp'),model!=='002');
}
assert(counts['002']>counts['004_FP']+50);
console.log(JSON.stringify(counts));
"""
    result = subprocess.run(['node', '--input-type=module', '--eval', script],
        input=json.dumps({'cases':list_ble_cases('002'),'profiles':device_profile_catalog_payload()['profiles']}),
        cwd=ROOT, capture_output=True, text=True, encoding='utf-8', check=True)
    counts = json.loads(result.stdout)
    assert counts['002'] > counts['004_FP']


def test_firmware_types_share_upgrade_category_and_other_resources_stay_separate():
    cases = {case['id']: case for case in list_ble_cases('002')}
    assert "resource.type1.full" not in cases
    for file_type in (0, 2, 3, 4, 5, 6, 7, 8):
        case = cases[f'resource.type{file_type}.full']
        assert case['category'] == ('固件升级' if file_type < 3 else '资源传输')
        assert case['title'].startswith('升级' if file_type < 3 else '资源传输完整流程')
    assert cases['calibrate.autoLock']['category'] == '设备校准'


@pytest.mark.parametrize('alias', ['001', 'L001', 'l001'])
def test_001_alias_catalog_and_preview(alias):
    ids = {case['id'] for case in list_ble_cases(alias)}
    assert set(EXTRA_CASES) <= ids
    assert 'calibrate.autoLock' not in ids
    assert ble_runtime.build_ble_message({'caseId': 'whitelist.queryPassword', 'modelId': alias})['ok']

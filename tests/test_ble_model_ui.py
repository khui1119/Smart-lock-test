"""Exercise production UI state transitions and filters without a BLE adapter."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_connected_device_snapshot_and_unsupported_case_filter():
    script = r"""
import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
const source=fs.readFileSync('web/app.js','utf8');
const noop=()=>{};
const state={protocol:'ble',bleDevices:[{address:'OLD',modelId:'004_FP'}],cases:[]};
const fields={bleDeviceSelect:{value:'OLD'},caseList:{},reportCaseList:{}};
let commands=[],events=[],profile=null;
const context=vm.createContext({state,fields,window:{},
  deviceProfileManager:{currentExecutionProfile:()=>state.bleConnectedDevice,setConnectedBleProfile:p=>profile=p,clearConnectedBleProfile:()=>profile=null,evaluateCase:item=>({status:item.status})},
  upsertBleDevice:d=>state.bleDevices.push(d),loadCases:async()=>false,renderCases:noop,updateAutomationModeUi:noop,updateBleConnectionUi:noop,updateBleUpgradeUi:noop,
  renderCommandCaseGroups:(_,items)=>commands=items,renderCaseGroups:(_,items)=>events=items,
  updateBleAdvertiseUi:noop,isMonitorCase:item=>item.monitor,caseSupportsActiveSuite:item=>item.suite!==false,
});
for(const name of ['syncSharedBleConnection','connectedBleDevice']){
 const start=source.indexOf(`function ${name}(`);const end=source.indexOf('\nfunction ',start+1);
 vm.runInContext(source.slice(start,end),context);
}
vm.runInContext("syncSharedBleConnection({detail:{connected:true,sessionId:'new',address:'NEW',profile:{modelId:'002'}}})",context);
assert.equal(profile.modelId,'002');assert.equal(fields.bleDeviceSelect.value,'NEW');
fields.bleDeviceSelect.value='OLD';
assert.equal(vm.runInContext('connectedBleDevice().modelId',context),'002');
vm.runInContext("syncSharedBleConnection({detail:{connected:false}})",context);
assert.equal(profile,null);assert.equal(state.bleConnectedDevice,null);assert.equal(state.bleSessionId,'');
const start=source.indexOf('function renderCases(');const end=source.indexOf('\nfunction ',start+1);vm.runInContext(source.slice(start,end),context);
for(const protocol of ['mqtt','ble']){
 state.protocol=protocol;
 state.cases=[{id:'yes',status:'allowed'},{id:'no',status:'not-supported'},{id:'unknown',status:'blocked'},
   {id:'other-suite',status:'allowed',suite:false},{id:'event-no',status:'not-supported',monitor:true},{id:'event-yes',status:'allowed',monitor:true}];
 vm.runInContext('renderCases()',context);
 assert.deepEqual(commands.map(x=>x.id),['yes','unknown']);assert.deepEqual(events.map(x=>x.id),['event-yes']);
}
"""
    result = subprocess.run(['node', '--input-type=module', '--eval', script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_ble_bulk_selection_survives_async_002_catalog_render_without_opening_gates():
    script = r"""
import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
const source=fs.readFileSync('web/app.js','utf8');
class Checkbox { constructor(id, disabled=false, checked=false) { this.dataset={caseId:id};this.disabled=disabled;this.checked=checked;this.listeners={}; }
  matches(selector){return selector==='[data-case-id]';} addEventListener(name,fn){this.listeners[name]=fn;} }
class Button { constructor(){this.listeners={};this.disabled=false;} addEventListener(name,fn){this.listeners[name]=fn;} click(){if(!this.disabled)this.listeners.click?.({});} }
let checkboxes=[];const buttons={selectAll:new Button(),selectNormal:new Button(),selectAbnormal:new Button(),selectAllSafe:new Button(),selectNone:new Button()};
const state={protocol:'ble',cases:[],caseSelection:{mode:'default',ids:[]},bleDevices:[]};
const caseList={listeners:{},addEventListener(name,fn){this.listeners[name]=fn;}};
const fields={...buttons,caseList,bleDeviceSelect:{value:''}};
let releaseLoad;
const context=vm.createContext({state,fields,window:{},document:{querySelectorAll:selector=>selector==='[data-case-id]'?checkboxes:selector==='[data-case-id]:checked'?checkboxes.filter(item=>item.checked):[]},
 deviceProfileManager:{currentExecutionProfile:()=>state.bleConnectedDevice,setConnectedBleProfile(){},clearConnectedBleProfile(){},evaluateCase:item=>({sendAllowed:!item.blocked,status:item.blocked?'blocked':'allowed'})},
 upsertBleDevice(){},updateAutomationModeUi(){},updateBleConnectionUi(){},updateBleUpgradeUi(){},updateBleAdvertiseUi(){},
 loadCases:()=>new Promise(resolve=>{releaseLoad=()=>{state.cases=[
   {id:'old-normal',category:'设备信息',defaultSelected:true},
   {id:'new-normal',category:'设备信息',defaultSelected:true},
   {id:'negative',category:'设备信息',allowInvalid:true},
   {id:'danger',category:'设备信息',dangerous:true},
   {id:'blocked',category:'设备信息',blocked:true,defaultSelected:true},
 ];resolve(true);}}),
 renderCases(){checkboxes=state.cases.map(item=>new Checkbox(item.id,Boolean(item.blocked),context.caseShouldBeSelected(item,!item.blocked)));},
});
for(const name of ['caseSelectionMatches','caseShouldBeSelected','selectedCaseIds','setCaseSelection','setCategorySelection','connectedBleDevice','syncSharedBleConnection']){
 const start=source.indexOf(`function ${name}(`);const end=source.indexOf('\nfunction ',start+1);vm.runInContext(source.slice(start,end),context);
}
const bindingStart=source.indexOf('  fields.selectAll.addEventListener');
const bindingEnd=source.indexOf('  fields.caseList.addEventListener',bindingStart);
vm.runInContext(source.slice(bindingStart,bindingEnd),context);
state.cases=[{id:'old-normal',category:'设备信息',defaultSelected:true}];context.renderCases();
vm.runInContext("syncSharedBleConnection({detail:{connected:true,sessionId:'sim-session',address:'SIM',profile:{modelId:'002'}}})",context);
buttons.selectNormal.click();
assert.deepEqual(checkboxes.filter(item=>item.checked).map(item=>item.dataset.caseId),['old-normal']);
releaseLoad();await new Promise(resolve=>setTimeout(resolve,0));
assert.deepEqual(checkboxes.filter(item=>item.checked).map(item=>item.dataset.caseId),['old-normal','new-normal','danger']);
assert.equal(checkboxes.find(item=>item.dataset.caseId==='blocked').disabled,true);
assert.equal(checkboxes.find(item=>item.dataset.caseId==='blocked').checked,false);
buttons.selectAbnormal.click();assert.deepEqual(checkboxes.filter(item=>item.checked).map(item=>item.dataset.caseId),['negative']);
buttons.selectAllSafe.click();assert.deepEqual(checkboxes.filter(item=>item.checked).map(item=>item.dataset.caseId),['old-normal','new-normal']);
buttons.selectAll.click();assert.deepEqual(checkboxes.filter(item=>item.checked).map(item=>item.dataset.caseId),['old-normal','new-normal','negative','danger']);
buttons.selectNone.click();assert.equal(checkboxes.some(item=>item.checked),false);
context.setCategorySelection('设备信息','case',true,'normal');
assert.deepEqual(checkboxes.filter(item=>item.checked).map(item=>item.dataset.caseId),['old-normal','new-normal','danger']);
assert.equal(checkboxes.find(item=>item.dataset.caseId==='blocked').checked,false);
context.setCategorySelection('设备信息','case',false,'all');assert.equal(checkboxes.some(item=>item.checked),false);
const changeStart=source.indexOf('  fields.caseList.addEventListener');
const changeEnd=source.indexOf('  fields.bleBindingTargetSn?.addEventListener',changeStart);
vm.runInContext(source.slice(changeStart,changeEnd),context);
checkboxes.find(item=>item.dataset.caseId==='old-normal').checked=true;
caseList.listeners.change({target:checkboxes.find(item=>item.dataset.caseId==='old-normal')});
context.renderCases();assert.deepEqual(checkboxes.filter(item=>item.checked).map(item=>item.dataset.caseId),['old-normal']);
vm.runInContext("syncSharedBleConnection({detail:{connected:true,sessionId:'sim-session-2',address:'SIM2',profile:{modelId:'001'}}})",context);
assert.equal(state.caseSelection.mode,'default');
state.protocol='mqtt';state.cases=[{id:'mqtt-default',defaultSelected:true}];context.renderCases();
assert.deepEqual(checkboxes.filter(item=>item.checked).map(item=>item.dataset.caseId),['mqtt-default']);
""";
    result = subprocess.run(['node', '--input-type=module', '--eval', script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_set_busy_does_not_reenable_capability_blocked_cases():
    script = r"""
import fs from 'node:fs';import vm from 'node:vm';import assert from 'node:assert/strict';
const source=fs.readFileSync('web/app.js','utf8');
const make=()=>({disabled:false,value:'',classList:{toggle(){}}});
const fields={};for(const name of ['stopRun','runSelected','exportReport','clearReport','selectAll','selectNormal','selectAbnormal','selectAllSafe','selectNone','protocolSuite','mqttOpenCustomCaseDialog','bleOpenCustomCaseDialog','mqttDeleteCase','mqttDeleteCaseSelect','mqttRestoreCase','mqttRestoreCaseSelect','startLiveListen']) fields[name]=make();
const boxes=[{dataset:{caseId:'allowed'},disabled:false,matches:()=>true},{dataset:{caseId:'blocked'},disabled:true,matches:()=>true}];
const state={cases:[{id:'allowed'},{id:'blocked'}],running:false,liveListenSessionId:'',protocol:'ble'};
const selector=make();
const context=vm.createContext({state,fields,document:{querySelectorAll:()=>boxes,getElementById:()=>selector},deviceProfileManager:{currentExecutionProfile:()=>state.bleConnectedDevice,setBusy(){},evaluateCase:item=>({sendAllowed:item.id==='allowed'})},updateBleConnectionUi(){}});
const start=source.indexOf('function setBusy('),end=source.indexOf('\nfunction setStatus',start+1);vm.runInContext(source.slice(start,end),context);
context.setBusy(true);assert.equal(selector.disabled,true);context.setBusy(false);
assert.equal(boxes[0].disabled,false);assert.equal(boxes[1].disabled,true);
assert.equal(selector.disabled,false);
state.liveListenSessionId='synthetic';context.updateMqttExecutionSelection();assert.equal(selector.disabled,true);
state.liveListenSessionId='';state.mqttListenStarting=true;context.updateMqttExecutionSelection();assert.equal(selector.disabled,true);
""";
    result = subprocess.run(['node', '--input-type=module', '--eval', script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_shared_connection_replays_current_snapshot_for_late_listeners():
    script = r"""
import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
const listeners=new Map(),events=[];
const context=vm.createContext({document:{querySelectorAll:()=>[]},sessionStorage:{getItem:()=>null},
 window:{addEventListener:(name,fn)=>listeners.set(name,fn),dispatchEvent:event=>events.push(event)},
 CustomEvent:class {constructor(type,options){this.type=type;this.detail=options.detail;}},
 readSharedBleConnection:()=>({}),writeSharedBleConnection:()=>{},scopedStorageKey:key=>key,
});
const source=fs.readFileSync('web/shared-ble-connection.mjs','utf8').replace(/^import .*;\r?\n/gm,'');
vm.runInContext(source,context);
vm.runInContext("window.sharedBleSessionId='current';setConnected(true,{address:'NEW',profile:{modelId:'002'}})",context);
events.length=0;listeners.get('shared-ble-connection-sync-request')();
assert.equal(events.length,1);assert.equal(events[0].detail.profile.modelId,'002');assert.equal(events[0].detail.sessionId,'current');
vm.runInContext('setConnected(false)',context);events.length=0;listeners.get('shared-ble-connection-sync-request')();
assert.equal(events[0].detail.connected,false);assert.equal(events[0].detail.profile,undefined);
"""
    result = subprocess.run(['node', '--input-type=module', '--eval', script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr

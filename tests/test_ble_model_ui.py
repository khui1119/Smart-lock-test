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
  deviceProfileManager:{setConnectedBleProfile:p=>profile=p,clearConnectedBleProfile:()=>profile=null,evaluateCase:item=>({status:item.status})},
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

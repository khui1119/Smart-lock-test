"""Offline regression for shared workspace navigation and delayed catalogs."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_protocol_navigation_and_out_of_order_catalogs():
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const app=fs.readFileSync('web/app.js','utf8'),performance=fs.readFileSync('web/performance.mjs','utf8');
const state={protocol:'ble',bleSessionId:'connected',running:false,liveListenSessionId:'',protocolResults:{},records:[],executionLog:[]};
const noop=()=>{};
const fields=new Proxy({}, {get:(o,k)=>o[k] ||= {classList:{toggle:noop}}});
let workspaceChange;
const window={addEventListener:(type,fn)=>{if(type==='platform-workspace-change') workspaceChange=fn;}};
const pending=[];
const context=vm.createContext({state,fields,window,fetch:url=>new Promise(resolve=>pending.push({url,resolve})),
loadMqttCaseCatalog:async()=>{},loadBleCaseCatalog:async()=>{},
applyMqttCaseCatalog:()=>{state.cases=state.mqttSourceCases},applyBleCaseCatalog:()=>{state.cases=state.bleSourceCases},
 updateBleUpgradeUi:noop,updateAutomationModeUi:()=>{fields.pageTitle.textContent=state.protocol.toUpperCase()+' 纯协议自动化';},renderCases:noop,renderSummary:noop,renderDetail:noop,
renderExecutionLog:noop,setStatus:noop,updateBleConnectionUi:noop,suiteLabel:()=>state.protocol});
vm.runInContext(app.slice(app.indexOf('let caseLoadVersion'),app.indexOf('function applyBleCaseCatalog')),context);
vm.runInContext(app.slice(app.indexOf('async function switchProtocol'),app.indexOf('function activeSuite')),context);
(async()=>{
 const mqtt=vm.runInContext("switchProtocol('mqtt')",context);
 assert.equal(state.protocol,'mqtt');assert.equal(state.bleSessionId,'connected');
 const ble=vm.runInContext("switchProtocol('ble')",context);
 assert.equal(pending[0].url,'/api/presets');assert.equal(pending[1].url,'/api/ble/presets');
 pending[1].resolve({json:async()=>({cases:['ble-case']})});await ble;
 pending[0].resolve({json:async()=>({cases:['mqtt-case']})});await mqtt;
 assert.deepEqual(state.cases,['ble-case']);
 state.records=[{id:'ble-result'}];state.running=true;
 await vm.runInContext("switchProtocol('ble')",context);
 assert.equal(state.protocol,'ble');assert.deepEqual(state.records,[{id:'ble-result'}]);
 await vm.runInContext("switchProtocol('mqtt')",context);assert.equal(state.protocol,'ble');
 state.running=false;state.liveListenSessionId='ble-listen';
 // Run both production click registrations in capture/bubble order.
 const listeners=[];const mqttButton={dataset:{workspace:'mqtt'},addEventListener:(_,fn,options)=>listeners.push({fn,capture:!!options?.capture})};
 const bleButton={dataset:{workspace:'ble'},addEventListener:(_,fn,options)=>listeners.push({fn,capture:!!options?.capture})};
 context.fields={mqttTab:mqttButton,bleTab:bleButton};context.navButtons=[mqttButton,bleButton];
 let workspace='ble';context.setWorkspace=value=>workspace=value;
 vm.runInContext(app.slice(app.indexOf('  [fields.mqttTab, fields.bleTab]'),app.indexOf('  fields.protocolSuite.addEventListener')),context);
 vm.runInContext(app.slice(app.indexOf('  window.addEventListener("platform-workspace-change"'),app.indexOf('  [fields.mqttTab, fields.bleTab]')),context);
 vm.runInContext(performance.slice(performance.indexOf('navButtons.forEach((button) => button.addEventListener'),performance.indexOf('function bindPerformanceTabs')),context);
 const opposite={defaultPrevented:false,preventDefault(){this.defaultPrevented=true}};
 [listeners[0],listeners[2]].sort((a,b)=>Number(b.capture)-Number(a.capture)).forEach(({fn})=>fn(opposite));
 assert.equal(workspace,'ble');assert.equal(opposite.defaultPrevented,true);
 const same={defaultPrevented:false,preventDefault(){this.defaultPrevented=true}};
 [listeners[1],listeners[3]].sort((a,b)=>Number(b.capture)-Number(a.capture)).forEach(({fn})=>fn(same));
 assert.equal(workspace,'ble');assert.equal(same.defaultPrevented,false);
 workspaceChange({detail:{workspace:'ble'}});
 assert.equal(fields.pageTitle.textContent,'BLE 纯协议自动化');
})().catch(error=>{console.error(error);process.exitCode=1});
'''
    result = subprocess.run(['node', '-e', script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr

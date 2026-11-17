"""Exercise cloud storage races and public/private catalog semantics with Node."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_node(script):
    result = subprocess.run(["node", "--input-type=module"], input=script, text=True, cwd=ROOT, capture_output=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_mqtt_location_defaults_to_local_bridge_and_is_account_scoped():
    run_node(r'''
import vm from 'node:vm';
import fs from 'node:fs';
import assert from 'node:assert/strict';
const source=fs.readFileSync('web/cloud-session.js','utf8');
function create(scope, preferences={}) {
  const events={},sent=[];
  const nodes={mqttExecutionLocationField:{hidden:true},mqttExecutionLocation:{listeners:{},
    addEventListener(n,fn){this.listeners[n]=fn;}},mqttExecutionLocationHint:{},cloudSaveStatus:{style:{}}};
  const context={URL,Request,Headers,Map,location:{href:'http://localhost/platform',origin:'http://localhost'},
    setTimeout(){return 1;},clearTimeout(){},addEventListener(){},
    document:{addEventListener(n,fn){events[n]=fn;},getElementById:id=>nodes[id]},
    SMARTLOCK_CLOUD:{userId:1,scope,preferences,preferenceVersions:{}},
    fetch:async(url,options)=>{sent.push(options);return {ok:true,json:async()=>({})};}};
  context.window=context;vm.createContext(context);vm.runInContext(source,context);
  events.DOMContentLoaded();return {context,nodes,sent};
}
const first=create('cloud-1');
assert.equal(first.nodes.mqttExecutionLocationField.hidden,false);
assert.equal(first.nodes.mqttExecutionLocation.value,'bridge');
await first.context.fetch('/api/mqtt/session/start',{method:'POST'});
assert.equal(first.sent.at(-1).headers.get('X-Smartlock-Mqtt-Location'),'bridge');
first.nodes.mqttExecutionLocation.value='cloud';first.nodes.mqttExecutionLocation.listeners.change();
await first.context.fetch('/api/run',{method:'POST'});
assert.equal(first.sent.at(-1).headers.get('X-Smartlock-Mqtt-Location'),'cloud');
assert.equal(first.context.SMARTLOCK_STORAGE.getItem('cloud-1:mqtt-execution-location.v1'),'cloud');
const second=create('cloud-2',{'cloud-1:mqtt-execution-location.v1':'cloud'});
assert.equal(second.nodes.mqttExecutionLocation.value,'bridge');
assert.equal(create('cloud-1',{'cloud-1:mqtt-execution-location.v1':'cloud'}).nodes.mqttExecutionLocation.value,'cloud');
''')


def test_cloud_preference_save_serializes_and_preserves_failed_edits():
    run_node(r'''
import vm from "node:vm";
import fs from "node:fs";
import assert from "node:assert/strict";
const timers = new Map(), sent = [], events = {};
let next = 0;
const context = {URL, Request, Headers, Map, console,
  location: {href:"http://localhost/platform",origin:"http://localhost"},
  setTimeout(fn) { timers.set(++next, fn); return next; },
  clearTimeout(id) { timers.delete(id); }, setInterval() {},
  document: {addEventListener() {}},
  SMARTLOCK_CLOUD: {userId:2,scope:"cloud-2",preferences:{"cloud-2:a":"old"},preferenceVersions:{"cloud-2:a":3}},
  addEventListener(name, fn) { events[name]=fn; },
  fetch(url, options) { return new Promise(resolve => sent.push({url,options,resolve})); },
};
context.window=context;
vm.createContext(context);
vm.runInContext(fs.readFileSync("web/cloud-session.js","utf8"),context);
const storage=context.SMARTLOCK_STORAGE;
const tick=()=>new Promise(setImmediate);
const flush=async()=>{ const current=[...timers.values()];timers.clear();current.forEach(fn=>fn());await tick(); };
assert.equal(storage.getItem("cloud-2:a"),"old");
storage.setItem("cloud-2:a","first");await flush();
assert.equal(sent.length,1);
assert.equal(sent[0].options.headers["X-Smartlock-Request"],"1");
assert.equal(sent[0].options.headers["X-Smartlock-Account"],"2");
assert.equal(JSON.parse(sent[0].options.body).version,3);
storage.setItem("cloud-2:a","newer");await flush();assert.equal(sent.length,1);
sent[0].resolve({ok:true,json:async()=>({ok:true,version:4})});await tick();await flush();
assert.equal(sent.length,2);
assert.equal(JSON.parse(sent[1].options.body).version,4);
assert.equal(JSON.parse(sent[1].options.body).value,"newer");
sent[1].resolve({ok:false,status:409,json:async()=>({error:"conflict"})});await tick();
let warned=false;events.beforeunload({preventDefault(){warned=true;}});assert.ok(warned);
assert.equal(storage.getItem("cloud-2:a"),"newer");
storage.setItem("cloud-2:a","unsaved");await flush();assert.equal(sent.length,2);
''')


def test_shared_cases_are_not_duplicated_or_saved_as_personal():
    run_node(r'''
import assert from "node:assert/strict";
globalThis.window={localStorage:{getItem(){return null},removeItem(){}}};
for (const protocol of ["mqtt","ble"]) {
 const shared={id:`custom.${protocol}.shared`,title:"shared",cmd:"getConfig",expectedCode:"000000",command:1,expectedStatus:"0x00",dataHex:""};
 const privateCase={...shared,id:`custom.${protocol}.mine`,title:"mine"};
 let posted;
 const payload={ok:true,catalog:{cases:[shared,privateCase],hiddenCaseIds:[]},publicCatalog:{cases:[shared],hiddenCaseIds:[]},personalCatalog:{cases:[privateCase],hiddenCaseIds:[]},personalVersion:3};
 globalThis.fetch=async(path,init)=>{if(path.endsWith("/save")) posted=JSON.parse(init.body); return {ok:true,json:async()=>payload};};
 const mod=await import(`./web/${protocol}-case-catalog.mjs`);
 const title=protocol==="mqtt"?"Mqtt":"Ble";
 const loaded=await mod[`load${title}CaseCatalog`]();assert.equal(loaded.cases.length,2);
 await mod[`save${title}CaseCatalog`](loaded);
 assert.equal(posted.version,3);assert.equal(posted.catalog.cases.length,1);assert.equal(posted.catalog.cases[0].id,privateCase.id);
}
''')


def test_login_redirects_into_platform_and_cloud_controls_live_in_main_ui():
    login = (ROOT / "web/cloud-ui.mjs").read_text(encoding="utf-8")
    html = (ROOT / "web/index.html").read_text(encoding="utf-8")
    platform = (ROOT / "web/platform-cloud.mjs").read_text(encoding="utf-8")
    session = (ROOT / "web/cloud-session.js").read_text(encoding="utf-8")
    assert 'location.replace("/platform")' in login
    assert "setInterval" not in login
    assert 'id="userManagementTab" class="hidden"' in html
    assert 'id="cloudAccountDialog"' in html
    assert 'id="deviceBridgeButton"' in html
    assert 'href="/downloads/DeviceTestBridge.exe"' in html
    editor = (ROOT / "web/markdown-editor.mjs").read_text(encoding="utf-8")
    assert "/vendor/marked.esm.js" in editor and "/vendor/purify.es.mjs" in editor
    assert "DOMPurify.sanitize(marked.parse(value)" in editor
    assert "script" not in editor.split("function render", 1)[1].split("}", 1)[0]
    assert 'id="cloudUserTotal"' not in html
    assert 'Windows 执行端' not in html
    assert 'devicetest://connect' in platform
    assert 'id="createCloudUserDialog"' in html
    assert 'id="editCloudUserDialog"' in html
    assert 'id="resetCloudPasswordDialog"' in html
    assert 'id="deleteCloudUserDialog"' in html
    assert 'data-password-toggle="newCloudUserPassword"' in html
    assert 'role.textContent = user.role === "admin" ? "管理员" : "测试人员"' in platform
    assert 'action: "delete"' in platform
    assert '"账号已创建"' not in platform
    assert "公共自定义用例" not in html
    assert 'cloud.role === "admin"' in platform
    assert 'action: "update"' in platform
    assert 'loadUsers().catch(() => {})' in platform
    assert "执行端管理与云端报告" not in session
    assert "document.body.prepend" not in session
    reports = (ROOT / "web/report-aggregate.mjs").read_text(encoding="utf-8")
    styles = (ROOT / "web/styles.css").read_text(encoding="utf-8")
    assert 'fetch("/cloud/reports/delete"' in reports
    assert 'preview.textContent = "在线预览"' in reports
    assert 'download.textContent = "下载"' in reports
    assert 'remove.textContent = "删除"' in reports
    assert ".cloud-report-row" in styles and ".cloud-report-actions" in styles


def test_empty_ble_auth_preferences_migrate_to_the_default_key():
    run_node(r'''
globalThis.window={SMARTLOCK_CLOUD:null,localStorage:{getItem(){return null},setItem(){}}};
const {DEFAULT_BLE_AUTH_KEY,readSharedBleConnection,writeSharedBleConnection}=await import("./web/persistence.mjs");
const empty={getItem(){return JSON.stringify({authKey:"",keyword:"LOCK001"})},setItem(){}};
if(readSharedBleConnection(empty).authKey!==DEFAULT_BLE_AUTH_KEY) throw new Error("empty saved key did not migrate");
const writes=[];const storage={getItem(){return null},setItem(key,value){writes.push(JSON.parse(value))}};
if(writeSharedBleConnection({authKey:""},storage).authKey!==DEFAULT_BLE_AUTH_KEY) throw new Error("empty new key did not default");
if(writes[0].authKey!==DEFAULT_BLE_AUTH_KEY) throw new Error("default key was not persisted");
''')

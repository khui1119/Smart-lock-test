"""Exercise cloud storage races and public/private catalog semantics with Node."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_node(script):
    result = subprocess.run(["node", "--input-type=module"], input=script, text=True, cwd=ROOT, capture_output=True)
    assert result.returncode == 0, result.stdout + result.stderr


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

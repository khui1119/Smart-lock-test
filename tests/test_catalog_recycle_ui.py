"""Exercise the real recycle dialog against an isolated DOM and API."""
import subprocess
from pathlib import Path


def test_permanent_delete_dialog_confirmation_error_retry_and_permissions():
    script = r"""
import assert from 'node:assert/strict';
const ids = new Map();
class Element {
  children=[]; listeners={}; disabled=false; textContent='';
  set id(value) { ids.set(value,this); }
  setAttribute() {}
  append(...items) { this.children.push(...items); }
  prepend(item) { this.children.unshift(item); }
  replaceChildren() { this.children=[]; }
  addEventListener(name, fn) { this.listeners[name]=fn; }
  querySelector(selector) { return ids.get(selector.slice(1)); }
  querySelectorAll() { return this.children.flatMap(e => [ ...(e.type==='button' ? [e] : []), ...e.querySelectorAll() ]); }
  showModal() { this.open=true; }
  close() { this.open=false; }
}
globalThis.document={getElementById:id=>ids.get(id),createElement:()=>new Element(),body:new Element()};
let confirmed=false, fail=false, failId='', posts=[], revision=7;
let rows=[{id:'a',kind:'draft',label:'测试草稿',deletedAt:'2026-11-09',modelId:''},
  {id:'hidden',kind:'model',modelId:'001',label:'永久删除项目',permanent:true}];
globalThis.window={confirm:()=>confirmed,dispatchEvent:()=>{}};
globalThis.CustomEvent=class {};
globalThis.fetch=async (url,opts)=>{
  if(opts?.method==='POST') {
    posts.push({url,body:JSON.parse(opts.body)});
    if(fail || JSON.parse(opts.body).id===failId) return {ok:false,json:async()=>({error:'目录已变更'})};
    assert.equal(JSON.parse(opts.body).revision,revision);
    const selected=rows.find(row=>row.id===JSON.parse(opts.body).id);
    rows=rows.filter(row=>row.id!==selected.id && !(selected.kind==='model' && row.modelId===selected.modelId));
    revision++;
  }
  return {ok:true,json:async()=>({revision,catalog:{recycleBin:rows}})};
};
const {openRecycleBin}=await import('./web/catalog-recycle.mjs');
await openRecycleBin();
const root=ids.get('catalogRecycleList');
assert.equal(root.children.length,1);
let button=root.children[0].children.find(e=>e.textContent==='彻底删除');
assert.equal(button.className,'danger');
await button.listeners.click();
assert.equal(posts.length,0);
confirmed=true; fail=true;
await button.listeners.click();
assert.equal(button.disabled,false);
assert.equal(root.children.at(-1).textContent,'目录已变更');
fail=false;
await button.listeners.click();
assert.equal(posts.at(-1).url,'/api/protocol-catalog/purge');
assert.deepEqual(posts.at(-1).body,{revision:7,id:'a',confirmed:true,responseMode:'compact'});
assert.equal(root.textContent,'回收站为空');
assert.equal(root.children[0].textContent,'已彻底删除，无法恢复。');
rows=[{id:'b',kind:'case',modelId:'001',label:'用例',deletedAt:'2026-11-09'}];
globalThis.SMARTLOCK_CLOUD={role:'user'};
await openRecycleBin();
button=root.children[0].children.find(e=>e.textContent==='彻底删除');
assert.equal(button.disabled,true);
const count=posts.length;
await button.listeners.click();
assert.equal(posts.length,count);

// Both shared entry points use the same clear action, fenced by permission and confirmation.
const clear=ids.get('catalogRecycleClear');
assert.equal(clear.disabled,true);
await clear.onclick();
assert.equal(posts.length,count);
globalThis.SMARTLOCK_CLOUD={role:'admin'};
rows=[{id:'model',kind:'model',modelId:'M1',label:'型号一'},
  {id:'child',kind:'case',modelId:'M1',label:'关联用例'},
  {id:'other',kind:'case',modelId:'M2',label:'其他用例'},
  {id:'hidden',kind:'model',modelId:'M3',label:'永久标记',permanent:true}];
await openRecycleBin();
confirmed=false;
await clear.onclick();
assert.equal(posts.length,count);
confirmed=true; failId='other';
const running=clear.onclick();
assert.equal(clear.disabled,true);
await clear.onclick(); // Rapid second click cannot start a second deletion pass.
await running;
assert.equal(posts.length,count+2); // Model purge also removes its child; no stale child request.
assert.match(ids.get('catalogRecycleStatus').textContent,/清空未完成.*2\/3/);
assert.equal(clear.disabled,false);
assert.equal(rows.some(row=>row.id==='other'),true);
failId='';
await clear.onclick();
assert.equal(rows.length,1);
assert.equal(rows[0].id,'hidden');
assert.equal(clear.disabled,true);
assert.match(ids.get('catalogRecycleStatus').textContent,/清空完成/);

// An item added after confirmation stays in the recycle bin.
rows=[{id:'snapshot',kind:'case',modelId:'M4',label:'已确认项目'}];
await openRecycleBin();
window.confirm=()=>{rows.push({id:'later',kind:'case',modelId:'M4',label:'新项目'});return true;};
await clear.onclick();
assert.deepEqual(rows.map(row=>row.id),['later']);
assert.equal(clear.disabled,false);
"""
    subprocess.run(["node", "--input-type=module", "--eval", script],
                   cwd=Path(__file__).resolve().parents[1], check=True, capture_output=True, text=True)

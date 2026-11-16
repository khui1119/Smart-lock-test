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
  showModal() { this.open=true; }
  close() { this.open=false; }
}
globalThis.document={getElementById:id=>ids.get(id),createElement:()=>new Element(),body:new Element()};
let confirmed=false, fail=false, posts=[];
let rows=[{id:'a',kind:'draft',label:'测试草稿',deletedAt:'2026-11-09',modelId:''},
  {id:'hidden',kind:'model',modelId:'001',label:'永久删除项目',permanent:true}];
globalThis.window={confirm:()=>confirmed,dispatchEvent:()=>{}};
globalThis.CustomEvent=class {};
globalThis.fetch=async (url,opts)=>{
  if(opts?.method==='POST') {
    posts.push({url,body:JSON.parse(opts.body)});
    if(fail) return {ok:false,json:async()=>({error:'目录已变更'})};
    rows=rows.filter(row=>row.id!=='a');
  }
  return {ok:true,json:async()=>({revision:7,catalog:{recycleBin:rows}})};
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
"""
    subprocess.run(["node", "--input-type=module", "--eval", script],
                   cwd=Path(__file__).resolve().parents[1], check=True, capture_output=True, text=True)

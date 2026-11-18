import subprocess
from pathlib import Path


def test_recreation_and_protocol_removal_confirmation_permissions_and_failure():
    script = r"""
import assert from 'node:assert/strict';
import {prepareModelCreation,removeModelProtocol} from './web/protocol-removal.mjs';
import {modelProtocolRows} from './web/model-protocol-domain.mjs';
let confirmed=false, fail=false, posts=[], events=[];
let rows=[{kind:'model',modelId:'OLD',permanent:true}];
globalThis.window={confirm:()=>confirmed,dispatchEvent:e=>events.push(e.type)};
globalThis.CustomEvent=class {constructor(type){this.type=type;}};
globalThis.fetch=async (url,options)=>{
  if(options?.method==='POST') {
    posts.push({url,body:JSON.parse(options.body)});
    if(fail)return {ok:false,json:async()=>({error:'目录已变更'})};
    if(url.endsWith('/reset-model'))rows=[];
  }
  return {ok:true,json:async()=>({revision:8,catalog:{recycleBin:rows}})};
};
assert.deepEqual(await prepareModelCreation('NEW'),{allowed:true,reset:false});
assert.equal((await prepareModelCreation('OLD')).allowed,false);
assert.equal(posts.length,0);
confirmed=true;
assert.deepEqual(await prepareModelCreation('OLD'),{allowed:true,reset:true});
assert.equal(posts[0].url,'/api/protocol-catalog/reset-model');
assert.equal(posts[0].body.modelId,'OLD');
assert.equal(posts[0].body.confirmed,true);
const target={modelId:'NEW',transport:'mqtt',clear:true};
confirmed=false;
assert.equal(await removeModelProtocol(target),false);
assert.equal(posts.length,1);
confirmed=true;fail=true;
await assert.rejects(removeModelProtocol(target),/目录已变更/);
assert.equal(events.length,0);
fail=false;
assert.equal(await removeModelProtocol(target),true);
assert.equal(posts.at(-1).url,'/api/protocol-catalog/clear-protocols');
assert.equal(posts.at(-1).body.revision,8);
assert.equal(events.length,3);
assert.equal(await removeModelProtocol({...target,clear:false,reference:{adapterId:'sample',transport:'mqtt',version:'1'}}),true);
assert.equal(posts.at(-1).url,'/api/protocol-catalog/delete-protocol');
globalThis.SMARTLOCK_CLOUD={role:'user'};
const count=posts.length;
assert.equal(await removeModelProtocol(target),false);
await assert.rejects(prepareModelCreation('OLD'),/无权/);
assert.equal(posts.length,count);
const catalog={recycleBin:[{kind:'protocol',modelId:'001',transport:'mqtt',permanent:true}]};
const builtins=[{protocolId:'mqtt',transport:'mqtt'},{protocolId:'ble',transport:'ble'}];
const profile={modelId:'001',lifecycleStatus:'published',protocolTypes:['mqtt','ble']};
assert.deepEqual(modelProtocolRows(catalog,builtins,profile).map(row=>row.item.transport),['ble']);
"""
    result = subprocess.run(['node', '--input-type=module', '--eval', script],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stdout + result.stderr

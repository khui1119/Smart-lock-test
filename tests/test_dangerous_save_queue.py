import subprocess
from pathlib import Path


def test_rapid_checkbox_changes_are_serialized_and_keep_latest_intent():
    script = r'''
import assert from 'node:assert/strict';
import {createDangerousSaveQueue} from './web/dangerous-save-queue.mjs';
const identity = caseId => ({modelId:'VF105', transport:'mqtt', caseId});
let server={revision:1,dangerousCases:{}}, visible={}, active=0, maxActive=0, writes=[];
let release, entered;
const started=new Promise(resolve=>entered=resolve);
const gate=new Promise(resolve=>release=resolve);
const queue=createDangerousSaveQueue({
 load:async()=>structuredClone(server),
 save:async body=>{
   maxActive=Math.max(maxActive,++active); writes.push(body);
   if(writes.length===1){entered();await gate;}
   assert.equal(body.revision,server.revision);
   server={revision:server.revision+1,dangerousCases:{...server.dangerousCases,[queue.keyOf(body)]:body.dangerous}};
   active--; return structuredClone(server);
 },
 changed: flags=>visible=flags,
 settled: failures=>assert.deepEqual(failures,[]),
});
const done=queue.set(identity('a'),true,false);
await started;
queue.set(identity('a'),false,true);
queue.set(identity('b'),true,false);
queue.set(identity('b'),false,true);
queue.set(identity('b'),true,false);
queue.accept({revision:0,dangerousCases:{}});
assert.equal(visible[queue.keyOf(identity('a'))],false);
assert.equal(visible[queue.keyOf(identity('b'))],true);
release();await done;
assert.equal(maxActive,1);
assert.deepEqual(writes.map(b=>[b.caseId,b.dangerous]),[['a',true],['a',false],['b',true]]);
assert.equal(server.dangerousCases[queue.keyOf(identity('a'))],false);
assert.equal(server.dangerousCases[queue.keyOf(identity('b'))],true);
queue.accept({revision:1,dangerousCases:{}});
assert.deepEqual(visible,server.dangerousCases);

let attempts=0, failures, state;
const retry=createDangerousSaveQueue({
 load:async()=>structuredClone(server),
 save:async body=>{
   if(attempts++===0){server.revision++;throw new Error('用例草稿已被其他页面修改，请重新加载');}
   assert.equal(body.revision,server.revision);
   server.revision++;server.dangerousCases[retry.keyOf(body)]=body.dangerous;
   return structuredClone(server);
 }, changed:flags=>state=flags,settled:errors=>failures=errors,
});
await retry.set(identity('a'),true,false);
assert.equal(attempts,2);assert.deepEqual(failures,[]);
const broken=createDangerousSaveQueue({
 load:async()=>structuredClone(server),save:async()=>{throw new Error('offline');},
 changed:flags=>state=flags,settled:errors=>failures=errors,
});
await broken.set(identity('a'),false,true);
assert.equal(state[broken.keyOf(identity('a'))],true);
assert.equal(failures.length,1);
// Switching model while saving cannot change the captured identity.
const other={modelId:'001',transport:'ble',caseId:'a'};
await retry.set(other,false,true);
assert.equal(server.dangerousCases[retry.keyOf(identity('a'))],true);
assert.equal(server.dangerousCases[retry.keyOf(other)],false);
const lost=createDangerousSaveQueue({
 load:async()=>structuredClone(server),
 save:async body=>{server.revision++;server.dangerousCases[lost.keyOf(body)]=body.dangerous;throw new Error('response lost');},
 changed:flags=>state=flags,settled:errors=>failures=errors,
});
await lost.set(identity('a'),false,true);
assert.deepEqual(failures,[]);assert.equal(state[lost.keyOf(identity('a'))],false);
const offline=createDangerousSaveQueue({
 load:async()=>{throw new Error('offline');},save:async()=>assert.fail(),
 changed:flags=>state=flags,settled:errors=>failures=errors,
});
await offline.set(identity('a'),false,false);
assert.equal(failures.length,1);
'''
    result = subprocess.run(['node', '--input-type=module'], input=script, text=True,
                            encoding='utf-8', capture_output=True, cwd=Path(__file__).resolve().parents[1])
    assert result.returncode == 0, result.stdout + result.stderr

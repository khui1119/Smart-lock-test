import test from 'node:test';
import assert from 'node:assert/strict';
import { catalogFetch } from './catalog-fetch.mjs';
test('concurrent reads share the request but not the body, completed reads refresh', async () => {
  let calls=0, release;
  globalThis.fetch=()=>{calls++; return new Promise(resolve=>{release=resolve;});};
  const a=catalogFetch('/catalog'), b=catalogFetch('/catalog');
  assert.equal(calls,1); release(new Response('{"revision":1}'));
  assert.deepEqual(await (await a).json(), {revision:1});
  assert.deepEqual(await (await b).json(), {revision:1});
  const c=catalogFetch('/catalog'); assert.equal(calls,2); release(new Response('{"revision":2}'));
  assert.equal((await (await c).json()).revision,2);
});

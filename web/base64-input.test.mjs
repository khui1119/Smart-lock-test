import test from 'node:test';
import assert from 'node:assert/strict';
import { encodeBase64, fillBase64, renderBase64Input } from './base64-input.mjs';

test('encodes UTF-8 and binary bytes without a data URL and fills nested array fields only', () => {
  assert.equal(encodeBase64(new TextEncoder().encode('中文')), '5Lit5paH');
  assert.equal(encodeBase64(new Uint8Array([0, 255, 128])), 'AP+A');
  const request = { data: [{ code: '', userId: 'one' }] };
  assert.deepEqual(fillBase64(request, ['data', '0', 'code'], 'AP+A'), { data: [{ code: 'AP+A', userId: 'one' }] });
  assert.equal(request.data[0].code, '');
  assert.throws(() => fillBase64(request, ['data', '1', 'code'], 'a'));
  assert.throws(() => fillBase64(request, ['__proto__', 'x'], 'a'));
});

class Element {
  constructor(tag) { this.tagName = tag; this.children = []; this.listeners = {}; this.value = ''; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren() { this.children = []; }
  setAttribute() {}
  addEventListener(name, callback) { this.listeners[name] = callback; }
}
const all = root => [root, ...root.children.flatMap(all)];
test('file and text UI update the JSON, report errors and honor read-only state', async () => {
  globalThis.document = { createElement: tag => new Element(tag) };
  let request = { imageBase64: '' }, readOnly = false;
  const root = new Element('div');
  const group = renderBase64Input(root, { readRequest: () => request, writeRequest: value => { request = value; }, isReadOnly: () => readOnly });
  group.open = true; group.listeners.toggle();
  const nodes = all(root), button = nodes.find(n => n.tagName === 'button');
  const file = nodes.find(n => n.type === 'file');
  file.files = [{ size: 3, arrayBuffer: async () => new Uint8Array([0, 255, 128]).buffer }];
  await button.listeners.click(); assert.equal(request.imageBase64, 'AP+A');
  const mode = nodes.find(n => n.tagName === 'select'); mode.value = 'text'; mode.listeners.change();
  nodes.find(n => n.tagName === 'textarea').value = '中文';
  await button.listeners.click(); assert.equal(request.imageBase64, '5Lit5paH');
  readOnly = true; nodes.find(n => n.tagName === 'textarea').value = 'changed';
  await button.listeners.click(); assert.equal(request.imageBase64, '5Lit5paH');
  readOnly = false; mode.value = 'file'; file.files[0].size = 11 * 1024 * 1024;
  await button.listeners.click(); assert.equal(request.imageBase64, '5Lit5paH');
  assert.ok(nodes.some(n => /10 MB/.test(n.textContent)));
});

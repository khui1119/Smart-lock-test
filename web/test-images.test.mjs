import test from 'node:test';
import assert from 'node:assert/strict';
import { encodeBase64, imageData, materializeTestImages, materializeImagePreset, createTestImages } from './test-images.mjs';

const snapshot = { defaultName: 'face.jpg', images: { 'face.jpg': 'FACE', 'screen.png': 'SCREEN' } };
test('multiple images fill separate positions in one request and never silently repeat on shortage', () => {
  const batch = {...snapshot, mode:'sequence'};
  const data = {people:[{type:300, extra:{faceType:0}, code:''}, {type:300, extra:{faceType:0}, code:''}]};
  assert.deepEqual(materializeTestImages(data, batch).people.map(p=>p.code), ['FACE', 'SCREEN']);
  assert.deepEqual(materializeTestImages({photoBase64:['', '']}, batch), {photoBase64:['FACE','SCREEN']});
  assert.throws(()=>materializeTestImages({photoBase64:['','','']}, batch), /超过已上传数量/);
  assert.deepEqual(materializeTestImages({a:'{{base64:screen.png}}', b:'{{base64}}'}, batch), {a:'SCREEN', b:'FACE'});
  assert.deepEqual(materializeTestImages(data, batch).people.map(p=>p.code), ['FACE', 'SCREEN']);
  assert.equal(data.people[0].code, '');
});
test('resolves named/default images and conditional face credentials without changing templates', () => {
  const data = { items: [{ type: '300', code: 'example', extra: { faceType: '0' } },
    { type: '103', code: '123456' }, { type: '300', code: 'FEATURE', extra: { faceType: '1' } }],
    wallpaperBase64: '', other: '{{base64:screen.png}}', faceBase64: null, featureBase64: 'FEATURE' };
  const filled = materializeTestImages(data, snapshot);
  assert.equal(filled.items[0].code, 'FACE'); assert.equal(filled.items[1].code, '123456');
  assert.equal(filled.items[2].code, 'FEATURE'); assert.equal(filled.featureBase64, 'FEATURE');
  assert.equal(filled.wallpaperBase64, 'FACE'); assert.equal(filled.faceBase64, 'FACE'); assert.equal(filled.other, 'SCREEN');
  assert.equal(data.items[0].code, 'example'); assert.equal(data.wallpaperBase64, '');
  assert.throws(() => materializeTestImages({ faceBase64: '' }), /上传/);
  assert.throws(() => materializeTestImages({ x: '{{base64:missing.jpg}}' }, snapshot), /missing.jpg/);
});
test('negative inputs and feature extraction remain unchanged unless explicitly templated', () => {
  const invalid = { faceBase64: 'bad', x: '{{base64}}' };
  assert.deepEqual(materializeTestImages(invalid, snapshot, { allowInvalid: true }), { faceBase64: 'bad', x: 'FACE' });
  assert.deepEqual(materializeTestImages({ faceBase64: 'AP+A' }), { faceBase64: 'AP+A' });
  assert.equal(encodeBase64(new Uint8Array([0,255,128])), 'AP+A');
  assert.throws(() => imageData(new Uint8Array([1,2,3])), /图片/);
  assert.throws(() => imageData(new Uint8Array(0)), /非空/);
});

test('runtime presets fill main and cleanup steps while preserving expected replies and negative inputs', () => {
  const preset = { expectedCode: '000000', data: { faceBase64: '' }, customExpectedData: { faceBase64: '' },
    customWorkflowSteps: [
      { phase: 'main', expectedCode: '000000', data: { photoBase64: '' } },
      { phase: 'cleanup', expectedCode: '000000', data: { code: '{{base64:screen.png}}' } },
      { phase: 'main', expectedCode: '100000', data: { faceBase64: 'invalid' } },
    ] };
  const filled = materializeImagePreset(preset, snapshot);
  assert.equal(filled.data.faceBase64, 'FACE');
  assert.equal(filled.customWorkflowSteps[0].data.photoBase64, 'FACE');
  assert.equal(filled.customWorkflowSteps[1].data.code, 'SCREEN');
  assert.equal(filled.customWorkflowSteps[2].data.faceBase64, 'invalid');
  assert.equal(filled.customExpectedData.faceBase64, ''); assert.equal(preset.data.faceBase64, '');
  assert.throws(() => materializeImagePreset(preset), /上传/);
});

class Element {
  constructor(tag) { this.tagName = tag; this.children = []; this.listeners = {}; this.value = ''; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute() {}
  addEventListener(name, callback) { this.listeners[name] = callback; }
}
const all = root => [root, ...root.children.flatMap(all)];
test('uploaded images are memory-only, validated atomically and snapshotted per run', async () => {
  globalThis.document = { createElement: tag => new Element(tag) };
  const root = new Element('section'), manager = createTestImages(root);
  const file = all(root).find(n => n.type === 'file');
  let release;
  file.files = [{ name:'face.jpg', size:3, arrayBuffer: () => new Promise(resolve => { release = resolve; }) }];
  const reading = file.listeners.change(); assert.throws(() => manager.snapshot(), /读取/);
  release(new Uint8Array([255,216,255]).buffer); await reading;
  const saved = manager.snapshot(); assert.equal(saved.defaultName, 'face.jpg'); assert.equal(saved.images['face.jpg'], '/9j/');
  all(root).find(n=>n.tagName === 'button').listeners.click();
  assert.equal(manager.snapshot().defaultName, ''); assert.equal(saved.images['face.jpg'], '/9j/');
  file.files = [{name:'bad.jpg',size:3,arrayBuffer:async()=>new Uint8Array([1,2,3]).buffer}];
  await file.listeners.change(); assert.deepEqual(manager.snapshot().images, {});
});

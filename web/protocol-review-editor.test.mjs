import test from "node:test";
import assert from "node:assert/strict";
import { describeReviewIssue, resolveEvidence, renderSchemaEditor, renderValueEditor, renderProtocolReviewForms, renderExamplePairing, summarizeExample } from "./protocol-review-editor.mjs";

class Element {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.listeners = {}; this.value = ""; }
  append(...nodes) { for (const node of nodes) { node.parentElement = this; this.children.push(node); } }
  replaceChildren() { this.children = []; }
  addEventListener(name, action) { this.listeners[name] = action; }
  setAttribute() {}
  setCustomValidity(message) { this.error = message; }
  focus() {}
}
globalThis.document = { createElement: tag => new Element(tag) };
const all = root => [root, ...root.children.flatMap(all)];
const expandAll = root => { for (const node of root.children) { if (node.tagName === "DETAILS") { node.open = true; node.listeners.toggle?.(); } expandAll(node); } };
const click = (root, text) => all(root).find(node => node.tagName === "BUTTON" && node.textContent === text).listeners.click();

test("issues expose actual problem and original location, not internal issue numbers", () => {
  const item = { status: "unknown", source: "protocol.md 第 45 行", conflictDetails: "control 示例含省略内容" };
  const result = describeReviewIssue("字段尚未确认: documentIssue.2", { "documentIssue.2": item });
  assert.equal(result.key, "documentIssue.2");
  assert.match(result.text, /control 示例含省略内容.*protocol.md 第 45 行/);
  assert.doesNotMatch(result.text, /documentIssue/);
  assert.throws(() => resolveEvidence(item, "confirmed", "", item.source), /处理说明/);
  const resolved = resolveEvidence(item, "confirmed", "已按完整报文补齐", item.source);
  assert.equal(resolved.conflictDetails, item.conflictDetails);
  assert.equal(resolved.resolution, "已按完整报文补齐");
  assert.equal(item.status, "unknown");
});

test("schema editing preserves extra rules and subsequent type changes", () => {
  const schema = { type: "object", properties: { count: { type: "integer", minimum: 1, maximum: 9 } }, required: ["count"], additionalProperties: false };
  const root = new Element("div"); let saved;
  renderSchemaEditor(root, schema, value => { saved = structuredClone(value); });
  expandAll(root);
  const minimum = all(root).find(node => node.tagName === "INPUT" && node.value === 1);
  minimum.value = "2"; minimum.listeners.input();
  const type = all(root).find(node => node.tagName === "SELECT" && node.value === "integer");
  type.value = "number"; type.listeners.change();
  assert.deepEqual(saved.properties.count, { type: "number", minimum: 2, maximum: 9 });
  assert.equal(saved.additionalProperties, false);
  assert.deepEqual(saved.required, ["count"]);
});

test("typed example edits retain nested data and reject invalid numbers", () => {
  const value = { request: { count: 3, enabled: false, extension: [null, { key: "keep" }] } };
  const root = new Element("div"); let saved;
  renderValueEditor(root, value, next => { saved = structuredClone(next); });
  expandAll(root);
  const number = all(root).find(node => node.tagName === "INPUT" && node.value === 3);
  number.value = ""; number.listeners.input(); assert.ok(number.error); assert.equal(saved, undefined);
  number.value = "4"; number.listeners.input();
  assert.equal(saved.request.count, 4); assert.equal(saved.request.enabled, false);
  assert.deepEqual(saved.request.extension, [null, { key: "keep" }]);
});

test("confirmation requires explanation and forms write full evidence without data loss", () => {
  const nodes = new Map(); const byId = id => { if (!nodes.has(id)) nodes.set(id, new Element("div")); return nodes.get(id); };
  for (const side of ["Request", "Response"]) byId(`protocol${side}Schema`).value = '{"type":"object"}';
  byId("protocolFeatures").value = "[]"; byId("protocolExamples").value = "[]";
  const original = { "documentIssue.0": { status: "unknown", source: "doc:12", conflictDetails: "缺少回复", custom: "preserve" } };
  byId("protocolAdditionalEvidence").value = JSON.stringify(original);
  let changes = 0; renderProtocolReviewForms({ byId, onChange: () => changes++ });
  click(byId("protocolDocumentReview"), "已核对并解决"); assert.equal(changes, 0);
  const note = all(byId("protocolDocumentReview")).find(node => node.tagName === "TEXTAREA");
  note.value = "已补齐第12行回复"; note.listeners.input();
  click(byId("protocolDocumentReview"), "已核对并解决");
  const saved = JSON.parse(byId("protocolAdditionalEvidence").value)["documentIssue.0"];
  assert.equal(saved.status, "confirmed"); assert.equal(saved.custom, "preserve"); assert.equal(saved.conflictDetails, "缺少回复");
  note.value = "重新核对"; note.listeners.input();
  assert.equal(JSON.parse(byId("protocolAdditionalEvidence").value)["documentIssue.0"].status, "unknown");
});

test("one request and reply are shown directly without selecting or changing evidence", () => {
  const root = new Element("div"); let saved = [];
  const feature = { id: "getConfig", label: "配置查询", documentExamples: { request: [{ source: "doc:1", value: { data: ["mqtt", "sys"] } }], response: [{ source: "doc:2", value: { data: { mqtt: {}, sys: {} }, code: "000000" } }] } };
  const evidence = { test: { status: "unknown" } };
  renderExamplePairing(root, [feature], evidence, () => saved, next => { saved = next; });
  assert.equal(all(root).filter(node => node.tagName === "SELECT").length, 0);
  assert.equal(saved.length, 0);
  assert.equal(summarizeExample(feature, feature.documentExamples.request[0].value), "查询MQTT 连接配置、系统信息");
  click(root, "将这组内容加入测试示例");
  assert.equal(saved.length, 1); assert.equal(saved[0].executable, false); assert.equal(saved[0].expectedStatus, "unknown");
  assert.deepEqual(evidence, { test: { status: "unknown" } });
  renderExamplePairing(root, [feature], evidence, () => saved, next => { saved = next; });
  const add = all(root).find(node => node.tagName === "BUTTON" && node.textContent !== "编辑该条协议");
  assert.equal(add.disabled, true); assert.equal(add.hidden, true);
  assert.ok(all(root).some(node => node.tagName === "SUMMARY" && node.textContent === "配置查询 · 识别成功"));
});

test("multiple replies require explicit selection and reject missing or incomplete examples", () => {
  const root = new Element("div"); let saved = [];
  const feature = { id: "query", label: "查询", documentExamples: { request: [{ source: "doc:1", value: { id: 3 } }], response: [{ source: "doc:2", value: { ok: true } }, { source: "doc:3", value: { ok: false } }] } };
  const original = structuredClone(feature);
  renderExamplePairing(root, [feature], {}, () => saved, next => { saved = next; });
  click(root, "将这组内容加入测试示例"); assert.equal(saved.length, 0);
  const choice = all(root).find(node => node.tagName === "SELECT"); choice.value = "1"; choice.listeners.change();
  click(root, "将这组内容加入测试示例"); assert.deepEqual(saved[0].expectedResponse, { ok: false });
  assert.equal(saved[0].source, "doc:1 / doc:3"); assert.deepEqual(feature, original);
  for (const broken of [ { ...feature, documentExamples: { ...feature.documentExamples, response: [] } }, feature ]) {
    saved = [];
    renderExamplePairing(root, [broken], { issue: { status: "unknown", conflictDetails: "query 示例含省略内容" } }, () => saved, next => { saved = next; });
    const add = all(root).find(node => node.tagName === "BUTTON" && node.textContent !== "编辑该条协议"); assert.equal(add.disabled, true);
    add.listeners.click(); assert.equal(saved.length, 0);
  }
});

test("each result opens only its own feature editor and unresolved evidence is not success", () => {
  const root = new Element("div"); const ids = [];
  const feature = { id: "control", label: "控制", documentExamples: { request: [{ value: { action: 1 } }], response: [{ value: { code: 0 } }] } };
  const examples = [{ featureId: "control", request: { action: 1 }, expectedResponse: { code: 0 } }];
  const evidence = { issue: { status: "unknown", conflictDetails: "control 示例含省略内容" } };
  renderExamplePairing(root, [feature], evidence, () => examples, () => assert.fail("viewing must not mutate data"), id => ids.push(id));
  assert.ok(all(root).some(node => node.tagName === "SUMMARY" && node.textContent === "控制 · 需补充"));
  click(root, "编辑该条协议"); assert.deepEqual(ids, ["control"]);
  assert.equal(evidence.issue.status, "unknown");
});

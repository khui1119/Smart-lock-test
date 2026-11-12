import { renderFunctionEditor, reconcileCorrectedJsonEvidence } from "./protocol-function-editor.mjs";
import { setUpgradeConfigReader } from "./upgrade-config-reuse.mjs";
import test from "node:test";
import assert from "node:assert/strict";
import { describeReviewIssue, resolveEvidence, renderSchemaEditor, renderValueEditor, renderProtocolReviewForms, renderExamplePairing, summarizeExample } from "./protocol-review-editor.mjs";

class Element {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.listeners = {}; this.dataset = {}; this.value = ""; }
  append(...nodes) { for (const node of nodes) { node.parentElement = this; this.children.push(node); } }
  replaceChildren() { this.children = []; }
  addEventListener(name, action) { this.listeners[name] = action; }
  setAttribute() {}
  querySelectorAll(selector) {
    const key = selector === '[data-review-state]' ? 'reviewState' : selector === '[data-shared-topic]' ? 'sharedTopic' : null;
    return key ? this.children.flatMap(all).filter(node => Object.hasOwn(node.dataset, key)) : [];
  }
  setCustomValidity(message) { this.error = message; }
  focus() {}
  remove() { if (this.parentElement) this.parentElement.children = this.parentElement.children.filter(node => node !== this); }
}
globalThis.document = { createElement: tag => new Element(tag) };
const all = root => [root, ...root.children.flatMap(all)];
const expandAll = root => { for (const node of root.children) { if (node.tagName === "DETAILS") { node.open = true; node.listeners.toggle?.(); } expandAll(node); } };
const click = (root, text) => all(root).find(node => node.tagName === "BUTTON" && node.textContent === text).listeners.click();

test("issues expose actual problem and original location, not internal issue numbers", () => {
  const item = { status: "unknown", source: "protocol.md 第 45 行", conflictDetails: "control 示例含省略内容" };
  const result = describeReviewIssue("字段尚未确认: documentIssue.2", { "documentIssue.2": item });
  assert.equal(result.key, "documentIssue.2");
  assert.match(result.text, /control 示例含省略内容.*protocol.md/);
  assert.doesNotMatch(result.text, /第 45 行/);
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

function fixture(features, mqtt = { topicMode: "per_operation", topics: {} }, examples = []) {
  const nodes = new Map();
  const byId = id => { if (!nodes.has(id)) nodes.set(id, new Element("div")); return nodes.get(id); };
  for (const [id, value] of [["protocolFeatures", features], ["protocolMqttDetails", mqtt], ["protocolExamples", examples]]) byId(id).value = JSON.stringify(value);
  byId("protocolTransport").value = "mqtt";
  renderFunctionEditor({ byId, onChange() {} });
  const fill = (label, value, index = 0) => { const row = all(byId("protocolFeaturesForm")).filter(node => node.tagName === "LABEL" && node.textContent === label)[index]; assert.ok(row, label); const input = row.children[0]; input.value = value; input.listeners.input(); };
  const json = (value, index = 0) => { const raw = all(byId("protocolFeaturesForm")).filter(node => node.tagName === "TEXTAREA")[index]; raw.value = JSON.stringify(value); raw.listeners.input(); };
  return { byId, fill, json, read: id => JSON.parse(byId(id).value) };
}

test("reused firmware configuration updates draft JSON, examples and saved content without altering replies", () => {
  const configuration = { id: "0", label: "MQTT · 前锁", url: "https://example.test/v2.bin", md5: "1234567890abcdef1234567890abcdef" };
  setUpgradeConfigReader(() => [configuration]);
  try {
    const f = fixture([{ id: "upgrade", operationVariants: [{ id: "upgrade", request: { cmd: "upgrade", data: { url: "old", md5: "old" } }, expectedResponse: { code: "000000" } }] }]);
    const group = all(f.byId("protocolFeaturesForm")).find(node => node.tagName === "DETAILS" && node.children[0]?.textContent === "填入已有升级配置");
    group.open = true; group.listeners.toggle();
    const source = all(group).find(node => node.tagName === "SELECT");
    source.value = "0"; source.listeners.change();
    click(group, "填入发送 JSON");
    const operation = f.read("protocolFeatures")[0].operationVariants[0];
    assert.deepEqual(operation.request.data, { url: configuration.url, md5: configuration.md5 });
    assert.deepEqual(f.read("protocolExamples")[0].request, operation.request);
    assert.deepEqual(operation.expectedResponse, { code: "000000" });
    const reopened = fixture(f.read("protocolFeatures"), f.read("protocolMqttDetails"), f.read("protocolExamples"));
    assert.deepEqual(reopened.read("protocolFeatures")[0].operationVariants[0].request, operation.request);
  } finally { setUpgradeConfigReader(() => []); }
});

test("simple function editor saves typed payloads, topics and result codes to operations and examples", () => {
  const feature = { id: "query", label: "查询", source: "doc:1", extension: { keep: true }, operationVariants: [{ id: "query", request: { count: 2, enabled: true }, expectedResponse: { code: "000000" }, extra: 3 }], resultCodes: [{ code: "000000", meaning: "成功", source: "doc:2" }] };
  const f = fixture([feature], { topicMode: "per_operation", topics: { "query.request": { value: "old", source: "doc:1", extra: 7 } } }, [{ id: "query", featureId: "query", request: { count: 2, enabled: true }, expectedResponse: { code: "000000" }, executable: false }]);
  f.json({ count: 4, enabled: true }); f.fill("发送 Topic（发到哪里）", "new"); f.fill("含义（例如：成功、参数错误）", "执行成功");
  const saved = f.read("protocolFeatures")[0], example = f.read("protocolExamples")[0];
  assert.equal(saved.operationVariants[0].request.count, 4); assert.equal(saved.operationVariants[0].request.enabled, true);
  assert.equal(example.request.count, 4); assert.equal(example.requestTopic, "new"); assert.equal(example.resultCodes[0].meaning, "执行成功");
  assert.equal(f.read("protocolExamples").length, 1); assert.deepEqual(saved.extension, { keep: true }); assert.equal(saved.operationVariants[0].extra, 3);
  assert.equal(f.read("protocolMqttDetails").topics["query.request"].extra, 7);
  assert.equal(f.read("protocolMqttDetails").resultCodes[0].meaning, "执行成功");
});

test("events remain receive-only and viewing never changes serialized data", () => {
  const features = [{ id: "event", interfaceType: "主动上报", operationVariants: [{ id: "event", request: null, expectedResponse: { code: 1 } }] }];
  const f = fixture(features); assert.deepEqual(f.read("protocolFeatures"), features);
  assert.ok(!all(f.byId("protocolFeaturesForm")).some(node => node.textContent === "发送内容"));
  f.json({ code: 2 }); f.fill("接收 Topic（设备上报到哪里）", "event/new");
  assert.equal(f.read("protocolFeatures")[0].operationVariants[0].request, null);
  assert.equal(f.read("protocolFeatures")[0].operationVariants[0].responseTopic, "event/new");
  assert.deepEqual(f.read("protocolExamples"), []);
});

test("multiple operations retain their own replies and update existing examples without duplicates", () => {
  const operations = [1, 2].map(count => ({ id: `query.${count}`, request: { count }, expectedResponse: { code: count } }));
  const examples = operations.map(({ request, expectedResponse }) => ({ featureId: "query", request, expectedResponse, extra: "keep" }));
  const f = fixture([{ id: "query", operationVariants: operations }], {}, examples);
  f.json({ count: 8 }, 2);
  const saved = f.read("protocolExamples"); assert.equal(saved.length, 2); assert.equal(saved[0].request.count, 1); assert.equal(saved[1].request.count, 8); assert.equal(saved[1].expectedResponse.code, 2); assert.equal(saved[1].extra, "keep");
});

test("invalid complete JSON prevents submission and never overwrites the last valid payload", () => {
  const f = fixture([{ id: "query", operationVariants: [{ id: "query", request: { x: 1 }, expectedResponse: null }] }]);
  const raw = all(f.byId("protocolFeaturesForm")).find(node => node.tagName === "TEXTAREA");
  raw.value = "{"; raw.listeners.input(); assert.ok(raw.error); assert.equal(f.read("protocolFeatures")[0].operationVariants[0].request.x, 1);
  raw.value = '{"x":false,"nested":[null,2]}'; raw.listeners.input(); assert.equal(raw.error, "");
  assert.deepEqual(f.read("protocolExamples")[0].request, { x: false, nested: [null, 2] });
  assert.equal(f.read("protocolExamples")[0].expectedResponse, null);
});


test("message JSON is directly editable without nested disclosures and clearing preserves missing state", () => {
  const f = fixture([{ id: "query", operationVariants: [{ id: "query", request: { data: ["mqtt", "sys"], enabled: false }, expectedResponse: { code: "000000" } }] }]);
  const nodes = all(f.byId("protocolFeaturesForm"));
  const editors = nodes.filter(node => node.tagName === "TEXTAREA");
  assert.equal(editors.length, 2);
  assert.equal(editors[0].parentElement.tagName, "DIV");
  assert.equal(nodes.filter(node => node.tagName === "DETAILS" && node.className !== "protocol-function-category" && !["填入已有升级配置", "填入 Base64 数据"].includes(node.children[0]?.textContent)).length, 1);
  assert.equal(editors[0].value, JSON.stringify({ data: ["mqtt", "sys"], enabled: false }, null, 2));
  editors[1].value = ""; editors[1].listeners.input();
  assert.equal(f.read("protocolExamples")[0].expectedResponse, null);
  assert.equal(editors[1].error, "");
});


function addFeature(f, id, label = "手动查询", kind = "指令") {
  const root = f.byId("protocolFeaturesForm");
  click(root, "添加协议功能");
  f.fill("功能名称（例如：查询配置）", label);
  f.fill("功能标识（例如：getConfig，不可重复）", id);
  all(root).find(node => node.tagName === "LABEL" && node.textContent === "功能类型").children[0].value = kind;
  click(root, "添加并填写内容");
}

test("manual function adds from empty list and round trips its topics, JSON and codes", () => {
  const f = fixture([]); addFeature(f, "lookup");
  assert.equal(f.read("protocolFeatures")[0].id, "lookup");
  assert.equal(f.read("protocolExamples")[0].expectedResponse, null);
  f.fill("发送 Topic（发到哪里）", "demo/request");
  f.fill("接收 Topic（从哪里收回复）", "demo/reply");
  f.json({ cmd: "lookup", data: [1, false] }); f.json({ code: "000000" }, 1);
  click(f.byId("protocolFeaturesForm"), "添加结果码");
  f.fill("结果码", "000000"); f.fill("含义（例如：成功、参数错误）", "成功");
  const saved = f.read("protocolFeatures"), mqtt = f.read("protocolMqttDetails"), examples = f.read("protocolExamples");
  assert.deepEqual(examples[0].request, { cmd: "lookup", data: [1, false] });
  assert.equal(examples[0].responseTopic, "demo/reply");
  assert.equal(mqtt.topics["lookup.request"].featureId, "lookup");
  assert.equal(mqtt.topics["lookup.request"].direction, "request");
  assert.equal(mqtt.topics["lookup.request"].status, "confirmed");
  const reopened = fixture(saved, mqtt, examples);
  assert.deepEqual(reopened.read("protocolFeatures"), saved);
  assert.equal(all(reopened.byId("protocolFeaturesForm")).filter(node => node.tagName === "TEXTAREA").length, 2);
});

test("manual addition rejects missing and duplicate identity without losing unsaved invalid JSON", () => {
  const f = fixture([{ id: "existing", operationVariants: [{ id: "existing", request: { x: 1 }, expectedResponse: {} }] }]);
  const raw = all(f.byId("protocolFeaturesForm")).find(node => node.tagName === "TEXTAREA");
  raw.value = "{"; raw.listeners.input();
  addFeature(f, "existing"); assert.equal(f.read("protocolFeatures").length, 1);
  addFeature(f, ""); assert.equal(f.read("protocolFeatures").length, 1);
  addFeature(f, "new"); assert.equal(f.read("protocolFeatures").length, 2);
  assert.ok(all(f.byId("protocolFeaturesForm")).includes(raw)); assert.equal(raw.value, "{"); assert.ok(raw.error);
});

test("manual events stay receive only and shared topics are inherited without replacement", () => {
  const f = fixture([]); addFeature(f, "alarm", "告警上报", "主动上报");
  f.fill("接收 Topic（设备上报到哪里）", "demo/alarm"); f.json({ alarm: 1 });
  assert.deepEqual(f.read("protocolExamples"), []);
  assert.equal(f.read("protocolFeatures")[0].operationVariants[0].request, null);
  assert.equal(f.read("protocolMqttDetails").topics["alarm.response"].status, "not_applicable");
  const topics = { commandRequest: { value: "shared/request", source: "doc" }, commandResponse: { value: "shared/reply", source: "doc" } };
  const shared = fixture([], { topics }); addFeature(shared, "read");
  assert.deepEqual(shared.read("protocolMqttDetails").topics, topics);
  assert.equal(shared.read("protocolExamples")[0].requestTopic, "shared/request");
});


test("add button stays below functions, including newly added ones", () => {
  const f = fixture([]); addFeature(f, "first"); addFeature(f, "second");
  const nodes = all(f.byId("protocolFeaturesForm"));
  const add = nodes.findIndex(node => node.tagName === "BUTTON" && node.textContent === "添加协议功能");
  assert.ok(nodes.filter(node => node.className === "protocol-function-card").every(node => nodes.indexOf(node) < add));
});

test("delete removes only the selected function and its dependencies, retaining other unsaved edits", () => {
  const features = ["one", "two"].map(id => ({ id, operationVariants: [{ id, request: { cmd: id }, expectedResponse: {} }] }));
  const mqtt = { topicMode: "per_operation", topics: { "one.request": { featureId: "one" }, "two.request": { featureId: "two" } }, resultCodes: [{ scope: "one" }, { scope: "two" }, { scope: "common" }], requestParameters: [{ scope: "one" }, { scope: "two" }] };
  const f = fixture(features, mqtt, features.map(item => ({ featureId: item.id, request: { cmd: item.id } })));
  f.byId("protocolAdditionalEvidence").value = JSON.stringify({ one: { conflictDetails: "one 缺少回复" }, two: { conflictDetails: "two 缺少回复" } });
  const root = f.byId("protocolFeaturesForm");
  const cards = all(root).filter(node => node.className === "protocol-function-card");
  const raw = all(cards[1]).find(node => node.tagName === "TEXTAREA"); raw.value = "{"; raw.listeners.input();
  click(cards[0], "删除功能"); click(cards[0], "取消删除"); assert.equal(f.read("protocolFeatures").length, 2);
  click(cards[0], "删除功能"); click(cards[0], "确认删除");
  assert.deepEqual(f.read("protocolFeatures").map(item => item.id), ["two"]);
  assert.deepEqual(f.read("protocolExamples").map(item => item.featureId), ["two"]);
  assert.deepEqual(Object.keys(f.read("protocolMqttDetails").topics), ["two.request"]);
  assert.deepEqual(f.read("protocolMqttDetails").resultCodes.map(item => item.scope), ["two", "common"]);
  assert.deepEqual(Object.keys(f.read("protocolAdditionalEvidence")), ["two"]);
  assert.ok(all(root).includes(raw)); assert.equal(raw.value, "{"); assert.ok(raw.error);
});

test("deleting the final feature keeps shared topics and allows adding again", () => {
  const topics = { commandRequest: { value: "shared" } };
  const f = fixture([{ id: "last" }], { topics });
  click(f.byId("protocolFeaturesForm"), "确认删除");
  assert.deepEqual(f.read("protocolFeatures"), []); assert.deepEqual(f.read("protocolMqttDetails").topics, topics);
  addFeature(f, "last"); assert.equal(f.read("protocolFeatures").length, 1);
});


test("recognized result branches show code labels without ambiguous reply selection", () => {
  const feature = { id: "query", operationVariants: ["000000", "100000"].map(code => ({ id: `query.${code}`, label: `查询 · ${code}`, responseCode: code, request: { cmd: "query" }, expectedResponse: { code } })), documentExamples: { response: [{ value: { code: "000000" } }, { value: { code: "100000" } }] } };
  const f = fixture([feature]);
  const nodes = all(f.byId("protocolFeaturesForm"));
  assert.equal(nodes.filter(node => node.tagName === "TEXTAREA").length, 4);
  assert.equal(nodes.filter(node => node.tagName === "SELECT").length, 2); // Add-function type and category selectors.
  assert.ok(nodes.some(node => node.tagName === "H4" && node.textContent.includes("100000")));
});


test("pending and invalid message states stay visible when collapsed and clear after correction", () => {
  const f = fixture([{ id: "query", operationVariants: [{ id: "query", request: null, expectedResponse: null }] }]);
  const root = f.byId("protocolFeaturesForm");
  const group = all(root).find(node => node.className === "protocol-function-card");
  const badge = all(group).find(node => node.className === "protocol-review-badge");
  assert.equal(group.dataset.reviewState, "pending"); assert.equal(badge.textContent, "待补充");
  f.fill("发送 Topic（发到哪里）", "send"); f.fill("接收 Topic（从哪里收回复）", "reply");
  f.json({ cmd: "query" }); f.json({ value: true }, 1);
  assert.equal(group.dataset.reviewState, ""); assert.equal(badge.hidden, true);
  const raw = all(group).find(node => node.tagName === "TEXTAREA"); raw.value = "{"; raw.listeners.input(); root.oninput();
  assert.equal(group.dataset.reviewState, "conflict"); assert.equal(badge.textContent, "需修改");
  f.json({ cmd: "query" }); assert.equal(group.dataset.reviewState, "");
});

test("real document conflict remains highlighted after missing fields are filled", () => {
  const f = fixture([{ id: "query", operationVariants: [{ id: "query", request: {}, expectedResponse: {} }] }]);
  const root = f.byId("protocolFeaturesForm"), group = all(root).find(node => node.className === "protocol-function-card");
  f.byId("protocolAdditionalEvidence").value = JSON.stringify({ conflict: { status: "conflict", conflictDetails: "query Topic 存在冲突" } });
  f.fill("发送 Topic（发到哪里）", "send"); f.fill("接收 Topic（从哪里收回复）", "reply");
  assert.equal(group.dataset.reviewState, "conflict");
  f.byId("protocolAdditionalEvidence").value = JSON.stringify({ conflict: { status: "confirmed", conflictDetails: "query Topic 存在冲突" } });
  root.onclick(); assert.equal(group.dataset.reviewState, "");
});


test("invalid imported JSON remains visible and editable without changing source evidence", () => {
  const original = { value: null, raw: '{"data":1 "other":2}', error: 'JSON 第 1 行第 11 列：缺少逗号', source: 'doc:10' };
  const f = fixture([{ id: "query", documentExamples: { request: [original], response: [{ value: { code: "OK" } }] } }]);
  const input = all(f.byId("protocolFeaturesForm")).find(node => node.tagName === "TEXTAREA");
  assert.equal(input.value, original.raw); assert.ok(input.error); assert.equal(input.dataset.reviewState, 'conflict');
  input.value = '{"data":1,"other":2}'; input.listeners.input();
  assert.equal(input.error, ''); assert.deepEqual(f.read("protocolExamples")[0].request, { data: 1, other: 2 });
  assert.deepEqual(f.read("protocolFeatures")[0].documentExamples.request[0], original);
});


test("corrected document JSON clears only its syntax evidence and reopens when incomplete", () => {
  const feature = {id:'delSecurity', documentExamples:{request:[{value:{uuid:'demo'}}], response:[{source:'doc:12',raw:'{,}',error:'JSON 第 1 行格式错误',value:null}]},
    operationVariants:[{request:{uuid:'demo'},expectedResponse:{uuid:'demo',code:'000000'}}]};
  const evidence = {syntax:{status:'unknown',source:'doc:12',conflictDetails:'delSecurity 原文示例不完整或 JSON 格式有误，请修改'},
    other:{status:'unknown',conflictDetails:'delSecurity 缺少字段说明'}};
  const solved = reconcileCorrectedJsonEvidence([feature],evidence);
  assert.equal(solved.syntax.status,'confirmed');
  assert.equal(evidence.syntax.status,'unknown');
  assert.deepEqual(solved.other,evidence.other);
  assert.equal(feature.documentExamples.response[0].raw,'{,}');
  for (const reply of [null, {}, 'wrong-type', {uuid:'other'}, {data:'...'}]) {
    const incomplete=structuredClone(feature); incomplete.operationVariants[0].expectedResponse=reply;
    assert.equal(reconcileCorrectedJsonEvidence([incomplete],solved).syntax.status,'unknown');
  }
  const multiple=structuredClone(feature); multiple.documentExamples.response.push({value:{code:'100000'}});
  assert.equal(reconcileCorrectedJsonEvidence([multiple],evidence).syntax.status,'unknown');
  const manual=structuredClone(evidence); manual.syntax.status='confirmed'; manual.syntax.resolution='人工确认';
  assert.deepEqual(reconcileCorrectedJsonEvidence([],manual),manual);
});


test("reopening a corrected single-pair draft no longer shows pending syntax badge", () => {
  const feature = {id:'delSecurity',resultCodes:[{code:'000000',meaning:'成功'}],
    documentExamples:{request:[{value:{uuid:'demo'}}],response:[{source:'doc:12',raw:'{,}',error:'JSON 第 1 行格式错误',value:null}]},
    operationVariants:[{request:{uuid:'demo'},expectedResponse:{uuid:'demo',code:'000000'},requestTopic:'request',responseTopic:'reply'}]};
  const f=fixture([feature]);
  f.byId('protocolAdditionalEvidence').value=JSON.stringify({syntax:{status:'unknown',source:'doc:12',conflictDetails:'delSecurity 原文示例不完整或 JSON 格式有误，请修改'}});
  renderFunctionEditor({byId:f.byId,onChange(){}});
  const group=all(f.byId('protocolFeaturesForm')).find(node=>node.className==='protocol-function-card');
  assert.equal(group.dataset.reviewState,'');
  assert.equal(f.read('protocolAdditionalEvidence').syntax.status,'confirmed');
  f.json(null,1);
  assert.equal(group.dataset.reviewState,'pending');
  assert.equal(f.read('protocolAdditionalEvidence').syntax.status,'unknown');
});


test("event report and ACK stay separate in per-operation and shared topics", () => {
  for (const topicMode of ['per_operation', 'shared']) {
    const f = fixture([{id:'alarm', interfaceType:'主动上报', ackRequired:true, operationVariants:[
      {id:'alarm.1',request:null,expectedResponse:{code:'online'},responseTopic:'event',ackTopic:'ack',ackResponse:{code:'000000'}}
    ]}], {topicMode, topics:{}});
    f.fill('接收 Topic（设备上报到哪里）','new-event');
    f.fill('平台回复 Topic（ACK 发到哪里）','new-ack');
    f.json({code:'accepted'},1);
    const operation=f.read('protocolFeatures')[0].operationVariants[0];
    assert.equal(operation.responseTopic,'new-event'); assert.equal(operation.ackTopic,'new-ack');
    assert.deepEqual(operation.expectedResponse,{code:'online'}); assert.deepEqual(operation.ackResponse,{code:'accepted'});
    assert.deepEqual(f.read('protocolExamples'),[]);
    const topics=f.read('protocolMqttDetails').topics;
    assert.equal(topics[topicMode==='shared'?'eventRequest':'alarm.request'].value,'new-event');
    assert.equal(topics[topicMode==='shared'?'eventResponse':'alarm.response'].value,'new-ack');
  }
});

test("event without ACK does not request reply or command result codes", () => {
  const f=fixture([{id:'heartbeat',interfaceType:'主动上报',ackRequired:false,operationVariants:[
    {request:null,expectedResponse:{code:'online'},responseTopic:'event'}]}]);
  const nodes=all(f.byId('protocolFeaturesForm'));
  assert.equal(nodes.filter(n=>n.tagName==='TEXTAREA').length,1);
  assert.equal(nodes.find(n=>n.className==='protocol-function-card').dataset.reviewState,'');
});


test("document categories retain order, nested paths, counts and uncategorized functions", () => {
  const feature = (id, categoryPath) => ({id,categoryPath,operationVariants:[{request:{cmd:id},expectedResponse:{ok:true},requestTopic:'send',responseTopic:'reply'}]});
  const f=fixture([feature('getConfig',['二. 设备管理']),feature('setConfig',['二. 设备管理']),
    feature('insertUser',['四. 人员管理','基础操作']),feature('custom',[])]);
  const root=f.byId('protocolFeaturesForm');
  const groups=all(root).filter(n=>n.className==='protocol-function-category');
  assert.deepEqual(groups.map(n=>n.children[0].textContent),['设备管理 · 2 项','人员管理 · 1 项','基础操作 · 1 项','未分类 · 1 项']);
  assert.equal(all(root).filter(n=>n.className==='protocol-function-card').length,4);
  f.fill('发送 Topic（发到哪里）','');
  assert.equal(groups[0].children[0].textContent,'设备管理 · 2 项 · 1 项待处理');
  const cards=all(root).filter(n=>n.className==='protocol-function-card');
  click(cards[1],'删除功能'); click(cards[1],'确认删除');
  assert.equal(groups[0].children[0].textContent,'设备管理 · 1 项 · 1 项待处理');
  const reopened=fixture(f.read('protocolFeatures'),f.read('protocolMqttDetails'),f.read('protocolExamples'));
  assert.deepEqual(reopened.read('protocolFeatures').map(x=>x.categoryPath),[['二. 设备管理'],['四. 人员管理','基础操作'],[]]);
  const choice=all(root).find(n=>n.tagName==='LABEL' && n.textContent==='所属分类').children[0];
  choice.value=JSON.stringify(['二. 设备管理']); addFeature(f,'newSetting');
  assert.deepEqual(f.read('protocolFeatures').at(-1).categoryPath,['二. 设备管理']);
  assert.equal(groups[0].open,true);
});


test('readable document locations keep original evidence coordinates on confirmation', () => {
  const f=fixture([{id:'getConfig',label:'配置查询',categoryPath:['二. 设备管理和事件接口'],operationVariants:[{request:{},expectedResponse:{}}]}]);
  const evidence={'documentIssue.0':{status:'unknown',source:'241 行 176',conflictDetails:'getConfig 多组示例需核对'}};
  f.byId('protocolAdditionalEvidence').value=JSON.stringify(evidence);
  renderProtocolReviewForms({byId:f.byId,onChange(){}});
  const card=f.byId('protocol-feature-issues-getConfig');
  const location=all(card).find(n=>n.tagName==='INPUT');
  assert.equal(location.value,'设备管理和事件接口 / 配置查询');
  const note=all(card).find(n=>n.tagName==='TEXTAREA');note.value='已核对文档示例';note.listeners.input();
  click(card,'已核对并解决');
  assert.equal(f.read('protocolAdditionalEvidence')['documentIssue.0'].source,'241 行 176');
});


test('success defaults keep error replies as reference and preserve manual expectation changes', () => {
  const f=fixture([{id:'query',label:'查询',defaultResponseCode:'000000',
    failureResponses:[{value:{code:'100000',message:'失败'},meaning:'失败'}],
    resultCodes:[{code:'000000',meaning:'成功'},{code:'100000',meaning:'失败'}],
    operationVariants:[{id:'query.success.1',request:{cmd:'query'},expectedResponse:{code:'000000'},expectedStatus:'success',responseCode:'000000'}]}],
    {topicMode:'per_operation',topics:{}},[{id:'query.success.1',featureId:'query',request:{cmd:'query'},expectedResponse:{code:'000000'},expectedStatus:'success',executable:false}]);
  const nodes=all(f.byId('protocolFeaturesForm'));
  assert.ok(nodes.some(n=>n.tagName==='SUMMARY' && n.textContent==='异常回复参考 · 1 种'));
  assert.equal(nodes.filter(n=>n.tagName==='TEXTAREA').length,2);
  assert.equal(f.read('protocolExamples').length,1);
  f.json({code:'100000'},1);
  assert.equal(f.read('protocolFeatures')[0].responseSelectionEdited,true);
  assert.equal(f.read('protocolExamples')[0].expectedStatus,'unknown');
  assert.deepEqual(f.read('protocolExamples')[0].expectedResponse,{code:'100000'});
});


test('repairing the request clears its syntax warning when success and failure replies are classified', () => {
  const feature={id:'insertUser',defaultResponseCode:'OK',documentExamples:{
    request:[{source:'doc:1',raw:'{broken}',error:'JSON 格式错误',value:null}],
    response:[{value:{code:'OK'}},{value:{code:'FAIL'}}]},
    operationVariants:[{request:null,expectedResponse:{code:'OK'}}]};
  const evidence={syntax:{status:'unknown',source:'doc:1',conflictDetails:'insertUser 原文示例不完整或 JSON 格式有误'}};
  assert.equal(reconcileCorrectedJsonEvidence([feature],evidence).syntax.status,'unknown');
  feature.operationVariants[0].request={data:{name:'test'}};
  const solved=reconcileCorrectedJsonEvidence([feature],evidence);
  assert.equal(solved.syntax.status,'confirmed');
  feature.operationVariants[0].request=null;
  assert.equal(reconcileCorrectedJsonEvidence([feature],solved).syntax.status,'unknown');
});

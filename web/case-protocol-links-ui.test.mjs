import assert from "node:assert/strict";

class Element {
  constructor(tag = "div") { this.tagName = tag; this.children = []; this.dataset = {}; this.listeners = {}; this.attrs = {}; this.classList = { toggle() {}, add() {}, remove() {} }; this.value = ""; this.textContent = ""; this.hidden = false; this.disabled = false; this.open = false; }
  append(...nodes) { for (const node of nodes) { this.children.push(node); node.parentElement = this; } }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); if (this.tagName === "select") this.value = nodes[0]?.value || ""; }
  add(option) { const first = this.children.length === 0; this.append(option); if (first) this.value = option.value; }
  setAttribute(key, value) { this.attrs[key] = value; }
  addEventListener(name, callback) { (this.listeners[name] ||= []).push(callback); }
  async fire(name, event = {}) { let result; for (const callback of this.listeners[name] || []) result = await callback(event); return result; }
  querySelector(selector) {
    if (selector.startsWith(".")) {
      const className = selector.slice(1);
      const visit = (node) => { for (const child of node.children) { if (String(child.className || "").split(/\s+/).includes(className)) return child; const nested = visit(child); if (nested) return nested; } return null; };
      return visit(this);
    }
    return this.querySelectorAll(selector)[0] || null;
  }
  querySelectorAll(selector) {
    const key = selector.match(/^\[data-([\w-]+)\]$/)?.[1]?.replace(/-([a-z])/g, (_, letter) => letter.toUpperCase());
    if (!key) return [];
    const result = [];
    const visit = (node) => { for (const child of node.children) { if (Object.hasOwn(child.dataset, key)) result.push(child); visit(child); } };
    visit(this); return result;
  }
  get options() { return this.children; }
  get parentElement() { return this._parentElement; }
  set parentElement(value) { this._parentElement = value; }
}

const nodes = new Map();
const byId = (id) => { if (!nodes.has(id)) nodes.set(id, new Element()); return nodes.get(id); };
globalThis.document = { getElementById: byId, createElement: (tag) => new Element(tag) };
globalThis.window = { addEventListener() {}, confirm: () => true };
globalThis.Option = class extends Element { constructor(text, value) { super("option"); this.textContent = text; this.value = value; } };

const feature = { id: "cfg", label: "配置", source: { kind: "published", adapterId: "adapter", version: "v1", revisionId: "proto-r1", sourceReference: "spec://v1" },
  definition: { supportStatus: "supported", requestTopic: "request/topic", responseTopic: "reply/topic", operationVariants: [
    { id: "read", label: "读取配置", request: { cmd: "getConfig", data: { field: "doorInfo" } }, expectedResponse: { cmd: "getConfig", code: "000000", data: { field: "doorInfo" } } },
  ] } };
let drafts = [];
let revision = 0;
const calls = [];
globalThis.fetch = async (url, options = {}) => {
  calls.push({ url, options });
  let body = { ok: true };
  if (url === "/api/protocol-catalog/operations") body.features = [feature];
  else if (url === "/api/generated-case-drafts") body = { ok: true, revision, drafts };
  else if (url === "/api/generated-case-drafts/save") {
    const next = JSON.parse(options.body).draft; drafts = [...drafts.filter((item) => item.caseId !== next.caseId), next]; revision += 1; body = { ok: true, revision, drafts };
  } else if (url === "/api/generated-case-drafts/review") {
    const request = JSON.parse(options.body); drafts = drafts.map((item) => item.caseId === request.caseId ? { ...item, review: { status: "confirmed" } } : item); revision += 1; body = { ok: true, revision, drafts };
  } else if (url === "/api/generated-case-drafts/simulate") body = { ok: true, sent: false, simulated: true, status: "passed", reason: "全部步骤符合明确预期" };
  else if (url === "/api/device-profiles") body = { ok: true, profiles: [{ modelId: "M1", lifecycleStatus: "published", protocolTypes: ["mqtt"] }] };
  else if (url === "/api/protocol-catalog") body = { ok: true, builtins: [], catalog: { drafts: [], published: [], protocolTypes: [] } };
  else if (url === "/api/presets" || url === "/api/custom-cases/load" || url === "/api/generated-case-drafts" || url === "/api/builtin-case-overrides") body = { ok: true, cases: [], presets: {}, catalog: { cases: [] }, drafts, revision };
  return { ok: true, status: 200, async json() { return body; } };
};

const { mountProtocolLinkEditor } = await import("./case-management.mjs");
const dialog = new Element("dialog");
const scroll = new Element("div"); scroll.className = "case-dialog-scroll";
const footer = new Element("footer"); footer.className = "mqtt-case-dialog-foot";
dialog.append(scroll, footer);
const editor = mountProtocolLinkEditor(dialog, { title: "查看门配置", context: { transport: "mqtt", modelId: "M1" } });
await editor.state.loadPromise;
assert.equal(editor.parentElement, scroll, "关联面板 must be inside scrolling body before footer");
editor.querySelector("[data-link-feature]").value = "cfg";
await editor.querySelector("[data-link-feature]").fire("change");
const operationSelect = editor.querySelector("[data-link-operation]");
operationSelect.value = "read";
await operationSelect.fire("change");
assert.equal(operationSelect.value, "read", "operation change must keep the selected option");
assert.match(editor.querySelector("[data-link-operation-preview]").textContent, /getConfig/);
await editor.querySelector("[data-link-add-step]").fire("click");
const stepEditor = editor.querySelector("[data-link-step-editor]");
const changed = JSON.parse(stepEditor.value); changed.request.data.field = "sysInfo"; stepEditor.value = JSON.stringify(changed);
await editor.querySelector("[data-link-save]").fire("click");
assert.equal(drafts.length, 1);
assert.equal(drafts[0].workflowSteps[0].request.data.field, "sysInfo", "save captures current textarea without requiring Apply");
assert.equal(drafts[0].workflowSteps[0].protocolLink.protocolSnapshot.request.data.field, "doorInfo");
assert.equal(drafts[0].executable, false);
await editor.querySelector("[data-link-review]").fire("click");
assert.equal(drafts[0].review.status, "confirmed");
editor.querySelector("[data-link-mock-reply]").value = JSON.stringify([{ payload: { cmd: "getConfig", code: "000000", data: { field: "sysInfo" } } }]);
await editor.querySelector("[data-link-simulate]").fire("click");
const simulateCall = calls.findLast((call) => call.url === "/api/generated-case-drafts/simulate");
assert.equal(JSON.parse(simulateCall.options.body).mockReply[0].payload.code, "000000");
assert.equal(calls.filter((call) => call.url === "/api/protocol-catalog/operations")[0].options.method, "POST");

for (const transport of ["mqtt", "ble"]) {
  const caseId = `${transport}.read`;
  const exact = { ...feature, id: `${transport}.feature`, label: "配置查询", transport,
    source: { kind: "builtin", adapterId: `overseas-lock-${transport}`, version: "legacy" },
    definition: { ...feature.definition, label: "配置查询功能", operationVariants: [{ ...feature.definition.operationVariants[0],
      id: caseId, label: "查询门状态", expectedResponse: transport === "ble" ? { statusHex: "0x00" } : { code: "000000" } }] } };
  calls.length = 0;
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url, options });
    return { ok: true, status: 200, async json() { return url === "/api/protocol-catalog/operations" ? { ok: true, features: [exact] } : { ok: true, revision: 0, drafts: [] }; } };
  };
  const builtinDialog = new Element("dialog");
  const builtinScroll = new Element("div"); builtinScroll.className = "case-dialog-scroll"; builtinDialog.append(builtinScroll);
  const builtinEditor = mountProtocolLinkEditor(builtinDialog, { title: "配置查询", context: { transport, modelId: "M1",
    builtinCase: { id: caseId, title: "配置查询", requiredCapabilities: [`${transport}.feature`] } } });
  await builtinEditor.state.loadPromise;
  assert.equal(builtinEditor.querySelector("[data-link-status]").textContent, "", "successful loading clears transient status");
  assert.equal(builtinEditor.state.steps.length, 1, `${transport} stable case ID auto-links a single exact operation`);
  assert.equal(builtinEditor.state.steps[0].protocolLink.operationId, caseId);
  assert.equal(builtinEditor.state.steps[0].phase, "main");
  assert.equal(builtinEditor.state.steps[0].role, undefined, "automatic main operation is not relabeled as a readback step");
  assert.match(builtinEditor.querySelector("[data-link-steps]").children[0].children[0].textContent, /主步骤/);
  assert.doesNotMatch(builtinEditor.querySelector("[data-link-steps]").children[0].children[0].textContent, /回查/);
  assert.match(builtinEditor.querySelector("[data-builtin-link-summary]").textContent, /配置.*查询门状态/);
  assert.equal(builtinEditor.querySelector("[data-link-add-details]").open, false);
  assert.equal(builtinEditor.querySelector("[data-link-save]").hidden, true, "builtin keeps one footer save entry");
  assert.equal(JSON.parse(calls[0].options.body).modelId, "M1");
  assert.equal(JSON.parse(calls[0].options.body).transport, transport);
}

const noMatchDialog = new Element("dialog");
const noMatchScroll = new Element("div"); noMatchScroll.className = "case-dialog-scroll"; noMatchDialog.append(noMatchScroll);
const noMatch = mountProtocolLinkEditor(noMatchDialog, { context: { transport: "mqtt", modelId: "M1",
  builtinCase: { id: "builtin.no-match", title: "无法匹配", requiredCapabilities: [] } } });
await noMatch.state.loadPromise;
assert.equal(noMatch.state.steps.length, 0);
assert.match(noMatch.querySelector("[data-builtin-link-summary]").textContent, /海外锁 MQTT 内置协议.*待关联/);

const eventFeature = { ...feature, id: "event.feature", transport: "mqtt", source: { kind: "builtin", adapterId: "overseas-lock-mqtt", version: "legacy" },
  definition: { ...feature.definition, responseTopic: "events/door", operationVariants: [{ id: "event.case", label: "门状态事件", request: null,
    expectedResponse: { code: "000000" } }] } };
globalThis.fetch = async (url) => ({ ok: true, status: 200, async json() { return { ok: true, features: url === "/api/protocol-catalog/operations" ? [eventFeature] : [] }; } });
const eventDialog = new Element("dialog"); const eventScroll = new Element("div"); eventScroll.className = "case-dialog-scroll"; eventDialog.append(eventScroll);
const eventEditor = mountProtocolLinkEditor(eventDialog, { context: { transport: "mqtt", modelId: "M1",
  builtinCase: { id: "event.case", title: "门状态事件", requiredCapabilities: ["event.feature"] } } });
await eventEditor.state.loadPromise;
assert.equal(eventEditor.state.steps.length, 0, "receive-only events must not create a fake send step");
assert.match(eventEditor.querySelector("[data-builtin-link-summary]").textContent, /响应 Topic：events\/door/);
assert.match(eventEditor.querySelector("[data-link-status]").textContent, /接收关联/);
assert.equal(eventEditor.querySelector("[data-link-add-details]").open, false);
assert.equal(eventEditor.querySelector("[data-link-receive]").hidden, false);
assert.match(eventEditor.querySelector("[data-link-receive]").textContent, /000000/);

const pendingLoads = [];
globalThis.fetch = (url, options = {}) => new Promise((resolve) => pendingLoads.push({ url, options, resolve }));
const switchedDialog = new Element("dialog"); const switchedScroll = new Element("div"); switchedScroll.className = "case-dialog-scroll"; switchedDialog.append(switchedScroll);
const firstLoadEditor = mountProtocolLinkEditor(switchedDialog, { context: { transport: "mqtt", modelId: "M1" } });
const firstLoad = firstLoadEditor.state.loadPromise;
const secondLoadEditor = mountProtocolLinkEditor(switchedDialog, { context: { transport: "ble", modelId: "M2",
  builtinCase: { id: "ble.read", title: "BLE读取", requiredCapabilities: ["ble.feature"] } } });
const secondLoad = secondLoadEditor.state.loadPromise;
pendingLoads[1].resolve({ ok: true, status: 200, async json() { return { ok: true, features: [{ ...eventFeature, id: "ble.feature",
  source: { kind: "builtin", adapterId: "overseas-lock-ble", version: "legacy" }, transport: "ble",
  definition: { supportStatus: "supported", operationVariants: [{ id: "ble.read", label: "BLE读取", request: { commandHex: "0x01", dataHex: "" }, expectedResponse: { statusHex: "0x00" } }] } }] }; } });
await secondLoad;
pendingLoads[0].resolve({ ok: true, status: 200, async json() { return { ok: true, features: [feature] }; } });
await firstLoad;
assert.equal(secondLoadEditor.state.modelId, "M2");
assert.equal(secondLoadEditor.state.transport, "ble");
assert.equal(secondLoadEditor.state.steps[0].protocolLink.operationId, "ble.read", "late response from old selection must not overwrite current association");

const reopenDialog = new Element("dialog"); const reopenScroll = new Element("div"); reopenScroll.className = "case-dialog-scroll"; reopenDialog.append(reopenScroll);
const savedRequests = [];
const reopenedCase = (id, request) => ({ ...feature, id: `${id}.feature`, source: { kind: "builtin", adapterId: "overseas-lock-mqtt", version: "legacy" },
  definition: { ...feature.definition, operationVariants: [{ id, label: `${id}标题`, request, expectedResponse: { code: "000000" } }] } });
let activeFeature = reopenedCase("first.case", { cmd: "first" });
globalThis.fetch = async (url, options = {}) => {
  savedRequests.push({ url, options });
  if (url === "/api/protocol-catalog/operations") return { ok: true, status: 200, async json() { return { ok: true, features: [activeFeature] }; } };
  if (url === "/api/generated-case-drafts") return { ok: true, status: 200, async json() { return { ok: true, revision: 1, drafts: [] }; } };
  const draft = JSON.parse(options.body).draft;
  return { ok: true, status: 200, async json() { return { ok: true, revision: 2, drafts: [draft] }; } };
};
const firstEditor = mountProtocolLinkEditor(reopenDialog, { title: "第一条标题", context: { transport: "mqtt", modelId: "M1",
  builtinCase: { id: "first.case", title: "第一条标题", requiredCapabilities: ["first.case.feature"] } } });
await firstEditor.state.loadPromise;
activeFeature = reopenedCase("second.case", { cmd: "second" });
const reopenedEditor = mountProtocolLinkEditor(reopenDialog, { title: "第二条标题", context: { transport: "mqtt", modelId: "M2",
  builtinCase: { id: "second.case", title: "第二条标题", requiredCapabilities: ["second.case.feature"] } } });
await reopenedEditor.state.loadPromise;
await reopenedEditor.querySelector("[data-link-save]").fire("click");
const savedReopen = JSON.parse(savedRequests.find((call) => call.url === "/api/generated-case-drafts/save").options.body).draft;
assert.equal(savedReopen.title, "second.case标题", "reused dialog save must use the current matched operation title");
assert.equal(savedReopen.modelId, "M2", "reused dialog save must use the current model");
assert.deepEqual(savedReopen.workflowSteps[0].request, { cmd: "second" }, "reused dialog save must use current parameters");

const savedStep = { ...editor.state.steps[0], label: "历史步骤名", role: "readback", request: { cmd: "old" }, protocolLink: {
  ...editor.state.steps[0].protocolLink, protocolSnapshot: { request: { cmd: "old" }, expectedResponse: { code: "000000" }, requestTopic: "old/request", responseTopic: "old/reply" } } };
const savedDraft = { caseId: "linked.old", modelId: "M1", transport: "mqtt", adapterId: "adapter", protocolVersion: "v1",
  protocolRevisionId: "proto-r1", sourceReference: "spec://v1", caseType: "workflow", workflowSteps: [savedStep, { ...savedStep, order: 2, phase: "cleanup", label: "历史清理" }],
  protocolLinks: [savedStep.protocolLink, savedStep.protocolLink], reviewRequired: true, blockedReason: "收发已变化" };
globalThis.fetch = async (url) => ({ ok: true, status: 200, async json() { return { ok: true, features: url === "/api/protocol-catalog/operations" ? [feature] : [] }; } });
const savedDialog = new Element("dialog"); const savedScroll = new Element("div"); savedScroll.className = "case-dialog-scroll"; savedDialog.append(savedScroll);
const savedEditor = mountProtocolLinkEditor(savedDialog, { draft: savedDraft, context: { transport: "mqtt", modelId: "M1" } });
await savedEditor.state.loadPromise;
assert.deepEqual(savedEditor.state.steps.map((item) => item.label), ["历史步骤名", "历史清理"]);
assert.equal(savedEditor.state.steps[0].role, "readback", "explicit saved role remains intact");
assert.deepEqual(savedEditor.state.steps[0].protocolLink.protocolSnapshot, savedStep.protocolLink.protocolSnapshot);
assert.equal(savedEditor.querySelectorAll("[data-link-step-editor]").length, 2);
assert.equal(savedEditor.querySelector("[data-link-review]").hidden, false);

const ordinaryDraft = { caseId: "generated.unlinked", modelId: "M1", transport: "mqtt", adapterId: "adapter", protocolVersion: "v1",
  protocolRevisionId: "rev-1", sourceReference: "spec://v1", caseType: "workflow", workflowSteps: [{ order: 1, phase: "main",
    label: "普通发送步骤", request: { cmd: "legacy" }, expectedResponse: { code: "000000" }, expectedStatus: "000000" }], protocolLinks: [] };
const ordinaryDialog = new Element("dialog"); const ordinaryScroll = new Element("div"); ordinaryScroll.className = "case-dialog-scroll"; ordinaryDialog.append(ordinaryScroll);
const ordinaryEditor = mountProtocolLinkEditor(ordinaryDialog, { draft: ordinaryDraft, context: { transport: "mqtt", modelId: "M1" } });
await ordinaryEditor.state.loadPromise;
assert.equal(ordinaryEditor.state.steps.length, 1, "ordinary workflow parameters remain present");
assert.equal(ordinaryEditor.state.steps[0].protocolLink, undefined, "ordinary steps are not marked linked by presence alone");
assert.match(ordinaryEditor.querySelector("[data-link-status]").textContent, /待关联/);
assert.equal(ordinaryEditor.querySelector("[data-link-save]").disabled, true, "mixed or unlinked workflow cannot be rewritten as linked");

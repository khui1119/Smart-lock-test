import assert from "node:assert/strict";

class Element {
  constructor(tag = "div") { this.tagName = tag; this.children = []; this.dataset = {}; this.listeners = {}; this.attrs = {}; this.style = {}; this.classList = { toggle() {}, add() {}, remove() {} }; this.value = ""; this.textContent = ""; this.hidden = false; this.disabled = false; this.open = false; }
  append(...nodes) { for (const node of nodes) { this.children.push(node); node.parentElement = this; } }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); if (this.tagName === "select") this.value = nodes[0]?.value || ""; }
  add(option) { const first = this.children.length === 0; this.append(option); if (first) this.value = option.value; }
  setAttribute(key, value) { this.attrs[key] = value; }
  addEventListener(name, callback) { (this.listeners[name] ||= []).push(callback); }
  dispatchEvent(event) { for (const callback of this.listeners[event.type] || []) callback(event); return true; }
  focus() { document.activeElement = this; }
  contains(node) { return node === this || this.children.some((child) => child.contains?.(node)); }
  getBoundingClientRect() { return { left: 20, top: 100, bottom: 136, width: 240 }; }
  showModal() { this.open = true; }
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
globalThis.document = { getElementById: byId, createElement: (tag) => new Element(tag), documentElement: { clientHeight: 800, clientWidth: 1200 } };
globalThis.window = { addEventListener() {}, confirm: () => true, innerHeight: 800, innerWidth: 1200 };
globalThis.Option = class extends Element { constructor(text, value) { super("option"); this.textContent = text; this.value = value; } };

async function chooseSearchOption(picker, value, query = "") {
  const toggle = picker.querySelector("[data-search-select-toggle]");
  await toggle.fire("click");
  const search = picker.querySelector("[data-search-select-input]");
  search.value = query;
  await search.fire("input");
  const option = picker.querySelectorAll("[data-search-select-option]").find((item) => item.dataset.searchSelectOption === value);
  assert.ok(option, `search should expose ${value}; visible: ${picker.querySelectorAll("[data-search-select-option]").map((item) => item.dataset.searchSelectOption).join(", ")}`);
  await option.fire("click");
}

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
  else if (url === "/api/management/case-state") body = { ok: true, revision, drafts };
  else if (url === "/api/generated-case-drafts/save") {
    const next = JSON.parse(options.body).draft; drafts = [...drafts.filter((item) => item.caseId !== next.caseId), next]; revision += 1; body = { ok: true, revision, drafts };
  } else if (url === "/api/generated-case-drafts/review") {
    const request = JSON.parse(options.body); drafts = drafts.map((item) => item.caseId === request.caseId ? { ...item, review: { status: "confirmed" } } : item); revision += 1; body = { ok: true, revision, drafts };
  } else if (url === "/api/generated-case-drafts/simulate") body = { ok: true, sent: false, simulated: true, status: "passed", reason: "全部步骤符合明确预期" };
  else if (url === "/api/device-profiles") body = { ok: true, profiles: [{ modelId: "M1", lifecycleStatus: "published", protocolTypes: ["mqtt"] }] };
  else if (url === "/api/protocol-catalog") body = { ok: true, builtins: [], catalog: { drafts: [], published: [], protocolTypes: [] } };
  else if (url === "/api/presets" || url === "/api/custom-cases/load" || url === "/api/management/case-state" || url === "/api/builtin-case-overrides") body = { ok: true, cases: [], presets: {}, catalog: { cases: [] }, drafts, revision };
  return { ok: true, status: 200, clone() { return this; }, async json() { return body; } };
};

const { mountProtocolLinkEditor, openEditor } = await import("./case-management.mjs");
const dialog = new Element("dialog");
const scroll = new Element("div"); scroll.className = "case-dialog-scroll";
const footer = new Element("footer"); footer.className = "mqtt-case-dialog-foot";
dialog.append(scroll, footer);
const editor = mountProtocolLinkEditor(dialog, { title: "查看门配置", context: { transport: "mqtt", modelId: "M1" } });
await editor.state.loadPromise;
assert.equal(editor.parentElement, scroll, "关联面板 must be inside scrolling body before footer");
const initialPickers = editor.querySelectorAll("[data-searchable-select]");
await chooseSearchOption(initialPickers[0], "cfg", "配");
const operationSelect = editor.querySelector("[data-link-operation]");
await chooseSearchOption(initialPickers[1], "read", "读取");
assert.equal(operationSelect.value, "read", "operation change must keep the selected option");
assert.match(editor.querySelector("[data-link-operation-preview]").textContent, /getConfig/);
await editor.querySelector("[data-link-add-step]").fire("click");
const stepEditor = editor.querySelector("[data-link-step-request]");
const changed = JSON.parse(stepEditor.value); changed.data.field = "sysInfo"; stepEditor.value = JSON.stringify(changed);
editor.querySelector("[data-link-step-expected]").value = JSON.stringify({ cmd: "getConfig", code: "000000", data: { field: "sysInfo" } });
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
    return { ok: true, status: 200, clone() { return this; }, async json() { return url === "/api/protocol-catalog/operations" ? { ok: true, features: [exact] } : { ok: true, revision: 0, drafts: [] }; } };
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
  assert.equal(builtinEditor.state.featurePicker.element.querySelector("[data-search-select-toggle]").textContent, exact.label,
    "automatic feature selection updates the visible searchable control");
  assert.equal(builtinEditor.state.operationPicker.element.querySelector("[data-search-select-toggle]").textContent,
    exact.definition.operationVariants[0].label, "automatic operation selection updates the visible searchable control");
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
globalThis.fetch = async (url) => ({ ok: true, status: 200, clone() { return this; }, async json() { return { ok: true, features: url === "/api/protocol-catalog/operations" ? [eventFeature] : [] }; } });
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
pendingLoads[1].resolve({ ok: true, status: 200, clone() { return this; }, async json() { return { ok: true, features: [{ ...eventFeature, id: "ble.feature",
  source: { kind: "builtin", adapterId: "overseas-lock-ble", version: "legacy" }, transport: "ble",
  definition: { supportStatus: "supported", operationVariants: [{ id: "ble.read", label: "BLE读取", request: { commandHex: "0x01", dataHex: "" }, expectedResponse: { statusHex: "0x00" } }] } }] }; } });
await secondLoad;
pendingLoads[0].resolve({ ok: true, status: 200, clone() { return this; }, async json() { return { ok: true, features: [feature] }; } });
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
  if (url === "/api/protocol-catalog/operations") return { ok: true, status: 200, clone() { return this; }, async json() { return { ok: true, features: [activeFeature] }; } };
  if (url === "/api/management/case-state") return { ok: true, status: 200, clone() { return this; }, async json() { return { ok: true, revision: 1, drafts: [] }; } };
  const draft = JSON.parse(options.body).draft;
  return { ok: true, status: 200, clone() { return this; }, async json() { return { ok: true, revision: 2, drafts: [draft] }; } };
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
globalThis.fetch = async (url) => ({ ok: true, status: 200, clone() { return this; }, async json() { return { ok: true, features: url === "/api/protocol-catalog/operations" ? [feature] : [] }; } });
const savedDialog = new Element("dialog"); const savedScroll = new Element("div"); savedScroll.className = "case-dialog-scroll"; savedDialog.append(savedScroll);
const savedEditor = mountProtocolLinkEditor(savedDialog, { draft: savedDraft, context: { transport: "mqtt", modelId: "M1" } });
await savedEditor.state.loadPromise;
assert.deepEqual(savedEditor.state.steps.map((item) => item.label), ["历史步骤名", "历史清理"]);
assert.equal(savedEditor.state.steps[0].role, "readback", "explicit saved role remains intact");
assert.deepEqual(savedEditor.state.steps[0].protocolLink.protocolSnapshot, savedStep.protocolLink.protocolSnapshot);
assert.equal(savedEditor.querySelectorAll("[data-link-step-request]").length, 2);
assert.equal(savedEditor.querySelector("[data-link-review]").hidden, false);
assert.equal(savedEditor.querySelectorAll("[data-link-step-operation]")[0].attrs["aria-label"], "步骤 1 协议操作");
assert.equal(savedEditor.querySelectorAll("[data-link-step-phase]")[0].attrs["aria-label"], "步骤 1 阶段");
savedEditor.querySelectorAll("[data-link-step-phase]")[0].value = "readback";
savedEditor.querySelectorAll("[data-link-step-request]")[0].value = JSON.stringify({ cmd: "edited", data: { field: "door" } });
savedEditor.querySelectorAll("[data-link-step-expected]")[0].value = JSON.stringify({ code: "123456" });
await savedEditor.querySelector("[data-link-save]").fire("click");
assert.equal(savedEditor.state.steps[0].label, "历史步骤名", "loading and saving preserves the historical custom step label");
assert.equal(savedEditor.state.steps[0].phase, "main", "readback serializes using the backend-supported main phase");
assert.equal(savedEditor.state.steps[0].role, "readback", "readback selection persists in the role field");
assert.deepEqual(savedEditor.state.steps[0].request, { cmd: "edited", data: { field: "door" } });
assert.deepEqual(savedEditor.state.steps[0].expectedResponse, { code: "123456" });
assert.deepEqual(savedEditor.state.steps[0].protocolLink.protocolSnapshot, savedStep.protocolLink.protocolSnapshot,
  "editing either parameter does not change the published MQTT snapshot");
assert.equal(savedEditor.querySelectorAll("[data-link-step-request]").length, 2, "all saved workflow steps remain editable after save rerender");
const mqttReopenedEditor = mountProtocolLinkEditor(savedDialog, { draft: savedEditor.state.draft, context: { transport: "mqtt", modelId: "M1" } });
await mqttReopenedEditor.state.loadPromise;
assert.equal(mqttReopenedEditor.querySelectorAll("[data-link-step-request]").length, 2, "multi-step workflow remains editable after close and reopen");
assert.deepEqual(JSON.parse(mqttReopenedEditor.querySelectorAll("[data-link-step-request]")[0].value), { cmd: "edited", data: { field: "door" } });
assert.deepEqual(JSON.parse(mqttReopenedEditor.querySelectorAll("[data-link-step-expected]")[0].value), { code: "123456" });

const bleSnapshot = { request: { commandHex: "0x01", dataHex: "00" }, expectedResponse: { statusHex: "0x00" }, requestTopic: "", responseTopic: "" };
const bleFeature = { id: "ble.link", label: "BLE功能", transport: "ble", source: { kind: "builtin", adapterId: "overseas-lock-ble", version: "legacy" },
  definition: { supportStatus: "supported", operationVariants: [
    { id: "ble.old", label: "旧读取", request: { commandHex: "0x01", dataHex: "00" }, expectedResponse: { statusHex: "0x00" } },
    { id: "ble.new", label: "新读取", request: { commandHex: "0x09", dataHex: "FF" }, expectedResponse: { statusHex: "0x7F" } },
  ] } };
const bleStep = { ...savedStep, request: { commandHex: "0x02", dataHex: "01" }, expectedResponse: { statusHex: "0x01" }, expectedStatus: "0x01",
  label: "历史 BLE 步骤", protocolLink: { ...savedStep.protocolLink, featureId: bleFeature.id, operationId: "ble.old", transport: "ble",
    source: bleFeature.source, revisionId: "builtin", protocolSnapshot: bleSnapshot } };
const bleDraft = { ...savedDraft, caseId: "linked.ble", transport: "ble", adapterId: "overseas-lock-ble", protocolVersion: "legacy",
  protocolRevisionId: "builtin", sourceReference: "", protocolLinks: [bleStep.protocolLink], workflowSteps: [bleStep] };
globalThis.fetch = async (url, options = {}) => {
  if (url === "/api/protocol-catalog/operations") return { ok: true, status: 200, clone() { return this; }, async json() { return { ok: true, features: [bleFeature] }; } };
  if (url === "/api/management/case-state") return { ok: true, status: 200, clone() { return this; }, async json() { return { ok: true, revision: 1, drafts: [] }; } };
  const draft = JSON.parse(options.body).draft;
  return { ok: true, status: 200, clone() { return this; }, async json() { return { ok: true, revision: 2, drafts: [draft] }; } };
};
const bleSavedDialog = new Element("dialog"); const bleSavedScroll = new Element("div"); bleSavedScroll.className = "case-dialog-scroll"; bleSavedDialog.append(bleSavedScroll);
const bleSavedEditor = mountProtocolLinkEditor(bleSavedDialog, { draft: bleDraft, context: { transport: "ble", modelId: "M1" } });
await bleSavedEditor.state.loadPromise;
const bleOperationSelector = bleSavedEditor.querySelector("[data-link-step-operation]");
bleOperationSelector.value = JSON.stringify([bleFeature.id, "ble.new"]);
await bleOperationSelector.fire("change");
assert.deepEqual(bleSavedEditor.state.steps[0].request, { commandHex: "0x09", dataHex: "FF" }, "BLE operation switch updates the actual send frame");
assert.deepEqual(bleSavedEditor.state.steps[0].expectedResponse, { statusHex: "0x7F" }, "BLE operation switch updates the expected response");
assert.equal(bleSavedEditor.state.steps[0].protocolLink.operationId, "ble.new", "BLE operation switch updates the stable reference");
bleSavedEditor.querySelector("[data-link-step-request]").value = JSON.stringify({ commandHex: "0x08", dataHex: "AB" });
bleSavedEditor.querySelector("[data-link-step-expected]").value = JSON.stringify({ statusHex: "0x06" });
await bleSavedEditor.querySelector("[data-link-save]").fire("click");
assert.deepEqual(bleSavedEditor.state.steps[0].request, { commandHex: "0x08", dataHex: "AB" });
assert.deepEqual(bleSavedEditor.state.steps[0].protocolLink.protocolSnapshot.request, { commandHex: "0x09", dataHex: "FF" },
  "editing BLE parameters after operation switch leaves the refreshed snapshot unchanged");

const flowCaseId = "flow.write";
const flowOperations = ["read", "write", "extra"].map((id) => ({ id: `flow.${id}`, label: `协议操作 ${id}`,
  request: { cmd: id, original: true }, expectedResponse: { code: "000000", result: id } }));
const flowFeature = { id: "flow.feature", label: "配置工作流", transport: "mqtt",
  source: { kind: "builtin", adapterId: "overseas-lock-mqtt", version: "legacy" },
  definition: { supportStatus: "supported", requestTopic: "flow/request", responseTopic: "flow/reply", operationVariants: flowOperations } };
const flowDescriptors = [
  { operationId: "flow.read", requiredCapabilities: [], phase: "main", role: "readback", label: "读取前状态",
    request: { cmd: "before", value: 1 }, expectedResponse: { code: "000000", value: 1 } },
  { operationId: "flow.write", requiredCapabilities: [], phase: "main", label: "写入配置",
    request: { cmd: "set", value: 2 }, expectedResponse: { code: "000000", value: 2 } },
];
let flowSavedDrafts = [];
let flowRevision = 0;
const flowFetchCalls = [];
globalThis.fetch = async (url, options = {}) => {
  flowFetchCalls.push({ url, options });
  if(String(url).startsWith('/api/management/case?')) return {ok:true,json:async()=>({revision:flowRevision,item:{id:flowCaseId,kind:'builtin',title:'配置修改',raw:{},linkedDraft:flowSavedDrafts[0]}})};
  if(url==='/api/management/navigation') return {ok:true,json:async()=>({profiles:[{modelId:'M1',lifecycleStatus:'published',protocolTypes:['mqtt']}],catalog:{protocolTypes:[]},builtins:[]})};
  if(String(url).startsWith('/api/management/cases?'))return {ok:true,json:async()=>({revision:flowRevision,page:1,pages:1,total:0,items:[],reviewSummary:{}})};
  if (url === "/api/protocol-catalog/operations") return { ok: true, status: 200, clone() { return this; }, async json() { return {
    ok: true, features: [flowFeature], caseFlows: {
      [flowCaseId]: { steps: flowDescriptors, pendingFields: [] },
      "builtin.pending": { steps: [...flowDescriptors, { operationId: "missing.operation", phase: "main", label: "未匹配" }], pendingFields: ["用户意图待确认"] },
    },
  }; } };
  if (url === "/api/management/case-state") return { ok: true, status: 200, clone() { return this; }, async json() { return { ok: true, revision: flowRevision, drafts: flowSavedDrafts }; } };
  if (url === "/api/generated-case-drafts/save") {
    const draft = JSON.parse(options.body).draft;
    flowSavedDrafts = [...flowSavedDrafts.filter((existing) => existing.caseId !== draft.caseId), draft];
    flowRevision += 1;
    return { ok: true, status: 200, clone() { return this; }, async json() { return { ok: true, revision: flowRevision, drafts: flowSavedDrafts }; } };
  }
  if (url === "/api/device-profiles") return { ok: true, status: 200, clone() { return this; }, async json() { return { ok: true, profiles: [{ modelId: "M1", lifecycleStatus: "published", protocolTypes: ["mqtt"] }] }; } };
  if (url === "/api/protocol-catalog") return { ok: true, status: 200, clone() { return this; }, async json() { return { ok: true, catalog: { protocolTypes: [] }, builtins: [] }; } };
  if (url === "/api/builtin-case-overrides") return { ok: true, status: 200, clone() { return this; }, async json() { return { ok: true, drafts: [] }; } };
  if (url === "/api/custom-cases/load") return { ok: true, status: 200, clone() { return this; }, async json() { return { ok: true, catalog: { cases: [] } }; } };
  if (url === "/api/presets" || url.startsWith("/api/presets?")) return { ok: true, status: 200, clone() { return this; }, async json() { return { ok: true, cases: [], presets: {} }; } };
  return { ok: true, status: 200, clone() { return this; }, async json() { return { ok: true, drafts: flowSavedDrafts, revision: flowRevision }; } };
};
const flowDialog = new Element("dialog"); const flowScroll = new Element("div"); flowScroll.className = "case-dialog-scroll"; flowDialog.append(flowScroll);
const flowContext = { transport: "mqtt", modelId: "M1", builtinCase: { id: flowCaseId, title: "配置修改", requiredCapabilities: [] } };
Object.assign(byId("builtinCaseForm").dataset, { caseId: flowCaseId, modelId: "M1", transport: "mqtt" });
const flowEditor = mountProtocolLinkEditor(flowDialog, { title: "配置修改", context: flowContext });
await flowEditor.state.loadPromise;
assert.equal(flowEditor.state.steps.length, 2, "all caseFlow descriptors populate the builtin workflow");
assert.equal(byId("builtinCaseSave").disabled, false, "a loaded multi-step builtin flow can be saved after its main operation matches");
assert.equal(flowEditor.state.steps[0].phase, "main");
assert.equal(flowEditor.state.steps[0].role, "readback");
assert.deepEqual(flowEditor.state.steps[0].protocolLink.protocolSnapshot.request, { cmd: "read", original: true },
  "caseFlow values do not replace the matched operation snapshot");
assert.deepEqual(flowEditor.state.steps[0].request, { cmd: "before", value: 1 }, "descriptor request supplies editable flow parameters");
flowEditor.querySelectorAll("[data-link-step-request]")[0].value = JSON.stringify({ cmd: "user-edited", value: 7 });
flowEditor.querySelectorAll("[data-link-step-expected]")[0].value = JSON.stringify({ code: "000000", value: 7 });
flowEditor.querySelectorAll("[data-link-step-request]")[1].value = JSON.stringify({ cmd: "second-unsaved", value: 8 });
flowEditor.querySelectorAll("[data-link-step-expected]")[1].value = JSON.stringify({ code: "000000", value: 8 });
flowEditor.querySelectorAll("[data-link-step-phase]")[0].value = "cleanup";
const readOperationSelector = flowEditor.querySelector("[data-link-steps]").querySelectorAll("[data-searchable-select]")[0];
await chooseSearchOption(readOperationSelector, JSON.stringify([flowFeature.id, "flow.extra"]), "extra");
assert.equal(document.activeElement, flowEditor.querySelector("[data-link-steps]").children[0].querySelector("[data-search-select-toggle]"),
  "redrawing a step after selection restores focus to its new searchable control");
assert.equal(flowEditor.state.steps[0].protocolLink.operationId, "flow.extra", "step selector replaces the protocol reference");
assert.equal(flowEditor.state.steps[0].label, "协议操作 extra", "an explicit operation switch updates the step label");
assert.deepEqual(flowEditor.state.steps[0].request, { cmd: "extra", original: true }, "selection replaces sent JSON with the protocol original");
assert.deepEqual(flowEditor.state.steps[0].expectedResponse, { code: "000000", result: "extra" }, "selection replaces expected JSON with the protocol original");
assert.equal(flowEditor.state.steps[0].phase, "cleanup", "operation selection preserves the chosen phase");
assert.deepEqual(flowEditor.state.steps[1].request, { cmd: "second-unsaved", value: 8 }, "switching one operation captures other unsaved step edits");
const flowAddPickers = flowEditor.querySelector("[data-link-add-details]").querySelectorAll("[data-searchable-select]");
await chooseSearchOption(flowAddPickers[0], flowFeature.id, "配置");
await chooseSearchOption(flowAddPickers[1], "flow.extra", "extra");
await flowEditor.querySelector("[data-link-add-step]").fire("click");
assert.equal(flowEditor.state.steps.length, 3, "users can append a third explicitly selected operation");
await flowEditor.querySelector("[data-link-save]").fire("click");
const firstFlowDraft = flowSavedDrafts[0];
assert.ok(firstFlowDraft, "builtin workflow save persists a draft");
assert.equal(firstFlowDraft.sourceCaseId, flowCaseId, "saved builtin workflow records the stable source case id");
assert.equal(firstFlowDraft.workflowSteps.length, 3);
assert.deepEqual(firstFlowDraft.workflowSteps[0].request, { cmd: "extra", original: true }, "selected operation keeps its original request on save");
assert.equal(firstFlowDraft.workflowSteps[0].phase, "cleanup", "selected cleanup phase persists on save");
assert.equal(firstFlowDraft.workflowSteps[0].role, undefined, "changing to cleanup clears the old readback role");
assert.deepEqual(firstFlowDraft.workflowSteps[0].protocolLink.protocolSnapshot.request, { cmd: "extra", original: true });
const firstFlowDraftId = firstFlowDraft.caseId;
const reopenedFlowDialog = new Element("dialog"); const reopenedFlowScroll = new Element("div"); reopenedFlowScroll.className = "case-dialog-scroll"; reopenedFlowDialog.append(reopenedFlowScroll);
const reopenedFlowEditor = mountProtocolLinkEditor(reopenedFlowDialog, { title: "配置修改", context: flowContext });
await reopenedFlowEditor.state.loadPromise;
assert.equal(reopenedFlowEditor.state.steps.length, 3, "reopening builtin loads all saved steps instead of the caseFlow template");
assert.equal(byId("builtinCaseSave").disabled, false, "a reopened builtin override retains an enabled save button");
assert.deepEqual(JSON.parse(reopenedFlowEditor.querySelectorAll("[data-link-step-request]")[0].value), { cmd: "extra", original: true });
assert.deepEqual(reopenedFlowEditor.state.steps[0].protocolLink.protocolSnapshot.request, { cmd: "extra", original: true });
await reopenedFlowEditor.querySelector("[data-link-save]").fire("click");
assert.equal(flowSavedDrafts.length, 1, "saving reopened builtin updates its sourceCaseId draft rather than creating a duplicate");
assert.equal(flowSavedDrafts[0].caseId, firstFlowDraftId);

// Exercise the real list entry point with a saved override, not only the mount helper.
await byId("caseManagementRefresh").fire("click");
const listDialog = byId("builtinCaseDialog");
const listScroll = new Element("div"); listScroll.className = "case-dialog-scroll"; listDialog.append(listScroll);
listScroll.scrollTop = 500;
await assert.doesNotReject(() => openEditor({ kind: "builtin", id: flowCaseId, title: "配置修改", category: "配置修改", raw: {} }));
const listEditor = listDialog.querySelector("[data-case-protocol-link-editor]");
await listEditor.state.loadPromise;
assert.equal(listDialog.open, true, "reopening the original builtin row shows its dialog");
assert.equal(listScroll.scrollTop, 0, "reopening begins at the first step");
assert.equal(listEditor.state.draft.caseId, firstFlowDraftId);
assert.equal(listEditor.state.steps.length, 3, "the list entry point retains all saved steps");
assert.deepEqual(JSON.parse(listEditor.querySelectorAll("[data-link-step-request]")[0].value), { cmd: "extra", original: true });
assert.equal(byId("builtinCaseSave").disabled, false);

byId("builtinCaseStatus").textContent = "旧审核提示";
byId("builtinCaseStatus").hidden = false;
listEditor.querySelector("[data-link-simulate]").hidden = false;
await byId("builtinCaseForm").fire("submit", { preventDefault() {} });
assert.equal(byId("builtinCaseStatus").hidden, true, "save clears the stale builtin review message");
assert.equal(listEditor.querySelector("[data-link-simulate]").hidden, true, "saving parameters requires review again before simulation");
assert.equal(flowSavedDrafts.length, 1);

const pendingFlowDialog = new Element("dialog"); const pendingFlowScroll = new Element("div"); pendingFlowScroll.className = "case-dialog-scroll"; pendingFlowDialog.append(pendingFlowScroll);
const pendingFlowEditor = mountProtocolLinkEditor(pendingFlowDialog, { context: { ...flowContext,
  builtinCase: { ...flowContext.builtinCase, id: "builtin.pending" } } });
await pendingFlowEditor.state.loadPromise;
assert.equal(pendingFlowEditor.state.steps.length, 2, "available known steps remain visible when a descriptor cannot be matched");
assert.equal(pendingFlowEditor.state.hasUnlinkedSteps, true, "unmatched template operations block saving as complete");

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

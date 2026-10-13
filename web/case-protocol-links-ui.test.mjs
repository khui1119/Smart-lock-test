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
const buttons = editor.children.filter((node) => node.tagName === "button");
await buttons.find((button) => button.textContent === "加入步骤").fire("click");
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

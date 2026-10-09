import assert from "node:assert/strict";
import { buildProfileDraft } from "./device-profile-domain.mjs";

assert.deepEqual(buildProfileDraft({ modelId: "N", protocolTypes: ["mqtt", "custom"] }).protocolTypes, ["mqtt", "custom"]);

class Element {
  constructor(tag = "div") {
    this.tagName = tag.toUpperCase(); this.children = []; this.options = []; this.listeners = {}; this.attributes = {};
    this.dataset = {}; this.value = ""; this.textContent = ""; this.hidden = false; this.disabled = false;
    this.classList = { add() {}, remove() {}, contains: () => false, toggle() {} };
  }
  set innerHTML(_value) { this.children = []; this.options = []; }
  get innerHTML() { return ""; }
  append(...items) { this.children.push(...items); }
  appendChild(item) { this.children.push(item); if (item.tagName === "OPTION") this.options.push(item); return item; }
  add(item) { this.appendChild(item); }
  replaceChildren(...items) { this.children = items; this.options = items.filter((item) => item.tagName === "OPTION"); }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  setAttribute(name, value) { this.attributes[name] = value; }
  removeAttribute(name) { delete this.attributes[name]; }
  querySelectorAll(selector) {
    if (selector === "input:checked") return this.children.flatMap((label) => label.children || []).filter((child) => child.tagName === "INPUT" && child.checked);
    return [];
  }
  closest() { return null; }
  showModal() { this.open = true; }
  close() { this.open = false; }
  focus() {}
  scrollIntoView() {}
}
const nodes = new Map();
const tabs = ["protocols", "features"].map((tab) => { const item = new Element("button"); item.dataset.modelProtocolTab = tab; return item; });
const document = {
  body: new Element("body"),
  getElementById(id) { if (!nodes.has(id)) nodes.set(id, new Element()); return nodes.get(id); },
  querySelectorAll(selector) { return selector === "[data-model-protocol-tab]" ? tabs : []; },
  createElement(tag) { return new Element(tag); },
};
const listeners = new Map();
const window = {
  addEventListener(name, callback) { const list = listeners.get(name) || []; list.push(callback); listeners.set(name, list); },
  dispatchEvent(event) { for (const callback of listeners.get(event.type) || []) callback(event); return true; },
  DEVICE_TEST_SET_WORKSPACE() {},
};
class CustomEvent { constructor(type, init = {}) { this.type = type; this.detail = init.detail; } }
globalThis.document = document; globalThis.window = window; globalThis.CustomEvent = CustomEvent;
globalThis.HTMLSelectElement = Element; globalThis.Option = class extends Element { constructor(text, value) { super("option"); this.textContent = text; this.value = value; } };

const catalogPayload = {
  revision: 1, drafts: [
    { draftId: "a-draft", targetModelId: "001", sourceReference: "a.md", fields: { transport: "mqtt", displayName: "A draft" } },
    { draftId: "a-other", targetModelId: "001", fields: { transport: "mqtt", displayName: "A other" } },
    { draftId: "a-legacy", targetModelId: "001", fields: { transport: "legacy-x", displayName: "Legacy type" } },
    { draftId: "b-draft", targetModelId: "K004", fields: { transport: "mqtt", displayName: "B draft" } },
    { draftId: "unassigned", fields: { transport: "mqtt", displayName: "Shared draft" } },
  ], published: [], bindings: [], protocolTypes: [{ id: "mqtt", displayName: "MQTT" }, { id: "ble", displayName: "BLE" }],
  builtins: [{ protocolId: "builtin-id", transport: "mqtt", displayName: "Built-in MQTT" }],
};
const manyCapabilities = Object.fromEntries(Array.from({ length: 21 }, (_, index) => [`feature-${index}`, index % 2 ? "unknown" : "supported"]));
const profilePayload = { profiles: [
  { modelId: "001", displayName: "Alpha", lifecycleStatus: "published", profileVersion: "1", capabilities: manyCapabilities },
  { modelId: "K004", displayName: "Beta", lifecycleStatus: "published", profileVersion: "1", capabilities: { lock: "unknown" } },
], templates: [
  { modelId: "MqttBase", displayName: "MQTT base", lifecycleStatus: "published", profileVersion: "1", protocolTypes: ["mqtt"], capabilities: { lock: "supported" } },
  { modelId: "BleBase", displayName: "BLE base", lifecycleStatus: "published", profileVersion: "1", protocolTypes: ["ble"], capabilities: { lock: "supported" } },
  { modelId: "BothBase", displayName: "Both base", lifecycleStatus: "published", profileVersion: "1", protocolTypes: ["mqtt", "ble"], capabilities: { lock: "supported" } },
], capabilityCatalog: { groups: [], capabilities: [
  ...Object.keys(manyCapabilities).map((id) => ({ id, label: id, scope: "shared" })), { id: "lock", label: "锁", scope: "shared" },
] } };
const counts = { profiles: 0, protocols: 0 };
globalThis.fetch = async (url) => {
  if (String(url).includes("device-profiles")) { counts.profiles += 1; return { ok: true, json: async () => profilePayload }; }
  if (String(url).includes("protocol-catalog")) { counts.protocols += 1; return { ok: true, json: async () => ({ revision: catalogPayload.revision, catalog: catalogPayload, builtins: catalogPayload.builtins }) }; }
  throw new Error(`Unexpected fetch ${url}`);
};

const { createDeviceProfileManager } = await import("./device-profile-manager.mjs");
const noop = () => {};
const manager = createDeviceProfileManager({ state: {}, appendResultRecord: noop, connectedBleDevice: noop, maskBroker: noop, renderCases: noop, setStatus: noop, updateAutomationModeUi: noop });
manager.bindActions();
await import("./protocol-manager.mjs");
await manager.load();
window.dispatchEvent(new CustomEvent("platform-workspace-change", { detail: { workspace: "model-protocol-management" } }));
await new Promise((resolve) => setTimeout(resolve, 0));
const managementRows = () => nodes.get("modelManagementList").children.flatMap((branch) => branch.children[1].children);
const managementRow = (name, transport) => managementRows().find((row) => row.textContent === name && (!transport || row.dataset.transport === transport));
assert.equal(managementRows().length, 5);
assert.ok(nodes.get("modelManagementList").children.every((branch) => branch.className === "case-tree-branch"));
assert.ok(managementRows().every((row) => row.className === "case-model-button" && row.textContent && /ID /.test(row.attributes["aria-label"])));
const mqttBranch = nodes.get("modelManagementList").children.find((branch) => branch.children[0].textContent === "MQTT");
mqttBranch.children[0].listeners.click();
assert.equal(mqttBranch.children[0].attributes["aria-expanded"], "false");
assert.equal(mqttBranch.children[1].hidden, true);
assert.equal(mqttBranch.children[0].attributes["aria-pressed"], "true");
await manager.load();
const rerenderedMqttBranch = nodes.get("modelManagementList").children.find((branch) => branch.children[0].textContent === "MQTT");
assert.equal(rerenderedMqttBranch.children[0].attributes["aria-expanded"], "false", "collapse state survives rerender");
rerenderedMqttBranch.children[0].listeners.click();
assert.equal(nodes.get("modelProtocolHeading").textContent, "Alpha");
assert.ok(nodes.get("deviceProfileTemplate").options.some((option) => option.value === "MqttBase"), "published model bases are offered before protocol types are selected");
const protocolTypeInputs = nodes.get("deviceProfileProtocolTypes").children.map((label) => label.children[0]);
protocolTypeInputs.find((input) => input.value === "mqtt").checked = true;
nodes.get("deviceProfileProtocolTypes").listeners.change();
assert.deepEqual(nodes.get("deviceProfileTemplate").options.map((option) => option.value).filter(Boolean).sort(), ["BothBase", "MqttBase"]);
protocolTypeInputs.find((input) => input.value === "ble").checked = true;
nodes.get("deviceProfileProtocolTypes").listeners.change();
assert.deepEqual(nodes.get("deviceProfileTemplate").options.map((option) => option.value).filter(Boolean).sort(), ["BothBase"]);
await new Promise((resolve) => setTimeout(resolve, 0));
const rowTitle = (row) => row.children[0].children[0].textContent;
assert.ok(nodes.get("protocolCatalogList").children.some((row) => rowTitle(row) === "A draft"));
assert.equal(nodes.get("protocolNameFilterLabel").hidden, false);
nodes.get("protocolTypeFilter").value = "legacy-x";
nodes.get("protocolTypeFilter").listeners.change({ target: nodes.get("protocolTypeFilter") });
assert.equal(rowTitle(nodes.get("protocolCatalogList").children[0]), "Legacy type");
assert.equal(nodes.get("protocolNameFilterLabel").hidden, true);
assert.ok(nodes.get("protocolTypeFilter").options.some((option) => option.value === "legacy-x"));
nodes.get("protocolTypeFilter").value = "mqtt";
nodes.get("protocolTypeFilter").listeners.change({ target: nodes.get("protocolTypeFilter") });
nodes.get("protocolNameFilter").value = "A draft";
nodes.get("protocolNameFilter").listeners.change({ target: nodes.get("protocolNameFilter") });
assert.equal(nodes.get("protocolCatalogList").children.length, 1);
assert.equal(rowTitle(nodes.get("protocolCatalogList").children[0]), "A draft");

tabs[1].listeners.click();
assert.equal(nodes.get("modelProtocolFeatureList").children.length, 20);
nodes.get("modelFeatureNext").listeners.click();
assert.equal(nodes.get("modelProtocolFeatureList").children.length, 1);
nodes.get("modelFeaturePageSize").value = "5";
nodes.get("modelFeaturePageSize").listeners.change({ target: nodes.get("modelFeaturePageSize") });
assert.equal(nodes.get("modelProtocolFeatureList").children.length, 5);
profilePayload.profiles[0].capabilities = Object.fromEntries(Object.entries(manyCapabilities).slice(0, 3));
profilePayload.capabilityCatalog.capabilities = profilePayload.capabilityCatalog.capabilities.slice(0, 3);
await manager.load();
assert.equal(nodes.get("modelFeaturePageNumber").textContent, "第 1 / 1 页");
assert.equal(nodes.get("modelProtocolFeatureList").children.length, 3);

managementRow("Beta").listeners.click();
assert.equal(nodes.get("modelProtocolHeading").textContent, "Beta");
assert.equal(rowTitle(nodes.get("protocolCatalogList").children[0]), "B draft");

const beforeProtocolRefresh = counts.protocols;
window.dispatchEvent(new CustomEvent("protocol-catalog-changed"));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.ok(counts.protocols > beforeProtocolRefresh, "protocol changes refresh the device-profile manager catalog");
const beforeProfileRefresh = counts.profiles;
window.dispatchEvent(new CustomEvent("profile-catalog-changed"));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.ok(counts.profiles > beforeProfileRefresh, "profile changes refresh the protocol manager model catalog");

// The shared catalog remains available outside the model branches.
nodes.get("modelProtocolShared").listeners.click();
assert.equal(nodes.get("protocolCatalogList").children.length, 1);
assert.equal(rowTitle(nodes.get("protocolCatalogList").children[0]), "Shared draft");

managementRow("Alpha", "mqtt").listeners.click();
const builtinRow = nodes.get("protocolCatalogList").children.find((row) => rowTitle(row) === "Built-in MQTT");
builtinRow.children[3].children[0].listeners.click();
assert.equal(nodes.get("protocolDetailDialog").open, true);
assert.match(nodes.get("protocolDetailBody").children[0].textContent, /现有内置兼容实现/);
nodes.get("protocolDetailX").listeners.click();
assert.equal(nodes.get("protocolDetailDialog").open, false);

catalogPayload.published = [
  { adapterId: "mqtt-a", transport: "mqtt", version: "1", metadata: { features: [{ id: "same", label: "MQTT feature" }] } },
  { adapterId: "ble-a", transport: "ble", version: "1", metadata: { features: [{ id: "same", label: "BLE feature" }] } },
];
catalogPayload.bindings = catalogPayload.published.map((item) => ({
  modelId: "001", reference: { adapterId: item.adapterId, transport: item.transport, version: item.version },
  supportedFeatures: { same: item.transport === "mqtt" ? "supported" : "unsupported" },
}));
await manager.load();
managementRow("Alpha", "mqtt").listeners.click();
const boundRows = nodes.get("modelProtocolBoundFeatures").children;
assert.equal(boundRows.length, 1);
assert.deepEqual(boundRows.map((row) => row.children.map((cell) => cell.textContent)), [["MQTT feature", "协议功能 · MQTT", "支持"]]);
managementRow("Alpha", "ble").listeners.click();
assert.deepEqual(nodes.get("modelProtocolBoundFeatures").children.map((row) => row.children.map((cell) => cell.textContent)), [["BLE feature", "协议功能 · BLE", "不支持"]]);
console.log("Device-profile and protocol manager selection and catalog synchronization checks passed");

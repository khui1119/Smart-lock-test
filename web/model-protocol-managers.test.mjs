import assert from "node:assert/strict";
import { buildProfileDraft } from "./device-profile-domain.mjs";
import { modelProtocolFeatureRows, modelProtocolDraftRows } from "./model-protocol-domain.mjs";

assert.deepEqual(buildProfileDraft({ modelId: "N", protocolTypes: ["mqtt", "custom"] }).protocolTypes, ["mqtt", "custom"]);

const builtins = [
  { protocolId: "legacy-mqtt", transport: "mqtt", displayName: "legacy mqtt", status: "builtin" },
  { protocolId: "legacy-ble", transport: "ble", displayName: "legacy ble", status: "builtin" },
];
const capabilityDefinitions = [
  { id: "shared", label: "Shared capability", scope: "shared" },
  { id: "mqtt-only", label: "MQTT capability", scope: "mqtt" },
  { id: "ble-only", label: "BLE capability", scope: "ble" },
];
const firstModel = { modelId: "001", lifecycleStatus: "published", protocolTypes: ["mqtt", "ble"], capabilities: {
  shared: "supported", "mqtt-only": "unknown", "ble-only": "unsupported", "unmapped-capability": "supported",
} };
assert.deepEqual(modelProtocolFeatureRows(firstModel, "mqtt", { catalog: { bindings: [] }, builtins }, capabilityDefinitions)
  .map(({ id, source, status }) => [id, source, status]), [
  ["shared", "内置协议功能", "supported"], ["mqtt-only", "内置协议功能", "unknown"],
  ["unmapped-capability", "内置协议功能", "unknown"],
]);
const anotherModel = { ...firstModel, modelId: "002", capabilities: { shared: "unknown" } };
assert.deepEqual(modelProtocolFeatureRows(anotherModel, "mqtt", { catalog: { bindings: [] }, builtins }, capabilityDefinitions)
  .map(({ id, status }) => [id, status]), [["shared", "unknown"]], "builtin support status is model-specific");
const publishedCatalog = {
  bindings: [{ modelId: "001", reference: { adapterId: "new-mqtt", transport: "mqtt", version: "2" }, supportedFeatures: { old: "unsupported", pending: "unknown", yes: "supported" } }],
  published: [{ adapterId: "new-mqtt", transport: "mqtt", version: "2", metadata: { features: [
    { id: "old", label: "Deprecated" }, { id: "pending", label: "Pending" }, { id: "yes", label: "Supported" },
  ] } }],
};
assert.deepEqual(modelProtocolFeatureRows(firstModel, "mqtt", { catalog: publishedCatalog, builtins }, capabilityDefinitions)
  .map(({ id, source, status }) => [id, source, status]), [
  ["pending", "new-mqtt", "unknown"], ["yes", "new-mqtt", "supported"],
], "an explicit published binding replaces legacy capability rows and hides unsupported features");
assert.deepEqual(modelProtocolFeatureRows(firstModel, "ble", { catalog: publishedCatalog, builtins }, capabilityDefinitions)
  .map(({ id, status }) => [id, status]), [["shared", "supported"], ["unmapped-capability", "unknown"]], "changing transport selects the other applicable feature scope");
const draftRows = modelProtocolDraftRows("001", "mqtt", [
  { draftId: "with-features", targetModelId: "001", sourceReference: "draft.md", fields: { transport: "mqtt", displayName: "Draft", features: [{ id: "draft-feature", label: "Draft feature" }] } },
  { draftId: "empty", targetModelId: "001", sourceReference: "empty.md", fields: { transport: "mqtt" } },
  { draftId: "wrong-model", targetModelId: "002", sourceReference: "other.md", fields: { transport: "mqtt", features: [{ id: "hide" }] } },
]);
assert.deepEqual(draftRows.map(({ draftId, id, label }) => [draftId, id, label]), [
  ["with-features", "Draft", "Draft"], ["empty", "empty.md", "未命名协议草稿"],
]);

class Element {
  constructor(tag = "div") {
    this.tagName = tag.toUpperCase(); this.children = []; this.options = []; this.listeners = {}; this.attributes = {};
    this.dataset = {}; this.value = ""; this.textContent = ""; this.hidden = false; this.disabled = false;
    this.classList = { add() {}, remove() {}, contains: () => false, toggle() {} };
  }
  set innerHTML(_value) { this.children = []; this.options = []; }
  get innerHTML() { return ""; }
  append(...items) { this.children.push(...items); this.options.push(...items.filter((item) => item.tagName === "OPTION")); }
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
const document = {
  body: new Element("body"),
  getElementById(id) { if (!nodes.has(id)) nodes.set(id, new Element()); return nodes.get(id); },
  querySelectorAll() { return []; },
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
let featureDraftWrites = 0;
let lastFeatureSave = null;
let featureDefinitionFixture = null;
globalThis.fetch = async (url, options = {}) => {
  if (String(url).includes("device-profiles")) { counts.profiles += 1; return { ok: true, json: async () => profilePayload }; }
  if (String(url).includes("feature-definition")) {
    const body = JSON.parse(options.body);
    const pending = catalogPayload.drafts.find((draft) => draft.fields?.featureEditIds?.includes(body.featureId)
      && draft.fields.featureEditBase?.transport === body.transport);
    const definition = featureDefinitionFixture || pending?.fields.featureDefinitions[body.featureId] || (body.transport === "mqtt"
      ? { requestTopic: "cmd/{uuid}", responseTopic: "reply", requestParameters: [{ name: "explicit-feature-param" }], responseParameters: [], resultCodes: [], supportStatus: "supported" }
      : { bleRequest: { operations: [{ caseId: "read-status", command: 1, dataHex: "0100" }] },
        bleResponse: { operations: [{ caseId: "read-status", expected: { responseCommand: 1, expectedStatus: "0x03", expectedDataHex: "AABB" } }] },
        resultCodes: {}, supportStatus: "supported" });
    return { ok: true, json: async () => ({ ok: true, revision: catalogPayload.revision, isPending: Boolean(pending), sourceLabel: "当前已发布协议定义", definition }) };
  }
  if (String(url).includes("save-feature-draft")) {
    featureDraftWrites += 1;
    const body = JSON.parse(options.body);
    lastFeatureSave = body;
    assert.equal(body.revision, catalogPayload.revision, "save uses the definition load revision");
    const base = { kind: body.source.kind, modelId: body.modelId, transport: body.transport,
      adapterId: body.source.adapterId, version: body.source.version };
    const existing = catalogPayload.drafts.find((draft) => draft.fields?.featureEditBase
      && Object.keys(base).every((key) => draft.fields.featureEditBase[key] === base[key]));
    if (existing) {
      existing.fields.featureEditIds = [...new Set([...(existing.fields.featureEditIds || []), body.featureId])];
      existing.fields.featureDefinitions[body.featureId] = body.definition;
    } else catalogPayload.drafts.push({ draftId: "feature-edit-draft", targetModelId: body.modelId,
      sourceReference: "feature-edit:test", fields: { transport: body.transport, featureEditBase: base,
        featureEditIds: [body.featureId], featureDefinitions: { [body.featureId]: body.definition } } });
    catalogPayload.revision += 1;
    return { ok: true, json: async () => ({ revision: catalogPayload.revision, catalog: catalogPayload, builtins: catalogPayload.builtins }) };
  }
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

assert.equal(nodes.get("modelProtocolFeatureList").children.length, 20);
nodes.get("modelProtocolFeatureNext").listeners.click();
assert.equal(nodes.get("modelProtocolFeatureList").children.length, 1);
nodes.get("modelProtocolFeaturePageSize").value = "5";
nodes.get("modelProtocolFeaturePageSize").listeners.change({ target: nodes.get("modelProtocolFeaturePageSize") });
assert.equal(nodes.get("modelProtocolFeatureList").children.length, 5);
profilePayload.profiles[0].capabilities = Object.fromEntries(Object.entries(manyCapabilities).slice(0, 3));
profilePayload.capabilityCatalog.capabilities = profilePayload.capabilityCatalog.capabilities.slice(0, 3);
await manager.load();
assert.equal(nodes.get("modelProtocolFeaturePageNumber").textContent, "第 1 / 1 页");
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

catalogPayload.published = [
  { adapterId: "mqtt-a", transport: "mqtt", version: "1", metadata: {
    features: [{ id: "same", label: "MQTT feature" }],
    featureDefinitions: { same: { supportStatus: "unsupported", requestParameters: [{ name: "explicit-feature-param" }] } },
  } },
  { adapterId: "ble-a", transport: "ble", version: "1", metadata: { features: [{ id: "same", label: "BLE feature" }] } },
];
catalogPayload.bindings = catalogPayload.published.map((item) => ({
  modelId: "001", reference: { adapterId: item.adapterId, transport: item.transport, version: item.version },
  supportedFeatures: { same: "supported" },
}));
await manager.load();
managementRow("Alpha", "mqtt").listeners.click();
const boundRows = nodes.get("modelProtocolFeatureList").children;
assert.equal(boundRows.length, 1);
assert.deepEqual(boundRows.map((row) => row.children.map((cell) => cell.textContent)), [["MQTT feature", "mqtt-a · v1", "支持", ""]]);
const editButton = () => nodes.get("modelProtocolFeatureList").children[0].children[3].children[1];
editButton().listeners.click();
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(nodes.get("protocolFeatureEditDialog").open, true);
assert.equal(nodes.get("protocolFeatureSupportStatus").value, "supported", "support status is model-specific, not copied from shared metadata");
assert.match(nodes.get("protocolFeatureRequestParameters").value, /explicit-feature-param/, "explicit per-feature definition is read back");
nodes.get("protocolFeatureEditCancel").listeners.click();
assert.equal(nodes.get("protocolFeatureEditDialog").open, false);
assert.equal(featureDraftWrites, 0, "cancel does not persist a feature draft");
editButton().listeners.click();
await new Promise((resolve) => setTimeout(resolve, 0));
nodes.get("protocolFeatureRequestTopic").value = "device/{id}/request";
nodes.get("protocolFeatureRequestParameters").value = '{"cmd":"read"}';
nodes.get("protocolFeatureSupportStatus").value = "unsupported";
nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(featureDraftWrites, 1);
assert.equal(lastFeatureSave.definition.requestTopic, "device/{id}/request");
assert.deepEqual(Object.keys(lastFeatureSave.definition).sort(), ["requestParameters", "requestTopic", "responseParameters", "responseTopic", "resultCodes", "supportStatus"].sort());
assert.equal(nodes.get("protocolFeatureEditDialog").open, false);
assert.match(nodes.get("modelProtocolFeatureList").children[0].children[2].textContent, /^不支持 · 待审核修改$/);
editButton().listeners.click();
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(nodes.get("protocolFeatureRequestTopic").value, "device/{id}/request", "reopening reads the saved feature draft");
assert.equal(nodes.get("protocolFeatureRequestParameters").value, '{\n  "cmd": "read"\n}');
assert.equal(nodes.get("protocolFeatureSupportStatus").value, "unsupported");
nodes.get("protocolFeatureEditCancel").listeners.click();
managementRow("Alpha", "ble").listeners.click();
assert.equal(nodes.get("modelProtocolFeatureList").children.length, 1, "BLE is read from its own transport binding");
nodes.get("modelProtocolFeatureList").children[0].children[3].children[1].listeners.click();
await new Promise((resolve) => setTimeout(resolve, 0));
assert.match(nodes.get("protocolFeatureBleRequest").value, /command/);
assert.match(nodes.get("protocolFeatureEditStatus").textContent, /当前已发布协议定义/);
nodes.get("protocolFeatureBleRequest").value = '{"operations":[{"command":2}]}';
nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise((resolve) => setTimeout(resolve, 0));
assert.deepEqual(Object.keys(lastFeatureSave.definition).sort(), ["bleRequest", "bleResponse", "operationVariants", "resultCodes", "supportStatus"].sort());
assert.equal(lastFeatureSave.definition.bleRequest.operations[0].command, 1, "legacy wrapper is retained on save");
assert.deepEqual(lastFeatureSave.definition.operationVariants[0].expectedResponse,
  { commandHex: "0x01", statusHex: "0x03", dataHex: "AABB" }, "legacy reply expectations survive wrapper conversion");

featureDefinitionFixture = { bleRequest: { operations: [{ caseId: "legacy-tlv", label: "旧 TLV 操作", commandHex: "0X07", command: 7, dataHex: "",
  tlv: [{ tag: 2, tagHex: "0x02", value: 1 }] }] },
bleResponse: { operations: [{ caseId: "legacy-tlv", expected: { expectedStatus: "0x04", expectedTlvs: [{ tag: 2, value: 1 }] } }] },
resultCodes: {}, supportStatus: "supported" };
editButton().listeners.click();
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(nodes.get("protocolFeatureVariant").options[0].textContent, "旧 TLV 操作");
assert.deepEqual(JSON.parse(nodes.get("protocolFeatureBleRequest").value), { commandHex: "0x07", dataHex: "020101" }, "legacy TLV is rendered as exact bytes even when wrapper dataHex is empty");
assert.deepEqual(JSON.parse(nodes.get("protocolFeatureBleResponse").value), { statusHex: "0x04", tlvs: [{ tag: 2, value: 1 }] });
nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(lastFeatureSave.definition.operationVariants[0].request.dataHex, "020101");
featureDefinitionFixture = null;

const whitelistHex = "000000000000000000000080700020FD00000000000000000000000000000002000006${testPassword.period.hex}0454657374";
featureDefinitionFixture = { operationVariants: [
  { id: "whitelist.add", label: "添加白名单", request: { commandHex: "0x10", dataHex: whitelistHex, extraRequest: "keep" }, expectedResponse: { statusHex: "0x07", extraReply: "keep" } },
  { id: "whitelist.query", label: "查询白名单", request: { commandHex: "0x13", dataHex: "00000006313233343536", extraRequest: true }, expectedResponse: null },
], supportStatus: "supported" };
editButton().listeners.click();
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(nodes.get("protocolFeatureBleForm").hidden, false, "recognized whitelist layout opens readable controls");
assert.equal(nodes.get("bleWhitelistPeriod1Start").value, "08:00:00");
assert.equal(nodes.get("protocolFeatureBleRaw").open, false, "raw bytes are collapsed by default");
assert.equal(nodes.get("bleWhitelistPeriod2Fields").hidden, true, "disabled periods stay out of the basic form");
const beforeInvalidWhitelistSave = lastFeatureSave;
nodes.get("bleWhitelistCount").value = "";
await nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
assert.equal(lastFeatureSave, beforeInvalidWhitelistSave, "invalid numeric input cannot create a draft");
assert.match(nodes.get("protocolFeatureEditStatus").textContent, /数值不能为空/);
nodes.get("bleWhitelistCount").value = "0";
nodes.get("bleWhitelistPeriod1Start").value = "09:15:00";
nodes.get("bleWhitelistPeriod1Start").listeners.change();
nodes.get("protocolFeatureVariant").value = "1";
nodes.get("protocolFeatureVariant").listeners.change({ target: nodes.get("protocolFeatureVariant") });
assert.equal(nodes.get("protocolFeatureBleForm").hidden, false, "credential query has a readable form");
nodes.get("protocolFeatureVariant").value = "0";
nodes.get("protocolFeatureVariant").listeners.change({ target: nodes.get("protocolFeatureVariant") });
assert.equal(nodes.get("bleWhitelistPeriod1Start").value, "09:15:00", "structured edit survives switching operations");
nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise((resolve) => setTimeout(resolve, 0));
assert.deepEqual(lastFeatureSave.definition.operationVariants[0].expectedResponse, { statusHex: "0x07", extraReply: "keep" }, "structured editing preserves non-status reply properties");
assert.equal(lastFeatureSave.definition.operationVariants[0].request.extraRequest, "keep", "structured editing preserves extra request properties");
assert.match(lastFeatureSave.definition.operationVariants[0].request.dataHex, /14820020FD00/);
editButton().listeners.click();
await new Promise((resolve) => setTimeout(resolve, 0));
nodes.get("protocolFeatureBleRequest").value = "{broken";
const beforeBrokenWhitelistSave = lastFeatureSave;
await nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
assert.equal(lastFeatureSave, beforeBrokenWhitelistSave, "invalid raw JSON is not overwritten or saved by the form");
assert.equal(nodes.get("protocolFeatureBleRequest").value, "{broken");
nodes.get("protocolFeatureBleRequest").value = '{"commandHex":"0x10","dataHex":"unknown","manual":true}';
await nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
assert.equal(lastFeatureSave.definition.operationVariants[0].request.manual, true, "manual raw edits are preserved");
featureDefinitionFixture = null;

featureDefinitionFixture = { bleRequest: { original: true }, bleResponse: { original: true }, resultCodes: { old: "kept" }, supportStatus: "unknown" };
editButton().listeners.click();
await new Promise((resolve) => setTimeout(resolve, 0));
nodes.get("protocolFeatureBleRequest").value = '{"request":"edited"}';
nodes.get("protocolFeatureBleResponse").value = '{"reply":"edited"}';
nodes.get("protocolFeatureResultCodes").value = '{"new":"edited"}';
nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise((resolve) => setTimeout(resolve, 0));
assert.deepEqual(lastFeatureSave.definition.bleRequest, { request: "edited" }, "legacy four-field BLE request edits are saved");
assert.deepEqual(lastFeatureSave.definition.bleResponse, { reply: "edited" }, "legacy four-field BLE reply edits are saved");
assert.deepEqual(lastFeatureSave.definition.resultCodes, { new: "edited" });
featureDefinitionFixture = null;

featureDefinitionFixture = { operationVariants: [], supportStatus: "unknown" };
editButton().listeners.click();
await new Promise((resolve) => setTimeout(resolve, 0));
nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise((resolve) => setTimeout(resolve, 0));
assert.deepEqual(lastFeatureSave.definition, { operationVariants: [
  { id: "pending-operation", label: "待确认操作", request: null, expectedResponse: null, pendingFields: ["request", "expectedResponse"] },
], supportStatus: "unknown" }, "unmapped feature saves a valid pending operation instead of an invalid empty array");
editButton().listeners.click();
await new Promise((resolve) => setTimeout(resolve, 0));
nodes.get("protocolFeatureBleRequest").value = '{"commandHex":"0x07","dataHex":"020100"}';
nodes.get("protocolFeatureBleResponse").value = '{"statusHex":"0x00"}';
await nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
assert.deepEqual(lastFeatureSave.definition.operationVariants[0].request, { commandHex: "0x07", dataHex: "020100" }, "user-entered values on an unmapped function are saved");
assert.deepEqual(lastFeatureSave.definition.operationVariants[0].expectedResponse, { statusHex: "0x00" });
featureDefinitionFixture = null;

featureDefinitionFixture = { requestTopic: "cmd/{uuid}", responseTopic: "reply", operationVariants: [
  { id: "sound.on", label: "开启锁声音", requestTopic: "cmd/{uuid}", responseTopic: "reply",
    request: { cmd: "setConfig", data: { doorInfo: { sound: 1 } } }, expectedResponse: { code: "000000" } },
  { id: "sound.off", label: "关闭锁声音", requestTopic: "cmd/{uuid}", responseTopic: "reply",
    request: { cmd: "setConfig", data: { doorInfo: { sound: 0 } } }, expectedResponse: { code: "000000" } },
], supportStatus: "supported" };
managementRow("Alpha", "mqtt").listeners.click();
editButton().listeners.click();
await new Promise((resolve) => setTimeout(resolve, 0));
assert.deepEqual(nodes.get("protocolFeatureVariant").options.map(({ textContent }) => textContent), ["开启锁声音", "关闭锁声音"]);
nodes.get("protocolFeatureVariant").value = "1";
nodes.get("protocolFeatureVariant").listeners.change({ target: nodes.get("protocolFeatureVariant") });
nodes.get("protocolFeatureRequestParameters").value = '{"cmd":"setConfig","data":{"doorInfo":{"sound":0,"localEdit":true}}}';
nodes.get("protocolFeatureVariant").value = "0";
nodes.get("protocolFeatureVariant").listeners.change({ target: nodes.get("protocolFeatureVariant") });
assert.deepEqual(JSON.parse(nodes.get("protocolFeatureRequestParameters").value), { cmd: "setConfig", data: { doorInfo: { sound: 1 } } });
nodes.get("protocolFeatureVariant").value = "1";
nodes.get("protocolFeatureVariant").listeners.change({ target: nodes.get("protocolFeatureVariant") });
assert.equal(JSON.parse(nodes.get("protocolFeatureRequestParameters").value).data.doorInfo.localEdit, true, "variant edits survive selector changes");
nodes.get("protocolFeatureVariant").value = "0";
nodes.get("protocolFeatureVariant").listeners.change({ target: nodes.get("protocolFeatureVariant") });
nodes.get("protocolFeatureRequestParameters").value = "{invalid JSON";
nodes.get("protocolFeatureVariant").value = "1";
nodes.get("protocolFeatureVariant").listeners.change({ target: nodes.get("protocolFeatureVariant") });
assert.equal(nodes.get("protocolFeatureVariant").value, "0", "invalid JSON blocks variant switch");
assert.equal(nodes.get("protocolFeatureRequestParameters").value, "{invalid JSON", "invalid JSON remains available for correction");
assert.match(nodes.get("protocolFeatureEditStatus").textContent, /JSON 格式错误/);
nodes.get("protocolFeatureRequestParameters").value = '{"cmd":"setConfig","data":{"doorInfo":{"sound":1}}}';
nodes.get("protocolFeatureVariant").value = "1";
nodes.get("protocolFeatureVariant").listeners.change({ target: nodes.get("protocolFeatureVariant") });
assert.equal(JSON.parse(nodes.get("protocolFeatureRequestParameters").value).data.doorInfo.localEdit, true);
nodes.get("protocolFeatureResponseParameters").value = "null";
nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(lastFeatureSave.definition.operationVariants[1].request.data.doorInfo.localEdit, true);
assert.equal(lastFeatureSave.definition.operationVariants[1].expectedResponse, null, "JSON null is accepted consistently for expected replies");
assert.equal(lastFeatureSave.definition.operationVariants[0].label, "开启锁声音");
featureDefinitionFixture = null;

// A delayed save must not close or overwrite another feature opened meanwhile.
const normalFetch = globalThis.fetch;
for (const fails of [false, true]) {
  let releaseSave;
  const saveGate = new Promise((resolve) => { releaseSave = resolve; });
  globalThis.fetch = async (url, options) => {
    if (String(url).includes("save-feature-draft")) {
      await saveGate;
      if (fails) throw new Error("delayed save failed");
    }
    return normalFetch(url, options);
  };
  managementRow("Alpha", "mqtt").listeners.click();
  editButton().listeners.click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  const saving = nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
  nodes.get("protocolFeatureEditCancel").listeners.click();
  managementRow("Alpha", "ble").listeners.click();
  editButton().listeners.click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  const newStatus = nodes.get("protocolFeatureEditStatus").textContent;
  releaseSave();
  await saving;
  assert.equal(nodes.get("protocolFeatureEditDialog").open, true);
  assert.equal(nodes.get("protocolFeatureEditStatus").textContent, newStatus);
  assert.equal(nodes.get("protocolFeatureEditSave").disabled, false);
  nodes.get("protocolFeatureEditCancel").listeners.click();
}
globalThis.fetch = normalFetch;
const oldBleDraft = catalogPayload.drafts.find((draft) => draft.fields?.featureEditBase?.transport === "ble");
oldBleDraft.fields.featureDefinitions.same = { requestTopic: "", responseTopic: "",
  requestParameters: { oldCommand: 7, nested: [1, 2] }, responseParameters: { oldStatus: 0 },
  resultCodes: { "00": "成功" }, supportStatus: "unknown" };
editButton().listeners.click();
await new Promise((resolve) => setTimeout(resolve, 0));
assert.deepEqual(JSON.parse(nodes.get("protocolFeatureBleRequest").value), { oldCommand: 7, nested: [1, 2] });
await nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
assert.deepEqual(lastFeatureSave.definition.responseParameters, { oldStatus: 0 });
assert.equal(lastFeatureSave.definition.supportStatus, "unknown");
assert.deepEqual(lastFeatureSave.definition.requestParameters, { oldCommand: 7, nested: [1, 2] });

globalThis.fetch = async (url, options) => {
  if (String(url).includes("feature-definition")) throw new Error("offline read failed");
  return normalFetch(url, options);
};
editButton().listeners.click();
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(nodes.get("protocolFeatureEditSave").disabled, true);
assert.equal(nodes.get("protocolFeatureBleRequest").disabled, true);
assert.match(nodes.get("protocolFeatureEditStatus").textContent, /载入失败/);
const beforeFailedLoadSave = lastFeatureSave;
await nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
assert.equal(lastFeatureSave, beforeFailedLoadSave, "a failed read cannot overwrite a definition");
nodes.get("protocolFeatureEditCancel").listeners.click();
globalThis.fetch = normalFetch;
console.log("Device-profile and protocol manager selection and catalog synchronization checks passed");

import assert from "node:assert/strict";
import { buildProfileDraft } from "./device-profile-domain.mjs";
import { modelProtocolFeatureRows, sortModelProtocolFeatureRows, modelProtocolDraftRows, modelProtocolRows } from "./model-protocol-domain.mjs";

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
const releasedCatalog = { bindings: [{ modelId: "001", reference: { adapterId: "mqtt-r", transport: "mqtt", version: "3" }, supportedFeatures: { configRead: "supported" } }],
  published: [{ adapterId: "mqtt-r", transport: "mqtt", version: "3", metadata: { features: [{ id: "configRead", label: "旧名称" }] } }],
  featureSelections: [{ base: { kind: "published", modelId: "001", transport: "mqtt", adapterId: "mqtt-r", version: "3" }, featureId: "configRead", revisionId: "r1" }],
  featureReleases: [{ revisionId: "r1", featureId: "configRead", base: { modelId: "001" }, definition: { featureLabel: "活动名称", operationVariants: [{ id: "read", label: "查询状态" }] } }] };
assert.deepEqual(modelProtocolFeatureRows(firstModel, "mqtt", { catalog: releasedCatalog, builtins },
  [{ id: "configRead", scope: "mqtt", groupId: "configuration" }]).map(({ label, category, operationLabels }) => [label, category, operationLabels]),
[["活动名称", "配置查询", ["查询状态"]]], "feature lists display the active release label, category, and operation names");
assert.deepEqual(sortModelProtocolFeatureRows([
  { id: "other-a", category: "设备信息" }, { id: "permission", category: "权限" }, { id: "change", category: "配置修改" },
  { id: "query-a", category: "配置查询" }, { id: "query-b", category: "配置查询" }, { id: "other-b", category: "事件" },
]).map(({ id }) => id), ["query-a", "query-b", "change", "permission", "other-a", "other-b"], "protocol feature categories sort predictably with stable ordering within each category");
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
    const classes = new Set();
    this.classList = { add: value => classes.add(value), remove: value => classes.delete(value), contains: value => classes.has(value),
      toggle(value, force) { const active = force ?? !classes.has(value); if (active) classes.add(value); else classes.delete(value); return active; } };
  }
  set innerHTML(value) { this.html = value; this.children = []; this.options = []; }
  get innerHTML() { return this.html || ""; }
  append(...items) { this.children.push(...items); this.options.push(...items.filter((item) => item.tagName === "OPTION")); }
  appendChild(item) { this.children.push(item); if (item.tagName === "OPTION") this.options.push(item); return item; }
  add(item) { this.appendChild(item); }
  after(item) { this.nextSibling = item; }
  remove() { this.removed = true; }
  replaceChildren(...items) { this.children = items; this.options = items.filter((item) => item.tagName === "OPTION"); }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  setAttribute(name, value) { this.attributes[name] = value; }
  removeAttribute(name) { delete this.attributes[name]; }
  querySelectorAll(selector) {
    if (selector === "input:checked") return this.children.flatMap((label) => label.children || []).filter((child) => child.tagName === "INPUT" && child.checked);
    if (selector === "select, input") return this.children.flatMap((child) => [
      ...(["SELECT", "INPUT"].includes(child.tagName) ? [child] : []), ...child.querySelectorAll(selector),
    ]);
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
const featureListRows = () => nodes.get("modelProtocolFeatureList").children.flatMap(group => group.children[0].children[1].children);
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
let featureVersionsFixture = [];
let lastPreviewBody = null;
const featureActions = [];
globalThis.fetch = async (url, options = {}) => {
  if (String(url).startsWith('/api/management/')) {
    const u = new URL(url, 'http://localhost'), q = Object.fromEntries(u.searchParams), action = u.pathname.split('/').at(-1);
    const response = value => ({ok:true, status:200, json:async()=>structuredClone(value)});
    const pagination = items => {
      const pageSize=Number(q.pageSize || 20),pages=Math.max(1,Math.ceil(items.length/pageSize)),page=Math.min(Number(q.page || 1),pages);
      return {items:items.slice((page-1)*pageSize,page*pageSize),total:items.length,page,pages,pageSize};
    };
    if (['context','navigation','editor-context'].includes(action)) { counts.profiles++; counts.protocols++;
      return response({...profilePayload,revision:catalogPayload.revision,catalog:catalogPayload,builtins:catalogPayload.builtins,builtinChoices:catalogPayload.builtinChoices}); }
    if (action === 'profile') return response({profiles:profilePayload.profiles.filter(p=>p.modelId===q.modelId)});
    if (['recycle','recycle-state'].includes(action)) return response({revision:catalogPayload.revision,catalog:catalogPayload});
    if (action === 'features') {
      const profile=profilePayload.profiles.find(p=>p.modelId===q.modelId);
      let items=sortModelProtocolFeatureRows(modelProtocolFeatureRows(profile,q.transport,{catalog:catalogPayload,builtins:catalogPayload.builtins,capabilityCatalog:profilePayload.capabilityCatalog},profilePayload.capabilityCatalog.capabilities));
      items=items.map(row=>{const pending=catalogPayload.drafts.find(d=>d.targetModelId===q.modelId&&d.fields?.featureEditIds?.includes(row.id));return {...row,isPending:Boolean(pending),status:pending?.fields?.featureDefinitions?.[row.id]?.supportStatus||row.status};});
      if(q.q)items=items.filter(row=>`${row.label} ${row.id} ${row.category}`.toLowerCase().includes(q.q.toLowerCase()));
      return response(pagination(items));
    }
    if (action === 'protocols') {
      let items=modelProtocolRows({...catalogPayload,modelIds:profilePayload.profiles.map(p=>p.modelId)},catalogPayload.builtins,profilePayload.profiles.find(p=>p.modelId===q.modelId),q.shared==='true');
      const name=row=>row.item.fields?.displayName||row.item.metadata?.displayName||row.item.displayName||'';
      items=items.filter(row=>q.transport==='all'||!q.transport||(row.item.transport||row.item.fields?.transport)===q.transport);
      if(q.name&&q.name!=='all')items=items.filter(row=>name(row)===q.name);
      if(q.q)items=items.filter(row=>name(row).toLowerCase().includes(q.q.toLowerCase()));
      return response(pagination(items));
    }
    if(action==='protocol'){counts.protocols++;return response({revision:catalogPayload.revision,item:q.kind==='draft'?catalogPayload.drafts.find(d=>d.draftId===q.draftId):catalogPayload.published.find(p=>p.adapterId===q.adapterId&&p.version===q.version)});}
    throw Error(`Unexpected management route ${action}`);
  }

  if (String(url).includes("device-profiles")) { counts.profiles += 1; return { ok: true, clone() { return this; }, json: async () => profilePayload }; }
  if (String(url).includes("feature-definition")) {
    const body = JSON.parse(options.body);
    const pending = catalogPayload.drafts.find((draft) => draft.fields?.featureEditIds?.includes(body.featureId)
      && draft.fields.featureEditBase?.transport === body.transport);
    const definition = featureDefinitionFixture || pending?.fields.featureDefinitions[body.featureId] || (body.transport === "mqtt"
      ? { requestTopic: "cmd/{uuid}", responseTopic: "reply", requestParameters: [{ name: "explicit-feature-param" }], responseParameters: [], resultCodes: [], supportStatus: "supported" }
      : { bleRequest: { operations: [{ caseId: "read-status", command: 1, dataHex: "0100" }] },
        bleResponse: { operations: [{ caseId: "read-status", expected: { responseCommand: 1, expectedStatus: "0x03", expectedDataHex: "AABB" } }] },
        resultCodes: {}, supportStatus: "supported" });
    return { ok: true, clone() { return this; }, json: async () => ({ ok: true, revision: catalogPayload.revision, isPending: Boolean(pending), sourceLabel: "当前已发布协议定义", definition, originalDefinition: definition, draftId: pending?.draftId || "", featureVersions: featureVersionsFixture }) };
  }
  if (String(url).includes("preview-ble-frames")) {
    const body = JSON.parse(options.body);
    lastPreviewBody = body;
    return { ok: true, clone() { return this; }, json: async () => ({ ok: true, requestFrame: { hex: body.request ? "AA01" : "", pending: body.request ? [] : ["request"] }, responseFrame: { hex: "", pending: ["expectedResponse"] } }) };
  }
  if (["validate-feature", "confirm-feature", "publish-feature", "rollback-feature"].some((action) => String(url).endsWith(`/${action}`))) {
    const action = String(url).split("/").at(-1); const body = JSON.parse(options.body); featureActions.push({ action, body });
    if (action === "publish-feature") {
      catalogPayload.drafts = catalogPayload.drafts.filter((draft) => !draft.fields?.featureEditIds?.includes(body.featureId));
      catalogPayload.revision += 1;
      featureVersionsFixture = [{ revisionId: "previous-release", label: "旧版本" }];
    }
    return { ok: true, clone() { return this; }, json: async () => ({ ok: true, revision: catalogPayload.revision,
      ...(action === "validate-feature" ? { issues: [] } : {}), ...(action === "confirm-feature" ? { confirmationId: "confirmation-token" } : {}) }) };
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
    return { ok: true, clone() { return this; }, json: async () => ({ revision: catalogPayload.revision, catalog: catalogPayload, builtins: catalogPayload.builtins, draftId: "feature-edit-draft" }) };
  }
  if (String(url).includes("protocol-catalog")) { counts.protocols += 1; return { ok: true, clone() { return this; }, json: async () => ({ revision: catalogPayload.revision, catalog: catalogPayload, builtins: catalogPayload.builtins, builtinChoices: catalogPayload.builtinChoices }) }; }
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
manager.mqttProfileField.value = "001";
assert.equal(manager.evaluateCase({ requiredCapabilities: ["feature-1"], protocolCapabilities: { "feature-1": "supported" } }).sendAllowed, true,
  "the decorated feature status overrides a legacy unknown capability flag");
assert.deepEqual(["unsupported", "unknown"].map((status) => manager.evaluateCase({ requiredCapabilities: ["feature-1"], protocolCapabilities: { "feature-1": status } }).status), ["not-supported", "blocked"]);
assert.equal(manager.evaluateCase({ requiredCapabilities: ["feature-1", "unreviewed"], protocolCapabilities: { "feature-1": "supported" } }).sendAllowed, false,
  "publishing one supported feature never grants unrelated unknown capabilities");
assert.equal(manager.evaluateCase({ needsProtocolReview: true, protocolSupportStatus: "supported" }).sendAllowed, false,
  "required protocol review still blocks a feature marked supported");
const managementRows = () => nodes.get("modelManagementList").children.flatMap((branch) => branch.children[1].children);
const managementRow = (name, transport) => managementRows().find((row) => row.textContent === name && (!transport || row.dataset.transport === transport));
assert.equal(managementRows().length, 5);
assert.ok(nodes.get("modelManagementList").children.every((branch) => branch.className === "case-tree-branch"));
assert.ok(managementRows().every((row) => row.className === "case-model-button" && row.textContent && /ID /.test(row.attributes["aria-label"])));
const mqttBranch = nodes.get("modelManagementList").children.find((branch) => branch.children[0].textContent === "MQTT");
mqttBranch.children[0].listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(mqttBranch.children[0].attributes["aria-expanded"], "false");
assert.equal(mqttBranch.children[1].hidden, true);
assert.equal(mqttBranch.children[0].attributes["aria-pressed"], "true");
await manager.load();
const rerenderedMqttBranch = nodes.get("modelManagementList").children.find((branch) => branch.children[0].textContent === "MQTT");
assert.equal(rerenderedMqttBranch.children[0].attributes["aria-expanded"], "false", "collapse state survives rerender");
rerenderedMqttBranch.children[0].listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(nodes.get("modelProtocolHeading").textContent, "Alpha");
assert.ok(nodes.get("deviceProfileTemplate").options.some((option) => option.value === "MqttBase"), "published model bases are offered before protocol types are selected");
const protocolTypeInputs = nodes.get("deviceProfileProtocolTypes").children.map((label) => label.children[0]);
protocolTypeInputs.find((input) => input.value === "mqtt").checked = true;
nodes.get("deviceProfileProtocolTypes").listeners.change();
await new Promise(resolve => setTimeout(resolve, 210));
assert.deepEqual(nodes.get("deviceProfileTemplate").options.map((option) => option.value).filter(Boolean).sort(), ["BothBase", "MqttBase"]);
protocolTypeInputs.find((input) => input.value === "ble").checked = true;
nodes.get("deviceProfileProtocolTypes").listeners.change();
await new Promise(resolve => setTimeout(resolve, 210));
assert.deepEqual(nodes.get("deviceProfileTemplate").options.map((option) => option.value).filter(Boolean).sort(), ["BothBase"]);
await new Promise((resolve) => setTimeout(resolve, 0));
const rowTitle = (row) => row.children[0].children[0].textContent;
assert.ok(nodes.get("protocolCatalogList").children.some((row) => rowTitle(row) === "A draft"));
assert.equal(nodes.get("protocolNameFilterLabel").hidden, false);
nodes.get("protocolTypeFilter").value = "legacy-x";
nodes.get("protocolTypeFilter").listeners.change({ target: nodes.get("protocolTypeFilter") });
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(rowTitle(nodes.get("protocolCatalogList").children[0]), "Legacy type");
assert.equal(nodes.get("protocolNameFilterLabel").hidden, true);
assert.ok(nodes.get("protocolTypeFilter").options.some((option) => option.value === "legacy-x"));
nodes.get("protocolTypeFilter").value = "mqtt";
nodes.get("protocolTypeFilter").listeners.change({ target: nodes.get("protocolTypeFilter") });
await new Promise(resolve => setTimeout(resolve, 210));
nodes.get("protocolNameFilter").value = "A draft";
nodes.get("protocolNameFilter").listeners.change({ target: nodes.get("protocolNameFilter") });
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(nodes.get("protocolCatalogList").children.length, 1);
assert.equal(rowTitle(nodes.get("protocolCatalogList").children[0]), "A draft");

assert.equal(featureListRows().length, 20);
nodes.get("modelProtocolFeatureNext").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(featureListRows().length, 1);
nodes.get("modelProtocolFeaturePageSize").value = "5";
nodes.get("modelProtocolFeaturePageSize").listeners.change({ target: nodes.get("modelProtocolFeaturePageSize") });
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(featureListRows().length, 5);
profilePayload.profiles[0].capabilities = Object.fromEntries(Object.entries(manyCapabilities).slice(0, 3));
profilePayload.capabilityCatalog.capabilities = profilePayload.capabilityCatalog.capabilities.slice(0, 3);
await manager.load();
await new Promise(resolve => setTimeout(resolve, 0));
assert.equal(nodes.get("modelProtocolFeaturePageNumber").textContent, "第 1 / 1 页");
assert.equal(featureListRows().length, 3);

managementRow("Beta").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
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
await new Promise(resolve => setTimeout(resolve, 210));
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
await new Promise(resolve => setTimeout(resolve, 210));
const boundRows = featureListRows();
assert.equal(boundRows.length, 1);
assert.deepEqual(boundRows.map((row) => [row.children[0].children[0].textContent, ...row.children.slice(1).map((cell) => cell.textContent)]), [["MQTT feature", "mqtt-a", "支持", ""]]);
const editButton = () => featureListRows()[0].children[3].children[1];
editButton().listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(nodes.get("protocolFeatureEditDialog").open, true);
assert.equal(nodes.get("protocolFeatureSupportStatus").value, "supported", "support status is model-specific, not copied from shared metadata");
assert.match(nodes.get("protocolFeatureRequestParameters").value, /explicit-feature-param/, "explicit per-feature definition is read back");
nodes.get("protocolFeatureEditCancel").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(nodes.get("protocolFeatureEditDialog").open, false);
assert.equal(featureDraftWrites, 0, "cancel does not persist a feature draft");
editButton().listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
nodes.get("protocolFeatureRequestTopic").value = "device/{id}/request";
nodes.get("protocolFeatureRequestParameters").value = '{"cmd":"read"}';
nodes.get("protocolFeatureSupportStatus").value = "unsupported";
nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(featureDraftWrites, 1);
assert.equal(lastFeatureSave.definition.requestTopic, "device/{id}/request");
assert.deepEqual(Object.keys(lastFeatureSave.definition).sort(), ["featureLabel", "requestParameters", "requestTopic", "responseParameters", "responseTopic", "resultCodes", "supportStatus"].sort());
assert.equal(nodes.get("protocolFeatureEditDialog").open, true, "saving leaves the draft open for validation and review");
nodes.get("protocolFeatureValidate").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(nodes.get("protocolFeatureConfirm").disabled, true, "confirmation stays disabled until the reviewer checks the confirmation box");
nodes.get("protocolFeatureConfirmCheck").checked = true;
nodes.get("protocolFeatureConfirmCheck").listeners.change();
await new Promise(resolve => setTimeout(resolve, 210));
nodes.get("protocolFeatureConfirm").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(nodes.get("protocolFeaturePublish").disabled, false);
nodes.get("protocolFeatureRequestTopic").value = "device/{id}/changed";
nodes.get("protocolFeatureRequestTopic").listeners.input();
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(nodes.get("protocolFeaturePublish").disabled, true, "editing after confirmation invalidates publication approval");
assert.equal(nodes.get("protocolFeatureValidate").disabled, true, "edited values must be saved before validation");
nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
nodes.get("protocolFeatureValidate").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
nodes.get("protocolFeatureConfirmCheck").checked = true;
nodes.get("protocolFeatureConfirmCheck").listeners.change();
await new Promise(resolve => setTimeout(resolve, 210));
nodes.get("protocolFeatureConfirm").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
nodes.get("protocolFeaturePublish").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.deepEqual(featureActions.map(({ action }) => action), ["validate-feature", "confirm-feature", "validate-feature", "confirm-feature", "publish-feature"]);
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(nodes.get("protocolFeatureRollback").hidden, false, "published feature history exposes rollback without a pending draft");
assert.equal(nodes.get("protocolFeatureRollback").disabled, false);
assert.ok(nodes.get("protocolFeatureVersionSelect").options.some((option) => option.value === "builtin"), "history includes the original protocol definition");
nodes.get("protocolFeatureVersionSelect").value = "builtin";
nodes.get("protocolFeatureVersionSelect").listeners.change();
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(nodes.get("protocolFeatureRollback").disabled, false, "the original definition is a valid rollback target");
nodes.get("protocolFeatureRollback").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(featureActions.at(-1).action, "rollback-feature", "rollback is allowed after publication without draftId");
assert.equal(featureActions.at(-1).body.draftId, "");
assert.equal(featureActions.at(-1).body.revisionId, "", "original-definition rollback maps to the API empty revision id");
assert.match(featureListRows()[0].children[2].textContent, /^支持$/);
nodes.get("protocolFeatureEditCancel").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
editButton().listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(nodes.get("protocolFeatureRequestTopic").value, "cmd/{uuid}", "publishing reloads the active definition and clears the stale draft");
assert.match(nodes.get("protocolFeatureRequestParameters").value, /explicit-feature-param/);
assert.equal(nodes.get("protocolFeatureSupportStatus").value, "supported");
assert.equal(nodes.get("protocolFeatureEditSave").disabled, false, "a new revision can be edited after publication");
assert.equal(nodes.get("protocolFeaturePublish").disabled, true, "the previous confirmation is cleared after publication");
nodes.get("protocolFeatureEditCancel").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
managementRow("Alpha", "ble").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(featureListRows().length, 1, "BLE is read from its own transport binding");
featureListRows()[0].children[3].children[1].listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.match(nodes.get("protocolFeatureBleRequest").value, /command/);
assert.match(nodes.get("protocolFeatureEditStatus").textContent, /当前已发布协议定义/);
nodes.get("protocolFeatureBleRequest").value = '{"operations":[{"command":2}]}';
nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.deepEqual(Object.keys(lastFeatureSave.definition).sort(), ["bleRequest", "bleResponse", "featureLabel", "operationVariants", "resultCodes", "supportStatus"].sort());
assert.equal(lastFeatureSave.definition.bleRequest.operations[0].command, 1, "legacy wrapper is retained on save");
assert.deepEqual(lastFeatureSave.definition.operationVariants[0].expectedResponse,
  { commandHex: "0x01", statusHex: "0x03", dataHex: "AABB" }, "legacy reply expectations survive wrapper conversion");

featureDefinitionFixture = { bleRequest: { operations: [{ caseId: "legacy-tlv", label: "旧 TLV 操作", commandHex: "0X07", command: 7, dataHex: "",
  tlv: [{ tag: 2, tagHex: "0x02", value: 1 }] }] },
bleResponse: { operations: [{ caseId: "legacy-tlv", expected: { expectedStatus: "0x04", expectedTlvs: [{ tag: 2, value: 1 }] } }] },
resultCodes: {}, supportStatus: "supported" };
editButton().listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(nodes.get("protocolFeatureVariant").options[0].textContent, "旧 TLV 操作");
assert.deepEqual(JSON.parse(nodes.get("protocolFeatureBleRequest").value), { commandHex: "0x07", dataHex: "020101" }, "legacy TLV is rendered as exact bytes even when wrapper dataHex is empty");
assert.deepEqual(JSON.parse(nodes.get("protocolFeatureBleResponse").value), { statusHex: "0x04", tlvs: [{ tag: 2, value: 1 }] });
nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(lastFeatureSave.definition.operationVariants[0].request.dataHex, "020101");
featureDefinitionFixture = null;

const whitelistHex = "000000000000000000000080700020FD00000000000000000000000000000002000006${testPassword.period.hex}0454657374";
featureDefinitionFixture = { operationVariants: [
  { id: "whitelist.add", label: "添加白名单", request: { commandHex: "0x10", dataHex: whitelistHex, extraRequest: "keep" }, expectedResponse: { statusHex: "0x07", extraReply: "keep" } },
  { id: "whitelist.query", label: "查询白名单", request: { commandHex: "0x13", dataHex: "00000006313233343536", extraRequest: true }, expectedResponse: null },
], supportStatus: "supported" };
editButton().listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(nodes.get("protocolFeatureBleForm").hidden, false, "recognized whitelist layout opens readable controls");
assert.equal(nodes.get("bleWhitelistPeriod1Start").value, "08:00:00");
assert.equal(nodes.get("protocolFeatureBleRaw").open, false, "raw bytes are collapsed by default");
assert.equal(nodes.get("bleWhitelistPeriod2Fields").hidden, true, "disabled periods stay out of the basic form");
const beforeInvalidWhitelistSave = lastFeatureSave;
nodes.get("bleWhitelistCount").value = "";
await nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(lastFeatureSave, beforeInvalidWhitelistSave, "invalid numeric input cannot create a draft");
assert.match(nodes.get("protocolFeatureEditStatus").textContent, /数值不能为空/);
nodes.get("bleWhitelistCount").value = "0";
nodes.get("bleWhitelistPeriod1Start").value = "09:15:00";
nodes.get("bleWhitelistPeriod1Start").listeners.change();
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(lastPreviewBody.request.dataHex, JSON.parse(nodes.get("protocolFeatureBleRequest").value).dataHex,
  "BLE frame preview consumes the request synchronized from the structured whitelist form");
nodes.get("protocolFeatureVariant").value = "1";
nodes.get("protocolFeatureVariant").listeners.change({ target: nodes.get("protocolFeatureVariant") });
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(nodes.get("protocolFeatureBleForm").hidden, false, "credential query has a readable form");
nodes.get("protocolFeatureVariant").value = "0";
nodes.get("protocolFeatureVariant").listeners.change({ target: nodes.get("protocolFeatureVariant") });
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(nodes.get("bleWhitelistPeriod1Start").value, "09:15:00", "structured edit survives switching operations");
nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.deepEqual(lastFeatureSave.definition.operationVariants[0].expectedResponse, { statusHex: "0x07", extraReply: "keep" }, "structured editing preserves non-status reply properties");
assert.equal(lastFeatureSave.definition.operationVariants[0].request.extraRequest, "keep", "structured editing preserves extra request properties");
assert.match(lastFeatureSave.definition.operationVariants[0].request.dataHex, /14820020FD00/);
editButton().listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
nodes.get("protocolFeatureBleRequest").value = "{broken";
const beforeBrokenWhitelistSave = lastFeatureSave;
await nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(lastFeatureSave, beforeBrokenWhitelistSave, "invalid raw JSON is not overwritten or saved by the form");
assert.equal(nodes.get("protocolFeatureBleRequest").value, "{broken");
nodes.get("protocolFeatureBleRequest").value = '{"commandHex":"0x10","dataHex":"unknown","manual":true}';
await nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(lastFeatureSave.definition.operationVariants[0].request.manual, true, "manual raw edits are preserved");
featureDefinitionFixture = null;

featureDefinitionFixture = { bleRequest: { original: true }, bleResponse: { original: true }, resultCodes: { old: "kept" }, supportStatus: "unknown" };
editButton().listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
nodes.get("protocolFeatureBleRequest").value = '{"request":"edited"}';
nodes.get("protocolFeatureBleResponse").value = '{"reply":"edited"}';
nodes.get("protocolFeatureResultCodes").value = '{"new":"edited"}';
nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.deepEqual(lastFeatureSave.definition.bleRequest, { request: "edited" }, "legacy four-field BLE request edits are saved");
assert.deepEqual(lastFeatureSave.definition.bleResponse, { reply: "edited" }, "legacy four-field BLE reply edits are saved");
assert.deepEqual(lastFeatureSave.definition.resultCodes, { new: "edited" });
featureDefinitionFixture = null;

featureDefinitionFixture = { operationVariants: [], supportStatus: "unknown" };
editButton().listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.deepEqual(lastFeatureSave.definition, { featureLabel: "BLE feature", operationVariants: [
  { id: "pending-operation", label: "待确认操作", request: null, expectedResponse: null, pendingFields: ["request", "expectedResponse"] },
], supportStatus: "unknown" }, "unmapped feature saves a valid pending operation instead of an invalid empty array");
editButton().listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
nodes.get("protocolFeatureBleRequest").value = '{"commandHex":"0x07","dataHex":"020100"}';
nodes.get("protocolFeatureBleResponse").value = '{"statusHex":"0x00"}';
await nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise(resolve => setTimeout(resolve, 210));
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
await new Promise(resolve => setTimeout(resolve, 210));
editButton().listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.deepEqual(nodes.get("protocolFeatureVariant").options.map(({ textContent }) => textContent), ["开启锁声音", "关闭锁声音"]);
nodes.get("protocolFeatureVariant").value = "1";
nodes.get("protocolFeatureVariant").listeners.change({ target: nodes.get("protocolFeatureVariant") });
await new Promise(resolve => setTimeout(resolve, 210));
nodes.get("protocolFeatureRequestParameters").value = '{"cmd":"setConfig","data":{"doorInfo":{"sound":0,"localEdit":true}}}';
nodes.get("protocolFeatureVariant").value = "0";
nodes.get("protocolFeatureVariant").listeners.change({ target: nodes.get("protocolFeatureVariant") });
await new Promise(resolve => setTimeout(resolve, 210));
assert.deepEqual(JSON.parse(nodes.get("protocolFeatureRequestParameters").value), { cmd: "setConfig", data: { doorInfo: { sound: 1 } } });
nodes.get("protocolFeatureVariant").value = "1";
nodes.get("protocolFeatureVariant").listeners.change({ target: nodes.get("protocolFeatureVariant") });
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(JSON.parse(nodes.get("protocolFeatureRequestParameters").value).data.doorInfo.localEdit, true, "variant edits survive selector changes");
nodes.get("protocolFeatureVariant").value = "0";
nodes.get("protocolFeatureVariant").listeners.change({ target: nodes.get("protocolFeatureVariant") });
await new Promise(resolve => setTimeout(resolve, 210));
nodes.get("protocolFeatureRequestParameters").value = "{invalid JSON";
nodes.get("protocolFeatureVariant").value = "1";
nodes.get("protocolFeatureVariant").listeners.change({ target: nodes.get("protocolFeatureVariant") });
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(nodes.get("protocolFeatureVariant").value, "0", "invalid JSON blocks variant switch");
assert.equal(nodes.get("protocolFeatureRequestParameters").value, "{invalid JSON", "invalid JSON remains available for correction");
assert.match(nodes.get("protocolFeatureEditStatus").textContent, /JSON 格式错误/);
nodes.get("protocolFeatureRequestParameters").value = '{"cmd":"setConfig","data":{"doorInfo":{"sound":1}}}';
nodes.get("protocolFeatureVariant").value = "1";
nodes.get("protocolFeatureVariant").listeners.change({ target: nodes.get("protocolFeatureVariant") });
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(JSON.parse(nodes.get("protocolFeatureRequestParameters").value).data.doorInfo.localEdit, true);
nodes.get("protocolFeatureResponseParameters").value = "null";
nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise(resolve => setTimeout(resolve, 210));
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
  await new Promise(resolve=>setTimeout(resolve,0));
  editButton().listeners.click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  const saving = nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
  nodes.get("protocolFeatureEditCancel").listeners.click();
  managementRow("Alpha", "ble").listeners.click();
  await new Promise(resolve=>setTimeout(resolve,0));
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
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.deepEqual(JSON.parse(nodes.get("protocolFeatureBleRequest").value), { oldCommand: 7, nested: [1, 2] });
await nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise(resolve => setTimeout(resolve, 210));
assert.deepEqual(lastFeatureSave.definition.responseParameters, { oldStatus: 0 });
assert.equal(lastFeatureSave.definition.supportStatus, "unknown");
assert.deepEqual(lastFeatureSave.definition.requestParameters, { oldCommand: 7, nested: [1, 2] });

globalThis.fetch = async (url, options) => {
  if (String(url).includes("feature-definition")) throw new Error("offline read failed");
  return normalFetch(url, options);
};
editButton().listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(nodes.get("protocolFeatureEditSave").disabled, true);
assert.equal(nodes.get("protocolFeatureBleRequest").disabled, true);
assert.match(nodes.get("protocolFeatureEditStatus").textContent, /载入失败/);
const beforeFailedLoadSave = lastFeatureSave;
await nodes.get("protocolFeatureEditForm").listeners.submit({ preventDefault() {} });
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(lastFeatureSave, beforeFailedLoadSave, "a failed read cannot overwrite a definition");
nodes.get("protocolFeatureEditCancel").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
globalThis.fetch = normalFetch;
console.log("Device-profile and protocol manager selection and catalog synchronization checks passed");

// New models start blank; optional protocol reuse owns its own feature list.
profilePayload.templates.push({ modelId: "BLANK_PROFILE", profileVersion: "1", capabilities: {} });
catalogPayload.published.push({ adapterId: "mqtt-b", transport: "mqtt", version: "2",
  metadata: { displayName: "Second MQTT", features: [{ id: "other", label: "Other feature" }] } });
await manager.load();
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
const openNew = async () => { nodes.get("openDeviceProfilePageDialog").listeners.click(); await settle(); };
const chooseTypes = (...types) => {
  for (const label of nodes.get("deviceProfileProtocolTypes").children) label.children[0].checked = types.includes(label.children[0].value);
  nodes.get("deviceProfileProtocolTypes").listeners.change();
};
const reuse = (checked) => {
  nodes.get("deviceProfileReuseProtocol").checked = checked;
  nodes.get("deviceProfileReuseProtocol").listeners.change();
};
const chooseProtocol = (transport, adapterId) => {
  const row = nodes.get("deviceProfileProtocolPlanRows").children.find((row) => row.children[0].textContent === transport.toUpperCase());
  const select = row.children[1];
  select.value = adapterId ? select.options.find((option) => option.value && JSON.parse(option.value).adapterId === adapterId).value : "";
  select.listeners.change();
};
const plannedStatus = (transport) => nodes.get("deviceProfileCapabilities").children
  .find((section) => section.children[0].textContent.startsWith(transport.toUpperCase())).children[1].children[0];
await openNew();
chooseTypes("mqtt", "ble");
assert.ok(nodes.get("deviceProtocolBindings").classList.contains("hidden"), "new-model flow never shows a second protocol association step");
assert.equal(nodes.get("deviceProfileProtocolPlans").hidden, true, "choosing transports does not ask for a protocol plan");
assert.equal(nodes.get("deviceProfileCapabilities").children.length, 0);
assert.equal(nodes.get("deviceProfileTemplateLabel").hidden, true);
assert.equal(nodes.get("deviceProfileTemplate").value, "BLANK_PROFILE");
reuse(true);
assert.equal(nodes.get("deviceProfileProtocolPlans").hidden, false);
assert.equal(nodes.get("deviceProfileProtocolPlanRows").children.length, 2);
chooseProtocol("mqtt", "mqtt-a");
chooseProtocol("ble", "ble-a");
assert.equal(nodes.get("deviceProfileCapabilities").children.length, 2);
assert.equal(plannedStatus("mqtt").value, "supported", "new-model protocol features default to supported");
assert.doesNotMatch(plannedStatus("mqtt").innerHTML, /unknown|待确认/);
assert.doesNotMatch(plannedStatus("ble").innerHTML, /unknown|待确认/);
plannedStatus("mqtt").value = "supported"; plannedStatus("mqtt").listeners.change();
await new Promise(resolve => setTimeout(resolve, 210));
plannedStatus("ble").value = "unsupported"; plannedStatus("ble").listeners.change();
await new Promise(resolve => setTimeout(resolve, 210));
chooseTypes("mqtt");
assert.equal(nodes.get("deviceProfileCapabilities").children.length, 1, "deselected transport leaves the feature editor");
chooseTypes("mqtt", "ble");
assert.equal(plannedStatus("mqtt").value, "supported");
assert.equal(plannedStatus("ble").value, "unsupported", "same feature ID in another transport stays independent");
chooseProtocol("mqtt", "mqtt-b");
assert.equal(plannedStatus("mqtt").value, "supported", "switching protocols resets features to supported");
assert.equal(nodes.get("deviceProfileCapabilities").children[0].children[1].textContent, "Other feature");
reuse(false);
assert.equal(nodes.get("deviceProfileCapabilities").children.length, 0);
reuse(true);
const profileWrites = [], protocolWrites = [];
let failBleBinding = false;
globalThis.fetch = async (url, options = {}) => {
  if (String(url) === '/api/management/recycle') return {ok:true,json:async()=>({revision:catalogPayload.revision,catalog:catalogPayload})};
  if (String(url).startsWith('/api/management/')) {
    const u = new URL(url, 'http://localhost'), q = Object.fromEntries(u.searchParams), action = u.pathname.split('/').at(-1);
    const response = value => ({ok:true, status:200, json:async()=>structuredClone(value)});
    const pagination = items => {
      const pageSize=Number(q.pageSize || 20),pages=Math.max(1,Math.ceil(items.length/pageSize)),page=Math.min(Number(q.page || 1),pages);
      return {items:items.slice((page-1)*pageSize,page*pageSize),total:items.length,page,pages,pageSize};
    };
    if (['context','navigation','editor-context'].includes(action)) { counts.profiles++; counts.protocols++;
      return response({...profilePayload,revision:catalogPayload.revision,catalog:catalogPayload,builtins:catalogPayload.builtins,builtinChoices:catalogPayload.builtinChoices}); }
    if (action === 'profile') return response({profiles:profilePayload.profiles.filter(p=>p.modelId===q.modelId)});
    if (action === 'features') {
      const profile=profilePayload.profiles.find(p=>p.modelId===q.modelId);
      let items=sortModelProtocolFeatureRows(modelProtocolFeatureRows(profile,q.transport,{catalog:catalogPayload,builtins:catalogPayload.builtins,capabilityCatalog:profilePayload.capabilityCatalog},profilePayload.capabilityCatalog.capabilities));
      items=items.map(row=>{const pending=catalogPayload.drafts.find(d=>d.targetModelId===q.modelId&&d.fields?.featureEditIds?.includes(row.id));return {...row,isPending:Boolean(pending),status:pending?.fields?.featureDefinitions?.[row.id]?.supportStatus||row.status};});
      if(q.q)items=items.filter(row=>`${row.label} ${row.id} ${row.category}`.toLowerCase().includes(q.q.toLowerCase()));
      return response(pagination(items));
    }
    if (action === 'protocols') {
      let items=modelProtocolRows({...catalogPayload,modelIds:profilePayload.profiles.map(p=>p.modelId)},catalogPayload.builtins,profilePayload.profiles.find(p=>p.modelId===q.modelId),q.shared==='true');
      const name=row=>row.item.fields?.displayName||row.item.metadata?.displayName||row.item.displayName||'';
      items=items.filter(row=>q.transport==='all'||!q.transport||(row.item.transport||row.item.fields?.transport)===q.transport);
      if(q.name&&q.name!=='all')items=items.filter(row=>name(row)===q.name);
      if(q.q)items=items.filter(row=>name(row).toLowerCase().includes(q.q.toLowerCase()));
      return response(pagination(items));
    }
    if(action==='protocol'){counts.protocols++;return response({revision:catalogPayload.revision,item:q.kind==='draft'?catalogPayload.drafts.find(d=>d.draftId===q.draftId):catalogPayload.published.find(p=>p.adapterId===q.adapterId&&p.version===q.version)});}
    throw Error(`Unexpected management route ${action}`);
  }

  const path = String(url);
  if (options.method === "POST" && path.includes("/api/device-profiles/")) {
    const { draft } = JSON.parse(options.body);
    profileWrites.push({ path, draft });
    if (path.endsWith("/preview")) return { ok: true, clone() { return this; }, json: async () => ({ effectiveCapabilities: {} }) };
    profilePayload.profiles = profilePayload.profiles.filter((profile) => profile.modelId !== draft.modelId);
    profilePayload.profiles.push({ ...draft, lifecycleStatus: path.endsWith("/publish") ? "published" : "draft", profileVersion: "1", capabilities: {} });
    return { ok: true, clone() { return this; }, json: async () => ({ ok: true }) };
  }
  if (options.method === "POST" && path.includes("/api/protocol-catalog/")) {
    const body = JSON.parse(options.body);
    protocolWrites.push({ path, body });
    if (failBleBinding && body.transport === "ble") throw new Error("simulated BLE binding failure");
    catalogPayload.bindings.push({ ...body });
    return { ok: true, clone() { return this; }, json: async () => ({ revision: ++catalogPayload.revision, catalog: catalogPayload }) };
  }
  return normalFetch(url, options);
};
nodes.get("deviceProfileModelId").value = "NEW_REUSE";
await nodes.get("saveDeviceProfileDraft").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(protocolWrites.length, 0, "saving a model draft does not bind protocols");
assert.equal(plannedStatus("ble").value, "unsupported", "saving the model preserves in-window selections");
failBleBinding = true;
await nodes.get("publishDeviceProfile").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(profileWrites.at(-1).draft.templateId, "BLANK_PROFILE");
assert.deepEqual(profileWrites.at(-1).draft.capabilityOverrides, {}, "published protocol features must not become built-in capabilities");
assert.deepEqual(protocolWrites.map(({ body }) => [body.transport, body.supportedFeatures]), [
  ["mqtt", { other: "supported" }], ["ble", { same: "unsupported" }],
]);
assert.equal(nodes.get("retryDeviceProfileProtocolPlans").hidden, false);
failBleBinding = false;
await nodes.get("retryDeviceProfileProtocolPlans").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await settle();
assert.deepEqual(protocolWrites.map(({ body }) => body.transport), ["mqtt", "ble", "ble"], "retry leaves successful MQTT binding alone");
assert.equal(nodes.get("retryDeviceProfileProtocolPlans").hidden, true);
await openNew();
chooseTypes("mqtt", "ble");
reuse(true);
chooseProtocol("mqtt", "mqtt-a");
chooseProtocol("ble", "ble-a");
reuse(false);
nodes.get("deviceProfileModelId").value = "NEW_IMPORT";
await nodes.get("publishDeviceProfile").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(nodes.get("deviceProfileDialog").open, false, "creating without reuse returns to the model page for import");
assert.ok(nodes.get("deviceProtocolBindings").classList.contains("hidden"));
assert.equal(nodes.get("deviceProtocolBindingControls").children.length, 0);
assert.equal(protocolWrites.length, 3, "disabling reuse skips remembered selections at publish time");
assert.equal(profileWrites.at(-1).draft.templateId, "BLANK_PROFILE");
await openNew();
chooseTypes("mqtt");
reuse(true);
chooseProtocol("mqtt", "mqtt-b");
catalogPayload.published = catalogPayload.published.filter((item) => item.adapterId !== "mqtt-b");
nodes.get("deviceProfileModelId").value = "STALE_PROTOCOL";
const beforeStale = profileWrites.length;
await nodes.get("publishDeviceProfile").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(profileWrites.length, beforeStale, "stale protocol selection is blocked before model publication");
assert.match(nodes.get("deviceProfileEditorStatus").textContent, /请选择当前目录中的协议/);
globalThis.fetch = normalFetch;
console.log("Simplified new-model creation, protocol reuse, feature differences and retry checks passed");

const publishedBeforeEmptyCheck = [...catalogPayload.published];
catalogPayload.published = [];
await openNew();
chooseTypes("mqtt", "ble");
reuse(true);
for (const group of nodes.get("deviceProfileProtocolPlanRows").children) {
  assert.equal(group.children[1].disabled, true, "no published protocol means no interactive empty dropdown");
  assert.match(group.children[1].options[0].textContent, /暂无可复用/);
  assert.match(group.children[2].textContent, /审核发布后即可/);
}
await nodes.get("saveDeviceProfileDraft").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
assert.ok(nodes.get("deviceProfileProtocolPlanRows").children.every((group) => group.children[1].disabled),
  "finishing a failed save must not enable empty protocol dropdowns");
catalogPayload.published = publishedBeforeEmptyCheck.filter((item) => item.transport === "mqtt");
await manager.load();
assert.equal(nodes.get("deviceProfileProtocolPlanRows").children[0].children[1].disabled, false, "refresh makes new published versions selectable");
assert.equal(nodes.get("deviceProfileProtocolPlanRows").children[1].children[1].disabled, true, "another transport still has its own empty state");
globalThis.fetch = async (url, options) => {
  if (String(url) === "/api/management/editor-context") throw new Error("offline catalog");
  return normalFetch(url, options);
};
await manager.load();
assert.match(nodes.get("deviceProfileProtocolPlanRows").children[0].children[1].options[0].textContent, /加载失败/);
globalThis.fetch = normalFetch;
await manager.load();
assert.equal(nodes.get("deviceProfileProtocolPlanRows").children[0].children[1].disabled, false, "catalog recovery clears the failure state");
catalogPayload.published = publishedBeforeEmptyCheck;
console.log("Empty, per-transport, failed and recovered protocol catalog checks passed");

catalogPayload.published = [];
catalogPayload.builtinChoices = [["mqtt", "001", "mqtt-one"], ["mqtt", "002", "mqtt-two"], ["ble", "001", "ble-one"]].map(([transport, sourceModelId, id]) => {
  const reference = { kind: "builtin", adapterId: `overseas-lock-${transport}`, transport, version: "1", sourceModelId };
  return { ...reference, reference, metadata: { displayName: `海外锁 ${transport}（${sourceModelId}）`, features: [{ id, label: id }] } };
});
await openNew();
chooseTypes("mqtt", "ble");
reuse(true);
const mqttBuiltinSelect = nodes.get("deviceProfileProtocolPlanRows").children[0].children[1];
assert.equal(mqttBuiltinSelect.disabled, false, "built-in protocols are selectable even without imports");
assert.equal(mqttBuiltinSelect.options.length, 3);
assert.match(mqttBuiltinSelect.options[1].textContent, /内置/);
mqttBuiltinSelect.value = mqttBuiltinSelect.options[1].value;
mqttBuiltinSelect.listeners.change();
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(nodes.get("deviceProfileCapabilities").children[0].children[1].textContent, "mqtt-one");
mqttBuiltinSelect.value = mqttBuiltinSelect.options[2].value;
mqttBuiltinSelect.listeners.change();
await new Promise(resolve => setTimeout(resolve, 210));
assert.equal(nodes.get("deviceProfileCapabilities").children[0].children[1].textContent, "mqtt-two", "same adapter and version must still match the selected source model");
chooseProtocol("ble", "overseas-lock-ble");
assert.equal(nodes.get("deviceProfileCapabilities").children[1].children[1].textContent, "ble-one");
assert.equal(plannedStatus("mqtt").value, "supported");
assert.equal(plannedStatus("ble").value, "supported");
console.log("Built-in choices and source-model-specific feature checks passed");

catalogPayload.published = [{ adapterId: "existing-mqtt", transport: "mqtt", version: "1",
  metadata: { features: ["yes", "no", "legacy", "unset"].map((id) => ({ id, label: id })) } }];
catalogPayload.bindings = [{ modelId: "001",
  reference: { adapterId: "existing-mqtt", transport: "mqtt", version: "1", kind: "published" },
  supportedFeatures: { yes: "supported", no: "unsupported", legacy: "unknown" } }];
await manager.load();
managementRow("Alpha", "mqtt").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
nodes.get("modelProtocolEditFeatures").listeners.click();
await new Promise(resolve => setTimeout(resolve, 210));
await settle();
const bindingFeatures = nodes.get("deviceProtocolBindingControls").children[0].children[1].children.slice(1)
  .map((label) => label.children[0]);
assert.deepEqual(bindingFeatures.map((control) => [control.dataset.protocolFeature, control.value]), [
  ["yes", "supported"], ["no", "unsupported"], ["legacy", "supported"], ["unset", "supported"],
]);
for (const control of bindingFeatures) assert.doesNotMatch(control.innerHTML, /unknown|待确认/);
assert.equal(catalogPayload.bindings[0].supportedFeatures.legacy, "unknown", "opening the editor does not rewrite stored bindings");
assert.equal(nodes.get("deviceProtocolBindings").classList.contains("hidden"), false, "existing model binding management remains available");
console.log("Existing binding defaults and unsupported preservation checks passed");


document.getElementById('protocolManualFeatureTemplate').content = {firstElementChild: {cloneNode() { const row = new Element(); row.querySelector = () => new Element('button'); return row; }}};
const freshDraft = {draftId:'fresh-on-open',targetModelId:'001',sourceReference:'手工填写',
  fields:{manualEntry:true,transport:'mqtt',adapterId:'fresh',displayName:'Old draft',features:[]}};
catalogPayload.drafts.push(freshDraft);
window.dispatchEvent(new CustomEvent('model-protocol-refresh'));
await settle();
catalogPayload.drafts = catalogPayload.drafts.map(draft => draft.draftId === freshDraft.draftId
  ? {...draft,fields:{...draft.fields,displayName:'Latest draft'}} : draft);
const readsBeforeOpen=counts.protocols;
window.dispatchEvent(new CustomEvent('protocol-open-draft',{detail:{draftId:freshDraft.draftId}}));
await settle();
assert.equal(counts.protocols,readsBeforeOpen+1,'opening a draft fetches current data');
assert.equal(nodes.get('protocolManualDisplayName').value,'Latest draft','old page cache cannot hide updated content');
console.log('Draft opening refreshes server data before rendering');

import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { canCreateProtocolForProfile, effectiveProtocolTypes, modelNavigationState, modelProtocolRows, modelProtocolFeatureRows, protocolTargetForProfile } from "./model-protocol-domain.mjs";

const profiles = [
  { modelId: "A", lifecycleStatus: "published" },
  { modelId: "B", lifecycleStatus: "draft" },
];
assert.equal(modelNavigationState(profiles).selectedModelId, "A");
assert.equal(modelNavigationState(profiles, "B").selectedModelId, "B");
assert.equal(modelNavigationState(profiles, "B", true).sharedMode, true);
assert.equal(canCreateProtocolForProfile(profiles[0]), true);
assert.equal(canCreateProtocolForProfile(profiles[1]), false);
assert.equal(protocolTargetForProfile(profiles[0]), "A");
assert.equal(protocolTargetForProfile(profiles[0], true), "");
assert.deepEqual(effectiveProtocolTypes({ modelId: "001", lifecycleStatus: "published" }).sort(), ["ble", "mqtt"]);
assert.deepEqual(effectiveProtocolTypes({ modelId: "X", protocolTypes: ["mqtt", "custom"] }, { bindings: [{ modelId: "X", reference: { transport: "ble" } }] }), ["mqtt", "custom"]);
const grouped = modelNavigationState([
  { modelId: "001", displayName: "One", lifecycleStatus: "published" },
  { modelId: "X", displayName: "Custom", lifecycleStatus: "published", protocolTypes: ["mqtt", "custom"] },
  { modelId: "Z", displayName: "Unassigned", lifecycleStatus: "published" },
], "", false, { protocolTypes: [{ id: "mqtt", displayName: "MQTT" }, { id: "custom", displayName: "Custom" }] });
assert.deepEqual(grouped.groups.map((group) => [group.id, group.entries.map((entry) => entry.modelId)]), [
  ["mqtt", ["X", "001"]], ["custom", ["X"]], ["__unassigned__", ["Z"]],
]);

const catalog = {
  modelIds: ["A", "B"],
  drafts: [{ draftId: "unassigned" }, { draftId: "orphan", targetModelId: "gone" }, { draftId: "B", targetModelId: "B" }],
  published: [{ adapterId: "free", transport: "ble", version: "1" }, { adapterId: "bound", transport: "mqtt", version: "1" }],
  bindings: [{ modelId: "A", reference: { adapterId: "bound", transport: "mqtt", version: "1" } }],
};
assert.deepEqual(modelProtocolRows(catalog, [], null, true).map(({ kind, item }) => `${kind}:${item.draftId || item.adapterId}`), [
  "draft:unassigned", "draft:orphan", "published:free",
]);
assert.deepEqual(modelProtocolRows(catalog, [], profiles[0]).map(({ kind, item }) => `${kind}:${item.draftId || item.adapterId}`), ["published:bound"]);
assert.deepEqual(modelProtocolRows(catalog, [], profiles[1]).map(({ kind, item }) => item.draftId), ["B"]);
const legacy001 = { modelId: "001", lifecycleStatus: "published", protocolTypes: ["mqtt"] };
const featureCatalog = structuredClone(catalog);
featureCatalog.published.find(p => p.adapterId === 'bound').metadata = { features: [
  {id:'read',label:'读取'}, {id:'write',label:'修改'}, {id:'pending',label:'待核实'}] };
featureCatalog.bindings[0].supportedFeatures = {write:'unsupported',pending:'unknown'};
assert.deepEqual(modelProtocolFeatureRows(profiles[0], 'mqtt', featureCatalog).map(r=>[r.id,r.status]),
  [['read','supported'],['pending','unknown']]);
featureCatalog.bindings[0].supportedFeatures = {};
assert.ok(modelProtocolFeatureRows(profiles[0], 'mqtt', featureCatalog).every(r=>r.status==='supported'));
assert.deepEqual(modelProtocolRows(catalog, [{ protocolId: "builtin-mqtt", transport: "mqtt" }], legacy001).map(({ kind }) => kind), ["builtin"]);

// Run the real shell controller against a small DOM and verify both legacy routes.
const ids = ["protocolWorkspace", "consistencyWorkspace", "protocolManagementWorkspace", "caseManagementWorkspace", "wifiPerformanceWorkspace", "blePerformanceWorkspace", "reportAggregateWorkspace", "embeddedBrokerWorkspace", "userManagementWorkspace", "pageTitle", "subtitle", "protocolCaseNavigation"];
const nodes = new Map(ids.map((id) => [id, {
  id, classList: { add() {}, remove() {}, toggle(name, value) { this[name] = value; } },
  setAttribute(name, value) { this[name] = value; }, removeAttribute(name) { delete this[name]; },
  addEventListener(name, callback) { this[name] = callback; },
} ]));
const buttons = ["model-management", "protocol-management", "model-protocol-management"].map((workspace) => ({
  dataset: { workspace }, classList: { toggle(name, value) { this[name] = value; } },
  setAttribute(name, value) { this[name] = value; }, removeAttribute(name) { delete this[name]; },
  addEventListener(name, callback) { this[name] = callback; },
}));
const events = [];
const document = { getElementById: (id) => nodes.get(id), querySelectorAll: () => buttons, body: { append() {} } };
const window = { dispatchEvent: (event) => events.push(event) };
class CustomEvent { constructor(type, init) { this.type = type; this.detail = init?.detail; } }
vm.runInNewContext(fs.readFileSync(new URL("./workspace-shell.js", import.meta.url), "utf8"), { document, window, CustomEvent, Set });
window.DEVICE_TEST_SET_WORKSPACE("model-management");
assert.equal(nodes.get("protocolManagementWorkspace").classList.hidden, false);
assert.equal(nodes.get("modelManagementWorkspace"), undefined);
assert.equal(nodes.get("pageTitle").textContent, "型号与协议管理");
assert.equal(events.at(-1).detail.workspace, "model-protocol-management");
window.DEVICE_TEST_SET_WORKSPACE("protocol-management");
assert.equal(events.at(-1).detail.workspace, "model-protocol-management");
console.log("Model/protocol management navigation and routing checks passed");

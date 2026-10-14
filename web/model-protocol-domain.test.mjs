import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { canCreateProtocolForProfile, effectiveProtocolTypes, filterModelNavigationGroups, modelNavigationState, modelProtocolRows, protocolTargetForProfile } from "./model-protocol-domain.mjs";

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
assert.deepEqual(modelProtocolRows(catalog, [{ protocolId: "builtin-mqtt", transport: "mqtt" }], legacy001).map(({ kind }) => kind), ["builtin"]);

const searchCatalog = {
  drafts: [{ targetModelId: "X", fields: { transport: "ble", displayName: "新锁蓝牙草稿" } }],
  published: [
    { adapterId: "new-lock", transport: "mqtt", version: "1", metadata: { displayName: "新锁消息协议" } },
    { adapterId: "unused", transport: "mqtt", version: "1", metadata: { displayName: "未绑定协议" } },
  ],
  bindings: [{ modelId: "X", reference: { adapterId: "new-lock", transport: "mqtt", version: "1" } }],
};
const searchNav = modelNavigationState([
  { modelId: "001", displayName: "海外锁", lifecycleStatus: "published" },
  { modelId: "X", displayName: "新设备", lifecycleStatus: "published", protocolTypes: ["mqtt", "ble"] },
], "001", false, searchCatalog);
const searchBuiltins = [{ protocolId: "overseas-lock-mqtt", displayName: "海外锁 MQTT 协议", transport: "mqtt" }];
const matches = (query) => filterModelNavigationGroups(searchNav.groups, query, searchCatalog, searchBuiltins)
  .map((group) => [group.id, group.entries.map((entry) => entry.modelId)]);
assert.deepEqual(matches("  MQTT  "), [["mqtt", ["001", "X"]]]);
assert.deepEqual(matches("001"), [["mqtt", ["001"]], ["ble", ["001"]]]);
assert.deepEqual(matches("新设备"), [["mqtt", ["X"]], ["ble", ["X"]]]);
assert.deepEqual(matches("新锁消息协议"), [["mqtt", ["X"]]]);
assert.deepEqual(matches("蓝牙草稿"), [["ble", ["X"]]]);
assert.deepEqual(matches("海外锁 MQTT 协议"), [["mqtt", ["001"]]]);
assert.deepEqual(matches("未绑定协议"), []);
assert.deepEqual(matches("无匹配"), []);
assert.equal(filterModelNavigationGroups(searchNav.groups, " "), searchNav.groups);
assert.equal(searchNav.selectedModelId, "001");
assert.equal(searchNav.groups.length, 2);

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

import assert from "node:assert/strict";
import { classifyCase, cleanBuiltinPresetRequest, createProtocolLinkStep, createProtocolLinkedDraft, operationForBuiltinCase, protocolOperations } from "./case-protocol-links.mjs";

const feature = {
  id: "access.config",
  transport: "mqtt",
  source: { kind: "published", adapterId: "model-a", version: "2" },
  featureRelease: { revisionId: "release-7" },
  definition: { operationVariants: [
    { id: "read-door", label: "查询门状态", request: { cmd: "getConfig", data: { config: "doorInfo" } }, expectedResponse: { code: "000000", data: { config: "doorInfo" } } },
  ] },
};
const operation = protocolOperations(feature)[0];
const step = createProtocolLinkStep({ feature, operation });
assert.equal(step.protocolLink.featureId, "access.config");
assert.equal(step.protocolLink.operationId, "read-door");
assert.equal(step.protocolLink.revisionId, "release-7");
assert.deepEqual(step.request, operation.request);
assert.deepEqual(step.expectedResponse, operation.expectedResponse);
assert.equal(step.expectedStatus, "000000");
assert.deepEqual(step.protocolLink.protocolSnapshot.request, operation.request);
step.request.data.config = "customized";
assert.equal(step.protocolLink.protocolSnapshot.request.data.config, "doorInfo", "editable request must not alter the published snapshot");
assert.throws(() => createProtocolLinkStep({ feature, operation: { ...operation, expectedResponse: {} } }), /code/);

const draft = createProtocolLinkedDraft({ modelId: "M1", transport: "mqtt", title: "读取门状态", steps: [step] });
assert.equal(draft.caseType, "workflow");
assert.equal(draft.modelId, "M1");
assert.equal(draft.executable, false);
assert.equal(draft.workflowSteps[0].protocolLink.operationId, "read-door");
assert.equal(draft.protocolRevisionId, "release-7");
assert.equal(classifyCase({ title: "门状态", category: "配置查询" }), "配置查询");
assert.equal(classifyCase({ title: "sound", category: "配置设置" }), "配置修改");
assert.equal(classifyCase({ title: "插入用户密码" }), "权限管理");

const builtinFeature = { ...feature, source: { kind: "builtin", adapterId: "overseas-lock-ble", version: "legacy" }, featureRelease: null, transport: "ble",
  definition: { operationVariants: [{ id: "ble.read", label: "读取配置", request: { commandHex: "0x01", dataHex: "" }, expectedResponse: { statusHex: "0x00" } }] } };
const bleStep = createProtocolLinkStep({ feature: builtinFeature, operation: protocolOperations(builtinFeature)[0], transport: "ble" });
const builtinDraft = createProtocolLinkedDraft({ modelId: "M1", transport: "ble", steps: [bleStep] });
assert.equal(builtinDraft.adapterId, "overseas-lock-ble");
assert.equal(builtinDraft.protocolVersion, "legacy");
assert.equal(builtinDraft.protocolRevisionId, "builtin");

const publishedValues = operationForBuiltinCase([feature], "read-door");
assert.equal(publishedValues.feature.id, "access.config");
assert.equal(publishedValues.operation.id, "read-door");
const duplicate = { ...feature, id: "config.alias" };
assert.equal(operationForBuiltinCase([feature, duplicate], "read-door"), null, "ambiguous stable IDs must not guess a feature");
const shared = operationForBuiltinCase([feature, duplicate], "read-door", ["config.alias", "access.config"]);
assert.equal(shared.feature.id, "config.alias", "equivalent shared operations prefer required capability order");
assert.deepEqual(shared.features.map((item) => item.id), ["access.config", "config.alias"]);
assert.equal(operationForBuiltinCase([feature, { ...duplicate, source: { ...duplicate.source, adapterId: "other" } }], "read-door", ["config.alias"]), null,
  "different protocol sources are not equivalent");
const changedOperation = { ...duplicate, definition: { ...duplicate.definition, operationVariants: [
  { ...duplicate.definition.operationVariants[0], request: { cmd: "setConfig" } }] } };
assert.equal(operationForBuiltinCase([feature, changedOperation], "read-door", ["access.config", "config.alias"]), null,
  "different wire parameters are not equivalent");
assert.equal(operationForBuiltinCase([feature, { ...duplicate, definition: { ...duplicate.definition, responseTopic: "other/reply" } }], "read-door", ["access.config", "config.alias"]), null,
  "different topics are not equivalent");
assert.deepEqual(cleanBuiltinPresetRequest({ direction: "request", data: { payload: 1 }, protocolRevision: "r1", revisionId: "r1" }),
  { data: { payload: 1 } }, "protocol metadata must not be shown in the builtin request editor");

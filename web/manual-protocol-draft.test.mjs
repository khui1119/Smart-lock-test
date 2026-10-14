import assert from "node:assert/strict";
import { buildManualProtocolDraft, manualProtocolComplete, manualFeatureTopicInput } from "./manual-protocol-draft.mjs";

function inputFor(transport, confirmed = true) {
  const request = transport === "mqtt" ? { cmd: "getConfig", data: "doorInfo" } : { commandHex: "0x07", dataHex: "0300" };
  const expectedResponse = transport === "mqtt" ? { cmd: "getConfig", code: "000000", data: { doorInfo: { unlock: 1 } } }
    : { commandHex: "0x07", statusHex: "0x00", dataHex: "030101" };
  return { modelId: "001", transport, displayName: "手工测试协议", version: "1.0", adapterId: `manual.test.${transport}`, confirmed,
    topics: { commandRequest: "qa/{uuid}/cmd", commandResponse: "qa/reply", eventRequest: { status: "not_applicable", value: "" }, eventResponse: { status: "not_applicable", value: "" } },
    functions: [{ id: "manual.read", label: "手动查询配置", request, expectedResponse, resultCodeMeaning: "测试声明的成功结果" }] };
}

for (const transport of ["mqtt", "ble"]) {
  const input = inputFor(transport);
  const payload = buildManualProtocolDraft(input);
  assert.equal(manualProtocolComplete(input), true);
  assert.equal(payload.targetModelId, "001");
  assert.equal(payload.sourceReference, "手工创建");
  assert.equal(payload.fields.adapterId, input.adapterId);
  assert.deepEqual(payload.fields.requestSchema, { type: "object" });
  assert.deepEqual(payload.fields.responseSchema, { type: "object" });
  assert.equal(payload.fields.features[0].label, "手动查询配置");
  assert.equal(payload.fields.manualEntry, true);
  assert.equal(payload.fields.features[0].resultCodes[0].meaning, input.functions[0].resultCodeMeaning);
  assert.deepEqual(payload.fields.features[0].operationVariants[0].request, input.functions[0].request);
  assert.deepEqual(payload.fields.features[0].operationVariants[0].expectedResponse, input.functions[0].expectedResponse);
  assert.equal(payload.examples[0].expectedStatus, transport === "mqtt" ? "000000" : "0x00");
  assert.equal(payload.fieldEvidence.displayName.status, "confirmed");
  assert.equal(payload.fieldEvidence.features.source, "手工填写");
}

const incomplete = inputFor("mqtt", true);
incomplete.functions[0].expectedResponse = null;
const pending = buildManualProtocolDraft(incomplete);
assert.equal(manualProtocolComplete(incomplete), false);
assert.equal(pending.fieldEvidence.displayName.status, "unknown", "checking the box cannot confirm an incomplete payload");
assert.equal(pending.fields.features[0].operationVariants[0].expectedResponse, null);
assert.equal(pending.examples[0].expectedStatus, "unknown", "missing status is not invented");
assert.equal(pending.fields.mqttDetails.topics.eventRequest.status, "not_applicable");
assert.equal(pending.fields.mqttDetails.topics.eventRequest.source, "手工确认无此 Topic");

const unconfirmed = buildManualProtocolDraft(inputFor("ble", false));
assert.equal(unconfirmed.fieldEvidence.adapterId.status, "unknown", "manual source confirmation is separate from protocol review");
assert.equal(unconfirmed.fieldEvidence.transport.source, "手工填写");
const bleMissingMeaning = inputFor("ble");
bleMissingMeaning.functions[0].resultCodeMeaning = "";
assert.equal(manualProtocolComplete(bleMissingMeaning), false, "BLE status meanings must be supplied before confirmation");
const inheritedInput = inputFor("mqtt");
const inheritedFeature = buildManualProtocolDraft(inheritedInput).fields.features[0];
const inheritedTopics = manualFeatureTopicInput(inheritedFeature, inheritedFeature.operationVariants[0]);
assert.deepEqual(inheritedTopics, { requestTopic: "", responseTopic: "" });
Object.assign(inheritedInput.functions[0], inheritedTopics);
inheritedInput.topics.commandRequest = "changed/default";
assert.equal(buildManualProtocolDraft(inheritedInput).fields.features[0].operationVariants[0].requestTopic, "changed/default");

inheritedInput.functions[0].requestTopic = "explicit/override";
const overrideFeature = buildManualProtocolDraft(inheritedInput).fields.features[0];
Object.assign(inheritedInput.functions[0], manualFeatureTopicInput(overrideFeature, overrideFeature.operationVariants[0]));
inheritedInput.topics.commandRequest = "second/default";
assert.equal(buildManualProtocolDraft(inheritedInput).fields.features[0].operationVariants[0].requestTopic, "explicit/override");

delete inheritedFeature.manualTopicDefaults;
assert.equal(manualFeatureTopicInput(inheritedFeature, inheritedFeature.operationVariants[0]).requestTopic, "qa/{uuid}/cmd",
  "legacy drafts without an inheritance flag retain their concrete topics");
console.log("manual protocol payload checks passed");

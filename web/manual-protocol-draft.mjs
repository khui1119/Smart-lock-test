const REQUIRED_FIELDS = ["adapterId", "transport", "displayName", "version", "requestSchema", "responseSchema"];
const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
const copy = (value) => JSON.parse(JSON.stringify(value));

export function manualFeatureTopicInput(feature, operation) {
  return {
    requestTopic: feature.manualTopicDefaults?.request === true ? "" : operation.requestTopic || "",
    responseTopic: feature.manualTopicDefaults?.response === true ? "" : operation.responseTopic || "",
  };
}

function parameterRows(functions, field) {
  const rows = [];
  for (const feature of functions) {
    const operation = feature[field];
    if (!isObject(operation)) continue;
    for (const [name, value] of Object.entries(operation)) {
      rows.push({ scope: feature.featureId || feature.id, name, type: value === null ? "null" : Array.isArray(value) ? "array" : typeof value,
        source: "手工填写" });
    }
  }
  return rows;
}

export function manualProtocolComplete(input) {
  const functions = Array.isArray(input.functions) ? input.functions : [];
  if (!String(input.displayName || "").trim() || !String(input.version || "").trim() || !functions.length) return false;
  if (functions.some((item) => !String(item.label || "").trim() || !isObject(item.request) || !isObject(item.expectedResponse))) return false;
  if (input.transport === "mqtt") {
    const topics = input.topics || {};
    if (!String(topics.commandRequest || "").trim() || !String(topics.commandResponse || "").trim()) return false;
    if (["eventRequest", "eventResponse"].some((key) => {
      const topic = topics[key];
      return !["confirmed", "not_applicable"].includes(topic?.status) || (topic.status === "confirmed" && !String(topic.value || "").trim());
    })) return false;
    return functions.every((item) => /^\d{6}$/.test(String(item.expectedResponse?.code || ""))
      && String(item.resultCodeMeaning || "").trim());
  }
  if (input.transport === "ble") return functions.every((item) => /^0x[\da-f]{2}$/i.test(String(item.expectedResponse?.statusHex || ""))
    && String(item.resultCodeMeaning || "").trim());
  return true;
}

export function buildManualProtocolDraft(input) {
  const functions = Array.isArray(input.functions) ? input.functions : [];
  const confirmed = Boolean(input.confirmed && manualProtocolComplete(input));
  const evidenceStatus = confirmed ? "confirmed" : "unknown";
  const topics = {};
  if (input.transport === "mqtt") {
    for (const key of ["commandRequest", "commandResponse", "eventRequest", "eventResponse"]) {
      const eventTopic = ["eventRequest", "eventResponse"].includes(key);
      const value = String(eventTopic ? input.topics?.[key]?.value || "" : input.topics?.[key] || "").trim();
      const status = eventTopic ? input.topics?.[key]?.status || "unknown" : evidenceStatus;
      const notApplicable = status === "not_applicable";
      topics[key] = { value: notApplicable ? "" : value, status: confirmed ? (notApplicable ? "not_applicable" : value ? "confirmed" : "unknown") : status,
        source: notApplicable ? "手工确认无此 Topic" : "手工填写" };
    }
  }
  const featureRows = functions.map((item) => ({
    id: item.featureId || item.id,
    label: String(item.label || "").trim(),
    source: "手工填写",
    ...(input.transport === "mqtt" ? { manualTopicDefaults: {
      request: !String(item.requestTopic || "").trim(), response: !String(item.responseTopic || "").trim(),
    } } : {}),
    resultCodes: [{ code: String(item.expectedResponse?.code || item.expectedResponse?.statusHex || ""), meaning: String(item.resultCodeMeaning || "").trim(), source: "手工填写" }],
    operationVariants: [{
      id: item.operationId || item.id || item.featureId,
      label: String(item.label || "").trim(),
      request: isObject(item.request) ? copy(item.request) : null,
      expectedResponse: isObject(item.expectedResponse) ? copy(item.expectedResponse) : null,
      ...(input.transport === "mqtt" ? {
        requestTopic: String(item.requestTopic || input.topics?.commandRequest || "").trim(),
        responseTopic: String(item.responseTopic || input.topics?.commandResponse || "").trim(),
      } : {}),
    }],
  }));
  const fieldEvidence = Object.fromEntries(REQUIRED_FIELDS.map((key) => [key, { status: evidenceStatus, source: "手工填写" }]));
  fieldEvidence.features = { status: evidenceStatus, source: "手工填写" };
  for (const item of functions) fieldEvidence[`feature:${item.featureId || item.id}`] = { status: evidenceStatus, source: "手工填写" };
  if (input.transport === "mqtt") fieldEvidence.mqttDetails = { status: evidenceStatus, source: "手工填写" };
  const examples = functions.map((item) => ({
    featureId: item.featureId || item.id,
    title: String(item.label || "").trim(),
    request: isObject(item.request) ? copy(item.request) : null,
    expectedResponse: isObject(item.expectedResponse) ? copy(item.expectedResponse) : null,
    expectedStatus: item.expectedResponse?.code || item.expectedResponse?.statusHex || "unknown",
    ...(input.transport === "mqtt" ? {
      requestTopic: String(item.requestTopic || input.topics?.commandRequest || "").trim(),
      responseTopic: String(item.responseTopic || input.topics?.commandResponse || "").trim(),
    } : {}),
    resultCodes: [{ code: String(item.expectedResponse?.code || item.expectedResponse?.statusHex || ""), meaning: String(item.resultCodeMeaning || "").trim(), source: "手工填写" }],
  }));
  const fields = {
    adapterId: String(input.adapterId || "").trim(),
    transport: input.transport,
    displayName: String(input.displayName || "").trim(),
    version: String(input.version || "").trim(),
    requestSchema: { type: "object" },
    responseSchema: { type: "object" },
    features: featureRows,
    manualEntry: true,
  };
  if (input.transport === "mqtt") {
    fields.mqttDetails = {
      topics,
      requestParameters: parameterRows(functions, "request"),
      responseParameters: parameterRows(functions, "expectedResponse"),
      resultCodes: functions.map((item) => ({ scope: item.featureId || item.id,
        code: String(item.expectedResponse?.code || ""), meaning: String(item.resultCodeMeaning || "").trim(), source: "手工填写" })),
    };
  }
  return { revision: 0, targetModelId: input.modelId, sourceReference: "手工创建", fields, fieldEvidence, examples };
}

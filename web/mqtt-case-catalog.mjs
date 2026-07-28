export const MQTT_CASE_CATALOG_STORAGE_KEY = "mqttAutomationCustomCaseCatalogV1";

export function validStoredCustomMqttCase(item) {
  if (!item || typeof item !== "object"
    || !String(item.id || "").startsWith("custom.mqtt.")
    || !String(item.title || "").trim()) return false;
  if (item.caseType === "workflow") {
    const steps = Array.isArray(item.workflowSteps) ? item.workflowSteps : [];
    return steps.filter((step) => step?.phase === "main").length >= 2
      && steps.every((step) => String(step?.cmd || "").trim() && /^\d{6}$/.test(String(step?.expectedCode || "")));
  }
  return Boolean(String(item.cmd || "").trim() && /^\d{6}$/.test(String(item.expectedCode || "")));
}

export function readMqttCaseCatalog(storage = window.localStorage) {
  try {
    const parsed = JSON.parse(storage.getItem(MQTT_CASE_CATALOG_STORAGE_KEY) || "{}");
    return {
      cases: Array.isArray(parsed.cases) ? parsed.cases.filter(validStoredCustomMqttCase) : [],
      hiddenCaseIds: Array.isArray(parsed.hiddenCaseIds)
        ? [...new Set(parsed.hiddenCaseIds.map((id) => String(id || "")).filter(Boolean))]
        : [],
    };
  } catch (_error) {
    return { cases: [], hiddenCaseIds: [] };
  }
}

export function writeMqttCaseCatalog(catalog, storage = window.localStorage) {
  storage.setItem(MQTT_CASE_CATALOG_STORAGE_KEY, JSON.stringify(catalog));
}

export function customMqttCaseMetadata(record) {
  const workflow = record.caseType === "workflow";
  return {
    id: String(record.id),
    title: String(record.title),
    category: String(record.category || "自定义协议"),
    dangerous: Boolean(record.dangerous),
    defaultSelected: false,
    dependencies: [],
    runOrder: Number(record.runOrder || 90000),
    direction: "command",
    cmd: workflow ? `闭环 ${record.workflowSteps.length} 步` : String(record.cmd),
    allowInvalid: Boolean(record.allowInvalid),
    physicalScenario: "",
    suites: Array.isArray(record.suites) ? record.suites : ["protocol", "full"],
    replaces: [],
    custom: true,
    caseType: workflow ? "workflow" : "single",
  };
}

export function customMqttPreset(record) {
  if (record.caseType === "workflow") {
    const firstStep = record.workflowSteps.find((step) => step.phase === "main") || record.workflowSteps[0];
    return {
      direction: "command",
      cmd: String(firstStep.cmd),
      data: firstStep.data === undefined ? null : firstStep.data,
      expectedCode: String(firstStep.expectedCode || "000000"),
      allowInvalid: Boolean(record.allowInvalid),
      customCommand: true,
      customWorkflow: true,
      customWorkflowSteps: record.workflowSteps,
    };
  }
  return {
    direction: "command",
    cmd: String(record.cmd),
    data: record.data === undefined ? null : record.data,
    expectedCode: String(record.expectedCode || "000000"),
    allowInvalid: Boolean(record.allowInvalid),
    customCommand: true,
    customExpectedDataConfigured: Boolean(record.customExpectedDataConfigured),
    customExpectedData: record.customExpectedData,
  };
}

export function parseCustomMqttJson(text, label) {
  const raw = String(text || "").trim();
  if (!raw) return { configured: false, value: null };
  try {
    return { configured: true, value: JSON.parse(raw) };
  } catch (error) {
    throw new Error(`${label}不是合法 JSON：${error.message}`);
  }
}

export function customMqttCommandIsDangerous(cmd, data) {
  if (["upgradeFirmware", "clearPermission"].includes(cmd)) return true;
  if (cmd === "control") return true;
  return cmd === "delPermission" && (!data || typeof data !== "object" || Array.isArray(data)
    || !String(data.code || "").trim());
}

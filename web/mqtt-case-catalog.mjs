let personalVersion = 0;
let publicCaseIds = new Set();
import { scopedStorageKey } from "./storage-scope.mjs";
export const MQTT_CASE_CATALOG_STORAGE_KEY = scopedStorageKey("mqttAutomationCustomCaseCatalogV1");
let activeCatalog = null;

function normalizedCatalog(value) {
  const parsed = value && typeof value === "object" ? value : {};
  return {
    cases: Array.isArray(parsed.cases) ? parsed.cases.filter(validStoredCustomMqttCase) : [],
    hiddenCaseIds: Array.isArray(parsed.hiddenCaseIds)
      ? [...new Set(parsed.hiddenCaseIds.map((id) => String(id || "")).filter(Boolean))]
      : [],
  };
}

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

export function readMqttCaseCatalog(storage = window.SMARTLOCK_STORAGE || window.localStorage) {
  if (activeCatalog) return structuredClone(activeCatalog);
  try {
    return normalizedCatalog(JSON.parse(storage.getItem(MQTT_CASE_CATALOG_STORAGE_KEY) || "{}"));
  } catch (_error) {
    return { cases: [], hiddenCaseIds: [] };
  }
}

export function writeMqttCaseCatalog(catalog) {
  activeCatalog = normalizedCatalog(catalog);
  return structuredClone(activeCatalog);
}

async function requestCatalog(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const payload = await response.json();
  if (!response.ok || payload.ok === false) throw new Error(payload.error || `HTTP ${response.status}`);
  return payload;
}

export async function loadMqttCaseCatalog(storage = window.SMARTLOCK_STORAGE || window.localStorage) {
  activeCatalog = null;
  const legacy = readMqttCaseCatalog(storage);
  const payload = await requestCatalog("/api/custom-cases/load", { protocol: "mqtt" });
  personalVersion = payload.personalVersion || 0;
  publicCaseIds = new Set((payload.publicCatalog?.cases || []).map((item) => item.id));
  const platform = normalizedCatalog(payload.catalog);
  const migrateLegacy = !platform.cases.length && !platform.hiddenCaseIds.length
    && (legacy.cases.length || legacy.hiddenCaseIds.length);
  activeCatalog = migrateLegacy ? legacy : platform;
  if (migrateLegacy) await saveMqttCaseCatalog(activeCatalog);
  try { storage.removeItem(MQTT_CASE_CATALOG_STORAGE_KEY); } catch (_error) { /* Ignore unavailable storage. */ }
  return structuredClone(activeCatalog);
}

export async function saveMqttCaseCatalog(catalog) {
  const normalized = normalizedCatalog(catalog);
  const payload = await requestCatalog("/api/custom-cases/save", { protocol: "mqtt", version: personalVersion, catalog: { ...normalized, cases: normalized.cases.filter((item) => !publicCaseIds.has(item.id)) } });
  personalVersion = payload.personalVersion || 0;
  publicCaseIds = new Set((payload.publicCatalog?.cases || []).map((item) => item.id));
  activeCatalog = normalizedCatalog(payload.catalog);
  return structuredClone(activeCatalog);
}

export function customMqttCaseMetadata(record) {
  const workflow = record.caseType === "workflow";
  return {
    id: String(record.id),
    modelId: String(record.modelId || ""),
    title: String(record.title),
    category: String(record.category || "自定义协议"),
    dangerous: Boolean(record.dangerous),
    defaultSelected: false,
    dependencies: [],
    runOrder: Number(record.runOrder || 90000),
    direction: "command",
    cmd: workflow ? `闭环 ${record.workflowSteps.length} 步` : String(record.cmd),
    allowInvalid: Boolean(record.allowInvalid),
    suites: ["protocol"],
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

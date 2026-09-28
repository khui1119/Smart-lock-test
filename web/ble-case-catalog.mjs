let personalVersion = 0;
let publicCaseIds = new Set();
let activeCatalog = { cases: [], hiddenCaseIds: [] };

function normalizeHex(value, label, { allowEmpty = true } = {}) {
  const text = String(value || "").replace(/\s+/g, "").toUpperCase();
  if (!text && allowEmpty) return "";
  if (!text || text.length % 2 || !/^[0-9A-F]+$/.test(text)) {
    throw new Error(`${label}必须是偶数位 HEX 字符串`);
  }
  return text;
}

function normalizeCommand(value) {
  if (typeof value === "number") {
    if (Number.isInteger(value) && value >= 0 && value <= 0xFF) return value;
    throw new Error("BLE 命令字必须是 00~FF HEX");
  }
  const text = String(value || "").trim().replace(/^0x/i, "");
  if (!/^[0-9A-Fa-f]{1,2}$/.test(text)) throw new Error("BLE 命令字必须是 00~FF HEX");
  return Number.parseInt(text, 16);
}

function normalizeStatus(value) {
  const text = String(value || "00").trim().replace(/^0x/i, "");
  if (!/^[0-9A-Fa-f]{1,2}$/.test(text)) throw new Error("BLE 预期 status 必须是 00~FF HEX");
  return `0x${Number.parseInt(text, 16).toString(16).padStart(2, "0").toUpperCase()}`;
}

function normalizeStep(step, index = 0) {
  return {
    ...step,
    id: String(step?.id || `step-${index + 1}`),
    label: String(step?.label || `步骤 ${index + 1}`).trim(),
    phase: step?.phase === "cleanup" ? "cleanup" : "main",
    command: normalizeCommand(step?.command),
    dataHex: normalizeHex(step?.dataHex, "BLE dataHex"),
    expectedStatus: normalizeStatus(step?.expectedStatus),
    expectedDataHex: normalizeHex(step?.expectedDataHex, "BLE 预期回复 dataHex"),
  };
}

export function normalizeBleCase(record) {
  if (!record || typeof record !== "object" || !String(record.id || "").startsWith("custom.ble.")) {
    throw new Error("BLE 自定义用例 ID 无效");
  }
  const normalized = {
    ...record,
    id: String(record.id),
    title: String(record.title || "").trim(),
    category: String(record.category || "自定义协议").trim(),
    caseType: record.caseType === "workflow" ? "workflow" : "single",
    dangerous: Boolean(record.dangerous),
    allowInvalid: Boolean(record.allowInvalid),
    suites: ["protocol"],
    requiredCapabilities: [...new Set((record.requiredCapabilities || []).map((value) => String(value || "").trim()).filter(Boolean))],
    runOrder: Number(record.runOrder || 90000),
  };
  if (!normalized.title) throw new Error("请填写用例名称");
  if (!normalized.suites.length) normalized.suites = ["protocol"];
  if (normalized.caseType === "workflow") {
    normalized.workflowSteps = (record.workflowSteps || []).map(normalizeStep);
    if (normalized.workflowSteps.filter((step) => step.phase === "main").length < 2) {
      throw new Error("BLE 逻辑闭环至少需要两个主流程步骤");
    }
  } else {
    Object.assign(normalized, normalizeStep({ ...record, label: normalized.title, phase: "main" }));
  }
  return normalized;
}

function normalizedCatalog(value) {
  const source = value && typeof value === "object" ? value : {};
  const cases = [];
  (Array.isArray(source.cases) ? source.cases : []).forEach((record) => {
    try { cases.push(normalizeBleCase(record)); } catch (_) { /* Ignore corrupt persisted records. */ }
  });
  return {
    cases,
    hiddenCaseIds: [...new Set((source.hiddenCaseIds || []).map((id) => String(id || "")).filter(Boolean))],
  };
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

export function readBleCaseCatalog() {
  return structuredClone(activeCatalog);
}

export async function loadBleCaseCatalog() {
  const payload = await requestCatalog("/api/custom-cases/load", { protocol: "ble" });
  personalVersion = payload.personalVersion || 0;
  publicCaseIds = new Set((payload.publicCatalog?.cases || []).map((item) => item.id));
  activeCatalog = normalizedCatalog(payload.catalog);
  return readBleCaseCatalog();
}

export async function saveBleCaseCatalog(catalog) {
  const normalized = normalizedCatalog(catalog);
  const payload = await requestCatalog("/api/custom-cases/save", { protocol: "ble", version: personalVersion, catalog: { ...normalized, cases: normalized.cases.filter((item) => !publicCaseIds.has(item.id)) } });
  personalVersion = payload.personalVersion || 0;
  publicCaseIds = new Set((payload.publicCatalog?.cases || []).map((item) => item.id));
  activeCatalog = normalizedCatalog(payload.catalog);
  return readBleCaseCatalog();
}

export function customBleCaseMetadata(record) {
  const workflow = record.caseType === "workflow";
  return {
    id: record.id,
    modelId: String(record.modelId || ""),
    title: record.title,
    category: record.category,
    dangerous: Boolean(record.dangerous),
    defaultSelected: false,
    dependencies: [],
    runOrder: Number(record.runOrder || 90000),
    direction: "command",
    cmd: workflow ? `闭环 ${record.workflowSteps.length} 步` : `0x${record.command.toString(16).padStart(2, "0").toUpperCase()}`,
    allowInvalid: Boolean(record.allowInvalid),
    suites: ["protocol"],
    replaces: [],
    requiredCapabilities: record.requiredCapabilities,
    custom: true,
    caseType: record.caseType,
  };
}

function stepPreset(step, capabilities) {
  return {
    command: Number(step.command),
    dataHex: String(step.dataHex || ""),
    expectedStatus: String(step.expectedStatus || "0x00"),
    expectedDataHex: String(step.expectedDataHex || ""),
    requiredCapabilities: [...capabilities],
  };
}

export function customBlePreset(record) {
  const capabilities = record.requiredCapabilities || [];
  if (record.caseType === "workflow") {
    const first = record.workflowSteps.find((step) => step.phase === "main") || record.workflowSteps[0];
    return {
      ...stepPreset(first, capabilities),
      customCommand: true,
      customWorkflow: true,
      customWorkflowSteps: record.workflowSteps,
      allowInvalid: Boolean(record.allowInvalid),
    };
  }
  return {
    ...stepPreset(record, capabilities),
    customCommand: true,
    allowInvalid: Boolean(record.allowInvalid),
  };
}

export function customBleWorkflowStepRequest(baseRequest, step) {
  const command = Number(step.command);
  return {
    caseId: baseRequest.caseId,
    uuid: baseRequest.uuid,
    direction: "ble",
    cmd: `0x${command.toString(16).padStart(2, "0").toUpperCase()}`,
    sessionId: baseRequest.sessionId,
    ble: baseRequest.ble,
    timeout: baseRequest.timeout,
    allowInvalid: Boolean(baseRequest.allowInvalid),
    customCommand: true,
    customExpectedDataHex: String(step.expectedDataHex || ""),
    expectedCode: String(step.expectedStatus || "0x00"),
    customBlePreset: {
      command,
      dataHex: String(step.dataHex || ""),
      expectedStatus: String(step.expectedStatus || "0x00"),
      expectedDataHex: String(step.expectedDataHex || ""),
      requiredCapabilities: [...(baseRequest.customBlePreset?.requiredCapabilities || [])],
    },
  };
}

export function judgeCustomBleData(request, result) {
  const command = String(request.cmd || "").toUpperCase();
  const messages = [];
  const flatten = (items) => (items || []).forEach((item) => Array.isArray(item?.messages) ? flatten(item.messages) : messages.push(item));
  flatten(result.received || []);
  const payload = messages.map((item) => item?.payload).find((item) => item && String(item.command || "").toUpperCase() === command);
  if (!payload) return { passed: false, code: "", message: "BLE 自定义用例回复缺少解析数据" };
  const expected = String(request.customExpectedDataHex || "").replace(/\s+/g, "").toUpperCase();
  const actual = String(payload.dataHex || "").replace(/\s+/g, "").toUpperCase();
  if (!expected) return { passed: true, code: payload.status || request.expectedCode, message: `status=${payload.status || request.expectedCode}，自定义 BLE 回复成功` };
  return actual === expected
    ? { passed: true, code: payload.status || request.expectedCode, message: `status=${payload.status || request.expectedCode}，回复 dataHex 精确匹配` }
    : { passed: false, code: payload.status || request.expectedCode, message: `回复 dataHex 不符合预期：期望 ${expected || "(空)"}，实际 ${actual || "(空)"}` };
}

export const bleCaseInput = Object.freeze({ normalizeHex, normalizeCommand, normalizeStatus });

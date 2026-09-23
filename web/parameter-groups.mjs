const MAX_PARAMETER_GROUPS = 50;

function jsonValue(value) {
  if (typeof value === "number") return Number.isFinite(value);
  if (Array.isArray(value)) return value.every(jsonValue);
  if (value && typeof value === "object") return Object.values(value).every(jsonValue);
  return value === null || ["string", "boolean"].includes(typeof value);
}

export function parseParameterGroupJson(text, transport) {
  const raw = String(text || "").trim();
  if (!raw) return null;
  let values;
  try {
    values = JSON.parse(raw);
  } catch (error) {
    throw new Error(`多参数组不是合法 JSON：${error.message}`);
  }
  if (!Array.isArray(values) || values.length < 1 || values.length > MAX_PARAMETER_GROUPS) {
    throw new Error(`多参数组必须是 1~${MAX_PARAMETER_GROUPS} 项 JSON 数组`);
  }
  if (!["mqtt", "ble"].includes(transport)) throw new Error("多参数组仅支持 MQTT 或 BLE");
  return values.map((item, index) => {
    const label = String(item?.label || "").trim();
    if (!label) throw new Error(`第 ${index + 1} 组必须填写 label`);
    if (label.length > 80) throw new Error(`第 ${index + 1} 组 label 最多 80 个字符`);
    if (transport === "mqtt") {
      if (!item || !Object.hasOwn(item, "data") || !jsonValue(item.data)) {
        throw new Error(`第 ${index + 1} 组必须明确填写合法 JSON data`);
      }
      if (typeof item.expectedCode !== "string" || !/^\d{6}$/.test(item.expectedCode)) {
        throw new Error(`第 ${index + 1} 组必须明确填写六位数字 expectedCode`);
      }
      return { label, data: item.data, expectedCode: item.expectedCode };
    }
    if (!item || typeof item.dataHex !== "string") {
      throw new Error(`第 ${index + 1} 组必须明确填写 dataHex（无数据时填空字符串）`);
    }
    const dataHex = item.dataHex.replace(/\s+/g, "").toUpperCase();
    if (dataHex && (dataHex.length % 2 || !/^[0-9A-F]+$/.test(dataHex))) {
      throw new Error(`第 ${index + 1} 组 dataHex 必须是偶数位 HEX 字符串`);
    }
    if (typeof item.expectedStatus !== "string" || !/^(?:0x)?[0-9A-F]{1,2}$/i.test(item.expectedStatus.trim())) {
      throw new Error(`第 ${index + 1} 组必须明确填写 HEX expectedStatus`);
    }
    const status = item.expectedStatus.trim().replace(/^0x/i, "");
    return {
      label,
      dataHex,
      expectedStatus: `0x${Number.parseInt(status, 16).toString(16).padStart(2, "0").toUpperCase()}`,
    };
  });
}

export function materializeParameterCases({ transport, parameters, baseCase, runOrder = 90000, token }) {
  if (!["mqtt", "ble"].includes(transport) || !Array.isArray(parameters) || !parameters.length || parameters.length > MAX_PARAMETER_GROUPS) {
    throw new Error("多参数组数据无效");
  }
  const suffix = token || `${Date.now().toString(36)}.${Math.random().toString(36).slice(2, 8)}`;
  const parameterGroupId = `custom.${transport}.group.${suffix}`;
  return parameters.map((parameter, index) => {
    const number = String(index + 1);
    const label = parameter.label.slice(0, 52);
    const suffixText = `${number} · ${label}`;
    const title = `${String(baseCase.title || "用例").slice(0, Math.max(0, 77 - suffixText.length))} · ${suffixText}`;
    return {
      ...baseCase,
      id: `${parameterGroupId}.${index + 1}`,
      title,
      caseType: "single",
      parameterGroupId,
      parameterIndex: index + 1,
      parameterLabel: parameter.label,
      runOrder: runOrder + index,
      ...(transport === "mqtt" ? {
        data: parameter.data,
        expectedCode: parameter.expectedCode,
        customExpectedDataConfigured: false,
        customExpectedData: null,
      } : {
        dataHex: parameter.dataHex,
        expectedStatus: parameter.expectedStatus,
        expectedDataHex: "",
      }),
    };
  });
}

export async function saveParameterGroup({
  text,
  transport,
  baseCase,
  existingCases,
  runOrder = 90000,
  token,
  decorateCase,
  save,
}) {
  const parameters = parseParameterGroupJson(text, transport);
  if (!parameters) return null;
  const records = materializeParameterCases({ transport, parameters, baseCase, runOrder, token })
    .map((record) => decorateCase ? decorateCase(record) : record);
  await save([...existingCases, ...records]);
  return records;
}

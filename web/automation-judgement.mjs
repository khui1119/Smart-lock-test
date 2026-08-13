export function normalizeBleStatus(value) {
  const text = String(value || "0x00").trim();
  if (/^0x[0-9a-f]+$/i.test(text)) return `0x${Number.parseInt(text.slice(2), 16).toString(16).padStart(2, "0").toUpperCase()}`;
  if (/^\d+$/.test(text)) return `0x${Number(text).toString(16).padStart(2, "0").toUpperCase()}`;
  return text;
}
export function expectedBleStatuses(value) { return String(value || "0x00").split(/[|,]/).map(normalizeBleStatus).filter(Boolean); }
export function resultCodeLabel(code, messages) { const message = messages[String(code)]; if (message) return `（${message}）`; if (/^2\d{5}$/.test(String(code))) return "（参数异常）"; if (/^3\d{5}$/.test(String(code))) return "（其他异常）"; return "（未定义结果码）"; }
export function expectedMqttEvents(request) { if (Array.isArray(request?.waitForEvents) && request.waitForEvents.length) return request.waitForEvents; return request?.waitForEvent ? [request.waitForEvent] : []; }
export function expectedMqttEventNames(request) { return expectedMqttEvents(request).map((event) => event.cmd === "alarm" ? "升级成功告警" : "设备重新连接上报"); }
export function hasExpectedMqttEvent(result, request, subsetMismatches) { const expected = expectedMqttEvents(request); if (!expected.length) return true; return expected.every((item) => (result?.received || []).some((message) => message?.topic === "access_device/v1/event" && message?.retain !== true && message?.payload?.cmd === item.cmd && message?.payload?.uuid === request.uuid && (item.data === undefined || subsetMismatches(message.payload?.data, item.data).length === 0))); }
export function firstReplyPayload(received, serialNo, serialMatches) { const matched = serialNo ? received.find((item) => item?.payload && typeof item.payload === "object" && serialMatches(serialNo, item.payload.serialNo)) : null; return matched?.payload || received.find((item) => item?.payload && typeof item.payload === "object")?.payload || null; }
export function matchExpectedData(actual, expected) { if (!expected || Object.keys(expected).length === 0) return true; if (!actual || typeof actual !== "object") return false; return Object.entries(expected).every(([key, value]) => value === undefined || value === null || (value === "__ABSENT__" ? !(key in actual) : key in actual && actual[key] === value)); }
export function maskBroker(broker) { return { host: broker.host || "", address: broker.address || "", port: broker.port || "", username: broker.username || "", password: broker.password || "", authKey: broker.authKey ? "******" : "" }; }

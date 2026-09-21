export function isReadOnlyQuery(protocol, caseId, request = {}) {
  if (protocol === "mqtt") return ["getConfig", "getPermission"].includes(String(request.cmd || ""));
  return /(^|\.)(query[A-Z0-9_.]*|list)$/i.test(String(caseId || request.caseId || ""));
}

export function shouldRetryReadOnlyStep(protocol, request = {}, result = {}, attempt = 1, maxAttempts = 2) {
  return attempt < maxAttempts && isReadOnlyQuery(protocol, request.caseId, request)
    && String(request.expectedCode || "") !== "NO_REPLY" && !result.error && !(result.received || []).length;
}

export function classifyCaseRetry({ protocol, caseId, request = {}, result = {}, error = null } = {}) {
  if (error) {
    const name = String(error.name || "");
    const message = String(error.message || error);
    if (name === "AbortError" || /CANCELLED|用户终止/i.test(message)) return { retry: false, category: "cancelled", code: "CANCELLED", reason: "测试已终止" };
    if (isReadOnlyQuery(protocol, caseId, request) && /Failed to fetch|NetworkError|ERR_CONNECTION_(?:RESET|REFUSED)|fetch failed/i.test(message)) return { retry: true, category: "local_transport", code: "LOCAL_TRANSPORT_ERROR", reason: message };
    return { retry: false, category: "execution_error", code: "", reason: message || "执行异常" };
  }
  if (isReadOnlyQuery(protocol, caseId, request) && String(request.expectedCode || "") !== "NO_REPLY" && !(result.received || []).length) return { retry: true, category: "query_reply_timeout", code: protocol === "ble" ? "BLE_QUERY_REPLY_TIMEOUT" : "MQTT_QUERY_REPLY_TIMEOUT", reason: "只读查询未收到匹配回复" };
  return { retry: false, category: "not_retryable", code: "", reason: result.error || "设备已明确回复或属于业务判定失败" };
}

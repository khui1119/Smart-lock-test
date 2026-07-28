const TRANSIENT_PHYSICAL_CODES = new Set([
  "MQTT_SUBSCRIBE_TIMEOUT",
  "MQTT_LISTENER_NOT_READY",
  "BLE_CONNECT_OR_AUTH_FAILED",
  "ROBOT_UNREACHABLE",
  "ROBOT_BUSY",
  "ROBOT_ACTION_TIMEOUT",
  "ROBOT_HTTP_ERROR",
  "ROBOT_RESPONSE_INVALID",
  "ACCESS_REPORT_TIMEOUT",
  "DELETED_PASSWORD_FAILURE_REPORT_TIMEOUT",
  "PERMISSION_REJECTION_REPORT_TIMEOUT",
  "LOCK_OPEN_REPORT_TIMEOUT",
  "ONE_KEY_UNLOCK_REPORT_TIMEOUT",
  "DOOR_OPEN_REPORT_TIMEOUT",
  "DOOR_CLOSE_REPORT_TIMEOUT",
  "LOCK_CLOSE_REPORT_TIMEOUT",
  "OPEN_TIMEOUT_REPORT_TIMEOUT",
  "OPEN_TIMEOUT_LOCK_REPORT_TIMEOUT",
  "AUTO_LOCK_REPORT_TIMEOUT",
  "BLE_REMOTE_UNLOCK_REPORT_TIMEOUT",
  "BLE_REMOTE_LOCK_REPORT_TIMEOUT",
  "BLE_ONE_KEY_UNLOCK_FAILED_REPLY_TIMEOUT",
  "BLE_REMOTE_UNLOCK_FAILED_REPLY_TIMEOUT",
  "BLE_REMOTE_LOCK_FAILED_REPLY_TIMEOUT",
  "BLE_LOCK_STATUS_QUERY_FAILED_REPLY_TIMEOUT",
  "REMOTE_CONTROL_REPLY_TIMEOUT",
  "REMOTE_LOCK_REPORT_TIMEOUT",
  "MQTT_UNLOCK_CONFIG_REPLY_TIMEOUT",
]);

const PHYSICAL_CODES_REQUIRING_RECOVERY = new Set([
  "ACCESS_REPORT_TIMEOUT",
  "DELETED_PASSWORD_FAILURE_REPORT_TIMEOUT",
  "PERMISSION_REJECTION_REPORT_TIMEOUT",
  "LOCK_OPEN_REPORT_TIMEOUT",
  "ONE_KEY_UNLOCK_REPORT_TIMEOUT",
  "DOOR_OPEN_REPORT_TIMEOUT",
  "DOOR_CLOSE_REPORT_TIMEOUT",
  "LOCK_CLOSE_REPORT_TIMEOUT",
  "OPEN_TIMEOUT_REPORT_TIMEOUT",
  "OPEN_TIMEOUT_LOCK_REPORT_TIMEOUT",
  "AUTO_LOCK_REPORT_TIMEOUT",
  "BLE_REMOTE_UNLOCK_REPORT_TIMEOUT",
  "BLE_REMOTE_LOCK_REPORT_TIMEOUT",
  "REMOTE_CONTROL_REPLY_TIMEOUT",
]);

const NON_RETRYABLE_CODES = new Set([
  "CANCELLED",
  "ROBOT_NOT_SYNCED",
  "ROBOT_KEYPAD_NOT_CALIBRATED",
  "ROBOT_WORKFLOW_MISSING",
  "ROBOT_LOAD_EXCEEDED",
  "DOOR_OPEN_LOAD_EXCEEDED",
  "DOOR_CLOSE_LOAD_EXCEEDED",
  "DIGIT_KEY_LOAD_EXCEEDED",
  "LOCK_KEY_LOAD_EXCEEDED",
  "PASSWORD_ACCESS_REJECTED",
  "PERMISSION_RESTRICTION_BYPASSED",
  "DELETED_PASSWORD_STILL_VALID",
  "REMOTE_CONTROL_REJECTED",
  "MQTT_UNLOCK_CONFIG_REJECTED",
  "BLE_LOCK_STATUS_MISMATCH",
]);

function findPhysicalFailure(value) {
  if (!value || typeof value !== "object") return null;
  const errorCode = String(value.errorCode || "");
  if (errorCode && (TRANSIENT_PHYSICAL_CODES.has(errorCode) || NON_RETRYABLE_CODES.has(errorCode))) {
    return value;
  }
  for (const child of Object.values(value)) {
    if (Array.isArray(child)) {
      for (const item of child) {
        const found = findPhysicalFailure(item);
        if (found) return found;
      }
    } else if (child && typeof child === "object") {
      const found = findPhysicalFailure(child);
      if (found) return found;
    }
  }
  return errorCode ? value : null;
}

export function isReadOnlyQuery(protocol, caseId, request = {}) {
  if (protocol === "mqtt") {
    return ["getConfig", "getPermission"].includes(String(request.cmd || ""));
  }
  const id = String(caseId || request.caseId || "");
  return /(^|\.)(query[A-Z0-9_.]*|list)$/i.test(id);
}

export function shouldRetryReadOnlyStep(protocol, request = {}, result = {}, attempt = 1, maxAttempts = 2) {
  return (
    attempt < maxAttempts
    && isReadOnlyQuery(protocol, request.caseId, request)
    && String(request.expectedCode || "") !== "NO_REPLY"
    && !result.error
    && !(result.received || []).length
  );
}

export function classifyCaseRetry({
  protocol,
  caseId,
  request = {},
  result = {},
  error = null,
} = {}) {
  if (error) {
    const name = String(error.name || "");
    const message = String(error.message || error);
    if (name === "AbortError" || /CANCELLED|用户终止/i.test(message)) {
      return { retry: false, category: "cancelled", code: "CANCELLED", reason: "测试已终止", requiresPhysicalRecovery: false };
    }
    if (
      isReadOnlyQuery(protocol, caseId, request)
      && /Failed to fetch|NetworkError|ERR_CONNECTION_(?:RESET|REFUSED)|fetch failed/i.test(message)
    ) {
      return {
        retry: true,
        category: "local_transport",
        code: "LOCAL_TRANSPORT_ERROR",
        reason: message,
        requiresPhysicalRecovery: false,
      };
    }
    return { retry: false, category: "execution_error", code: "", reason: message || "执行异常", requiresPhysicalRecovery: false };
  }

  const physicalFailure = findPhysicalFailure(result.physical);
  if (physicalFailure) {
    const code = String(physicalFailure.errorCode || "");
    const reason = String(physicalFailure.error || physicalFailure.message || code || "机械臂闭环失败");
    if (NON_RETRYABLE_CODES.has(code) || !TRANSIENT_PHYSICAL_CODES.has(code)) {
      return { retry: false, category: "business_or_setup_failure", code, reason, requiresPhysicalRecovery: false };
    }
    const recovery = physicalFailure.safetyRecovery || result.physical?.safetyRecovery;
    const requiresPhysicalRecovery = PHYSICAL_CODES_REQUIRING_RECOVERY.has(code) || recovery?.attempted === true;
    if (requiresPhysicalRecovery && recovery?.status !== "passed") {
      return {
        retry: false,
        category: "physical_recovery_incomplete",
        code,
        reason: recovery?.message || "机械臂失败后未确认关门和关锁，禁止重试",
        requiresPhysicalRecovery: true,
      };
    }
    return {
      retry: true,
      category: "transient_physical_failure",
      code,
      reason,
      requiresPhysicalRecovery,
      recovery: recovery || null,
    };
  }

  if (
    isReadOnlyQuery(protocol, caseId, request)
    && String(request.expectedCode || "") !== "NO_REPLY"
    && !(result.received || []).length
  ) {
    return {
      retry: true,
      category: "query_reply_timeout",
      code: protocol === "ble" ? "BLE_QUERY_REPLY_TIMEOUT" : "MQTT_QUERY_REPLY_TIMEOUT",
      reason: "只读查询未收到匹配回复",
      requiresPhysicalRecovery: false,
    };
  }

  return {
    retry: false,
    category: "not_retryable",
    code: String(result.physical?.errorCode || ""),
    reason: result.error || "设备已明确回复或属于业务判定失败",
    requiresPhysicalRecovery: false,
  };
}

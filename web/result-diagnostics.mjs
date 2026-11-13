// Stable result categories shared with exported reports; legacy status is retained.
export const RESULT_CATEGORIES = Object.freeze({
  passed: "通过",
  "device-error": "设备返回不符",
  "verification-mismatch": "业务校验不符",
  "malformed-reply": "回复格式/字段异常",
  "no-reply": "未收到回复",
  skipped: "已跳过",
  "not-supported": "型号不支持",
  blocked: "执行已阻止",
  "manual-verification": "待人工验证",
  "execution-error": "执行异常",
  unclassified: "失败待定位",
});

export function resultCategory(record = {}) {
  if (record.status === "成功") return "passed";
  const statusCategories = { "已跳过": "skipped", "不支持": "not-supported", "已阻止": "blocked", "待人工验证": "manual-verification" };
  const statusCategory = Object.hasOwn(statusCategories, record.status) ? statusCategories[record.status] : "";
  if (statusCategory) return statusCategory;
  if (Object.hasOwn(RESULT_CATEGORIES, record.resultCategory) && record.resultCategory !== "passed") return record.resultCategory;
  // Historical records lack typed verdicts. Do not infer a device fault from text or empty frames.
  if (["未收到回复", "监听窗口内未收到设备上报"].includes(record.message)) return "no-reply";
  return "unclassified";
}

export function resultCategoryLabel(record) {
  return RESULT_CATEGORIES[resultCategory(record)];
}

export function summarizeResults(records, plannedTotal = 0) {
  const categoryCounts = Object.fromEntries(Object.keys(RESULT_CATEGORIES).map(key => [key, 0]));
  for (const record of records) categoryCounts[resultCategory(record)] += 1;
  return {
    total: plannedTotal || records.length,
    completed: records.length,
    passed: records.filter(record => record.status === "成功").length,
    failed: records.filter(record => record.status === "失败").length,
    noReply: categoryCounts["no-reply"],
    skipped: categoryCounts.skipped,
    notSupported: categoryCounts["not-supported"],
    blocked: categoryCounts.blocked,
    manualVerification: categoryCounts['manual-verification'],
    categoryCounts,
  };
}

export function verdictFields(verdict, stage = "", fallback = "verification-mismatch") {
  return {
    resultCategory: verdict.passed ? "passed" : verdict.resultCategory || fallback,
    resultStage: verdict.resultStage || stage,
    diagnosticExpected: verdict.diagnosticExpected || "",
    diagnosticActual: verdict.diagnosticActual ?? verdict.code ?? "",
  };
}

export function verdictStatus(verdict) {
  if (verdict.passed) return "成功";
  const statuses = { skipped: "已跳过", "not-supported": "不支持", blocked: "已阻止", 'manual-verification': '待人工验证' };
  return Object.hasOwn(statuses, verdict.resultCategory) ? statuses[verdict.resultCategory] : "失败";
}

export function verificationLabels(record) {
  if (!record.functionalVerification) return null;
  const protocol = record.protocolVerdict;
  const check = record.functionalVerification;
  const functional = !protocol?.passed ? '未完成'
    : check.kind === 'manual' ? '待人工验证'
      : check.verdict?.passed ? '通过'
        : check.verdict?.resultCategory === 'manual-verification' ? '待人工验证' : '失败';
  return {protocol: protocol ? (protocol.passed ? '协议应答通过' : '协议应答未通过') : '协议应答未执行', functional};
}

export function resultDiagnosticText(record) {
  const labels = verificationLabels(record);
  return [
    ...(labels ? [labels.protocol, `功能验证：${labels.functional}`] : [`结果分类：${resultCategoryLabel(record)}`]),
    record.resultStage ? `判定阶段：${record.resultStage}` : "",
    `判定说明：${record.message || record.error || "未提供判定说明"}`,
    record.diagnosticExpected ? `预期：${record.diagnosticExpected}` : "",
    record.diagnosticActual ? `实际：${record.diagnosticActual}` : "",
  ].filter(Boolean).join("\n");
}

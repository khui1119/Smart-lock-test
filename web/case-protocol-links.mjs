const copy = (value) => JSON.parse(JSON.stringify(value));
let linkedDraftSequence = 0;

export function protocolOperations(feature) {
  const definition = feature?.definition;
  const variants = definition?.operationVariants;
  if (!feature?.id || !Array.isArray(variants)) return [];
  return variants.filter((item) => item && typeof item.id === "string" && item.id.trim())
    .map((item) => ({ ...item, featureId: feature.id }));
}

export function operationForBuiltinCase(features, caseId, requiredCapabilities = []) {
  const matches = (features || []).flatMap((feature) => protocolOperations(feature)
    .filter((operation) => operation.id === caseId).map((operation) => ({ feature, operation })));
  if (matches.length === 1) return { ...matches[0], features: [matches[0].feature] };
  if (!matches.length) return null;
  const canonical = (value) => Array.isArray(value) ? `[${value.map(canonical).join(",")}]`
    : value && typeof value === "object" ? `{${Object.keys(value).sort().map((key) => `${JSON.stringify(key)}:${canonical(value[key])}`).join(",")}}`
      : JSON.stringify(value);
  const signature = ({ feature, operation }) => ({
    source: Object.fromEntries(["kind", "adapterId", "version"].map((key) => [key, feature.source?.[key]])),
    topics: { requestTopic: operation.requestTopic || feature.definition?.requestTopic || "",
      responseTopic: operation.responseTopic || feature.definition?.responseTopic || "" },
    operation: Object.fromEntries(Object.entries(operation).filter(([key]) => !["featureId", "label", "description"].includes(key))),
  });
  if (matches.some((item) => canonical(signature(item)) !== canonical(signature(matches[0])))) return null;
  const preferred = matches.filter(({ feature }) => requiredCapabilities.includes(feature.id));
  if (!preferred.length) return null;
  const selected = [...preferred].sort((a, b) => requiredCapabilities.indexOf(a.feature.id) - requiredCapabilities.indexOf(b.feature.id))[0];
  return { ...selected, features: matches.map(({ feature }) => feature) };
}

export function cleanBuiltinPresetRequest(value) {
  const request = value && typeof value === "object" && !Array.isArray(value) ? copy(value) : {};
  for (const key of ["direction", "protocolRevision", "protocolRevisionId", "featureRelease", "source", "revisionId"]) delete request[key];
  return request;
}

export function createProtocolLinkStep({ feature, operation, transport = feature?.transport, phase = "main", label }) {
  if (!feature || !operation || operation.featureId !== feature.id || !operation.id) {
    throw new Error("请选择当前已发布协议功能及其具体操作");
  }
  if (!new Set(["main", "cleanup"]).has(phase)) throw new Error("步骤阶段必须是 main 或 cleanup");
  const source = feature.source || {};
  if (!["published", "builtin"].includes(source.kind)) {
    throw new Error("只能关联当前型号已发布协议或内置生效协议");
  }
  if (source.kind === "published" && !(feature.featureRelease?.revisionId || source.revisionId)) {
    throw new Error("已发布协议功能缺少修订快照，请刷新当前型号的已发布协议");
  }
  const request = operation.request;
  const expectedResponse = operation.expectedResponse;
  if (!request || typeof request !== "object" || Array.isArray(request)
      || !expectedResponse || typeof expectedResponse !== "object" || Array.isArray(expectedResponse)) {
    throw new Error("协议操作缺少完整 request 或 expectedResponse，需先补齐并发布");
  }
  if (!new Set(["mqtt", "ble"]).has(String(transport).toLowerCase())) throw new Error("关联协议类型无效");
  const statusKey = String(transport).toLowerCase() === "ble" ? "statusHex" : "code";
  const expectedStatus = expectedResponse[statusKey];
  const statusValid = String(transport).toLowerCase() === "ble"
    ? /^0x[\da-f]{2}$/i.test(String(expectedStatus || ""))
    : /^\d{6}$/.test(String(expectedStatus || ""));
  if (!statusValid) {
    throw new Error(`协议操作缺少可审核的预期 ${statusKey}`);
  }
  const link = {
    featureId: feature.id,
    operationId: operation.id,
    transport: String(transport).toLowerCase(),
    source: { kind: source.kind || "published", adapterId: source.adapterId || "", version: source.version || "",
      ...(source.revisionId ? { revisionId: source.revisionId } : {}),
      ...(source.protocolRevisionId ? { protocolRevisionId: source.protocolRevisionId } : {}),
      ...(source.sourceReference ? { sourceReference: source.sourceReference } : {}) },
    revisionId: feature.featureRelease?.revisionId || source.revisionId || "builtin",
    protocolSnapshot: {
      request: copy(request),
      expectedResponse: copy(expectedResponse),
      requestTopic: String(operation.requestTopic || feature.definition?.requestTopic || ""),
      responseTopic: String(operation.responseTopic || feature.definition?.responseTopic || ""),
    },
  };
  return {
    order: 1,
    phase,
    ...(phase === "main" && /查询|回查|readback/i.test(label || operation.label || "") ? { role: "readback" } : {}),
    label: String(label || operation.label || operation.id),
    request: copy(request),
    expectedResponse: copy(expectedResponse),
    expectedStatus: copy(expectedStatus),
    passOnReceipt: false,
    protocolLink: link,
  };
}

export function createProtocolLinkedDraft({ modelId, transport, caseId, title, steps, sourceCaseId }) {
  if (!modelId || !transport || !Array.isArray(steps) || !steps.length) throw new Error("协议关联草稿必须指定型号、协议类型和步骤");
  if (steps.some((step) => !step?.protocolLink || !step.request || !step.expectedResponse || !step.expectedStatus)) {
    throw new Error("每个关联步骤都必须保留稳定操作引用、完整请求和明确预期");
  }
  const links = steps.map((step) => copy(step.protocolLink));
  const first = links[0];
  if (links.some((link) => link.transport !== transport || link.source.kind !== first.source.kind
      || link.source.adapterId !== first.source.adapterId || link.source.version !== first.source.version
      || link.source.revisionId !== first.source.revisionId || link.source.protocolRevisionId !== first.source.protocolRevisionId)) {
    throw new Error("一个用例流程只能关联当前型号和同一协议版本的操作");
  }
  const builtin = first.source.kind === "builtin";
  const adapterId = first.source.adapterId || (builtin ? `overseas-lock-${transport}` : "");
  const version = first.source.version || (builtin ? "legacy" : "");
  const revisionId = builtin ? "builtin" : (first.source.revisionId || first.source.protocolRevisionId || first.revisionId);
  if (!adapterId || !version || !revisionId) throw new Error("协议来源缺少已发布版本身份");
  const normalizedSteps = steps.map((step, index) => ({ ...copy(step), order: index + 1 }));
  const stableId = String(sourceCaseId || caseId || "case").replace(/[^a-zA-Z0-9._-]/g, "-");
  return {
    caseId: `linked.${transport}.${modelId}.${stableId}.${Date.now().toString(36)}.${(++linkedDraftSequence).toString(36)}`,
    ...(sourceCaseId ? { sourceCaseId: String(sourceCaseId) } : {}),
    title: String(title || "协议关联用例"),
    caseType: "workflow",
    status: "draft",
    executable: false,
    passOnReceipt: false,
    transport,
    modelId,
    adapterId,
    protocolVersion: version,
    protocolRevisionId: revisionId,
    sourceReference: builtin ? "builtin" : (first.source.sourceReference || first.source.adapterId),
    workflowSteps: normalizedSteps,
    protocolLinks: links,
    failurePolicy: "stop",
    timeoutPolicy: "fail",
  };
}

const CATEGORY_RULES = [
  ["配置查询", /(?:配置|config).*(?:查询|读取|获取|回查|read|query)|(?:getconfig)/i],
  ["配置修改", /(?:配置|config).*(?:修改|设置|写入|write|set)|(?:setconfig)/i],
  ["权限管理", /权限|密码|白名单|指纹|卡片|permission|credential/i],
  ["远程控制", /开锁|关锁|重启|控制|control|unlock|lock/i],
  ["固件升级", /升级|固件|firmware|upgrade/i],
];

export function classifyCase(item) {
  const explicit = String(item?.category || "").trim();
  if (explicit && explicit !== "未分类" && explicit !== "待分类") {
    return explicit === "配置设置" ? "配置修改" : explicit;
  }
  const text = [item?.title, item?.id, item?.detail, item?.raw?.category].filter(Boolean).join(" ");
  return CATEGORY_RULES.find(([, pattern]) => pattern.test(text))?.[0] || "其他";
}

import { protocolCaseCategory } from './management-categories.mjs';

export function generatedExecutionReason(item) {
  if (item.protocolLink || item.protocolLinks || item.reviewRequired) return '关联流程需要专用执行器或重新审核';
  if (item.transport !== 'mqtt' || item.caseType !== 'single') return '此用例需要流程、监听或 BLE 专用执行器';
  if (item.review?.status !== 'confirmed') return '请先在用例管理审核此用例';
  if (item.requiresSpecification || item.reviewRequirements?.length) return '请求、预期或执行条件尚未完整';
  if (!item.request || typeof item.request !== 'object' || Array.isArray(item.request)
      || item.expectedResponse?.code == null || !item.requestTopic || !item.responseTopic) return '缺少请求、预期 Code 或 Topic';
  if (item.request.uuid !== '{{uuid}}' || item.request.serialNo !== '{{serialNo}}') return '请使用当前设备 UUID 和动态流水号';
  if (item.request.sign) return '此用例需要动态签名规则';
  return '';
}

export function caseMatchesModelProtocol(item, profile, binding) {
  if (!profile) return false;
  if (item.custom && item.modelId !== profile.modelId) return false;
  if (item.generated) return item.modelId === profile.modelId && Boolean(binding)
    && item.adapterId === binding.adapterId && item.protocolVersion === binding.version
    && item.transport === binding.transport;
  // A published import replaces the built-in protocol; its old cases are not its tests.
  return !binding || Boolean(item.custom);
}

export function generatedAutomationCases(drafts, transport, modelId, catalog) {
  return drafts.filter(item => item.transport === transport && item.modelId === modelId).map(item => ({
    ...item, id: item.caseId, generated: true, defaultSelected: false,
    generatedExecutionReason: generatedExecutionReason(item),
    dangerous: true,
    category: protocolCaseCategory(item, catalog) || item.category || '协议生成用例',
    cmd: item.request?.cmd || item.featureId || '流程', direction: 'command',
    allowInvalid: item.expectedStatus === 'failure' || item.generation?.kind === 'negative',
    suites: ['protocol'], dependencies: [],
  }));
}

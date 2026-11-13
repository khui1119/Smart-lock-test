import { protocolCaseCategory, caseDangerous } from './management-categories.mjs';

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
    generatedExecutionReason: item.executionReason ?? '尚未取得服务端执行校验结果',
    dangerous: caseDangerous(item),
    category: protocolCaseCategory(item, catalog) || item.category || '协议生成用例',
    cmd: item.request?.cmd || item.featureId || '流程', direction: item.direction === 'event' ? 'event' : 'command',
    allowInvalid: item.expectedStatus === 'failure' || item.generation?.kind === 'negative',
    suites: ['protocol'], dependencies: item.crud?.dependencies || [], orderAfter: item.crud?.orderAfter || [],
  }));
}

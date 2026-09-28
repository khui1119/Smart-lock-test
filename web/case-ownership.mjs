export function hiddenCaseKey(modelId, caseId) {
  return `${modelId}::${caseId}`;
}

export function isCaseHidden(hiddenIds, modelId, caseId) {
  return hiddenIds.includes(caseId) || Boolean(modelId && hiddenIds.includes(hiddenCaseKey(modelId, caseId)));
}

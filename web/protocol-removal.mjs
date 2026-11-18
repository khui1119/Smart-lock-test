import { managementQuery } from './management-query.mjs';

let busy = false;
const allowed = () => globalThis.SMARTLOCK_CLOUD?.role !== 'user';
async function mutate(action, body, revision) {
  const response = await fetch(`/api/protocol-catalog/${action}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...body, revision, confirmed: true, responseMode: 'compact' }),
  });
  const result = await response.json();
  if (!response.ok || result.ok === false) throw new Error(result.error || `HTTP ${response.status}`);
}

export async function prepareModelCreation(modelId) {
  if (!allowed()) throw new Error('当前账号无权新增型号');
  const current = await managementQuery('recycle');
  const deleted = (current.catalog.recycleBin || []).find(row => row.kind === 'model' && row.modelId === modelId);
  if (!deleted) return { allowed: true, reset: false };
  if (!window.confirm(`重新创建型号“${modelId}”？\n将彻底清理旧型号、专属协议和所有账号下关联用例、审核记录及危险标记。旧数据无法恢复。\n其他型号共用的协议及历史报告保留。新型号创建后可重新导入协议。`)) return { allowed: false };
  await mutate('reset-model', { modelId }, current.revision);
  return { allowed: true, reset: true };
}

export async function removeModelProtocol({ modelId, transport, reference, clear = false }) {
  if (!allowed() || busy) return false;
  busy = true;
  try {
    const current = await managementQuery('recycle');
    const label = modelId ? `型号“${modelId}”下的 ${transport.toUpperCase()} 协议` : '这份未关联协议';
    if (!window.confirm(`${clear ? '清空' : '删除'}${label}？\n${modelId ? '型号保留，当前类型的关联用例、审核记录和危险标记会一并清理。' : ''}\n其他型号仍使用的协议和历史报告保留。此操作无法恢复，完成后可重新导入。`)) return false;
    await mutate(clear ? 'clear-protocols' : 'delete-protocol', { modelId, transport, reference }, current.revision);
    for (const event of ['profile-catalog-changed', 'protocol-catalog-changed', 'model-protocol-refresh']) {
      window.dispatchEvent(new CustomEvent(event));
    }
    return true;
  } finally {
    busy = false;
  }
}

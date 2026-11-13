import { documentHeading } from './protocol-document-labels.mjs';

export function caseFeatureCategory(item) {
  const raw = item.raw || item;
  const text = `${raw.featureId || raw.cmd || raw.command || ''} ${raw.request?.cmd || ''} ${raw.title || ''}`;
  if (/设备升级|固件.*升级|远程升级|upgradeFirmware|firmwareUpgrade/i.test(text)) return '设备升级';
  if (/远程控制|\bcontrol\b/i.test(text)) return '远程控制';
  if (/配置查询|getConfig/i.test(text)) return '配置查询';
  if (/配置修改|配置设置|setConfig/i.test(text)) return '配置修改';
  return '';
}

export function caseOutcome(item) {
  const raw = item.raw || item;
  if (raw.allowInvalid || raw.expectedStatus === 'failure' || raw.generation?.kind === 'negative') return '异常测试';
  if (raw.expectedStatus === 'unknown') return '待明确预期';
  return '正常测试';
}

const categoryOrder = ['配置查询', '配置修改', '人员管理类接口', '凭证管理接口', '权限管理', '权限管理接口', '密钥管理接口', '识别记录', '设备升级', '远程控制'];
const crudOrder = command => {
  const action = /^(insert|add|create|get|query|read|modify|update|del|delete|clear)(?=[A-Z._-])/.exec(String(command))?.[1];
  return ({insert: 0, add: 0, create: 0, get: 1, query: 1, read: 1, modify: 2, update: 2, del: 3, delete: 3, clear: 4})[action] ?? 5;
};
const collator = new Intl.Collator('zh-CN', { numeric: true });
export function automationCaseOrder(cases, terminalIds = []) {
  const rank = item => terminalIds.includes(item.id) ? terminalIds.indexOf(item.id) + 1 : 0;
  return [...cases].sort((a, b) => rank(a) - rank(b)
    || Number(Boolean(a.allowInvalid)) - Number(Boolean(b.allowInvalid)) || compareCases(a, b));
}
export function compareCases(left, right) {
  const category = item => item.displayCategory || item.category || '';
  const rank = name => categoryOrder.includes(name) ? categoryOrder.indexOf(name) : categoryOrder.length;
  const outcome = item => ['正常测试', '异常测试', '待明确预期'].indexOf(caseOutcome(item));
  const feature = item => { const raw = item.raw || item; return raw.featureId || raw.cmd || raw.command || item.title?.split(' · ')[0] || ''; };
  const value = item => { const raw = item.raw || item; return JSON.stringify(raw.request?.data?.command ?? raw.request?.data ?? raw.data ?? '') || ''; };
  return rank(category(left)) - rank(category(right)) || collator.compare(category(left), category(right))
    || outcome(left) - outcome(right) || crudOrder(feature(left)) - crudOrder(feature(right)) || collator.compare(String(feature(left)), String(feature(right)))
    || collator.compare(value(left), value(right)) || collator.compare(left.title || '', right.title || '')
    || collator.compare(left.id || left.caseId || '', right.id || right.caseId || '');
}

export function caseDangerous(item, flags = {}, modelId = '', transport = '') {
  const raw = item.raw || item;
  const marked = flags[JSON.stringify([modelId || raw.modelId, transport || raw.transport, item.id || raw.caseId])];
  return typeof marked === 'boolean' ? marked : typeof raw.dangerous === 'boolean' ? raw.dangerous
    : /^clear[A-Z]/.test(raw.featureId || raw.cmd || '') || ['设备升级', '远程控制'].includes(caseFeatureCategory(raw)) || /清空权限|删除权限/.test(raw.title || '');
}

export function featureCategory(feature) {
  return (Array.isArray(feature?.categoryPath) ? feature.categoryPath : [])
    .map(documentHeading).filter(Boolean).join(' / ');
}

export function protocolCaseCategory(draft, catalog = {}) {
  const dedicated = caseFeatureCategory(draft);
  if (dedicated) return dedicated;
  const protocol = (catalog?.published || []).find(item => item.transport === draft?.transport
    && item.adapterId === draft?.adapterId && item.version === draft?.protocolVersion);
  const features = protocol?.metadata?.features || [];
  const feature = features.find(item => item.id === draft?.featureId);
  if (feature) return featureCategory(feature) || feature.category || '';
  // Old examples may lack featureId; only use an unambiguous command in this version.
  const matches = features.filter(item => draft?.request?.cmd
    && (item.command === draft.request.cmd || item.id === draft.request.cmd));
  return matches.length === 1 ? featureCategory(matches[0]) : '';
}

const collapsed = new Set();
export function groupManagementRows(root, categories, scope, outcomes = []) {
  const rows = [...root.children];
  const groups = new Map();
  rows.forEach((row, index) => {
    const category = categories[index] || '未分类';
    if (!groups.has(category)) groups.set(category, []);
    groups.get(category).push(row);
  });
  root.replaceChildren();
  for (const [category, items] of groups) {
    const wrapper = document.createElement('li');
    wrapper.className = 'management-category';
    wrapper.setAttribute('role', 'listitem');
    const details = document.createElement('details');
    const key = `${root.id}:${scope}:${category}`;
    details.open = !collapsed.has(key);
    const summary = document.createElement('summary');
    summary.textContent = `${category}（本页 ${items.length} 条）`;
    const list = document.createElement('ul');
    list.className = 'management-category-items';
    list.setAttribute('role', 'list');
    if (outcomes.length) {
      for (const outcome of ['正常测试', '异常测试', '待明确预期']) {
        const children = items.filter(row => outcomes[rows.indexOf(row)] === outcome);
        if (!children.length) continue;
        const subgroup = document.createElement('li'); subgroup.className = 'management-subcategory';
        const nested = document.createElement('details'); nested.open = true;
        const heading = document.createElement('summary'); heading.textContent = `${outcome}（${children.length} 条）`;
        const body = document.createElement('ul'); body.className = 'management-category-items'; body.append(...children);
        nested.append(heading, body); subgroup.append(nested); list.append(subgroup);
      }
    } else list.append(...items);
    details.append(summary, list);
    details.addEventListener('toggle', () => {
      if (details.open) collapsed.delete(key); else collapsed.add(key);
    });
    wrapper.append(details);
    root.append(wrapper);
  }
}

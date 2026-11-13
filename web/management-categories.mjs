import { documentHeading } from './protocol-document-labels.mjs';

export function featureCategory(feature) {
  return (Array.isArray(feature?.categoryPath) ? feature.categoryPath : [])
    .map(documentHeading).filter(Boolean).join(' / ');
}

export function protocolCaseCategory(draft, catalog = {}) {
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
export function groupManagementRows(root, categories, scope) {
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
    list.append(...items);
    details.append(summary, list);
    details.addEventListener('toggle', () => {
      if (details.open) collapsed.delete(key); else collapsed.add(key);
    });
    wrapper.append(details);
    root.append(wrapper);
  }
}

import { renderBase64Input } from "./base64-input.mjs";
import { documentHeading, documentLocation } from './protocol-document-labels.mjs';
import { renderUpgradeConfigReuse } from "./upgrade-config-reuse.mjs";
// Dedicated draft view. Imported metadata stays intact behind the editable fields.
const node = (tag, text) => { const value = document.createElement(tag); if (text != null) value.textContent = text; return value; };
function control(root, label, value, change) {
  const row = node('label', label), input = node('input'); input.value = value ?? '';
  input.addEventListener('input', () => change(input.value)); row.append(input); root.append(row); return input;
}
function action(root, label, run) { const button = node('button', label); button.type = 'button'; button.addEventListener('click', run); root.append(button); }

function message(root, value, change, title, original) {
  const raw = node('textarea');
  raw.rows = 16;
  raw.spellcheck = false;
  raw.value = value == null ? original?.raw || '' : JSON.stringify(value, null, 2);
  raw.placeholder = '待补充：请填写文档中的完整 JSON 报文';
  raw.setAttribute('aria-label', `${title} JSON`);
  raw.dataset.reviewState = value == null ? 'pending' : '';
  const missing = node('p', '待补充：请填写完整 JSON 报文'); missing.className = 'protocol-pending-note'; missing.hidden = value != null;
  const error = node('p'); error.className = 'protocol-form-error'; error.setAttribute('role', 'alert');
  if (value == null && original?.raw) {
    const hint = '原文 JSON 有误，请直接修改下方内容。' + (original.error || '');
    raw.setCustomValidity(hint); raw.setAttribute('aria-invalid', 'true'); raw.dataset.reviewState = 'conflict';
    missing.hidden = true; error.textContent = hint;
  }
  raw.addEventListener('input', () => {
    try {
      const next = raw.value.trim() ? JSON.parse(raw.value) : null;
      raw.setCustomValidity(''); raw.setAttribute('aria-invalid', 'false'); error.textContent = '';
      raw.dataset.reviewState = next == null ? 'pending' : ''; missing.hidden = next != null; change(next);
    } catch {
      const hint = 'JSON 格式有误，请检查引号、逗号和括号。';
      raw.setCustomValidity(hint); raw.setAttribute('aria-invalid', 'true'); raw.dataset.reviewState = 'conflict'; missing.hidden = true; error.textContent = hint;
    }
  });
  root.append(raw, missing, error);
  return {
    read: () => raw.value.trim() ? JSON.parse(raw.value) : null,
    write: next => {
      raw.value = JSON.stringify(next, null, 2);
      raw.setCustomValidity(''); raw.setAttribute('aria-invalid', 'false'); error.textContent = '';
      raw.dataset.reviewState = ''; missing.hidden = true; change(next);
    },
  };
}

// Only resolve syntax errors with an unambiguous, complete edited request/reply pair.
export function reconcileCorrectedJsonEvidence(features, evidence) {
  const result = structuredClone(evidence);
  const object = value => value && typeof value === 'object' && !Array.isArray(value) && Object.keys(value).length;
  for (const item of Object.values(result)) {
    if (item.status === 'confirmed' && !item.autoResolvedJson) continue;
    const feature = features.find(row => item.conflictDetails?.startsWith(`${row.id} 原文示例不完整或 JSON 格式有误`));
    if (!feature) continue;
    const docs = feature.documentExamples || {};
    const operations = feature.operationVariants || [];
    const invalid = [...(docs.request || []), ...(docs.response || [])].filter(row => row.source === item.source && row.raw && row.error?.startsWith('JSON '));
    const op = operations[0];
    const selectedSuccess = feature.defaultResponseCode
      && invalid[0] && docs.request?.includes(invalid[0])
      && docs.response?.filter(row => row.value?.code === feature.defaultResponseCode).length === 1
      && op?.expectedResponse?.code === feature.defaultResponseCode;
    const complete = invalid.length === 1 && docs.request?.length === 1 && (docs.response?.length === 1 || selectedSuccess) && operations.length === 1
      && object(op?.request) && object(op?.expectedResponse)
      && !['serialNo', 'uuid', 'deviceSn', 'cmd'].some(key => key in op.request && key in op.expectedResponse && op.request[key] !== op.expectedResponse[key])
      && !/\.\.\.|…/.test(JSON.stringify([op.request, op.expectedResponse]));
    if (complete) {
      item.status = 'confirmed'; item.autoResolvedJson = true;
      item.resolution = '已根据当前编辑的完整收发 JSON 消除原文格式错误；原始文档保留供参考。';
    } else if (item.autoResolvedJson) {
      item.status = 'unknown'; delete item.autoResolvedJson; delete item.resolution;
    }
  }
  return result;
}

export function renderFunctionEditor({ byId, onChange }) {
  const read = (id, fallback) => JSON.parse(byId(id).value || fallback);
  const features = read('protocolFeatures', '[]'), mqtt = read('protocolMqttDetails', '{}');
  let examples = read('protocolExamples', '[]');
  const root = byId('protocolFeaturesForm'); root.replaceChildren();
  const statusRefreshers = [];
  const refreshStatuses = () => {
    const evidence = reconcileCorrectedJsonEvidence(features, read('protocolAdditionalEvidence', '{}'));
    byId('protocolAdditionalEvidence').value = JSON.stringify(evidence, null, 2);
    for (const [key, item] of Object.entries(evidence)) {
      if (item.autoResolvedJson && item.status === 'confirmed') byId(`protocol-review-${key.replaceAll('.', '-')}`)?.remove?.();
    }
    statusRefreshers.forEach(refresh => refresh());
    refreshCategories();
  };
  root.oninput = refreshStatuses; root.onchange = refreshStatuses; root.onclick = refreshStatuses;
  const commit = () => {
    for (const [id, value] of [['protocolFeatures', features], ['protocolMqttDetails', mqtt], ['protocolExamples', examples]]) byId(id).value = JSON.stringify(value, null, 2);
    refreshStatuses(); onChange();
  };
  const empty = node('p', '尚无协议功能，可以手动添加，或导入协议文档。');
  empty.hidden = features.length > 0; root.append(empty);
  const overview = node('p'); overview.className = 'protocol-category-overview'; root.append(overview);
  const list = node('div'); root.append(list);
  const categories = new Map(), featureCards = new Map();
  const categoryPath = feature => Array.isArray(feature.categoryPath) && feature.categoryPath.some(value => typeof value === 'string' && value.trim())
    ? feature.categoryPath.filter(value => typeof value === 'string' && value.trim()) : ['未分类'];
  const refreshCategories = () => {
    overview.textContent = `共 ${features.length} 个协议功能 · 按文档目录分组`;
    for (const category of categories.values()) {
      const members = features.filter(feature => category.members.has(feature));
      const pending = members.filter(feature => featureCards.get(feature)?.dataset.reviewState).length;
      category.group.hidden = !members.length;
      category.summary.textContent = `${documentHeading(category.title)} · ${members.length} 项${pending ? ` · ${pending} 项待处理` : ''}`;
    }
  };
  const categoryContainer = feature => {
    let parent = list;
    const path = categoryPath(feature);
    path.forEach((title, index) => {
      const key = JSON.stringify(path.slice(0, index + 1));
      if (!categories.has(key)) {
        const group = node('details'), summary = node('summary', title), body = node('div');
        group.className = 'protocol-function-category'; body.className = 'protocol-category-body';
        group.append(summary, body); parent.append(group);
        categories.set(key, {group, summary, body, title, members: new Set()});
      }
      const category = categories.get(key); category.members.add(feature); parent = category.body;
    });
    return parent;
  };
  const composer = node('section'); composer.hidden = true;
  action(root, '添加协议功能', () => { composer.hidden = false; name.focus(); });
  root.append(composer);
  const name = control(composer, '功能名称（例如：查询配置）', '', () => {});
  const identifier = control(composer, '功能标识（例如：getConfig，不可重复）', '', () => {});
  const categoryLabel = node('label', '所属分类'), categoryChoice = node('select');
  const paths = new Map(features.filter(feature => Array.isArray(feature.categoryPath) && feature.categoryPath.length).map(feature => [JSON.stringify(categoryPath(feature)), categoryPath(feature)]));
  paths.set('[]', ['未分类']);
  for (const [value, path] of paths) { const option = node('option', path.map(documentHeading).join(' / ')); option.value = value; categoryChoice.append(option); }
  categoryChoice.value = '[]'; categoryLabel.append(categoryChoice); composer.append(categoryLabel);
  const typeLabel = node('label', '功能类型'), kind = node('select');
  for (const text of ['指令', '主动上报']) { const option = node('option', text === '主动上报' ? '主动上报（无需平台回复）' : '指令（发送并接收回复）'); option.value = text; kind.append(option); }
  kind.value = '指令'; typeLabel.append(kind); composer.append(typeLabel);
  const error = node('p'); error.setAttribute('role', 'alert'); composer.append(error);
  action(composer, '添加并填写内容', () => {
    const id = identifier.value.trim(), label = name.value.trim();
    if (!label || !id) { error.textContent = '请填写功能名称和功能标识。'; return; }
    if (['__proto__', 'constructor', 'prototype'].includes(id) || /[\s\x00-\x1f]/.test(id)) { error.textContent = '功能标识不能包含空白或保留名称。'; return; }
    if (features.some(feature => feature.id === id)) { error.textContent = '这个功能标识已经存在，请使用其他标识。'; return; }
    const source = '人工补充协议功能';
    const event = kind.value === '主动上报';
    const feature = { id, label, source, categoryPath: JSON.parse(categoryChoice.value), interfaceType: kind.value, operationVariants: [{ id, label, source, request: null, expectedResponse: null, requestTopic: '', responseTopic: '' }], resultCodes: [] };
    const operation = feature.operationVariants[0];
    if (byId('protocolTransport').value.toLowerCase() === 'mqtt') {
      mqtt.topics ||= {};
      if (mqtt.topicMode === 'per_operation') {
        for (const direction of ['request', 'response']) mqtt.topics[`${id}.${direction}`] = { featureId: id, direction, label, value: '', source, status: event && direction === 'response' ? 'not_applicable' : 'unknown' };
      } else {
        // Shared topics are inherited; adding a function must not replace existing routing.
        operation.requestTopic = event ? '' : mqtt.topics.commandRequest?.value || '';
        operation.responseTopic = mqtt.topics[event ? 'eventRequest' : 'commandResponse']?.value || '';
      }
    }
    features.push(feature);
    if (!event) examples.push({ ...operation, featureId: id, title: label, expectedStatus: 'unknown', executable: false });
    commit(); empty.hidden = true; composer.hidden = true;
    name.value = ''; identifier.value = ''; error.textContent = '';
    const group = renderFeature(feature);
    for (let parent = group; parent; parent = parent.parentElement) if (parent.tagName === 'DETAILS') parent.open = true;
    group.scrollIntoView?.({ block: 'nearest' });
  });
  action(composer, '取消添加', () => { composer.hidden = true; error.textContent = ''; });
  function renderFeature(feature) {
    const group = node('details'); group.id = `protocol-feature-editor-${encodeURIComponent(feature.id)}`; group.className = 'protocol-function-card';
    const heading = node('summary', `${feature.label || feature.id} · ${feature.id}${feature.interfaceType === '主动上报' ? ' · 主动上报' : ''}`);
    const badge = node('span'); badge.className = 'protocol-review-badge'; heading.append(badge);
    group.append(heading); categoryContainer(feature).append(group); featureCards.set(feature, group);
    const refreshStatus = () => {
      const currentEvidence = read('protocolAdditionalEvidence', '{}');
      const questions = Object.values(currentEvidence).filter(item => item.status !== 'confirmed' && item.conflictDetails?.startsWith(`${feature.id} `));
      const controls = [...(group.querySelectorAll?.('[data-review-state]') || [])];
      const conflict = questions.some(item => item.status === 'conflict') || controls.some(item => item.dataset.reviewState === 'conflict');
      const codeRows = feature.resultCodes || operations.flatMap(item => item.resultCodes || []);
      const missingCodeMeaning = operations.some(item => !event && item.expectedResponse?.code != null && !codeRows.some(row => String(row.code) === String(item.expectedResponse.code) && row.meaning?.trim()));
      const pending = questions.length > 0 || missingCodeMeaning || controls.some(item => item.dataset.reviewState === 'pending');
      group.dataset.reviewState = conflict ? 'conflict' : pending ? 'pending' : '';
      badge.hidden = !conflict && !pending;
      badge.textContent = conflict ? '需修改' : pending ? '待补充' : '';
    };
    statusRefreshers.push(refreshStatus);
    const removal = node('div'); group.append(removal);
    const confirm = node('div'); confirm.hidden = true;
    action(removal, '删除功能', () => { confirm.hidden = false; });
    confirm.append(node('p', '删除此功能及其专属 Topic、收发示例和结果码，保存草稿后生效。'));
    action(confirm, '确认删除', () => {
      const index = features.indexOf(feature); if (index < 0) return;
      features.splice(index, 1);
      const operationIds = new Set((feature.operationVariants || []).map(item => item.id));
      examples = examples.filter(item => item.featureId !== feature.id && (item.featureId || !operationIds.has(item.id)));
      if (mqtt.topicMode === 'per_operation') {
        for (const [key, item] of Object.entries(mqtt.topics || {})) {
          if (item.featureId === feature.id || key === `${feature.id}.request` || key === `${feature.id}.response`) delete mqtt.topics[key];
        }
      }
      for (const key of ['requestParameters', 'responseParameters', 'resultCodes']) {
        if (Array.isArray(mqtt[key])) mqtt[key] = mqtt[key].filter(item => item.scope !== feature.id);
      }
      // Read current evidence, since other cards may have been edited since rendering.
      const currentEvidence = read('protocolAdditionalEvidence', '{}');
      for (const [key, item] of Object.entries(currentEvidence)) {
        if (item.featureId === feature.id || item.conflictDetails?.startsWith(`${feature.id} `)) {
          delete currentEvidence[key];
          byId(`protocol-review-${key.replaceAll('.', '-')}`)?.remove?.();
        }
      }
      byId('protocolAdditionalEvidence').value = JSON.stringify(currentEvidence, null, 2);
      commit(); group.remove(); empty.hidden = features.length > 0;
    });
    action(confirm, '取消删除', () => { confirm.hidden = true; }); removal.append(confirm);
    const event = feature.interfaceType === '主动上报';
    const issues = node('div'); issues.id = `protocol-feature-issues-${encodeURIComponent(feature.id)}`; group.append(issues);
    const operations = feature.operationVariants?.length ? feature.operationVariants : [{ id: feature.id, label: feature.label, request: event ? null : feature.documentExamples?.request?.[0]?.value ?? null, expectedResponse: event ? feature.documentExamples?.request?.[0]?.value ?? null : feature.documentExamples?.response?.length === 1 ? feature.documentExamples.response[0].value : null, ...(event && feature.ackRequired ? { ackResponse: feature.documentExamples?.response?.length === 1 ? feature.documentExamples.response[0].value : null } : {}) }];
    const exampleLinks = new Map(operations.map(operation => [operation, examples.find(item => item.featureId === feature.id && (item.id === operation.id || JSON.stringify(item.request) === JSON.stringify(operation.request)))]));
    const sync = operation => {
      feature.operationVariants = operations;
      if (!event) {
        let example = exampleLinks.get(operation);
        if (!example && operations.length === 1) example = examples.find(item => item.featureId === feature.id);
        if (!example) { example = { id: operation.id, featureId: feature.id, title: operation.label || feature.label, expectedStatus: 'unknown', executable: false }; examples.push(example); exampleLinks.set(operation, example); }
        Object.assign(example, { request: operation.request, expectedResponse: operation.expectedResponse, expectedStatus: operation.expectedStatus ?? example.expectedStatus, requestTopic: operation.requestTopic, responseTopic: operation.responseTopic, resultCodes: operation.resultCodes, source: operation.source || feature.source || '人工修改' });
      }
      commit();
    };
    if (feature.defaultResponseCode) group.append(node('p', `导入时已选用成功回复（${feature.defaultResponseCode}）。示例 UUID、流水号跟随请求；具体返回数据可在用例中调整。`));
    if (feature.failureResponses?.length) {
      const failures = node('details'); failures.append(node('summary', `异常回复参考 · ${feature.failureResponses.length} 种`));
      failures.append(node('p', '仅供异常用例设置预期使用；不会把正常请求自动生成成失败用例。'));
      for (const reply of feature.failureResponses) {
        failures.append(node('h4', `${reply.value?.code || ''} · ${reply.meaning || ''}`));
        failures.append(node('pre', JSON.stringify(reply.value, null, 2)));
      }
      group.append(failures);
    }
    const editedResponse = (operation, key) => {
      if (key !== 'expectedResponse' || event) return;
      feature.responseSelectionEdited = true;
      if (operation.responseCode && operation.expectedResponse?.code !== operation.responseCode) operation.expectedStatus = 'unknown';
    };
    if (event) group.append(node('p', feature.ackRequired ? '设备主动上报；文档要求平台回复 ACK，请分别填写上报内容和平台回复。' : '设备主动发送给平台，无需补充平台回复。'));
    const topic = (parent, direction, label) => {
      const key = mqtt.topicMode === 'per_operation' ? `${feature.id}.${direction}` : event ? direction === 'request' ? 'eventRequest' : 'eventResponse' : direction === 'request' ? 'commandRequest' : 'commandResponse';
      const item = mqtt.topics?.[key];
      const fallback = direction === 'request' && !event ? operations[0].requestTopic : event && direction === 'response' ? operations[0].ackTopic : operations[0].responseTopic;
      const input = control(parent, label, item?.value ?? fallback, next => {
        mqtt.topics ||= {}; mqtt.topics[key] = { ...item, value: next, source: item?.source || feature.source || '人工填写', status: next.trim() ? 'confirmed' : 'unknown' };
        for (const candidate of features) {
          const matches = mqtt.topicMode === 'per_operation' ? candidate === feature : (candidate.interfaceType === '主动上报') === event;
          if (!matches) continue;
          for (const operation of candidate === feature ? operations : candidate.operationVariants || []) {
            operation[event ? direction === 'request' ? 'responseTopic' : 'ackTopic' : direction === 'request' ? 'requestTopic' : 'responseTopic'] = next;
            for (const example of examples.filter(value => value.featureId === candidate.id)) example[event ? direction === 'request' ? 'responseTopic' : 'ackTopic' : direction === 'request' ? 'requestTopic' : 'responseTopic'] = next;
          }
        }
        feature.operationVariants = operations; commit();
        // A shared topic has one value even when displayed under several functions.
        for (const other of root.querySelectorAll?.('[data-shared-topic]') || []) if (other.dataset.sharedTopic === key) other.value = next;
      });
      input.dataset.sharedTopic = key;
      const updateTopicState = () => { input.dataset.reviewState = input.value.trim() || mqtt.topics?.[key]?.status === 'not_applicable' ? '' : 'pending'; };
      updateTopicState(); statusRefreshers.unshift(updateTopicState);
      input.placeholder = item?.status === 'not_applicable' ? '文档说明：无需此 Topic' : '待补充：填写文档中的 Topic';
    };
    if (byId('protocolTransport').value.toLowerCase() === 'mqtt') {
      topic(group, 'request', event ? '接收 Topic（设备上报到哪里）' : '发送 Topic（发到哪里）');
      if (!event || feature.ackRequired) topic(group, 'response', event ? '平台回复 Topic（ACK 发到哪里）' : '接收 Topic（从哪里收回复）');
    }
    for (const [index, operation] of operations.entries()) {
      const block = node('section'); group.append(block);
      if (operations.length > 1) block.append(node('h4', `${index + 1}. ${operation.label || '收发组合'}`));
      const columns = node('div'); columns.className = 'protocol-pair-overview'; block.append(columns);
      for (const [key, title] of [['request', '发送内容'], ['expectedResponse', event ? '接收内容（设备上报）' : '接收内容（预期回复）'], ...(event && feature.ackRequired ? [['ackResponse', '平台回复内容（ACK）']] : [])]) {
        if (event && key === 'request') continue;
        const panel = node('section'); panel.append(node('h4', title)); columns.append(panel);
        const options = feature.documentExamples?.[key === 'request' ? 'request' : event && key === 'expectedResponse' ? 'request' : 'response'] || [];
        let original = operation[key] == null ? options.find(item => item.raw) : null;
        if (options.length > 1 && !operation.responseCode) {
          const choice = node('select'), empty = node('option', '从文档示例选择对应内容'); empty.value = ''; choice.append(empty);
          options.forEach((item, number) => { const option = node('option', `示例 ${number + 1} · ${documentLocation(feature, item.source)}`); option.value = String(number); choice.append(option); });
          choice.setAttribute('aria-label', `选择${title}`);
          choice.addEventListener('change', () => { if (choice.value === '') return; original = options[Number(choice.value)]; operation[key] = structuredClone(original.value); editedResponse(operation, key); sync(operation); draw(); });
          panel.append(choice);
        }
        const editor = node('div'); panel.append(editor);
        const draw = () => {
          editor.replaceChildren();
          const json = message(editor, operation[key], next => { operation[key] = next; editedResponse(operation, key); sync(operation); }, title, original);
          const transport = byId('protocolTransport').value.toLowerCase();
          if (key === 'request' && ['mqtt', 'ble'].includes(transport)) for (const render of [renderBase64Input, renderUpgradeConfigReuse]) render(editor, {
            transport, readRequest: json.read, writeRequest: json.write,
            isReadOnly: () => globalThis.SMARTLOCK_CLOUD?.role === 'user',
          });
        }; draw();
      }
    }
    const codes = node('section'); codes.append(node('h4', '结果码（收到这个值代表什么）')); group.append(codes);
    const rows = node('div'); codes.append(rows);
    let resultCodes = structuredClone(feature.resultCodes || operations[0]?.resultCodes || (mqtt.resultCodes || []).filter(item => item.scope === feature.id));
    const saveCodes = () => {
      feature.resultCodes = resultCodes;
      for (const operation of operations) { operation.resultCodes = resultCodes; sync(operation); }
      mqtt.resultCodes = [...(mqtt.resultCodes || []).filter(item => item.scope !== feature.id), ...resultCodes.map(item => ({ ...item, scope: feature.id }))]; commit();
    };
    const drawCodes = () => {
      rows.replaceChildren();
      if (!resultCodes.length) rows.append(node('p', '尚未填写结果码含义，可按文档补充。'));
      resultCodes.forEach((item, index) => {
        const row = node('div'); row.className = 'protocol-result-row'; rows.append(row);
        const code = control(row, '结果码', item.code, next => { item.code = next; code.dataset.reviewState = next.trim() ? '' : 'pending'; saveCodes(); });
        const meaning = control(row, '含义（例如：成功、参数错误）', item.meaning, next => { item.meaning = next; meaning.dataset.reviewState = next.trim() ? '' : 'pending'; saveCodes(); });
        code.dataset.reviewState = String(item.code || '').trim() ? '' : 'pending';
        meaning.dataset.reviewState = String(item.meaning || '').trim() ? '' : 'pending';
        action(row, '删除此结果码', () => { resultCodes.splice(index, 1); saveCodes(); drawCodes(); });
      });
      refreshStatus();
    };
    action(codes, '添加结果码', () => { resultCodes.push({ code: '', meaning: '', source: feature.source || '人工填写' }); saveCodes(); drawCodes(); }); drawCodes();
    refreshStatuses(); return group;
  }
  features.forEach(renderFeature);
  refreshCategories();
}

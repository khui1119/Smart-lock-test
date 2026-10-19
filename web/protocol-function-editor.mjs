// Dedicated draft view. Imported metadata stays intact behind the editable fields.
const node = (tag, text) => { const value = document.createElement(tag); if (text != null) value.textContent = text; return value; };
function control(root, label, value, change) {
  const row = node('label', label), input = node('input'); input.value = value ?? '';
  input.addEventListener('input', () => change(input.value)); row.append(input); root.append(row); return input;
}
function action(root, label, run) { const button = node('button', label); button.type = 'button'; button.addEventListener('click', run); root.append(button); }

function message(root, value, change, parameters = []) {
  const body = node('div'); root.append(body);
  const render = () => {
    body.replaceChildren();
    const walk = (parent, current, path, save) => {
      if (current && typeof current === 'object') {
        for (const [key, item] of Object.entries(current)) {
          const name = path ? `${path}.${key}` : key;
          walk(parent, item, name, next => { current[key] = next; save(current); });
        }
      } else {
        const description = parameters.find(item => item.name === path.split('.').at(-1))?.description;
        const label = `${path || '内容'}${description ? ` · ${description}` : ''}`;
        if (typeof current === 'boolean' || current === null) {
          const row = node('label', label), select = node('select');
          for (const [key, text] of current === null ? [['null', '空值']] : [['true', '是'], ['false', '否']]) {
            const option = node('option', text); option.value = key; select.append(option);
          }
          select.value = String(current); select.addEventListener('change', () => save(select.value === 'null' ? null : select.value === 'true')); row.append(select); parent.append(row);
        } else {
          const input = control(parent, label, current, next => {
            const valid = typeof current !== 'number' || (next.trim() !== '' && Number.isFinite(Number(next)));
            input.setCustomValidity(valid ? '' : '请填写数字');
            if (valid) save(typeof current === 'number' ? Number(next) : next);
          });
          if (typeof current === 'number') { input.type = 'number'; input.step = 'any'; }
        }
      }
    };
    if (value == null) body.append(node('p', '待补充：文档没有明确内容，请在“编辑完整报文”中填写。'));
    else if (typeof value === 'object' && !Object.keys(value).length) body.append(node('p', '当前内容为空。'));
    else walk(body, value, '', next => { value = next; raw.value = JSON.stringify(value, null, 2); change(value); });
  };
  const advanced = node('details'); advanced.append(node('summary', '编辑完整报文（添加或删除字段）'));
  const raw = node('textarea'); raw.rows = 7; raw.value = value == null ? '' : JSON.stringify(value, null, 2);
  raw.setAttribute('aria-label', '完整报文 JSON');
  raw.addEventListener('input', () => {
    try { const next = JSON.parse(raw.value); raw.setCustomValidity(''); value = next; change(value); render(); }
    catch { raw.setCustomValidity('报文格式不完整，请检查引号、逗号和括号'); }
  }); advanced.append(raw); root.append(advanced); render();
}

export function renderFunctionEditor({ byId, onChange }) {
  const read = (id, fallback) => JSON.parse(byId(id).value || fallback);
  const features = read('protocolFeatures', '[]'), mqtt = read('protocolMqttDetails', '{}');
  const evidence = read('protocolAdditionalEvidence', '{}');
  let examples = read('protocolExamples', '[]');
  const root = byId('protocolFeaturesForm'); root.replaceChildren();
  const commit = () => {
    for (const [id, value] of [['protocolFeatures', features], ['protocolMqttDetails', mqtt], ['protocolExamples', examples]]) byId(id).value = JSON.stringify(value, null, 2);
    onChange();
  };
  if (!features.length) root.append(node('p', '尚未提取到协议功能，请导入包含功能和收发示例的文档。'));
  for (const feature of features) {
    const group = node('details'); group.id = `protocol-feature-editor-${encodeURIComponent(feature.id)}`; group.className = 'protocol-function-card';
    const unresolved = Object.values(evidence).some(item => item.status !== 'confirmed' && item.conflictDetails?.startsWith(`${feature.id} `));
    group.append(node('summary', `${feature.label || feature.id} · ${feature.id}${feature.interfaceType === '主动上报' ? ' · 主动上报' : ''}${unresolved ? ' · 待补充' : ''}`)); root.append(group);
    const event = feature.interfaceType === '主动上报';
    const issues = node('div'); issues.id = `protocol-feature-issues-${encodeURIComponent(feature.id)}`; group.append(issues);
    const operations = feature.operationVariants?.length ? feature.operationVariants : [{ id: feature.id, label: feature.label, request: event ? null : feature.documentExamples?.request?.[0]?.value ?? null, expectedResponse: event ? feature.documentExamples?.request?.[0]?.value ?? null : feature.documentExamples?.response?.length === 1 ? feature.documentExamples.response[0].value : null }];
    const exampleLinks = new Map(operations.map(operation => [operation, examples.find(item => item.featureId === feature.id && (item.id === operation.id || JSON.stringify(item.request) === JSON.stringify(operation.request)))]));
    const sync = operation => {
      feature.operationVariants = operations;
      if (!event) {
        let example = exampleLinks.get(operation);
        if (!example && operations.length === 1) example = examples.find(item => item.featureId === feature.id);
        if (!example) { example = { id: operation.id, featureId: feature.id, title: operation.label || feature.label, expectedStatus: 'unknown', executable: false }; examples.push(example); exampleLinks.set(operation, example); }
        Object.assign(example, { request: operation.request, expectedResponse: operation.expectedResponse, requestTopic: operation.requestTopic, responseTopic: operation.responseTopic, resultCodes: operation.resultCodes, source: operation.source || feature.source || '人工修改' });
      }
      commit();
    };
    if (event) group.append(node('p', '设备主动发送给平台，只需填写接收内容。'));
    const topic = (parent, direction, label) => {
      const key = mqtt.topicMode === 'per_operation' ? `${feature.id}.${direction}` : event ? 'eventRequest' : direction === 'request' ? 'commandRequest' : 'commandResponse';
      const item = mqtt.topics?.[key];
      const fallback = direction === 'request' && !event ? operations[0].requestTopic : operations[0].responseTopic;
      const input = control(parent, label, item?.value ?? fallback, next => {
        mqtt.topics ||= {}; mqtt.topics[key] = { ...item, value: next, source: item?.source || feature.source || '人工填写', status: next.trim() ? 'confirmed' : 'unknown' };
        for (const candidate of features) {
          const matches = mqtt.topicMode === 'per_operation' ? candidate === feature : (candidate.interfaceType === '主动上报') === event;
          if (!matches) continue;
          for (const operation of candidate === feature ? operations : candidate.operationVariants || []) {
            operation[direction === 'request' && !event ? 'requestTopic' : 'responseTopic'] = next;
            for (const example of examples.filter(value => value.featureId === candidate.id)) example[direction === 'request' && !event ? 'requestTopic' : 'responseTopic'] = next;
          }
        }
        feature.operationVariants = operations; commit();
        // A shared topic has one value even when displayed under several functions.
        for (const other of root.querySelectorAll?.('[data-shared-topic]') || []) if (other.dataset.sharedTopic === key) other.value = next;
      });
      input.dataset.sharedTopic = key;
      input.placeholder = item?.status === 'not_applicable' ? '文档说明：无需此 Topic' : '待补充：填写文档中的 Topic';
    };
    if (byId('protocolTransport').value.toLowerCase() === 'mqtt') {
      topic(group, 'request', event ? '接收 Topic（设备上报到哪里）' : '发送 Topic（发到哪里）');
      if (!event) topic(group, 'response', '接收 Topic（从哪里收回复）');
    }
    for (const [index, operation] of operations.entries()) {
      const block = node('section'); group.append(block);
      if (operations.length > 1) block.append(node('h4', `${index + 1}. ${operation.label || '收发组合'}`));
      const columns = node('div'); columns.className = 'protocol-pair-overview'; block.append(columns);
      for (const [key, title, parameters] of [['request', '发送内容', mqtt.requestParameters], ['expectedResponse', event ? '接收内容' : '接收内容（预期回复）', mqtt.responseParameters]]) {
        if (event && key === 'request') continue;
        const panel = node('section'); panel.append(node('h4', title)); columns.append(panel);
        const options = feature.documentExamples?.[key === 'request' ? 'request' : event ? 'request' : 'response'] || [];
        if (options.length > 1) {
          const choice = node('select'), empty = node('option', '从文档示例选择对应内容'); empty.value = ''; choice.append(empty);
          options.forEach((item, number) => { const option = node('option', `示例 ${number + 1} · ${item.source || '原文'}`); option.value = String(number); choice.append(option); });
          choice.setAttribute('aria-label', `选择${title}`);
          choice.addEventListener('change', () => { if (choice.value === '') return; operation[key] = structuredClone(options[Number(choice.value)].value); sync(operation); editor.replaceChildren(); message(editor, operation[key], next => { operation[key] = next; sync(operation); }, parameters); });
          panel.append(choice);
        }
        const editor = node('div'); panel.append(editor);
        const draw = () => { editor.replaceChildren(); message(editor, operation[key], next => { operation[key] = next; sync(operation); }, parameters); }; draw();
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
        control(row, '结果码', item.code, next => { item.code = next; saveCodes(); });
        control(row, '含义（例如：成功、参数错误）', item.meaning, next => { item.meaning = next; saveCodes(); });
        action(row, '删除此结果码', () => { resultCodes.splice(index, 1); saveCodes(); drawCodes(); });
      });
    };
    action(codes, '添加结果码', () => { resultCodes.push({ code: '', meaning: '', source: feature.source || '人工填写' }); saveCodes(); drawCodes(); }); drawCodes();
  }
}

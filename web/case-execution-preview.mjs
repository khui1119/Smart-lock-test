export function renderCaseExecutionPreview(root, preview) {
  root.replaceChildren();
  root.hidden = !preview;
  if (!preview) return;
  const text = (parent, tag, value) => {
    const node = document.createElement(tag);
    node.textContent = value;
    parent.append(node);
    return node;
  };
  text(root, 'h3', '执行流程与逻辑闭环');
  text(root, 'p', preview.summary);
  const list = document.createElement('div');
  list.className = 'case-execution-steps';
  for (const [index, step] of preview.steps.entries()) {
    const row = document.createElement('section');
    row.className = 'case-execution-step';
    text(row, 'h4', `步骤 ${index + 1} · ${step.title}`);
    if (step.condition) text(row, 'p', step.condition).className = 'case-execution-condition';
    if (step.description) text(row, 'p', step.description);
    const messages = document.createElement('div');
    messages.className = 'case-execution-messages';
    for (const [label, topic, payload] of [
      [preview.kind === 'event' ? '设备上报' : '发送', step.requestTopic, step.request],
      [preview.kind === 'event' ? '平台回复' : '预期返回', step.responseTopic, step.expectedResponse],
    ]) {
      const message = document.createElement('section');
      text(message, 'h5', label);
      if (topic) text(message, 'p', `Topic ${topic}`);
      text(message, 'pre', payload == null ? '协议未声明报文' : JSON.stringify(payload, null, 2));
      messages.append(message);
    }
    row.append(messages);
    list.append(row);
  }
  root.append(list);
  for (const note of preview.notes) text(root, 'p', note);
}

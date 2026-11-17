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
  const list = document.createElement('ol');
  for (const step of preview.steps) {
    const row = document.createElement('li');
    text(row, 'strong', step.title);
    text(row, 'p', step.description);
    if (step.requests?.length) {
      const detail = document.createElement('details');
      text(detail, 'summary', '查看此步骤的协议报文');
      for (const request of step.requests) {
        text(detail, 'p', request.title);
        text(detail, 'pre', JSON.stringify(request, null, 2));
      }
      row.append(detail);
    }
    list.append(row);
  }
  root.append(list);
  for (const note of preview.notes) text(root, 'p', note);
}

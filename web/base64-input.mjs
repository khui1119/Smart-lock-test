import { upgradeRequestFields } from './upgrade-config-reuse.mjs';

export function encodeBase64(bytes) {
  let binary = '';
  for (let i = 0; i < bytes.length; i += 32768) binary += String.fromCharCode(...bytes.subarray(i, i + 32768));
  return btoa(binary);
}

export function fillBase64(request, path, value) {
  if (!path?.length || !upgradeRequestFields(request).some(row => JSON.stringify(row.path) === JSON.stringify(path)))
    throw new Error('请选择已有的 JSON 字段；字段已变化时，请重新展开此工具。');
  const next = structuredClone(request);
  let target = next;
  for (const part of path.slice(0, -1)) target = target[part];
  target[path.at(-1)] = value;
  return next;
}

export function renderBase64Input(parent, { readRequest, writeRequest, isReadOnly = () => false }) {
  const node = (tag, text) => { const el = document.createElement(tag); if (text != null) el.textContent = text; return el; };
  const group = node('details'); group.append(node('summary', '填入 Base64 数据'));
  const body = node('div'); group.append(body); parent.append(group);
  group.addEventListener('toggle', () => {
    if (!group.open) return;
    body.replaceChildren();
    if (isReadOnly()) { body.append(node('p', '当前内容不可编辑。')); return; }
    body.append(node('p', '将文件或文本转为 Base64，填入后请保存。图片须符合协议的格式、尺寸要求；不生成照片特征值。'));
    const labeled = (title, input) => { const label = node('label', title); input.setAttribute('aria-label', title); label.append(input); body.append(label); return input; };
    const mode = labeled('数据来源', node('select'));
    for (const [value, text] of [['file', '图片或文件'], ['text', '文本（UTF-8）']]) mode.append(Object.assign(node('option', text), { value }));
    mode.value = 'file';
    const file = labeled('选择文件', node('input')); file.type = 'file';
    const text = labeled('输入文本', node('textarea'));
    const switchMode = () => { (file.parentElement || file).hidden = mode.value !== 'file'; (text.parentElement || text).hidden = mode.value !== 'text'; };
    mode.addEventListener('change', switchMode); switchMode();
    const destination = labeled('填入字段', node('select'));
    destination.append(Object.assign(node('option', '请选择字段（数组下标从 0 开始）'), { value: '' }));
    const status = node('p'); status.setAttribute('role', 'status');
    try {
      const rows = upgradeRequestFields(readRequest());
      for (const row of rows) destination.append(Object.assign(node('option', row.label), { value: JSON.stringify(row.path) }));
      const matches = rows.filter(row => /base64/i.test(row.name));
      destination.value = matches.length === 1 ? JSON.stringify(matches[0].path) : '';
    } catch { status.textContent = '请先修正 JSON 格式，再重新展开此工具。'; }
    const apply = node('button', '转换并填入 JSON'); apply.type = 'button'; body.append(apply, status);
    apply.addEventListener('click', async () => {
      if (isReadOnly() || apply.disabled) return;
      apply.disabled = true;
      try {
        if (!destination.value) throw new Error('请选择要填入的字段；没有对应字段时，请先在 JSON 中添加。');
        const before = readRequest(), path = JSON.parse(destination.value);
        let bytes;
        if (mode.value === 'file') {
          const selected = file.files?.[0];
          if (!selected) throw new Error('请先选择文件。');
          if (!selected.size || selected.size > 10 * 1024 * 1024) throw new Error('请选择非空且不超过 10 MB 的文件。');
          bytes = new Uint8Array(await selected.arrayBuffer());
        } else {
          bytes = new TextEncoder().encode(text.value);
          if (!bytes.length || bytes.length > 10 * 1024 * 1024) throw new Error('请输入非空且不超过 10 MB 的文本。');
        }
        if (isReadOnly()) return;
        if (JSON.stringify(before) !== JSON.stringify(readRequest())) throw new Error('读取文件期间 JSON 已变化，请重新点击填入。');
        writeRequest(fillBase64(before, path, encodeBase64(bytes)));
        status.textContent = `已填入 ${path.join('.')}（原始数据 ${bytes.length} 字节），请保存当前编辑。`;
      } catch (error) { status.textContent = error.message; }
      finally { apply.disabled = false; }
    });
  });
  return group;
}

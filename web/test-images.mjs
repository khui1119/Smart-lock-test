export function encodeBase64(bytes) {
  let binary = '';
  for (let i = 0; i < bytes.length; i += 32768) binary += String.fromCharCode(...bytes.subarray(i, i + 32768));
  return btoa(binary);
}

export function imageData(bytes) {
  if (!bytes.length || bytes.length > 10 * 1024 * 1024) throw new Error('图片须非空且不超过 10 MB。');
  const jpeg = bytes[0] === 255 && bytes[1] === 216 && bytes[2] === 255;
  const png = [137,80,78,71,13,10,26,10].every((v, i) => bytes[i] === v);
  const webp = String.fromCharCode(...bytes.slice(0, 4)) === 'RIFF' && String.fromCharCode(...bytes.slice(8, 12)) === 'WEBP';
  if (!jpeg && !png && !webp) throw new Error('请选择 JPG、PNG 或 WebP 图片。');
  return encodeBase64(bytes);
}

export function materializeTestImages(data, snapshot = { images: {}, defaultName: '' }, { allowInvalid = false } = {}) {
  let imageIndex = 0;
  const pick = name => {
    const sequential = !name && snapshot.mode === 'sequence';
    const selected = name || (sequential ? Object.keys(snapshot.images)[imageIndex++] : snapshot.defaultName);
    if (sequential && !selected) throw new Error('本条请求的图片数量超过已上传数量，请补充图片或切换为单图复用。');
    if (!selected || !Object.hasOwn(snapshot.images, selected)) throw new Error(`请先在“测试图片”上传${name ? `图片“${name}”` : '并选择默认图片'}。`);
    return snapshot.images[selected];
  };
  const visit = (value, key = '', parent = null) => {
    const marker = typeof value === 'string' && /^\{\{base64(?::([^{}]+))?\}\}$/.exec(value);
    if (marker) return pick(marker[1]);
    if (!allowInvalid && (typeof value === 'string' || value === null)) {
      const imageField = /base64/i.test(key) && !/feature/i.test(key);
      const face = key === 'code' && String(parent?.type) === '300' && String(parent?.extra?.faceType) === '0';
      if (imageField || face) {
        if (snapshot.defaultName || snapshot.mode === 'sequence') return pick();
        if (!value || !/^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/.test(value)) return pick();
      }
    }
    if (Array.isArray(value)) return value.map(item => visit(item, key, parent));
    if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(([name, item]) => [name, visit(item, name, value)]));
    return value;
  };
  return visit(data);
}

export function materializeImagePreset(preset, snapshot) {
  const resolve = item => materializeTestImages(item.data, snapshot, {
    allowInvalid: Boolean(preset.allowInvalid || item.allowInvalid) || String(item.expectedCode || '000000') !== '000000',
  });
  return { ...preset, data: resolve(preset), ...(Array.isArray(preset.customWorkflowSteps) ? {
    customWorkflowSteps: preset.customWorkflowSteps.map(step => ({ ...step, data: resolve(step) })),
  } : {}) };
}

export function createTestImages(root) {
  const images = new Map(); let pending = false;
  const node = (tag, text) => { const el = document.createElement(tag); if (text != null) el.textContent = text; return el; };
  const summary = node('summary'); summary.className = 'mqtt-upgrade-summary';
  const heading = node('div'), kicker = node('span', 'TEST IMAGES'); kicker.className = 'section-kicker';
  heading.append(kicker, node('h2', '测试图片'), node('p', '执行图片用例时展开，可一次选择多张图片。'));
  const count = node('span', '0 张图片'); count.className = 'resource-count';
  summary.append(heading, count);
  const body = node('div'); body.className = 'test-image-body'; root.append(summary, body); root = body;
  const controls = node('div'); controls.className = 'test-image-controls'; root.append(controls);
  const fileLabel = node('label', '上传图片（JPG / PNG / WebP，单张最多 10 MB）');
  const file = node('input'); file.type = 'file'; file.accept = 'image/jpeg,image/png,image/webp'; file.multiple = true; fileLabel.append(file);
  const modeLabel = node('label', '填入方式'), mode = node('select');
  mode.append(Object.assign(node('option', '单图复用'), {value: 'single'}), Object.assign(node('option', '多图按顺序填入'), {value: 'sequence'})); mode.value = 'single'; modeLabel.append(mode);
  const label = node('label', '默认图片 / 移除图片'), select = node('select'); label.append(select);
  const remove = node('button', '移除所选图片'); remove.type = 'button';
  controls.append(fileLabel, modeLabel, label, remove);
  const list = node('ol'); list.className = 'test-image-list'; root.append(list);
  const hint = node('p', '多图模式按下方顺序填入一条请求中的多个图片位置；用例需包含相应数量的图片字段。'); hint.className = 'test-image-hint'; root.append(hint);
  const status = node('output'); status.setAttribute('role', 'status'); root.append(status);
  const render = () => {
    count.textContent = `${images.size} 张图片`;
    const selected = select.value;
    select.replaceChildren(Object.assign(node('option', '请选择默认图片'), { value: '' }));
    for (const name of images.keys()) select.append(Object.assign(node('option', name), { value: name }));
    list.replaceChildren(...[...images.keys()].map(name => node('li', name)));
    select.value = images.has(selected) ? selected : images.keys().next().value || '';
    remove.disabled = !select.value;
  };
  select.addEventListener('change', () => { remove.disabled = !select.value; });
  remove.addEventListener('click', () => { images.delete(select.value); render(); status.textContent = `已保留 ${images.size} 张测试图片。`; });
  file.addEventListener('change', async () => {
    if (pending) return;
    pending = true; file.disabled = true; status.textContent = '正在读取图片…';
    try {
      const incoming = new Map();
      for (const selected of file.files || []) {
        if (!selected.size || selected.size > 10 * 1024 * 1024) throw new Error(`${selected.name}：图片须非空且不超过 10 MB。`);
        incoming.set(selected.name, imageData(new Uint8Array(await selected.arrayBuffer())));
      }
      for (const [name, data] of incoming) images.set(name, data);
      render(); status.textContent = `已准备 ${images.size} 张图片；同名上传会替换原图片。`;
    } catch (error) { status.textContent = error.message; }
    finally { pending = false; file.disabled = false; file.value = ''; }
  });
  render();
  return { snapshot() {
    if (pending) throw new Error('测试图片仍在读取，请稍后开始测试。');
    return { images: Object.fromEntries(images), defaultName: select.value, mode: mode.value };
  } };
}

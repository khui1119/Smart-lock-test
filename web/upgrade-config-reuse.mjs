let readConfigurations = () => [];

export function setUpgradeConfigReader(reader) { readConfigurations = reader; }

const fields = [
  { key: "url", label: "下载 URL", names: ["url", "firmwareurl", "downloadurl"] },
  { key: "md5", label: "MD5", names: ["md5", "firmwaremd5"] },
  { key: "size", label: "文件大小（字节）", names: ["size", "filesize"] },
  { key: "version", label: "固件版本", names: ["version", "firmwareversion", "expectedversion"] },
];

export function upgradeRequestFields(request, prefix = []) {
  if (!request || typeof request !== "object") return [];
  return Object.entries(request).flatMap(([key, value]) => {
    const path = [...prefix, key];
    if (["__proto__", "prototype", "constructor"].includes(key)) return [];
    return value !== null && typeof value === "object" ? upgradeRequestFields(value, path)
      : [{ path, name: key, label: path.join(".") }];
  });
}

export function applyUpgradeConfiguration(request, configuration, mappings) {
  if (!request || typeof request !== "object" || Array.isArray(request)) throw new Error("请先填写有效的发送 JSON 对象。");
  if (!configuration) throw new Error("请选择已有升级配置。");
  const selected = fields.filter(({ key }) => mappings[key]?.length);
  if (!selected.length) throw new Error("请选择要填入的发送字段；没有对应字段时，请先在发送 JSON 中补充。");
  const destinations = upgradeRequestFields(request).map(({ path }) => JSON.stringify(path));
  const used = new Set();
  const next = structuredClone(request);
  for (const { key, label } of selected) {
    const path = mappings[key], signature = JSON.stringify(path);
    if (!destinations.includes(signature)) throw new Error("发送字段已变化，请重新展开升级配置并选择字段。");
    if (used.has(signature)) throw new Error("多个升级参数不能填入同一个字段。");
    used.add(signature);
    const value = configuration[key];
    if (value === undefined || value === null || value === "") throw new Error(`现有配置缺少${label}，请先在测试页面的升级配置中填写。`);
    if (key === "url" && !/^https?:\/\/\S+$/i.test(value)) throw new Error("升级 URL 必须是有效的 HTTP 或 HTTPS 地址。");
    if (key === "md5" && !/^[\da-f]{32}$/i.test(value)) throw new Error("升级 MD5 必须为 32 位十六进制字符。");
    if (key === "size" && (!Number.isSafeInteger(value) || value <= 0)) throw new Error("固件文件大小无效，请重新选择文件。");
    let target = next;
    for (const segment of path.slice(0, -1)) target = target[segment];
    target[path.at(-1)] = value;
  }
  return next;
}

// Copy the current configuration into editable JSON; never persist firmware bytes or send to a device.
export function renderUpgradeConfigReuse(parent, { transport, readRequest, writeRequest, isReadOnly = () => false }) {
  const node = (tag, text) => { const result = document.createElement(tag); if (text != null) result.textContent = text; return result; };
  const group = node("details");
  group.append(node("summary", "填入已有升级配置"));
  group.append(node("p", "复用测试页面的升级配置，填入当前发送 JSON。更换固件后可再次填入，随后保存协议。"));
  const body = node("div"); group.append(body); parent.append(group);
  const render = () => {
    body.replaceChildren();
    if (isReadOnly()) { body.append(node("p", "当前内容不可编辑。")); return; }
    const configurations = readConfigurations(transport);
    if (!configurations.length) {
      body.append(node("p", transport === "ble" ? "请先在 BLE 测试页面的升级配置中选择固件文件。" : "请先在 MQTT 测试页面填写升级 URL 和 MD5。"));
      return;
    }
    let request;
    try { request = readRequest(); } catch { body.append(node("p", "发送 JSON 格式有误，请先修正。")); return; }
    const destinations = upgradeRequestFields(request);
    const sourceLabel = node("label", "选择升级配置"), source = node("select");
    source.setAttribute("aria-label", "选择升级配置");
    source.append(Object.assign(node("option", "请选择"), { value: "" }));
    for (const config of configurations) source.append(Object.assign(node("option", config.label), { value: config.id }));
    source.value = ""; sourceLabel.append(source); body.append(sourceLabel);
    const mappingRows = node("div"), status = node("p"); status.setAttribute("role", "status");
    const apply = node("button", "填入发送 JSON"); apply.type = "button"; apply.disabled = true;
    body.append(mappingRows, apply, status);
    let controls = [];
    source.addEventListener("change", () => {
      mappingRows.replaceChildren(); status.textContent = ""; controls = [];
      const configuration = configurations.find((item) => item.id === source.value);
      apply.disabled = !configuration;
      if (!configuration) return;
      for (const field of fields.filter(({ key }) => Object.hasOwn(configuration, key))) {
        const label = node("label", `${field.label} → 发送字段`), select = node("select");
        select.setAttribute("aria-label", `${field.label}填入字段`);
        select.append(Object.assign(node("option", "不填入"), { value: "" }));
        for (const destination of destinations) select.append(Object.assign(node("option", destination.label), { value: JSON.stringify(destination.path) }));
        const matches = destinations.filter(({ name }) => field.names.includes(name.replace(/[_-]/g, "").toLowerCase()));
        select.value = matches.length === 1 ? JSON.stringify(matches[0].path) : "";
        label.append(select); mappingRows.append(label); controls.push({ key: field.key, select });
      }
    });
    apply.addEventListener("click", () => {
      if (isReadOnly()) return;
      try {
        const configuration = readConfigurations(transport).find((item) => item.id === source.value);
        const mappings = Object.fromEntries(controls.filter(({ select }) => select.value).map(({ key, select }) => [key, JSON.parse(select.value)]));
        const next = applyUpgradeConfiguration(readRequest(), configuration, mappings);
        writeRequest(next);
        status.textContent = "已填入当前配置，请核对发送 JSON 并保存。未发送设备指令。";
      } catch (error) { status.textContent = error.message; }
    });
  };
  group.addEventListener("toggle", () => { if (group.open) render(); });
  return group;
}

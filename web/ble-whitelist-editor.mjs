export const WHITELIST_PASSWORD_ROLES = {
  primary: "主测试密码", updated: "更新后密码", replaced: "替换后密码",
  effectiveTime: "有效期测试密码", count: "次数测试密码", period: "时段一测试密码",
  period2: "时段二测试密码", period3: "时段三测试密码", week: "周重复测试密码",
  combined: "组合限制测试密码", notFound: "不存在的测试密码",
};
const markerPattern = /\$\{testPassword\.([\w-]+)\.hex\}/g;
const hexOf = (bytes) => bytes.map((b) => b.toString(16).padStart(2, "0")).join("").toUpperCase();
const read = (bytes, at, size) => bytes.slice(at, at + size).reduceRight((n, b) => n * 256 + b, 0);
function numeric(value, maximum) {
  if ((typeof value === "string" && !value.trim()) || value == null || typeof value === "boolean") throw new Error("数值不能为空");
  const number = Number(value);
  if (!Number.isSafeInteger(number) || number < 0 || number > maximum) throw new Error("数值超出协议字段范围");
  return number;
}
function write(bytes, at, size, value) {
  let number = numeric(value, 2 ** (size * 8) - 1);
  for (let i = 0; i < size; i += 1) { bytes[at + i] = number % 256; number = Math.floor(number / 256); }
}
function tokenize(source) {
  const text = source.replace(/\s+/g, "");
  const bytes = [], variables = [];
  let cursor = 0;
  const appendHex = (hex) => {
    if (hex.length % 2 || !/^[\da-f]*$/i.test(hex)) throw new Error("HEX 格式无效");
    for (let i = 0; i < hex.length; i += 2) bytes.push(Number.parseInt(hex.slice(i, i + 2), 16));
  };
  for (const match of text.matchAll(markerPattern)) {
    appendHex(text.slice(cursor, match.index));
    if (!Object.hasOwn(WHITELIST_PASSWORD_ROLES, match[1])) throw new Error("未知密码变量");
    variables.push({ offset: bytes.length, role: match[1] }); bytes.push(0, 0, 0, 0, 0, 0);
    cursor = match.index + match[0].length;
  }
  appendHex(text.slice(cursor));
  return { bytes, variables };
}
function credential(bytes, at, size, variables) {
  const matches = variables.filter((v) => v.offset < at + size && v.offset + 6 > at);
  if (matches.length) {
    if (matches.length !== 1 || matches[0].offset !== at || size !== 6) throw new Error("凭证变量位置无法确认");
    return { kind: "runtime", role: matches[0].role, value: "" };
  }
  return { kind: "custom", role: "", value: new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(new Uint8Array(bytes.slice(at, at + size))) };
}
function credentialFields(value, old = false) {
  return old ? { oldCredentialKind: value.kind, oldRole: value.role, oldCredentialValue: value.value } :
    { credentialKind: value.kind, role: value.role, credentialValue: value.value };
}
function credentialBytes(fields, old = false) {
  const kind = fields[old ? "oldCredentialKind" : "credentialKind"];
  if (kind === "runtime") {
    const role = fields[old ? "oldRole" : "role"];
    if (!Object.hasOwn(WHITELIST_PASSWORD_ROLES, role)) throw new Error("请选择已有测试密码角色");
    return { bytes: [0, 0, 0, 0, 0, 0], role };
  }
  if (kind !== "custom") throw new Error("凭证输入方式无效");
  const value = fields[old ? "oldCredentialValue" : "credentialValue"];
  if (typeof value !== "string") throw new Error("凭证必须是文本");
  const bytes = [...new TextEncoder().encode(value)];
  if (bytes.length > 255) throw new Error("凭证最长为 255 字节");
  return { bytes };
}
export function decodeWhitelistRequest(request) {
  if (!request || typeof request !== "object" || Array.isArray(request) || typeof request.dataHex !== "string") return null;
  const match = String(request.commandHex || "").match(/^0x(10|11|12|13|18)$/i);
  if (!match) return null;
  try {
    const command = Number.parseInt(match[1], 16);
    const { bytes, variables } = tokenize(request.dataHex);
    let fields, mode, offset = 0;
    const regions = [];
    if (command === 0x11 || command === 0x13) {
      mode = "credential"; offset = command === 0x13 ? 2 : 0;
      if (bytes.length < offset + 2 || bytes.length !== offset + 2 + bytes[offset + 1]) return null;
      const length = bytes[offset + 1]; regions.push([offset + 2, length]);
      fields = { credentialType: bytes[offset], ...credentialFields(credential(bytes, offset + 2, length, variables)) };
      if (command === 0x13) fields.index = read(bytes, 0, 2);
    } else {
      mode = "record"; fields = {};
      if (command === 0x18) {
        if (!bytes.length || bytes.length < 1 + bytes[0]) return null;
        offset = 1 + bytes[0]; regions.push([1, bytes[0]]);
        Object.assign(fields, credentialFields(credential(bytes, 1, bytes[0], variables), true));
      }
      if (bytes.length < offset + 36) return null;
      const length = bytes[offset + 34], at = offset + 35, nameAt = at + length;
      if (bytes.length <= nameAt || bytes.length !== nameAt + 1 + bytes[nameAt]) return null;
      regions.push([at, length]);
      Object.assign(fields, {
        startTimestamp: read(bytes, offset, 5), endTimestamp: read(bytes, offset + 5, 5),
        weekdays: bytes[offset + 10],
        periods: [0, 1, 2].map((i) => [read(bytes, offset + 11 + i * 6, 3), read(bytes, offset + 14 + i * 6, 3)]),
        count: read(bytes, offset + 29, 2), cycle: bytes[offset + 31],
        credentialType: bytes[offset + 32], source: bytes[offset + 33],
        username: new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(new Uint8Array(bytes.slice(nameAt + 1))),
        ...credentialFields(credential(bytes, at, length, variables)),
      });
      if (fields.periods.flat().some((v) => v > 86399) || fields.startTimestamp > 253402300799 || fields.endTimestamp > 253402300799) return null;
    }
    if (variables.some((v) => !regions.some(([at, size]) => at === v.offset && size === 6))) return null;
    return { command, mode, offset, bytes, fields, request: structuredClone(request) };
  } catch { return null; }
}
export function encodeWhitelistRequest(decoded, changes) {
  if (!decoded) throw new Error("当前请求格式不支持表单编辑");
  const fields = { ...decoded.fields, ...changes };
  const current = credentialBytes(fields), variables = [];
  let bytes;
  const appendCredential = (output, value) => {
    output.push(value.bytes.length);
    if (value.role) variables.push({ offset: output.length, role: value.role });
    output.push(...value.bytes);
  };
  if (decoded.mode === "credential") {
    bytes = decoded.command === 0x13 ? decoded.bytes.slice(0, 2) : [];
    if (decoded.command === 0x13) write(bytes, 0, 2, fields.index);
    bytes.push(numeric(fields.credentialType, 255)); appendCredential(bytes, current);
  } else {
    const record = decoded.bytes.slice(decoded.offset, decoded.offset + 34);
    write(record, 0, 5, fields.startTimestamp); write(record, 5, 5, fields.endTimestamp); write(record, 10, 1, fields.weekdays);
    if (!Array.isArray(fields.periods) || fields.periods.length !== 3) throw new Error("时段配置不完整");
    fields.periods.forEach((pair, i) => {
      if (!Array.isArray(pair) || pair.length !== 2) throw new Error("时段配置不完整");
      write(record, 11 + i * 6, 3, numeric(pair[0], 86399)); write(record, 14 + i * 6, 3, numeric(pair[1], 86399));
    });
    write(record, 29, 2, fields.count); write(record, 31, 1, fields.cycle);
    write(record, 32, 1, fields.credentialType); write(record, 33, 1, fields.source);
    if (typeof fields.username !== "string") throw new Error("用户名必须是文本");
    const name = [...new TextEncoder().encode(fields.username)];
    if (name.length > 255) throw new Error("用户名最长为 255 字节");
    bytes = [];
    if (decoded.command === 0x18) appendCredential(bytes, credentialBytes(fields, true));
    bytes.push(...record); appendCredential(bytes, current); bytes.push(name.length, ...name);
  }
  let dataHex = hexOf(bytes);
  for (const variable of variables.reverse()) {
    const at = variable.offset * 2;
    dataHex = dataHex.slice(0, at) + `\${testPassword.${variable.role}.hex}` + dataHex.slice(at + 12);
  }
  const original = tokenize(decoded.request.dataHex);
  if (hexOf(bytes) === hexOf(original.bytes) && JSON.stringify(variables.reverse()) === JSON.stringify(original.variables)) return structuredClone(decoded.request);
  return { ...structuredClone(decoded.request), dataHex };
}
export function whitelistTimestampLabel(value) {
  const number = numeric(value, 253402300799);
  return number ? new Date(number * 1000).toISOString().slice(0, 19).replace("T", " ") : "";
}
export function parseWhitelistTimestamp(value) {
  if (!String(value).trim()) return 0;
  const normalized = String(value).replace("T", " ");
  if (!/^\d{4}-\d\d-\d\d \d\d:\d\d(?::\d\d)?$/.test(normalized)) throw new Error("请填写有效的 UTC 日期时间，留空表示不限");
  const full = normalized.length === 16 ? normalized + ":00" : normalized;
  const milliseconds = Date.parse(full.replace(" ", "T") + "Z");
  if (!Number.isFinite(milliseconds) || milliseconds < 0 || new Date(milliseconds).toISOString().slice(0, 19).replace("T", " ") !== full) throw new Error("日期或时间无效");
  return milliseconds / 1000;
}

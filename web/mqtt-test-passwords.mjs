import { randomTestPasswords } from "./test-passwords.mjs";

const PERMISSION_COMMANDS = new Set(["insertPermission", "getPermission", "delPermission"]);

function isPasswordData(data) {
  return data && typeof data === "object" && !Array.isArray(data)
    && (data.type === undefined || data.type === 0)
    && typeof data.code === "string" && /^[0-9]{6}$/.test(data.code);
}

function isBuiltinPermission(preset) {
  return !preset?.customCommand && !preset?.customWorkflow && PERMISSION_COMMANDS.has(preset?.cmd);
}

export function createMqttTestPasswords(presets = {}) {
  const keys = new Set(["prepare.byType", "prepare.missingCode", "prepare.clearAll"]);
  for (const [id, preset] of Object.entries(presets)) {
    if (!isBuiltinPermission({...preset, cmd:preset.cmd || id})) continue;
    const entries = Array.isArray(preset.data) ? preset.data : [preset.data];
    for (const data of entries) if (isPasswordData(data)) keys.add(data.code);
  }
  return randomTestPasswords([...keys], [...keys]);
}

// Only credential fields of built-in permission commands are substituted.
// Malformed fields, other credential types and custom requests stay unchanged.
export function materializeMqttTestData(preset, passwords = {}) {
  const result = structuredClone(preset);
  if (!isBuiltinPermission(preset)) return result;
  const entries = Array.isArray(result.data) ? result.data : [result.data];
  for (const data of entries) {
    if (!isPasswordData(data)) continue;
    if (!passwords[data.code]) throw new Error("本轮 MQTT 测试密码未初始化，请重新开始测试");
    data.code = passwords[data.code];
  }
  return result;
}

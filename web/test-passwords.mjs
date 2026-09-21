// getRandomValues works on HTTP origins as well as HTTPS.
export function randomTestPasswords(keys, excluded = []) {
  const used = new Set(excluded);
  const passwords = {};
  for (const key of new Set(keys)) {
    let found = false;
    for (let attempt = 0; attempt < 1000; attempt += 1) {
      const value = globalThis.crypto.getRandomValues(new Uint32Array(1))[0];
      // Reject the partial modulo bucket to keep all six-digit values uniform.
      if (value >= Math.floor(2 ** 32 / 900000) * 900000) continue;
      const code = String(100000 + value % 900000);
      if (used.has(code)) continue;
      passwords[key] = code;
      used.add(code);
      found = true;
      break;
    }
    if (!found) throw new Error("无法生成不重复的测试密码，请重新开始测试");
  }
  return Object.freeze(passwords);
}

export function createBleTestPasswords() {
  return randomTestPasswords([
    "primary", "updated", "replaced", "effectiveTime", "count", "period",
    "period2", "period3", "week", "combined", "notFound",
  ]);
}

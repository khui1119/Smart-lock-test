const CONFIG_SECTIONS = ["sysInfo", "netInfo", "mqttInfo", "doorInfo"];

export function firmwareVersionFromUrl(value) {
  const raw = String(value || "").trim();
  if (!raw) return "";
  try {
    const parsed = new URL(raw);
    for (const key of ["version", "ver", "fwVersion"]) {
      const parameter = parsed.searchParams.get(key);
      if (parameter && /\d+(?:\.\d+)+/.test(parameter)) return parameter.trim();
    }
    const filename = decodeURIComponent(parsed.pathname.split("/").filter(Boolean).pop() || "");
    const stem = filename.replace(/(?:\.(?:tar\.gz|bin|zip|img|ota|fw|gz))+$/i, "");
    const patterns = [
      /(?:Debug_)?[A-Za-z]\d{3}_[Vv]\d+_[Vv]?\d+(?:\.\d+){1,3}/,
      /[A-Za-z]+\d{3}_[Vv]\d+_[A-Za-z0-9]+(?:_[A-Za-z0-9]+)*_\d+(?:\.\d+){1,3}/,
      /lock_wifi_\d+(?:\.\d+){1,3}/i,
    ];
    for (const pattern of patterns) {
      const matched = stem.match(pattern);
      if (matched) return matched[0].replace(/(_[Vv]\d+)_([Vv])(?=\d+(?:\.|$))/, "$1_");
    }
    return /\d+(?:\.\d+)+/.test(stem) ? stem : "";
  } catch (_error) {
    return "";
  }
}

export function configSectionData(data, section) {
  if (!data || typeof data !== "object") return null;
  if (data[section] && typeof data[section] === "object") return data[section];
  if (!CONFIG_SECTIONS.includes(section)) return null;
  if (Object.keys(data).length > 0 && !CONFIG_SECTIONS.some((key) => hasOwn(data, key))) return data;
  return null;
}

export function hasOwn(value, key) {
  return Boolean(value && typeof value === "object" && Object.prototype.hasOwnProperty.call(value, key));
}

export function upgradeConfigChanges(before, after, targetVersionKey) {
  const previous = stableUpgradeConfig(before, targetVersionKey);
  const current = stableUpgradeConfig(after, targetVersionKey);
  const changes = [];
  const walk = (left, right, path = "") => {
    const keys = new Set([...Object.keys(left || {}), ...Object.keys(right || {})]);
    for (const key of keys) {
      const nextPath = path ? `${path}.${key}` : key;
      const leftValue = left?.[key];
      const rightValue = right?.[key];
      if (leftValue && rightValue && typeof leftValue === "object" && typeof rightValue === "object") {
        walk(leftValue, rightValue, nextPath);
      } else if (!valuesEqual(leftValue, rightValue)) {
        changes.push(`${nextPath}：${JSON.stringify(leftValue)} -> ${JSON.stringify(rightValue)}`);
      }
    }
  };
  walk(previous, current);
  return changes;
}

export function stableUpgradeConfig(data, targetVersionKey) {
  const pick = (source, keys) => Object.fromEntries(keys.filter((key) => hasOwn(source, key)).map((key) => [key, source[key]]));
  const sysInfo = configSectionData(data, "sysInfo") || {};
  const netInfo = configSectionData(data, "netInfo") || {};
  const mqttInfo = configSectionData(data, "mqttInfo") || {};
  const doorInfo = configSectionData(data, "doorInfo") || {};
  const versions = ["version", "subVersion1", "subVersion2", "subVersion3"]
    .filter((key) => `sysInfo.${key}` !== targetVersionKey);
  const networkKeys = ["type", "ssid", "pwd", "dhcp", "mac", "ntp", "ntpAddr"];
  if (Number(netInfo.dhcp) === 0) networkKeys.push("ip", "gateway", "subnetMask", "dns0", "dns1");
  return {
    sysInfo: pick(sysInfo, ["deviceName", "mac", ...versions]),
    netInfo: pick(netInfo, networkKeys),
    mqttInfo: pick(mqttInfo, ["mqttAddr", "mqttPort", "clientId", "mqttName", "password", "qos"]),
    doorInfo: pick(doorInfo, ["openMode", "openTimeout", "sound", "lock", "unlock", "keyboard"]),
  };
}

export function verificationConfigValue(data, key) {
  let actual = extractConfigValue(data, key);
  if ((actual === undefined || actual === null) && key.includes(".")) {
    actual = extractConfigValue(data, key.split(".").slice(1).join("."));
  }
  return actual;
}

export function permissionDataIsEmpty(data) {
  if (data === null || data === undefined) return false;
  if (Array.isArray(data)) return data.length === 0;
  if (typeof data !== "object") return false;
  if (Array.isArray(data.codes)) return data.codes.length === 0;
  if (Number.isFinite(Number(data.total))) return Number(data.total) === 0;
  for (const key of ["content", "items", "records", "list"]) {
    if (Array.isArray(data[key])) return data[key].length === 0;
  }
  return Object.keys(data).length === 0;
}

export function activatePhysicalPermissionData(data, nowSeconds = Math.floor(Date.now() / 1000)) {
  const active = data && typeof data === "object" && !Array.isArray(data) ? { ...data } : data;
  if (!active || typeof active !== "object") return active;
  if (hasOwn(active, "beginTime") || hasOwn(active, "endTime")) {
    active.beginTime = nowSeconds - 86400;
    active.endTime = nowSeconds + 86400;
  }
  const repeat = Number(active.repeat || 0);
  if (repeat & 1) active.weekRepeat = 127;
  [
    [2, "timePeriodBegin1", "timePeriodEnd1"],
    [4, "timePeriodBegin2", "timePeriodEnd2"],
    [8, "timePeriodBegin3", "timePeriodEnd3"],
  ].forEach(([bit, beginKey, endKey]) => {
    if (repeat & bit) {
      active[beginKey] = 0;
      active[endKey] = 86400;
    }
  });
  if ((repeat & 16) && Number(active.times) < 1) active.times = 3;
  return active;
}

export function physicalPasswordPreflightPlan(passwords, type = 0) {
  const codes = [...new Set((passwords || []).map((code) => String(code || "").trim()).filter(Boolean))];
  const permissionType = Number(type);
  return {
    targetCodes: codes,
    permissionType: Number.isFinite(permissionType) ? permissionType : 0,
    query: { page: 0, size: 5 },
  };
}

export function physicalPasswordDeletions(entries, targetCodes, type = 0) {
  const targets = new Set((targetCodes || []).map((code) => String(code ?? "").trim()).filter(Boolean));
  const permissionType = Number(type);
  const seen = new Set();
  const deletions = [];
  for (const entry of Array.isArray(entries) ? entries : []) {
    const code = String(entry?.code ?? "").trim();
    if (!targets.has(code)) continue;
    const actualType = entry?.type === undefined || entry?.type === null ? permissionType : Number(entry.type);
    if (!Number.isFinite(actualType) || actualType !== permissionType) continue;
    const key = `${actualType}:${code}`;
    if (seen.has(key)) continue;
    seen.add(key);
    deletions.push({ type: actualType, code });
  }
  return deletions;
}

export function permissionInventoryPageComplete(data, entryCount, page, size) {
  const total = Number(data?.total);
  if (Number.isFinite(total) && total >= 0) {
    return Number(page) * Number(size) + Number(entryCount) >= total;
  }
  return Number(entryCount) < Number(size);
}

export function serialMatches(requestSerial, replySerial) {
  if (!requestSerial || !replySerial) return false;
  const requestText = String(requestSerial);
  const replyText = String(replySerial);
  return requestText === replyText || requestText.startsWith(replyText) || replyText.startsWith(requestText);
}

export function extractConfigValue(data, dottedKey) {
  if (data === undefined || data === null) return undefined;
  if (typeof data !== "object") return data;
  if (Object.prototype.hasOwnProperty.call(data, dottedKey)) return data[dottedKey];
  const parts = dottedKey.split(".");
  let cursor = data;
  for (const part of parts) {
    if (!cursor || typeof cursor !== "object" || !(part in cursor)) return undefined;
    cursor = cursor[part];
  }
  return cursor;
}

export function valuesEqual(actual, expected) {
  if (actual === expected) return true;
  if (Number.isFinite(Number(actual)) && Number.isFinite(Number(expected))) return Number(actual) === Number(expected);
  return String(actual) === String(expected);
}

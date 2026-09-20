const CONFIG_SECTIONS = ["sysInfo", "netInfo", "mqttInfo", "doorInfo"];

export function firmwareVersionFromUrl(value) {
  const raw = String(value || "").trim();
  if (!raw) return "";
  try {
    const parsed = new URL(raw);
    for (const key of ["version", "ver", "fwVersion"]) {
      const parameter = parsed.searchParams.get(key);
      if (parameter && /\d+(?:\.\d+)+/.test(parameter)) return normalizeFirmwareVersion(parameter);
    }
    return firmwareVersionFromFilename(parsed.pathname);
  } catch (_error) {
    return firmwareVersionFromFilename(raw);
  }
}

export function firmwareVersionFromFilename(value) {
  const raw = String(value || "").trim();
  if (!raw) return "";
  const filename = decodeURIComponent(raw.split(/[\\/]/).filter(Boolean).pop() || "")
    .split(/[?#]/, 1)[0];
  const stem = filename.replace(/(?:\.(?:tar\.gz|bin|zip|img|ota|fw|gz))+$/i, "");
  return /\d+(?:\.\d+)+/.test(stem) ? normalizeFirmwareVersion(stem) : "";
}

function normalizeFirmwareVersion(value) {
  return String(value || "").trim()
    .replace(/^Release_/i, "")
    .replace(/_\d{9,13}$/, "")
    .replace(/(_[Vv]\d+)_([Vv])(?=\d+(?:\.\d+){1,3}$)/, "$1_");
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

export function jsonSubsetMismatches(actual, expected, path = "data") {
  if (expected && typeof expected === "object" && !Array.isArray(expected)) {
    if (!actual || typeof actual !== "object" || Array.isArray(actual)) {
      return [`${path} 期望对象，实际 ${JSON.stringify(actual)}`];
    }
    return Object.entries(expected).flatMap(([key, value]) => (
      jsonSubsetMismatches(actual[key], value, `${path}.${key}`)
    ));
  }
  if (valuesEqual(actual, expected)) return [];
  return [`${path} 期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`];
}

const PHYSICAL_PERMISSION_KINDS = new Set([
  "effectiveTime",
  "count",
  "period1",
  "period2",
  "period3",
  "week",
  "combined",
]);

export function physicalPermissionValidationPlan(
  data,
  kind,
  nowSeconds = Math.floor(Date.now() / 1000),
  timezoneOffsetMinutes = new Date(nowSeconds * 1000).getTimezoneOffset(),
  boundary = "all",
) {
  if (!data || typeof data !== "object" || Array.isArray(data)) {
    throw new TypeError("周期权限必须是对象");
  }
  if (!PHYSICAL_PERMISSION_KINDS.has(kind)) {
    throw new TypeError(`不支持的周期权限类型：${kind}`);
  }
  if (!["all", "valid", "invalid"].includes(boundary)) {
    throw new TypeError(`不支持的周期权限边界：${boundary}`);
  }
  const deviceNow = Math.trunc(Number(nowSeconds));
  if (!Number.isFinite(deviceNow) || deviceNow <= 0) {
    throw new TypeError("设备 sysTime 必须是有效秒级时间戳");
  }
  const offsetMinutes = Number.isFinite(Number(timezoneOffsetMinutes))
    ? Number(timezoneOffsetMinutes)
    : 0;
  // Firmware evaluates daily periods against its raw sysTime day boundary.
  // Applying the browser timezone here shifts the period by eight hours in China.
  const deviceTime = new Date(deviceNow * 1000);
  const weekdayIndex = deviceTime.getUTCDay();
  const weekdayBit = 1 << weekdayIndex;
  const secondsOfDay = ((deviceNow % 86400) + 86400) % 86400;
  const activePeriod = periodContaining(secondsOfDay);
  const inactivePeriod = periodExcluding(secondsOfDay);
  const base = { ...data };

  const activate = (source = base) => {
    const active = { ...source };
    if (hasOwn(active, "beginTime") || hasOwn(active, "endTime")) {
      active.beginTime = deviceNow - 60;
      active.endTime = deviceNow + 3600;
    }
    const repeat = Number(active.repeat || 0);
    if (repeat & 1) active.weekRepeat = weekdayBit;
    [
      [2, "timePeriodBegin1", "timePeriodEnd1"],
      [4, "timePeriodBegin2", "timePeriodEnd2"],
      [8, "timePeriodBegin3", "timePeriodEnd3"],
    ].forEach(([bit, beginKey, endKey]) => {
      if (repeat & bit) {
        active[beginKey] = activePeriod.begin;
        active[endKey] = activePeriod.end;
      }
    });
    if (repeat & 16) active.times = 3;
    return active;
  };
  const successfulAttempt = (number = 1) => ({
    id: `success-${number}`,
    label: number > 1 ? `第 ${number} 次：规则满足，应允许通行` : "规则满足，应允许通行",
    outcome: "success",
  });
  const rejectedAttempt = (id, label, reason) => ({ id, label, outcome: "rejected", reason });
  const configuration = (id, label, permission, attempts) => ({ id, label, data: permission, attempts });
  const active = activate();
  let configurations = [];

  if (kind === "effectiveTime") {
    configurations = [
      configuration("effective-active", "生效时间内", active, [successfulAttempt()]),
      configuration(
        "effective-inactive",
        "生效时间外",
        { ...active, beginTime: deviceNow + 3600, endTime: deviceNow + 7200 },
        [rejectedAttempt("effective-rejected", "生效时间外，应拒绝通行", "当前时间不在生效时间内")],
      ),
    ];
  } else if (kind === "count") {
    configurations = [configuration(
      "count-three",
      "次数限制为 3 次",
      { ...active, times: 3 },
      [
        successfulAttempt(1),
        successfulAttempt(2),
        successfulAttempt(3),
        rejectedAttempt("count-fourth-rejected", "第 4 次：次数已耗尽，应拒绝通行", "三次可用次数已经耗尽"),
      ],
    )];
  } else if (["period1", "period2", "period3"].includes(kind)) {
    const periodNumber = Number(kind.slice(-1));
    const invalid = { ...active };
    invalid[`timePeriodBegin${periodNumber}`] = inactivePeriod.begin;
    invalid[`timePeriodEnd${periodNumber}`] = inactivePeriod.end;
    configurations = [
      configuration(`${kind}-active`, `时段 ${periodNumber} 内`, active, [successfulAttempt()]),
      configuration(
        `${kind}-inactive`,
        `时段 ${periodNumber} 外`,
        invalid,
        [rejectedAttempt(`${kind}-rejected`, `时段 ${periodNumber} 外，应拒绝通行`, `当前时间不在时段 ${periodNumber} 内`)],
      ),
    ];
  } else if (kind === "week") {
    configurations = [
      configuration("week-active", "周重复包含当天", active, [successfulAttempt()]),
      configuration(
        "week-inactive",
        "周重复排除当天",
        { ...active, weekRepeat: 127 ^ weekdayBit },
        [rejectedAttempt("week-rejected", "当天不在周重复范围，应拒绝通行", "周重复未包含设备当前星期")],
      ),
    ];
  } else {
    const effectiveInvalid = {
      ...active,
      beginTime: deviceNow + 3600,
      endTime: deviceNow + 7200,
      times: 3,
    };
    const periodsInvalid = { ...active, times: 3 };
    for (const number of [1, 2, 3]) {
      periodsInvalid[`timePeriodBegin${number}`] = inactivePeriod.begin;
      periodsInvalid[`timePeriodEnd${number}`] = inactivePeriod.end;
    }
    const weekInvalid = { ...active, weekRepeat: 127 ^ weekdayBit, times: 3 };
    configurations = [
      configuration("combined-active", "组合条件全部满足，次数限制为 3 次", { ...active, times: 3 }, [
        successfulAttempt(1),
        successfulAttempt(2),
        successfulAttempt(3),
        rejectedAttempt("combined-fourth-rejected", "第 4 次：组合权限次数已耗尽，应拒绝通行", "组合权限三次可用次数已经耗尽"),
      ]),
      configuration("combined-recovery-after-count", "恢复有效组合权限，清除连续错误计数", { ...active, times: 3 }, [successfulAttempt()]),
      configuration("combined-effective-invalid", "组合权限生效时间不满足", effectiveInvalid, [
        rejectedAttempt("combined-effective-rejected", "生效时间不满足，应拒绝通行", "组合权限当前不在生效时间内"),
      ]),
      configuration("combined-recovery-after-effective", "恢复有效组合权限，清除连续错误计数", { ...active, times: 3 }, [successfulAttempt()]),
      configuration("combined-period-invalid", "组合权限三个时段均不满足", periodsInvalid, [
        rejectedAttempt("combined-period-rejected", "三个时段均不满足，应拒绝通行", "组合权限当前不在任一启用时段内"),
      ]),
      configuration("combined-recovery-after-period", "恢复有效组合权限，清除连续错误计数", { ...active, times: 3 }, [successfulAttempt()]),
      configuration("combined-week-invalid", "组合权限星期条件不满足", weekInvalid, [
        rejectedAttempt("combined-week-rejected", "星期条件不满足，应拒绝通行", "组合权限周重复未包含设备当前星期"),
      ]),
    ];
  }

  if (boundary !== "all") {
    if (kind === "combined" || kind === "count") {
      throw new TypeError(`${kind} 不支持拆分有效/无效边界`);
    }
    const targetSuffix = boundary === "valid" ? "-active" : "-inactive";
    configurations = configurations.filter((item) => item.id.endsWith(targetSuffix));
  }

  return {
    kind,
    boundary,
    deviceNow,
    timeBasis: "deviceSysTimeModuloDay",
    timezoneOffsetMinutes: offsetMinutes,
    weekdayIndex,
    weekdayBit,
    secondsOfDay,
    configurations,
  };
}

function periodContaining(secondsOfDay) {
  const begin = Math.max(0, secondsOfDay - 60);
  const end = Math.min(86400, Math.max(begin + 1, secondsOfDay + 600));
  return { begin, end };
}

function periodExcluding(secondsOfDay) {
  if (secondsOfDay >= 600) {
    return { begin: Math.max(0, secondsOfDay - 600), end: secondsOfDay - 60 };
  }
  return { begin: secondsOfDay + 60, end: Math.min(86400, secondsOfDay + 660) };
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

export function sharedPhysicalCredentialWindow(commandIds, cases, sharedCaseIds) {
  const orderedIds = Array.isArray(commandIds) ? commandIds : [];
  const catalog = new Map((Array.isArray(cases) ? cases : []).map((item) => [item?.id, item]));
  const eligible = new Set(Array.isArray(sharedCaseIds) ? sharedCaseIds : []);
  const caseIds = orderedIds.filter((id) => eligible.has(id));
  if (!caseIds.length) return null;
  const configurationCaseIds = orderedIds.filter((id) => catalog.get(id)?.category === "配置设置");
  if (!configurationCaseIds.length) return null;
  return {
    caseIds,
    firstConfigurationCaseId: configurationCaseIds[0],
    lastConfigurationCaseId: configurationCaseIds[configurationCaseIds.length - 1],
  };
}

export function orderMqttFullFlowCaseIds(caseIds, cases, categoryOrder, terminalCaseIds = []) {
  const catalog = new Map((Array.isArray(cases) ? cases : []).map((item) => [item?.id, item]));
  const ranks = categoryOrder && typeof categoryOrder === "object" ? categoryOrder : {};
  const terminalRanks = new Map(
    (Array.isArray(terminalCaseIds) ? terminalCaseIds : []).map((caseId, index) => [caseId, index]),
  );
  return [...new Set(Array.isArray(caseIds) ? caseIds : [])].sort((leftId, rightId) => {
    const leftTerminal = terminalRanks.has(leftId) ? terminalRanks.get(leftId) : -1;
    const rightTerminal = terminalRanks.has(rightId) ? terminalRanks.get(rightId) : -1;
    if (leftTerminal >= 0 || rightTerminal >= 0) {
      if (leftTerminal < 0) return -1;
      if (rightTerminal < 0) return 1;
      return leftTerminal - rightTerminal;
    }
    const left = catalog.get(leftId);
    const right = catalog.get(rightId);
    const leftCategory = Number(ranks[left?.category] ?? 999);
    const rightCategory = Number(ranks[right?.category] ?? 999);
    if (leftCategory !== rightCategory) return leftCategory - rightCategory;
    const leftOrder = Number.isFinite(Number(left?.runOrder)) ? Number(left.runOrder) : 99999;
    const rightOrder = Number.isFinite(Number(right?.runOrder)) ? Number(right.runOrder) : 99999;
    return leftOrder - rightOrder;
  });
}

export function sharedPhysicalCredentialPlan(entries, code = "123456", type = 0) {
  const password = String(code || "").trim();
  const permissionType = Number(type);
  const normalizedType = Number.isFinite(permissionType) ? permissionType : 0;
  const matchingEntries = (Array.isArray(entries) ? entries : []).filter((entry) => {
    if (String(entry?.code ?? "").trim() !== password) return false;
    const actualType = entry?.type === undefined || entry?.type === null
      ? normalizedType
      : Number(entry.type);
    return Number.isFinite(actualType) && actualType === normalizedType;
  });
  if (!matchingEntries.length) {
    return {
      action: "create",
      code: password,
      permissionType: normalizedType,
      fixture: { type: normalizedType, code: password, repeat: 0 },
      deletions: [],
      originalPermissions: [],
    };
  }
  if (matchingEntries.some((entry) => unrestrictedPhysicalCredential(entry))) {
    return {
      action: "reuse",
      code: password,
      permissionType: normalizedType,
      fixture: { type: normalizedType, code: password, repeat: 0 },
      deletions: [],
      originalPermissions: [],
    };
  }
  const originalPermissions = matchingEntries
    .map((entry) => restorablePhysicalPermission(entry, normalizedType))
    .filter(Boolean);
  if (originalPermissions.length !== matchingEntries.length) {
    return {
      action: "blocked",
      code: password,
      permissionType: normalizedType,
      fixture: { type: normalizedType, code: password, repeat: 0 },
      deletions: [],
      originalPermissions: [],
      reason: `设备已存在受限密码 ${password}，但查询结果缺少 repeat 等恢复字段，无法安全临时替换`,
    };
  }
  return {
    action: "replace",
    code: password,
    permissionType: normalizedType,
    fixture: { type: normalizedType, code: password, repeat: 0 },
    deletions: physicalPasswordDeletions(matchingEntries, [password], normalizedType),
    originalPermissions,
  };
}

export function unrestrictedPhysicalCredential(entry) {
  if (!entry || typeof entry !== "object") return false;
  if (!hasOwn(entry, "repeat") || Number(entry.repeat) !== 0) return false;
  const beginTime = hasOwn(entry, "beginTime") ? Number(entry.beginTime) : 0;
  const endTime = hasOwn(entry, "endTime") ? Number(entry.endTime) : 0;
  return Number.isFinite(beginTime) && beginTime === 0
    && Number.isFinite(endTime) && endTime === 0;
}

function restorablePhysicalPermission(entry, fallbackType) {
  if (!entry || typeof entry !== "object" || !hasOwn(entry, "repeat")) return null;
  const repeat = Number(entry.repeat);
  const restored = {
    type: entry.type === undefined || entry.type === null ? fallbackType : Number(entry.type),
    code: String(entry.code ?? "").trim(),
    repeat,
  };
  const effectiveTimePresent = Number(entry.beginTime || 0) !== 0 || Number(entry.endTime || 0) !== 0;
  if (effectiveTimePresent) {
    if (hasOwn(entry, "beginTime")) restored.beginTime = entry.beginTime;
    if (hasOwn(entry, "endTime")) restored.endTime = entry.endTime;
  }
  let activeFieldsComplete = true;
  [
    [1, ["weekRepeat"]],
    [2, ["timePeriodBegin1", "timePeriodEnd1"]],
    [4, ["timePeriodBegin2", "timePeriodEnd2"]],
    [8, ["timePeriodBegin3", "timePeriodEnd3"]],
    [16, ["times"]],
  ].forEach(([bit, fields]) => {
    if (!(repeat & bit)) return;
    fields.forEach((key) => {
      if (hasOwn(entry, key)) restored[key] = entry[key];
      else activeFieldsComplete = false;
    });
  });
  return restored.code && Number.isFinite(restored.type) && Number.isInteger(restored.repeat) && activeFieldsComplete
    ? restored
    : null;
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

export function accessResultMatchesRule(result, rule) {
  if (!rule) return true;
  if (rule === "nonzero") return Number.isInteger(result) && result !== 0;
  return false;
}

export function physicalTimelineActions(actions) {
  const source = Array.isArray(actions) ? actions.filter((action) => action && typeof action === "object") : [];
  const preflight = source.find((action) => action.name === "机械臂预检");
  return source
    .filter((action) => action.name !== "机械臂预检")
    .map((action) => {
      if (action.name !== "动态密码输入") return { ...action };
      return {
        ...action,
        reportLabel: "启动机械臂输入密码",
        loadLimit: action.loadLimit ?? preflight?.loadLimit ?? null,
      };
    });
}

const ROBOT_PREFLIGHT_ERROR_CODES = new Set([
  "PHYSICAL_START_FAILED",
  "ROBOT_URL_INVALID",
  "ROBOT_UNREACHABLE",
  "ROBOT_RESPONSE_INVALID",
  "ROBOT_NOT_CONNECTED",
  "ROBOT_NOT_SYNCED",
  "ROBOT_BUSY",
  "ROBOT_KEYPAD_NOT_CALIBRATED",
  "ROBOT_WORKFLOW_MISSING",
  "BLE_TARGET_MISSING",
  "BLE_AUTH_KEY_MISSING",
  "BLE_CONNECT_OR_AUTH_FAILED",
  "BLE_ONE_KEY_UNLOCK_FAILED",
  "BLE_ONE_KEY_UNLOCK_FAILED_REPLY_TIMEOUT",
  "BLE_ONE_KEY_UNLOCK_FAILED_REJECTED",
  "MQTT_UNLOCK_CONFIG_REJECTED",
  "MQTT_UNLOCK_CONFIG_REPLY_TIMEOUT",
  "MQTT_UNLOCK_CONFIG_MISMATCH",
]);

export function physicalDidNotMove(physical) {
  if (!physical || physical.status === "passed") return false;
  return physical.phase === "preflight" || ROBOT_PREFLIGHT_ERROR_CODES.has(String(physical.errorCode || ""));
}

export function physicalFailureMessage(physical) {
  const reason = String(physical?.message || physical?.error || "机械臂物理闭环未完成").trim();
  if (!physicalDidNotMove(physical) || reason.includes("机械臂未动作")) return reason;
  return `机械臂未动作：${reason}`;
}

export function selectCaseBaseVerdict(
  executionVerdict,
  preparationVerdict,
  protocolVerdict,
  physicalOwnsPrimary = false,
) {
  if (executionVerdict) return executionVerdict;
  if (!preparationVerdict?.passed) return preparationVerdict;
  if (physicalOwnsPrimary) {
    return { passed: true, code: "", message: "主请求由机械臂物理闭环判定" };
  }
  return protocolVerdict;
}

export function combinedCaseElapsedMs(primaryElapsedMs, physicalElapsedMs, physicalOwnsPrimary = false) {
  const primary = Number(primaryElapsedMs || 0);
  const physical = Number(physicalElapsedMs || 0);
  return physicalOwnsPrimary ? (physical || primary) : primary + physical;
}

export function isTransientLocalFetchError(error) {
  if (!error || String(error?.name || "") === "AbortError") return false;
  const message = String(error?.message || error).toLowerCase();
  return [
    "failed to fetch",
    "networkerror",
    "network request failed",
    "load failed",
    "connection reset",
    "connection refused",
  ].some((text) => message.includes(text));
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

export function mqttUpgradeFailureEvent(result, request) {
  return (result?.received || []).find((message) => {
    const event = message?.payload;
    return message?.topic === "access_device/v1/event"
      && message?.retain !== true
      && event?.uuid === request?.uuid
      && event?.cmd === "alarm"
      && String(event?.data?.type) === "5"
      && String(event?.data?.value) === "0";
  }) || null;
}

export function upgradeSkippedVerdict(result) {
  return { passed: false, resultCategory: "skipped", code: "",
    message: `设备当前已是目标版本 ${result.currentVersion}，已跳过重复升级，未发送升级指令` };
}

export function mqttUpgradeSkipResult(request, preparations = []) {
  if (request.cmd !== "upgradeFirmware" || request.allowInvalid || !request.expectedUpgradeVersion || !request.upgradeVersionKey) return null;
  const currentVersion = verificationConfigValue(request.configBeforeAction, request.upgradeVersionKey);
  if (currentVersion == null || String(currentVersion).trim() !== String(request.expectedUpgradeVersion).trim()) return null;
  return { ok: true, upgradeSkipped: true, currentVersion,
    mainRequestExecuted: false, received: [], preparations,
    verifications: [], restorations: [], elapsedMs: 0 };
}

export const CAPABILITY_STATES = Object.freeze([
  "supported",
  "unsupported",
  "unknown",
]);

const CAPABILITY_STATE_SET = new Set(CAPABILITY_STATES);
const CAPABILITY_OVERRIDE_STATE_SET = new Set(["supported", "unsupported"]);
const CAPABILITY_FILTER_SET = new Set(["all", "differences", "pending"]);
const BLANK_TEMPLATE_ID = "BLANK_PROFILE";
const PUBLISHED_MODEL_ORDER = Object.freeze(["001", "002", "K004", "004_FP"]);
const DEFAULT_MQTT_FIRMWARE_TARGETS = Object.freeze({
  0: Object.freeze({ label: "主设备", versionKey: "sysInfo.version" }),
  1: Object.freeze({ label: "子设备", versionKey: "sysInfo.subVersion1" }),
  2: Object.freeze({ label: "WiFi", versionKey: "sysInfo.subVersion2" }),
});

function text(value) {
  return String(value ?? "").trim();
}

function profileId(profile) {
  return text(profile?.modelId || profile?.profileId || profile?.id);
}

function profileVersion(profile) {
  return text(profile?.profileVersion || profile?.version || profile?.publishedVersion);
}

function lifecycleStatus(profile) {
  return text(profile?.lifecycleStatus || profile?.status).toLowerCase();
}

function capabilityScope(value) {
  const scope = text(value).toLowerCase();
  return ["shared", "mqtt", "ble"].includes(scope) ? scope : "shared";
}

export function normalizeCapabilityMap(value) {
  if (Array.isArray(value)) {
    return Object.fromEntries(value.map((capability) => [text(capability), "supported"]).filter(([key]) => key));
  }
  if (!value || typeof value !== "object") return {};
  return Object.fromEntries(
    Object.entries(value)
      .map(([capability, status]) => [text(capability), text(status).toLowerCase()])
      .filter(([capability, status]) => capability && CAPABILITY_STATE_SET.has(status)),
  );
}

export function normalizeProfile(profile) {
  const capabilities = normalizeCapabilityMap(
    profile?.effectiveCapabilities
      || profile?.resolvedCapabilities
      || profile?.capabilities,
  );
  return {
    ...profile,
    modelId: profileId(profile),
    displayName: text(profile?.displayName || profile?.name || profileId(profile)),
    profileVersion: profileVersion(profile),
    lifecycleStatus: lifecycleStatus(profile),
    capabilities,
    manufacturerIds: Array.isArray(profile?.manufacturerIds)
      ? profile.manufacturerIds.map(text).filter(Boolean)
      : [],
  };
}

export function normalizeProfileCatalog(payload = {}) {
  const sourceProfiles = Array.isArray(payload?.profiles) ? payload.profiles : [];
  const sourceTemplates = Array.isArray(payload?.templates) ? payload.templates : [];
  const profiles = sourceProfiles.map(normalizeProfile);
  const templates = sourceTemplates.map(normalizeProfile);
  return {
    profiles,
    templates,
    capabilityCatalog: normalizeCapabilityCatalog(
      payload?.capabilityCatalog || payload?.capability_catalog,
    ),
    publishedProfiles: profiles.filter((profile) => (
      profile.lifecycleStatus === "published"
      || profile.lifecycleStatus === "已发布"
      || Boolean(profile.profileVersion && !profile.lifecycleStatus)
    )),
  };
}

export function publishedProfileOptionLabel(profile) {
  const normalized = normalizeProfile(profile);
  return normalized.displayName || normalized.modelId;
}

export function sortPublishedProfiles(profiles = []) {
  const order = new Map(PUBLISHED_MODEL_ORDER.map((modelId, index) => [modelId, index]));
  return [...profiles].sort((left, right) => {
    const leftIndex = order.get(normalizeProfile(left).modelId) ?? Number.MAX_SAFE_INTEGER;
    const rightIndex = order.get(normalizeProfile(right).modelId) ?? Number.MAX_SAFE_INTEGER;
    return leftIndex - rightIndex
      || publishedProfileOptionLabel(left).localeCompare(publishedProfileOptionLabel(right));
  });
}

export function mqttFirmwareTarget(profile, type) {
  const normalizedType = Number(type);
  const fallback = DEFAULT_MQTT_FIRMWARE_TARGETS[normalizedType]
    || DEFAULT_MQTT_FIRMWARE_TARGETS[0];
  const target = profile?.mqttFirmwareTargets?.[String(normalizedType)]
    || profile?.mqttFirmwareTargets?.[normalizedType];
  return {
    label: text(target?.label) || fallback.label,
    versionKey: text(target?.versionKey) || fallback.versionKey,
  };
}

export function normalizeCapabilityCatalog(value = {}) {
  const groups = (Array.isArray(value?.groups) ? value.groups : [])
    .map((group) => ({
      id: text(group?.id || group?.groupId || group?.group_id),
      label: text(group?.label || group?.name || group?.id),
      scope: capabilityScope(group?.scope),
    }))
    .filter((group) => group.id);
  const capabilities = (Array.isArray(value?.capabilities) ? value.capabilities : [])
    .map((capability) => ({
      id: text(capability?.id || capability?.capabilityId || capability?.capability_id),
      groupId: text(capability?.groupId || capability?.group_id || capability?.group),
      label: text(capability?.label || capability?.name || capability?.id),
      scope: capabilityScope(capability?.scope),
    }))
    .filter((capability) => capability.id);
  const knownGroupIds = new Set(groups.map((group) => group.id));
  capabilities.forEach((capability) => {
    if (capability.groupId && !knownGroupIds.has(capability.groupId)) {
      groups.push({
        id: capability.groupId,
        label: capability.groupId,
        scope: "shared",
      });
      knownGroupIds.add(capability.groupId);
    }
  });
  return { groups, capabilities };
}

export function profileEditorEntries(profiles = []) {
  const entries = new Map();
  profiles.map(normalizeProfile).forEach((profile) => {
    const current = entries.get(profile.modelId) || {
      modelId: profile.modelId,
      published: null,
      draft: null,
    };
    if (profile.lifecycleStatus === "draft") current.draft = profile;
    else if (profile.lifecycleStatus === "published") current.published = profile;
    entries.set(profile.modelId, current);
  });
  return [...entries.values()]
    .map((entry) => ({ ...entry, editable: entry.draft || entry.published }))
    .sort((left, right) => left.modelId.localeCompare(right.modelId));
}

export function profileTemplateSelection(profile, templates = []) {
  const choices = [...templates];
  const snapshot = profile?.templateSnapshot;
  if (snapshot?.templateId && snapshot.templateVersion && !choices.some((template) => (
    template.modelId === snapshot.templateId
    && template.profileVersion === snapshot.templateVersion
  ))) {
    choices.push({
      modelId: snapshot.templateId,
      profileVersion: snapshot.templateVersion,
      displayName: snapshot.templateId,
      capabilities: snapshot.capabilities || {},
      historical: true,
    });
  }
  const selected = choices.find((template) => (
    template.modelId === snapshot?.templateId
    && template.profileVersion === snapshot?.templateVersion
  )) || null;
  return { choices, selected };
}

export function profileManagementStepIds({
  isPublished = false,
  hasExistingProfile = false,
  hasBleBinding = false,
  hasManufacturerId = false,
} = {}) {
  const steps = ["identity", "capabilities"];
  if (isPublished) steps.push("protocolBindings");
  if (hasBleBinding || (hasExistingProfile && hasManufacturerId)) steps.push("recognition");
  return steps;
}

export function profileForBleDevice(device, profiles = []) {
  if (!device) return null;
  const direct = device.profile && typeof device.profile === "object"
    ? normalizeProfile(device.profile)
    : null;
  if (direct?.modelId && direct.profileVersion) return direct;
  const identifiers = new Set([
    text(device.modelId),
    text(device.profileId),
    text(device.deviceType),
  ].filter(Boolean));
  return profiles.find((profile) => (
    identifiers.has(profile.modelId)
    || (Array.isArray(profile.deviceAliases) && profile.deviceAliases.some((alias) => identifiers.has(text(alias))))
  )) || null;
}

export function evaluateCaseCapabilities(item, profile, source = "") {
  const requiredCapabilities = Array.isArray(item?.requiredCapabilities)
    ? [...new Set(item.requiredCapabilities.map(text).filter(Boolean))]
    : [];
  const normalizedProfile = profile ? normalizeProfile(profile) : null;
  if (!normalizedProfile?.modelId || !normalizedProfile.profileVersion) {
    return {
      status: "blocked",
      sendAllowed: false,
      modelId: normalizedProfile?.modelId || "",
      profileVersion: normalizedProfile?.profileVersion || "",
      source: text(source),
      requiredCapabilities,
      resultStatuses: ["blocked"],
      capabilityDecisions: requiredCapabilities.map((capability) => ({ capability, status: "unknown" })),
      decisions: requiredCapabilities.map((capability) => ({ capability, status: "unknown" })),
      reasons: ["未选择或未识别有效的已发布型号"],
    };
  }
  if (item?.custom && (!item.modelId || item.modelId !== normalizedProfile.modelId)) {
    return {
      status: "not-supported", sendAllowed: false, modelId: normalizedProfile.modelId,
      profileVersion: normalizedProfile.profileVersion, source: text(source), requiredCapabilities,
      resultStatuses: ["not-supported"], capabilityDecisions: [], decisions: [],
      reasons: [item.modelId ? "此手动用例属于其他型号" : "旧手动用例尚未分配型号"],
    };
  }
  const decisions = requiredCapabilities.map((capability) => ({
    capability,
    status: normalizedProfile.capabilities[capability] || "unknown",
  }));
  if (Array.isArray(item?.supportedModels) && item.supportedModels.length
      && !item.supportedModels.includes(normalizedProfile.modelId)) {
    return {
      status: "not-supported", sendAllowed: false, modelId: normalizedProfile.modelId,
      profileVersion: normalizedProfile.profileVersion, source: text(source), requiredCapabilities,
      resultStatuses: ["not-supported"], capabilityDecisions: decisions, decisions,
      reasons: ["此测试项不属于当前型号的协议目录"],
    };
  }
  const unsupported = decisions.filter((decision) => decision.status === "unsupported");
  const unknown = decisions.filter((decision) => decision.status !== "supported" && decision.status !== "unsupported");
  const reasons = [
    ...unsupported.map((decision) => `${decision.capability}：unsupported`),
    ...unknown.map((decision) => `${decision.capability}：unknown`),
  ];
  const status = unknown.length ? "blocked" : unsupported.length ? "not-supported" : "allowed";
  const resultStatuses = [
    ...(unsupported.length ? ["not-supported"] : []),
    ...(unknown.length ? ["blocked"] : []),
  ];
  return {
    status,
    sendAllowed: status === "allowed",
    modelId: normalizedProfile.modelId,
    profileVersion: normalizedProfile.profileVersion,
    source: text(source),
    requiredCapabilities,
    resultStatuses: resultStatuses.length ? resultStatuses : ["supported"],
    capabilityDecisions: decisions,
    decisions,
    reasons,
  };
}

export function effectiveCapabilities(template, overrides = {}) {
  const baseline = normalizeProfile(template).capabilities;
  const normalizedOverrides = normalizeCapabilityMap(overrides);
  return { ...baseline, ...normalizedOverrides };
}

export function compactCapabilityOverrides(template, overrides = {}) {
  const baseline = normalizeProfile(template).capabilities;
  return Object.fromEntries(
    Object.entries(normalizeCapabilityMap(overrides))
      .filter(([, status]) => CAPABILITY_OVERRIDE_STATE_SET.has(status))
      .filter(([capability, status]) => status !== (baseline[capability] || "unknown")),
  );
}

export function capabilityNames(template, draft = {}) {
  return [...new Set([
    ...Object.keys(normalizeProfile(template).capabilities),
    ...Object.keys(normalizeCapabilityMap(draft.capabilityOverrides)),
  ])].sort();
}

export function capabilityEditorGroups(
  catalog,
  template,
  overrides = {},
  filter = "differences",
) {
  const normalizedCatalog = normalizeCapabilityCatalog(catalog);
  const baseline = normalizeProfile(template).capabilities;
  const compactedOverrides = compactCapabilityOverrides(template, overrides);
  const catalogById = new Map(
    normalizedCatalog.capabilities.map((capability) => [capability.id, capability]),
  );
  const capabilityIds = [...new Set([
    ...normalizedCatalog.capabilities.map((capability) => capability.id),
    ...Object.keys(baseline),
    ...Object.keys(normalizeCapabilityMap(overrides)),
  ])];
  const fallbackGroupId = "other";
  const rows = capabilityIds.map((capabilityId) => {
    const definition = catalogById.get(capabilityId);
    const baselineStatus = baseline[capabilityId] || "unknown";
    const overrideStatus = compactedOverrides[capabilityId] || "";
    const effectiveStatus = overrideStatus || baselineStatus;
    return {
      id: capabilityId,
      groupId: definition?.groupId || fallbackGroupId,
      label: definition?.label || capabilityId,
      scope: definition?.scope || "shared",
      baselineStatus,
      overrideStatus,
      effectiveStatus,
      isDifference: Boolean(overrideStatus),
      isPending: effectiveStatus === "unknown",
    };
  });
  const selectedFilter = CAPABILITY_FILTER_SET.has(filter) ? filter : "differences";
  const visibleRows = rows.filter((row) => (
    selectedFilter === "all"
    || (selectedFilter === "differences" && row.isDifference)
    || (selectedFilter === "pending" && row.isPending)
  ));
  const groupDefinitions = [...normalizedCatalog.groups];
  if (rows.some((row) => row.groupId === fallbackGroupId)) {
    groupDefinitions.push({
      id: fallbackGroupId,
      label: "其他功能",
      scope: "shared",
    });
  }
  const groups = groupDefinitions
    .map((group) => ({
      ...group,
      capabilities: visibleRows.filter((row) => row.groupId === group.id),
      totalCount: rows.filter((row) => row.groupId === group.id).length,
    }))
    .filter((group) => group.capabilities.length);
  return {
    filter: selectedFilter,
    groups,
    capabilities: rows,
    counts: {
      all: rows.length,
      differences: rows.filter((row) => row.isDifference).length,
      pending: rows.filter((row) => row.isPending).length,
    },
  };
}

export function applyCapabilityGroupAction(
  template,
  overrides,
  capabilityIds,
  action,
) {
  const next = { ...compactCapabilityOverrides(template, overrides) };
  const normalizedAction = text(action);
  if (!["inherit", "supported", "unsupported"].includes(normalizedAction)) return next;
  const baseline = normalizeProfile(template).capabilities;
  [...new Set((capabilityIds || []).map(text).filter(Boolean))].forEach((capability) => {
    if (normalizedAction === "inherit") {
      delete next[capability];
      return;
    }
    if (normalizedAction === (baseline[capability] || "unknown")) {
      delete next[capability];
      return;
    }
    next[capability] = normalizedAction;
  });
  return next;
}

export function capabilityDraftSummary(
  catalog,
  template,
  overrides = {},
  preview = null,
) {
  const impactLists = [preview?.caseImpacts, preview?.impacts];
  const providedImpacts = impactLists.find(Array.isArray);
  const directImpactCount = [
    preview?.affectedCaseCount,
    preview?.caseImpactCount,
    preview?.summary?.affectedCaseCount,
  ].find((value) => Number.isFinite(Number(value)));
  const affectedImpacts = providedImpacts?.filter((impact) => {
    const status = text(impact?.status || impact?.result).toLowerCase();
    const resultStatuses = Array.isArray(impact?.resultStatuses)
      ? impact.resultStatuses.map((item) => text(item).toLowerCase())
      : [];
    return !["allowed", "supported"].includes(status)
      || resultStatuses.some((item) => ["not-supported", "blocked"].includes(item));
  });
  const affectedCaseCount = providedImpacts
    ? new Set(
      affectedImpacts
        .map((impact) => text(impact?.caseId || impact?.id || impact?.name))
        .filter(Boolean),
    ).size
    : directImpactCount === undefined ? null : Number(directImpactCount);
  if (template?.modelId === BLANK_TEMPLATE_ID) {
    return {
      totalCount: 0,
      inheritedCount: 0,
      differenceCount: 0,
      pendingCount: 0,
      affectedCaseCount,
    };
  }
  const editor = capabilityEditorGroups(catalog, template, overrides, "all");
  const baseline = normalizeProfile(template).capabilities;
  const compactedOverrides = compactCapabilityOverrides(template, overrides);
  return {
    totalCount: editor.counts.all,
    inheritedCount: Object.keys(baseline).filter((id) => !(id in compactedOverrides)).length,
    differenceCount: editor.counts.differences,
    pendingCount: editor.counts.pending,
    affectedCaseCount,
  };
}

export function buildProfileDraft(values = {}) {
  const normalizedOverrides = Object.fromEntries(
    Object.entries(normalizeCapabilityMap(values.capabilityOverrides))
      .filter(([, status]) => CAPABILITY_OVERRIDE_STATE_SET.has(status)),
  );
  const overrides = values.templateCapabilities === undefined
    ? normalizedOverrides
    : compactCapabilityOverrides(
      { capabilities: values.templateCapabilities },
      normalizedOverrides,
    );
  return {
    modelId: text(values.modelId),
    displayName: text(values.displayName),
    templateId: text(values.templateId),
    templateVersion: text(values.templateVersion),
    capabilityOverrides: overrides,
    ...(Array.isArray(values.protocolTypes) ? { protocolTypes: values.protocolTypes.map(text).filter(Boolean) } : {}),
    manufacturerIds: Array.isArray(values.manufacturerIds)
      ? values.manufacturerIds.map(text).filter(Boolean)
      : text(values.manufacturerIds).split(/[,，\s]+/).map(text).filter(Boolean),
  };
}

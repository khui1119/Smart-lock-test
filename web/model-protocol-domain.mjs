import { profileEditorEntries } from "./device-profile-domain.mjs";

const MQTT_COMPATIBLE_MODELS = new Set(["001", "002"]);
const BLE_COMPATIBLE_MODELS = new Set(["001", "002", "K004", "004_FP"]);

export function effectiveProtocolTypes(profile, catalog = {}) {
  if (Array.isArray(profile?.protocolTypes)) return [...profile.protocolTypes];
  const types = new Set((catalog.bindings || [])
    .filter((binding) => binding.modelId === profile?.modelId)
    .map((binding) => binding.reference?.transport).filter(Boolean));
  if (profile?.templateSnapshot?.templateId !== "BLANK_PROFILE") {
    if (MQTT_COMPATIBLE_MODELS.has(profile?.modelId)) { types.add("mqtt"); types.add("ble"); }
    else if (BLE_COMPATIBLE_MODELS.has(profile?.modelId)) types.add("ble");
  }
  (profile?.effectiveProtocolTypes || []).forEach((type) => types.add(type));
  return [...types];
}

export function modelNavigationState(profiles = [], selectedModelId = "", sharedMode = false, catalog = {}) {
  const entries = profileEditorEntries(profiles);
  const navigationTypes = (profile) => {
    const values = new Set(effectiveProtocolTypes(profile, catalog));
    (catalog.drafts || []).filter((draft) => draft.targetModelId === profile.modelId)
      .forEach((draft) => { if (draft.fields?.transport) values.add(draft.fields.transport); });
    return [...values];
  };
  const protocolTypes = [...(catalog.protocolTypes || [{ id: "mqtt", displayName: "MQTT" }, { id: "ble", displayName: "BLE" }])];
  for (const draft of catalog.drafts || []) {
    const id = draft.fields?.transport;
    if (id && !protocolTypes.some((type) => type.id === id)) protocolTypes.push({ id, displayName: id.toUpperCase() });
  }
  const groups = protocolTypes
    .map((type) => ({ ...type, entries: entries.filter((entry) => navigationTypes(entry.editable).includes(type.id)) }))
    .filter((group) => group.entries.length);
  const unassigned = entries.filter((entry) => !navigationTypes(entry.editable).length);
  if (unassigned.length) groups.push({ id: "__unassigned__", displayName: "待分配", entries: unassigned });
  groups.forEach((group) => group.entries.sort((a, b) => (
    (a.editable.displayName || a.modelId).localeCompare(b.editable.displayName || b.modelId, "zh-CN", { numeric: true })
  )));
  if (sharedMode) return { entries, groups, selectedModelId: "", sharedMode: true };
  const selected = entries.find((entry) => entry.modelId === selectedModelId) || entries[0];
  return selected
    ? { entries, groups, selectedModelId: selected.modelId, sharedMode: false }
    : { entries, groups, selectedModelId: "", sharedMode: true };
}

export function isPublishedProfile(profile) {
  return Boolean(profile && (
    profile.lifecycleStatus === "published"
    || profile.lifecycleStatus === "已发布"
    || profile.status === "published"
  ));
}

export function filterModelNavigationGroups(groups, query = "", catalog = {}, builtins = []) {
  const keyword = query.trim().toLocaleLowerCase();
  if (!keyword) return groups;
  return groups.map((group) => ({ ...group, entries: group.entries.filter((entry) => {
    const protocols = modelProtocolRows(catalog, builtins, entry.published || entry.editable)
      .filter(({ item }) => (item.transport || item.fields?.transport) === group.id)
      .flatMap(({ item }) => [item.metadata?.displayName, item.displayName, item.fields?.displayName, item.adapterId]);
    return [group.id, group.displayName, entry.modelId, entry.editable?.displayName, entry.published?.displayName, ...protocols]
      .filter(Boolean).join(" ").toLocaleLowerCase().includes(keyword);
  }) })).filter((group) => group.entries.length);
}

export function canCreateProtocolForProfile(profile) {
  return isPublishedProfile(profile);
}

export function protocolTargetForProfile(profile, sharedMode = false) {
  return !sharedMode && canCreateProtocolForProfile(profile)
    ? profile.modelId
    : "";
}

export function builtinCompatibility(profile, transport) {
  if (!isPublishedProfile(profile)) return false;
  if (profile.templateSnapshot?.templateId === "BLANK_PROFILE") return false;
  if (!effectiveProtocolTypes(profile).includes(transport)) return false;
  return transport === "mqtt"
    ? MQTT_COMPATIBLE_MODELS.has(profile.modelId)
    : transport === "ble" && BLE_COMPATIBLE_MODELS.has(profile.modelId);
}

export function modelProtocolFeatureRows(profile, transport, payload = {}, capabilityCatalog = []) {
  if (!isPublishedProfile(profile) || !transport) return [];
  const catalog = payload.catalog || payload;
  const builtins = payload.builtins || catalog.builtins || [];
  const groups = new Map((payload.capabilityCatalog?.groups || []).map((item) => [item.id, item.label]));
  const definitions = new Map(capabilityCatalog.map((item) => [item.id, item]));
  const activeDefinition = (id, kind, adapterId, version) => {
    const base = { kind, modelId: profile.modelId, transport, adapterId, version };
    const selection = (catalog.featureSelections || []).find((item) => item.base && item.base.kind === base.kind
      && item.base.modelId === base.modelId && item.base.transport === base.transport
      && item.base.adapterId === base.adapterId && item.base.version === base.version && item.featureId === id);
    return (catalog.featureReleases || []).find((item) => item.revisionId === selection?.revisionId
      && item.featureId === id && item.base?.modelId === profile.modelId)?.definition || null;
  };
  const classification = (id, feature, definition) => {
    const capability = definitions.get(id);
    const groupId = capability?.groupId || feature?.groupId || feature?.categoryId || "";
    const groupLabel = groups.get(groupId) || ({ device_info: "设备信息", network: "网络与配网", firmware_resource: "固件与资源",
      device_recovery: "设备恢复", remote_control: "远程控制" })[groupId] || feature?.category || feature?.categoryLabel || "";
    if (groupId === "configuration") return /(?:\.read|\.query|read|query)/i.test(id) ? "配置查询" : "配置修改";
    if (groupId === "credentials") return "权限";
    if (groupId === "events") return "事件";
    if (groupId === "access_records") return "通行记录";
    return groupLabel || definition?.category || "其他";
  };
  const binding = (catalog.bindings || []).find((item) => item.modelId === profile.modelId
    && item.reference?.transport === transport);
  if (binding) {
    const reference = binding.reference;
    const protocol = (catalog.published || []).find((item) => item.adapterId === reference.adapterId
      && item.transport === reference.transport && item.version === reference.version);
    if (!protocol) return [];
    return (protocol.metadata?.features || []).flatMap((feature) => {
      const id = typeof feature === "string" ? feature : feature?.id;
      if (typeof id !== "string" || !id.trim()) return [];
      const status = binding.supportedFeatures?.[id] || "unknown";
      if (status === "unsupported") return [];
      const definition = activeDefinition(id, "published", protocol.adapterId, protocol.version);
      const operationVariants = Array.isArray(definition?.operationVariants) ? definition.operationVariants : [];
      return [{ kind: "published", id, label: definition?.featureLabel || feature?.label || feature?.name || id,
        source: protocol.metadata?.displayName || protocol.adapterId, transport,
        version: protocol.version, adapterId: protocol.adapterId, status: ["supported", "unknown"].includes(status) ? status : "unknown",
        category: classification(id, feature, definition), operationLabels: operationVariants.map((item) => item.label || item.id).filter(Boolean) }];
    });
  }
  const builtinEntry = modelProtocolRows(catalog, builtins, profile)
    .find(({ kind, item }) => kind === "builtin" && item.transport === transport);
  if (!builtinEntry) return [];
  return Object.entries(profile.capabilities || {}).flatMap(([id, value]) => {
    const definition = definitions.get(id);
    if (definition && definition.scope !== "shared" && definition.scope !== transport) return [];
    if (value === "unsupported") return [];
    const active = activeDefinition(id, "builtin", builtinEntry.item.protocolId, "legacy");
    const operationVariants = Array.isArray(active?.operationVariants) ? active.operationVariants : [];
    return [{ kind: "builtin", id, label: active?.featureLabel || definition?.label || id, adapterId: builtinEntry.item.protocolId, version: "legacy",
      source: "内置协议功能", transport,
      status: !definition || !["supported", "unknown"].includes(value) ? "unknown" : value,
      category: classification(id, definition, active), operationLabels: operationVariants.map((item) => item.label || item.id).filter(Boolean) }];
  });
}

export function sortModelProtocolFeatureRows(rows = []) {
  const order = new Map([["配置查询", 0], ["配置修改", 1], ["权限", 2]]);
  return rows.map((row, index) => ({ row, index }))
    .sort((a, b) => (order.get(a.row.category) ?? 3) - (order.get(b.row.category) ?? 3) || a.index - b.index)
    .map(({ row }) => row);
}

export function modelProtocolDraftRows(modelId, transport, drafts = []) {
  return drafts.filter((draft) => !draft.fields?.featureEditBase && !String(draft.sourceReference || "").startsWith("feature-edit:")
    && draft.targetModelId === modelId && draft.fields?.transport === transport)
    .map((draft) => ({ kind: "draft", draftId: draft.draftId,
      id: draft.fields?.displayName || draft.sourceReference || draft.draftId,
      label: draft.fields?.displayName || "未命名协议草稿",
      source: draft.sourceReference || "协议草稿" }));
}

export function modelProtocolRows(catalog = {}, builtins = [], profile = null, sharedMode = false) {
  const drafts = (catalog.drafts || []).filter((draft) => !draft.fields?.featureEditBase
    && !String(draft.sourceReference || "").startsWith("feature-edit:"));
  const published = catalog.published || [];
  const bindings = catalog.bindings || [];
  if (sharedMode) {
    const bound = new Set(bindings.map((item) => (
      `${item.reference?.adapterId || ""}\0${item.reference?.transport || ""}\0${item.reference?.version || ""}`
    )));
    return [
      ...drafts.filter((item) => !item.targetModelId || !(catalog.modelIds || []).includes(item.targetModelId)).map((item) => ({ kind: "draft", item })),
      ...published.filter((item) => !bound.has(`${item.adapterId}\0${item.transport}\0${item.version}`))
        .map((item) => ({ kind: "published", item })),
    ];
  }
  const modelId = profile?.modelId;
  const boundTransports = new Set(bindings.filter((item) => item.modelId === modelId).map((item) => item.reference?.transport));
  const profileBuiltins = isPublishedProfile(profile)
    ? builtins.filter((item) => builtinCompatibility(profile, item.transport) && !boundTransports.has(item.transport))
    : [];
  const references = bindings.filter((item) => item.modelId === modelId).map((item) => item.reference);
  return [
    ...profileBuiltins.map((item) => ({ kind: "builtin", item })),
    ...drafts.filter((item) => item.targetModelId === modelId).map((item) => ({ kind: "draft", item })),
    ...published.filter((item) => references.some((reference) => (
      reference?.adapterId === item.adapterId
      && reference?.transport === item.transport
      && reference?.version === item.version
    ))).map((item) => ({ kind: "published", item })),
  ];
}

import { profileEditorEntries } from "./device-profile-domain.mjs";

const MQTT_COMPATIBLE_MODELS = new Set(["001", "002"]);
const BLE_COMPATIBLE_MODELS = new Set(["001", "002", "K004", "004_FP"]);

export function modelNavigationState(profiles = [], selectedModelId = "", sharedMode = false) {
  const entries = profileEditorEntries(profiles);
  if (sharedMode) return { entries, selectedModelId: "", sharedMode: true };
  const selected = entries.find((entry) => entry.modelId === selectedModelId) || entries[0];
  return selected
    ? { entries, selectedModelId: selected.modelId, sharedMode: false }
    : { entries, selectedModelId: "", sharedMode: true };
}

export function isPublishedProfile(profile) {
  return Boolean(profile && (
    profile.lifecycleStatus === "published"
    || profile.lifecycleStatus === "已发布"
    || profile.status === "published"
  ));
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
  return transport === "mqtt"
    ? MQTT_COMPATIBLE_MODELS.has(profile.modelId)
    : transport === "ble" && BLE_COMPATIBLE_MODELS.has(profile.modelId);
}

export function modelProtocolRows(catalog = {}, builtins = [], profile = null, sharedMode = false) {
  const drafts = catalog.drafts || [];
  const published = catalog.published || [];
  const bindings = catalog.bindings || [];
  if (sharedMode) {
    const bound = new Set(bindings.map((item) => (
      `${item.reference?.adapterId || ""}\0${item.reference?.transport || ""}\0${item.reference?.version || ""}`
    )));
    return [
      ...builtins.map((item) => ({ kind: "builtin", item })),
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

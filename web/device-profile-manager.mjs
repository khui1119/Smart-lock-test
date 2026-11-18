import { managementQuery, debounceQuery } from "./management-query.mjs";
import { prepareModelCreation } from "./protocol-removal.mjs";
import { caseMatchesModelProtocol } from "./automation-case-scope.mjs";
import { groupManagementRows } from "./management-categories.mjs";
import { isRecycled, recycleButton } from "./catalog-recycle.mjs";
import { renderUpgradeConfigReuse } from "./upgrade-config-reuse.mjs";
import {
  applyCapabilityGroupAction,
  buildProfileDraft,
  capabilityDraftSummary,
  capabilityEditorGroups,
  compactCapabilityOverrides,
  evaluateCaseCapabilities,
  normalizeProfile,
  normalizeProfileCatalog,
  publishedProfileOptionLabel,
  profileEditorEntries,
  profileForBleDevice,
  profileManagementStepIds,
  profileTemplateSelection,
  sortPublishedProfiles,
} from "./device-profile-domain.mjs";
import { readMqttConnection } from "./shared-connection-parameters.mjs";
import { modelNavigationState, isPublishedProfile, effectiveProtocolTypes, modelProtocolDraftRows } from "./model-protocol-domain.mjs";
import { decodeWhitelistRequest, encodeWhitelistRequest, parseWhitelistTimestamp, whitelistTimestampLabel, WHITELIST_PASSWORD_ROLES } from "./ble-whitelist-editor.mjs";

const el = (id) => document.getElementById(id);
const CAPABILITY_STATUS_LABELS = {
  supported: "支持",
  unsupported: "不支持（不会发送）",
  unknown: "待确认（不会发送）",
};
const CAPABILITY_SCOPE_LABELS = {
  shared: "MQTT + BLE",
  mqtt: "MQTT",
  ble: "BLE",
};
const BLANK_TEMPLATE_ID = "BLANK_PROFILE";

export function createDeviceProfileManager({
  state,
  appendResultRecord,
  connectedBleDevice,
  maskBroker,
  renderCases,
  setStatus,
  updateAutomationModeUi,
}) {
  const fields = {
    openDialog: el("openDeviceProfileDialog"),
    pageList: el("modelManagementList"),
    pageMessage: el("modelManagementMessage"),
    dialog: el("deviceProfileDialog"),
    form: el("deviceProfileForm"),
    closeDialog: el("closeDeviceProfileDialog"),
    cancelDialog: el("cancelDeviceProfileDialog"),
    modelId: el("deviceProfileModelId"),
    displayName: el("deviceProfileDisplayName"),
    protocolTypes: el("deviceProfileProtocolTypes"),
    reuseProtocol: el("deviceProfileReuseProtocol"),
    reuseLabel: el("deviceProfileReuseLabel"),
    capabilitySection: el("deviceProfileCapabilitySection"),
    protocolPlans: el("deviceProfileProtocolPlans"),
    protocolPlanRows: el("deviceProfileProtocolPlanRows"),
    protocolPlanStatus: el("deviceProfileProtocolPlanStatus"),
    retryProtocolPlans: el("retryDeviceProfileProtocolPlans"),
    template: el("deviceProfileTemplate"),
    manufacturerIds: el("deviceProfileManufacturerIds"),
    capabilities: el("deviceProfileCapabilities"),
    capabilityFilters: [...document.querySelectorAll("[data-profile-capability-filter]")],
    protocolBindings: el("deviceProtocolBindingControls"),
    protocolSection: el("deviceProtocolBindings"),
    recognitionSection: el("deviceProfileRecognition"),
    protocolBindingNotice: el("deviceProtocolBindingNotice"),
    protocolBindingStatus: el("deviceProtocolBindingStatus"),
    preview: el("deviceProfilePreview"),
    reviewSection: el("deviceProfileReviewSection"),
    editorStatus: el("deviceProfileEditorStatus"),
    saveDraft: el("saveDeviceProfileDraft"),
    publish: el("publishDeviceProfile"),
    mqttProfile: el("mqttDeviceProfile"),
    bleDetectedProfile: el("bleDetectedProfile"),
    runSelected: el("runSelected"),
    uuid: el("uuid"),
    host: el("host"),
    port: el("port"),
    username: el("username"),
    password: el("password"),
  };
  let profiles = [];
  let templates = [];
  let templateChoices = [];
  let capabilityCatalog = { groups: [], capabilities: [] };
  let capabilityFilter = "differences";
  let editorCapabilityOverrides = {};
  let bleConnectedProfile = null;
  let loadError = "";
  let pendingPublishSignature = "";
  let protocolCatalog = { revision: 0, catalog: { published: [], bindings: [] } };
  let protocolCatalogError = "";
  let selectedManagementModelId = "";
  let selectedManagementTransport = "";
  let sharedManagementMode = false;
  let editingProfileId = "";
  let editorReadOnly = false;
  let creatingModelFlow = false;
  let publishedInThisFlow = false;
  let protocolPlanTargetId = "";
  let protocolPlansBusy = false;
  let profileActionBusy = false;
  const protocolPlans = new Map();
  const collapsedManagementGroups = new Set();
  let lastExpandedManagementSelection = "";
  let profileLoadRequestId = 0;
  let protocolLoadRequestId = 0;
  let lastSelectionEvent = "";
  let protocolFeaturePage = 1;
  let protocolFeaturePageSize = 20;
  let protocolFeatureQuery = "";
  let featureEditTarget = null;
  let featureEditLoadId = 0;

  function updateWhitelistVisibility() {
    const model = featureEditTarget?.whitelistDecoded;
    if (!model) return;
    const cycle = Number(el("bleWhitelistCycle").value);
    el("bleWhitelistWeekdayChecks").hidden = !(cycle & 1);
    for (let i = 1; i <= 3; i += 1) el(`bleWhitelistPeriod${i}Fields`).hidden = !(cycle & (1 << i));
    el("bleWhitelistCountLabel").hidden = !(cycle & 16);
    for (const [kind, role, value] of [
      ["bleWhitelistCredentialKind", "bleWhitelistCredentialRoleLabel", "bleWhitelistCredentialValueLabel"],
      ["bleWhitelistSimpleCredentialKind", "bleWhitelistSimpleCredentialRoleLabel", "bleWhitelistSimpleCredentialValueLabel"],
      ["bleWhitelistOldCredentialKind", "bleWhitelistOldCredentialRoleLabel", "bleWhitelistOldCredentialValueLabel"],
    ]) {
      const isOld = kind === "bleWhitelistOldCredentialKind";
      el(role).hidden = (isOld && model.command !== 0x18) || el(kind).value !== "runtime";
      el(value).hidden = (isOld && model.command !== 0x18) || el(kind).value !== "custom";
    }
  }

  function syncWhitelistFormToJson() {
    const target = featureEditTarget;
    if (!target?.whitelistDecoded) return;
    const id = "protocolFeatureBleRequest";
    const rawValue = el(id).value;
    JSON.parse(rawValue || "null");
    if (rawValue !== target.whitelistRawValue) {
      target.whitelistDecoded = null;
      el("protocolFeatureBleForm").hidden = true;
      el("protocolFeatureBleRaw").open = true;
      return;
    }
    const timeSeconds = (key) => {
      const value = el(key).value;
      if (!/^\d{2}:\d{2}(?::\d{2})?$/.test(value)) throw new Error("时段请输入 HH:MM 或 HH:MM:SS");
      const [h, m, s = 0] = value.split(":").map(Number);
      if (h > 23 || m > 59 || s > 59) throw new Error("时段时间无效");
      return h * 3600 + m * 60 + s;
    };
    const decoded = target.whitelistDecoded;
    if (decoded.mode === "credential") {
      const fields = { ...decoded.fields, credentialType: el("bleWhitelistSimpleType").value,
        credentialKind: el("bleWhitelistSimpleCredentialKind").value, role: el("bleWhitelistSimpleCredentialRole").value,
        credentialValue: el("bleWhitelistSimpleCredentialValue").value,
        ...(decoded.command === 0x13 ? { index: el("bleWhitelistIndex").value } : {}) };
      el(id).value = JSON.stringify(encodeWhitelistRequest(decoded, fields), null, 2);
      target.whitelistRawValue = el(id).value;
      return;
    }
    const fields = {
      startTimestamp: parseWhitelistTimestamp(el("bleWhitelistStart").value), endTimestamp: parseWhitelistTimestamp(el("bleWhitelistEnd").value),
      weekdays: el("bleWhitelistWeekdays").value, cycle: el("bleWhitelistCycle").value, count: el("bleWhitelistCount").value,
      periods: [1, 2, 3].map((i) => [timeSeconds(`bleWhitelistPeriod${i}Start`), timeSeconds(`bleWhitelistPeriod${i}End`)]),
      username: el("bleWhitelistUsername").value,
      credentialType: el("bleWhitelistCredentialType").value,
      source: decoded.fields.source,
      credentialKind: el("bleWhitelistCredentialKind").value, role: el("bleWhitelistCredentialRole").value,
      credentialValue: el("bleWhitelistCredentialValue").value,
      ...(decoded.command === 0x18 ? { oldCredentialKind: el("bleWhitelistOldCredentialKind").value,
        oldRole: el("bleWhitelistOldCredentialRole").value, oldCredentialValue: el("bleWhitelistOldCredentialValue").value } : {}),
    };
    const request = encodeWhitelistRequest(decoded, fields);
    el(id).value = JSON.stringify(request, null, 2);
    target.whitelistRawValue = el(id).value;
  }

  function renderWhitelistForm(request, reply = null) {
    const decoded = decodeWhitelistRequest(request);
    const supported = decoded?.mode === "record" || decoded?.mode === "credential";
    const panel = el("protocolFeatureBleForm");
    const raw = el("protocolFeatureBleRaw");
    panel.hidden = !supported;
    el("protocolFeatureEditKicker").hidden = true;
    el("protocolFeatureBleRequestLabel").hidden = false;
    el("protocolFeatureBleResponseLabel").hidden = false;
    el("protocolFeatureBleReplySummary").hidden = false;
    const replyPieces = [];
    if (reply && typeof reply === "object") {
      if (reply.commandHex != null) replyPieces.push(`回复命令 ${reply.commandHex}`);
      if (reply.statusHex != null) replyPieces.push(String(reply.statusHex).toLowerCase() === "0x00" ? "成功（0x00）" : `状态 ${reply.statusHex}`);
    }
    el("protocolFeatureBleReplySummary").textContent = replyPieces.length ? `预期响应：${replyPieces.join(" · ")}` : "预期响应：回复数据待确认";
    if (!supported) { raw.open = true; featureEditTarget.whitelistDecoded = null; return; }
    raw.open = false;
    featureEditTarget.whitelistDecoded = decoded;
    featureEditTarget.whitelistRawValue = el("protocolFeatureBleRequest").value;
    const fields = decoded.fields;
    const recordMode = decoded.mode === "record";
    el("bleWhitelistRecordFields").hidden = !recordMode;
    el("bleWhitelistCredentialFields").hidden = recordMode;
    const setRole = (id, role) => {
      const select = el(id);
      if (!select.options?.length || select.options.length < 11) {
        select.replaceChildren();
        for (const [value, label] of Object.entries(WHITELIST_PASSWORD_ROLES)) {
          const option = document.createElement("option"); option.value = value; option.textContent = label; select.append(option);
        }
      }
      if (role && ![...select.options].some((option) => option.value === role)) { const option = document.createElement("option"); option.value = role; option.textContent = `未知角色 ${role}`; select.append(option); }
      select.value = role || "primary";
    };
    const runtime = fields.credentialKind !== "custom";
    el("bleWhitelistCredentialKind").value = fields.credentialKind || (fields.role ? "runtime" : "custom");
    el("bleWhitelistCredentialValue").value = fields.credentialValue || "";
    el("bleWhitelistCredentialValueLabel").hidden = runtime;
    setRole("bleWhitelistCredentialRole", fields.role);
    if (decoded.command === 0x18) {
      el("bleWhitelistOldCredentialKindLabel").hidden = false; el("bleWhitelistOldCredentialRoleLabel").hidden = false;
      el("bleWhitelistOldCredentialValueLabel").hidden = fields.oldCredentialKind !== "custom";
      el("bleWhitelistOldCredentialKind").value = fields.oldCredentialKind || "runtime";
      el("bleWhitelistOldCredentialValue").value = fields.oldCredentialValue || "";
      setRole("bleWhitelistOldCredentialRole", fields.oldRole);
    } else {
      el("bleWhitelistOldCredentialKindLabel").hidden = true; el("bleWhitelistOldCredentialRoleLabel").hidden = true; el("bleWhitelistOldCredentialValueLabel").hidden = true;
    }
    if (!recordMode) {
      el("bleWhitelistSimpleType").value = String(fields.credentialType);
      if (!el("bleWhitelistSimpleType").value) {
        const option = document.createElement("option"); option.value = String(fields.credentialType); option.textContent = `未知类型 ${fields.credentialType}`; el("bleWhitelistSimpleType").append(option); el("bleWhitelistSimpleType").value = String(fields.credentialType);
      }
      el("bleWhitelistIndexLabel").hidden = decoded.command !== 0x13;
      el("bleWhitelistIndex").value = fields.index ?? "";
      el("bleWhitelistSimpleCredentialKind").value = fields.credentialKind || "runtime";
      el("bleWhitelistSimpleCredentialValueLabel").hidden = fields.credentialKind !== "custom";
      el("bleWhitelistSimpleCredentialValue").value = fields.credentialValue || "";
      setRole("bleWhitelistSimpleCredentialRole", fields.role);
      updateWhitelistVisibility();
      return;
    }
    el("bleWhitelistStart").value = whitelistTimestampLabel(fields.startTimestamp).replace(" ", "T");
    el("bleWhitelistEnd").value = whitelistTimestampLabel(fields.endTimestamp).replace(" ", "T");
    el("bleWhitelistWeekdays").value = fields.weekdays;
    el("bleWhitelistWeekdayChecks")?.querySelectorAll?.("input[data-weekday]").forEach((input) => { input.checked = Boolean(fields.weekdays & Number(input.dataset.weekday)); });
    el("bleWhitelistCycle").value = fields.cycle;
    el("bleWhitelistCycleChecks")?.querySelectorAll?.("input[data-cycle]").forEach((input) => { input.checked = Boolean(fields.cycle & Number(input.dataset.cycle)); });
    el("bleWhitelistCount").value = fields.count;
    el("bleWhitelistUsername").value = fields.username;
    const type = el("bleWhitelistCredentialType");
    if (!["0", "2", "3"].includes(String(fields.credentialType))) {
      const option = document.createElement("option"); option.value = String(fields.credentialType); option.textContent = `未知类型 ${fields.credentialType}`; type.append(option);
    }
    type.value = String(fields.credentialType);
    el("bleWhitelistSource").value = fields.source;
    fields.periods.forEach(([start, end], i) => {
      const fmt = (value) => [Math.floor(value / 3600), Math.floor(value % 3600 / 60), value % 60].map((n) => String(n).padStart(2, "0")).join(":");
      el(`bleWhitelistPeriod${i + 1}Start`).value = fmt(start); el(`bleWhitelistPeriod${i + 1}End`).value = fmt(end);
    });
    el("bleWhitelistCredentialRole").value = fields.role || "primary";
    el("bleWhitelistCredentialKind").value = fields.credentialKind || "runtime";
    el("bleWhitelistCredentialValue").value = fields.credentialValue || "";
    el("bleWhitelistCredentialValueLabel").hidden = fields.credentialKind !== "custom";
    updateWhitelistVisibility();
  }

  function bindActions() {
    document.body.append(fields.dialog);
    el("openDeviceProfilePageDialog")?.addEventListener("click", () => openManager());
    fields.mqttProfile.addEventListener("change", () => {
      renderCases();
      updateAutomationModeUi();
      updateExecutionUi();
    });
    fields.openDialog.addEventListener("click", () => window.DEVICE_TEST_SET_WORKSPACE?.("model-management"));
    el("modelProtocolEditFeatures")?.addEventListener("click", () => openManager(selectedManagementModelId));
    el("modelProtocolShared")?.addEventListener("click", () => selectManagementModel(""));
    fields.retryProtocolPlans.addEventListener("click", () => void processProtocolPlans(protocolPlanTargetId, true));
    el("modelProtocolFeatureSearch")?.addEventListener("input", debounceQuery((event) => {
      protocolFeatureQuery = event.target.value.trim().toLocaleLowerCase();
      protocolFeaturePage = 1;
      renderManagementDetails();
    }));
    el("modelProtocolFeaturePageSize")?.addEventListener("change", (event) => {
      protocolFeaturePageSize = Number(event.target.value) || 20;
      protocolFeaturePage = 1;
      renderManagementDetails();
    });
    el("modelProtocolFeaturePrevious")?.addEventListener("click", () => { protocolFeaturePage -= 1; renderManagementDetails(); });
    el("modelProtocolFeatureNext")?.addEventListener("click", () => { protocolFeaturePage += 1; renderManagementDetails(); });
    el("protocolFeatureEditCancel")?.addEventListener("click", () => el("protocolFeatureEditDialog")?.close());
    el("protocolFeatureEditClose")?.addEventListener("click", () => el("protocolFeatureEditDialog")?.close());
    el("protocolFeatureEditDialog")?.addEventListener("close", () => {
      if (el("protocolFeatureEditDialog")?.open) return;
      featureEditLoadId += 1;
      featureEditTarget = null;
    });
    el("protocolFeatureEditForm")?.addEventListener("submit", saveFeatureEdit);
    const featureEditChanged = () => {
      const target = featureEditTarget;
      if (!target?.loaded) return;
      target.dirty = true;
      el("protocolFeatureEditSave").disabled = globalThis.SMARTLOCK_CLOUD?.role === "user";
      el("protocolFeatureValidate").disabled = true;
      target.confirmationId = ""; target.validated = false;
      el("protocolFeatureConfirmCheck").checked = false;
      el("protocolFeatureConfirm").disabled = true; el("protocolFeaturePublish").disabled = true;
      el("protocolFeatureIssues").replaceChildren();
      void refreshFeatureBlePreview();
    };
    for (const id of ["protocolFeatureLabel", "protocolFeatureOperationName", "protocolFeatureRequestTopic", "protocolFeatureResponseTopic", "protocolFeatureRequestParameters", "protocolFeatureResponseParameters", "protocolFeatureBleRequest", "protocolFeatureBleResponse", "protocolFeatureSupportStatus"]) {
      el(id)?.addEventListener("input", featureEditChanged); el(id)?.addEventListener("change", featureEditChanged);
    }
    el("protocolFeatureValidate")?.addEventListener("click", () => void runFeatureAction("validate-feature"));
    el("protocolFeatureConfirmCheck")?.addEventListener("change", () => { el("protocolFeatureConfirm").disabled = !el("protocolFeatureConfirmCheck").checked || !featureEditTarget?.validated || Boolean(featureEditTarget?.issues?.length); });
    el("protocolFeatureConfirm")?.addEventListener("click", () => void runFeatureAction("confirm-feature"));
    el("protocolFeaturePublish")?.addEventListener("click", () => void runFeatureAction("publish-feature"));
    el("protocolFeatureRollback")?.addEventListener("click", () => void runFeatureAction("rollback-feature"));
    el("protocolFeatureVersionSelect")?.addEventListener("change", () => { el("protocolFeatureRollback").disabled = !el("protocolFeatureVersionSelect").value; });
    el("protocolFeatureVariant")?.addEventListener("change", (event) => {
      try { showFeatureVariant(Number(event.target.value)); }
      catch (error) {
        event.target.value = String(featureEditTarget?.variantIndex ?? 0);
        el("protocolFeatureEditStatus").textContent = `JSON 格式错误，无法切换操作：${error.message}`;
      }
    });
    for (const id of ["bleWhitelistStart", "bleWhitelistEnd", "bleWhitelistWeekdays", "bleWhitelistCycle", "bleWhitelistCount", "bleWhitelistUsername", "bleWhitelistCredentialType", "bleWhitelistCredentialRole", "bleWhitelistCredentialKind", "bleWhitelistCredentialValue", "bleWhitelistOldCredentialKind", "bleWhitelistOldCredentialRole", "bleWhitelistOldCredentialValue", "bleWhitelistSimpleType", "bleWhitelistIndex", "bleWhitelistSimpleCredentialKind", "bleWhitelistSimpleCredentialRole", "bleWhitelistSimpleCredentialValue", "bleWhitelistPeriod1Start", "bleWhitelistPeriod1End", "bleWhitelistPeriod2Start", "bleWhitelistPeriod2End", "bleWhitelistPeriod3Start", "bleWhitelistPeriod3End"]) {
      el(id)?.addEventListener("change", () => {
        updateWhitelistVisibility();
        try { syncWhitelistFormToJson(); el("protocolFeatureEditStatus").textContent = ""; featureEditChanged(); }
        catch (error) { el("protocolFeatureEditStatus").textContent = `白名单字段无效：${error.message}`; }
      });
    }
    el("bleWhitelistWeekdayChecks")?.addEventListener("change", () => {
      const known = [...el("bleWhitelistWeekdayChecks").querySelectorAll("input[data-weekday]")].reduce((mask, input) => mask | Number(input.dataset.weekday), 0);
      const unknown = Number(el("bleWhitelistWeekdays").value) & ~known;
      const selected = [...el("bleWhitelistWeekdayChecks").querySelectorAll("input[data-weekday]")].filter((input) => input.checked).reduce((mask, input) => mask | Number(input.dataset.weekday), 0);
      el("bleWhitelistWeekdays").value = unknown | selected;
      try { syncWhitelistFormToJson(); featureEditChanged(); } catch (error) { el("protocolFeatureEditStatus").textContent = `白名单字段无效：${error.message}`; }
    });
    el("bleWhitelistCycleChecks")?.addEventListener("change", () => {
      const known = [...el("bleWhitelistCycleChecks").querySelectorAll("input[data-cycle]")].reduce((mask, input) => mask | Number(input.dataset.cycle), 0);
      const unknown = Number(el("bleWhitelistCycle").value) & ~known;
      const selected = [...el("bleWhitelistCycleChecks").querySelectorAll("input[data-cycle]")].filter((input) => input.checked).reduce((mask, input) => mask | Number(input.dataset.cycle), 0);
      el("bleWhitelistCycle").value = unknown | selected;
      updateWhitelistVisibility();
      try { syncWhitelistFormToJson(); featureEditChanged(); } catch (error) { el("protocolFeatureEditStatus").textContent = `白名单字段无效：${error.message}`; }
    });
    for (const id of ["protocolFeatureBleRequest", "protocolFeatureBleResponse"]) el(id)?.addEventListener("input", () => {
      if (!featureEditTarget?.whitelistDecoded) return;
      featureEditTarget.whitelistDecoded = null;
      el("protocolFeatureBleForm").hidden = true;
      el("protocolFeatureBleRaw").open = true;
      featureEditChanged();
    });
    window.addEventListener("platform-workspace-change", (event) => {
      if (["model-management", "protocol-management", "model-protocol-management"].includes(event.detail?.workspace)) void load();
    });
    window.addEventListener("model-protocol-refresh", () => void load());
    window.addEventListener("protocol-catalog-changed", () => void loadProtocolCatalog());
    fields.closeDialog.addEventListener("click", closeManager);
    fields.cancelDialog.addEventListener("click", closeManager);
    fields.dialog.addEventListener("click", (event) => {
      if (event.target === fields.dialog) closeManager();
    });
    fields.template.addEventListener("change", () => {
      editorCapabilityOverrides = compactCapabilityOverrides(
        selectedTemplate(),
        editorCapabilityOverrides,
      );
      renderCapabilityEditor();
      invalidatePublishReview();
    });
    fields.protocolTypes.addEventListener("change", () => { renderSelectors(); renderCapabilityEditor(); invalidatePublishReview(); });
    fields.reuseProtocol.addEventListener("change", () => {
      renderProtocolPlans();
      invalidatePublishReview();
    });
    fields.capabilityFilters.forEach((button) => {
      button.addEventListener("click", () => {
        capabilityFilter = button.dataset.profileCapabilityFilter || "differences";
        renderCapabilityEditor();
      });
    });
    fields.capabilities.addEventListener("change", (event) => {
      const target = event.target;
      if (!(target instanceof HTMLSelectElement)) return;
      if (target.dataset.profileCapability) {
        if (target.value) editorCapabilityOverrides[target.dataset.profileCapability] = target.value;
        else delete editorCapabilityOverrides[target.dataset.profileCapability];
        editorCapabilityOverrides = compactCapabilityOverrides(
          selectedTemplate(),
          editorCapabilityOverrides,
        );
      } else if (target.dataset.profileCapabilityGroup) {
        const allGroups = capabilityEditorGroups(
          capabilityCatalog,
          selectedTemplate(),
          editorCapabilityOverrides,
          "all",
        ).groups;
        const capabilityIds = allGroups
          .find((group) => group.id === target.dataset.profileCapabilityGroup)
          ?.capabilities.map((capability) => capability.id) || [];
        editorCapabilityOverrides = applyCapabilityGroupAction(
          selectedTemplate(),
          editorCapabilityOverrides,
          capabilityIds,
          target.value,
        );
      }
      renderCapabilityEditor();
      invalidatePublishReview();
    });
    fields.capabilities.addEventListener("click", (event) => {
      const showAll = event.target.closest("[data-profile-capability-show-all]");
      if (!showAll) return;
      capabilityFilter = "all";
      renderCapabilityEditor();
    });
    if (globalThis.SMARTLOCK_CLOUD?.role === "user") {
      fields.saveDraft.hidden = true;
      fields.publish.hidden = true;
      el("openDeviceProfilePageDialog").hidden = true;
    }
    fields.form.addEventListener("input", invalidatePublishReview);
    fields.saveDraft.addEventListener("click", saveDraft);
    fields.publish.addEventListener("click", publishDraft);
    fields.modelId.addEventListener("input", renderProtocolBindings);
  }

  let featureListRequest = 0;
  async function load() {
    const requestId = ++profileLoadRequestId;
    try {
      const payload = await managementQuery(fields.dialog.open ? 'editor-context' : 'context');
      const detailModel = editingProfileId || fields.modelId.value;
      if (fields.dialog.open && payload.profiles.some(p => p.modelId === detailModel)) {
        const detail = await managementQuery('profile', { modelId: detailModel });
        payload.profiles = payload.profiles.filter(p => p.modelId !== detailModel).concat(detail.profiles);
      }
      const catalog = normalizeProfileCatalog(payload);
      if (requestId !== profileLoadRequestId) return;
      profiles = catalog.profiles;
      templates = catalog.templates;
      capabilityCatalog = catalog.capabilityCatalog;
      loadError = "";
    } catch (error) {
      if (requestId !== profileLoadRequestId) return;
      profiles = [];
      templates = [];
      capabilityCatalog = { groups: [], capabilities: [] };
      loadError = `Device Profile 加载失败（${error.message || error}）。请关闭旧版测试面板服务并重新启动。`;
      setStatus(loadError, "bad");
      console.warn("读取 Device Profile 失败，执行保持阻止状态", error);
    }
    renderSelectors();
    await loadProtocolCatalog();
    if (requestId !== profileLoadRequestId) return;
    renderProtocolBindings();
    renderManagementList();
    updateAutomationModeUi();
    updateExecutionUi();
  }

  function publishedProfiles() {
    return sortPublishedProfiles(profiles.filter((profile) => (
      profile.lifecycleStatus === "published"
      || profile.lifecycleStatus === "已发布"
      || Boolean(profile.profileVersion && !profile.lifecycleStatus)
    )));
  }

  function mqttPublishedProfiles() {
    return publishedProfiles().filter((profile) => effectiveProtocolTypes(profile, protocolCatalog.catalog || {}).includes('mqtt'));
  }

  function renderSelectors() {
    const selectedModelId = fields.mqttProfile.value;
    const previousTemplate = selectedTemplate();
    const editingProfile = profileEditorEntries(profiles)
      .find((entry) => entry.modelId === editingProfileId)?.editable;
    fields.mqttProfile.innerHTML = `<option value="">${loadError ? "型号加载失败，请重启服务" : "请选择型号"}</option>`;
    mqttPublishedProfiles().forEach((profile) => {
      const option = document.createElement("option");
      option.value = profile.modelId;
      option.textContent = publishedProfileOptionLabel(profile);
      fields.mqttProfile.appendChild(option);
    });
    if ([...fields.mqttProfile.options].some((option) => option.value === selectedModelId)) {
      fields.mqttProfile.value = selectedModelId;
    }

    const selectedTypes = [...fields.protocolTypes.querySelectorAll("input:checked")].map((input) => input.value);
    const templateSelection = profileTemplateSelection(editingProfile, templates);
    templateChoices = templateSelection.choices.filter((template) => (
      template.modelId === BLANK_TEMPLATE_ID || template.historical
      || (isPublishedProfile(template) && (!selectedTypes.length
        || selectedTypes.every((type) => effectiveProtocolTypes(template, protocolCatalog.catalog || {}).includes(type))))
    ));
    fields.template.innerHTML = '<option value="">请选择空白型号或已有型号</option>';
    templateChoices.forEach((template) => {
      const option = document.createElement("option");
      option.value = template.historical ? "__historical_template__" : template.modelId;
      option.disabled = template.modelId === fields.modelId.value && template.modelId !== BLANK_TEMPLATE_ID;
      option.textContent = template.modelId === BLANK_TEMPLATE_ID
        ? "空白型号"
        : template.historical
          ? "当前型号原有基础"
          : `已有型号：${templateDisplayName(template)}`;
      fields.template.appendChild(option);
    });
    const selected = editingProfile
      ? templateSelection.selected
      : templateChoices.find((template) => (
        template.modelId === previousTemplate?.modelId
        && template.profileVersion === previousTemplate?.profileVersion
      ));
    if (creatingModelFlow) {
      fields.template.value = BLANK_TEMPLATE_ID;
    } else if (selected) {
      fields.template.value = selected.historical ? "__historical_template__" : selected.modelId;
    } else if (!editingProfile && !previousTemplate && templates.some((template) => template.modelId === BLANK_TEMPLATE_ID)) {
      fields.template.value = BLANK_TEMPLATE_ID;
    }
    renderProtocolPlans();
  }

  function reusableProtocols(transport) {
    return [
      ...(protocolCatalog.builtinChoices || []),
      ...(protocolCatalog.catalog?.published || []).map((item) => ({ ...item, reference: {
        adapterId: item.adapterId, transport: item.transport, version: item.version, kind: "published",
      } })),
    ].filter((item) => item.transport === transport);
  }

  function protocolForReference(reference) {
    return reusableProtocols(reference?.transport).find((item) => item.reference.kind === reference.kind
      && item.adapterId === reference.adapterId && item.version === reference.version
      && item.reference.sourceModelId === reference.sourceModelId);
  }

  function renderProtocolPlans() {
    const selectedTypes = [...fields.protocolTypes.querySelectorAll("input:checked")].map((input) => input.value);
    fields.reuseLabel.hidden = !creatingModelFlow || !selectedTypes.length;
    fields.reuseProtocol.disabled = protocolPlansBusy || profileActionBusy || publishedInThisFlow || editorReadOnly;
    fields.protocolPlans.hidden = !creatingModelFlow || !selectedTypes.length || !fields.reuseProtocol.checked;
    fields.protocolPlanRows.replaceChildren();
    if (fields.protocolPlans.hidden) {
      renderCapabilityEditor();
      return;
    }
    for (const transport of selectedTypes) {
      const plan = protocolPlans.get(transport) || { transport, action: "later", reference: "", supportedFeatures: {}, status: "pending" };
      const group = document.createElement("fieldset");
      const legend = document.createElement("legend");
      legend.textContent = protocolTypes().find((type) => type.id === transport)?.displayName || transport.toUpperCase();
      const existing = document.createElement("select");
      existing.setAttribute("aria-label", `${legend.textContent}已有协议`);
      const compatible = reusableProtocols(transport);
      const empty = document.createElement("option");
      empty.value = "";
      empty.textContent = protocolCatalogError ? "协议目录加载失败" : compatible.length
        ? "请选择已有协议（可选）" : `暂无可复用的 ${legend.textContent} 协议`;
      existing.append(empty);
      existing.dataset.unavailable = String(!compatible.length || Boolean(protocolCatalogError));
      compatible.forEach((item) => {
        const option = document.createElement("option");
        option.value = JSON.stringify(item.reference);
        option.textContent = `${item.metadata?.displayName || item.adapterId} · ${item.reference.kind === "builtin" ? "内置" : item.version}`;
        existing.append(option);
      });
      existing.value = plan.reference || "";
      group.append(legend, existing);
      if (!compatible.length || protocolCatalogError) {
        const note = document.createElement("p");
        note.className = "profile-info-note";
        note.setAttribute("role", "status");
        note.textContent = protocolCatalogError
          ? "协议目录未能加载，请关闭窗口后重试。"
          : "可先创建型号并导入协议，审核发布后即可在这里复用。草稿暂不列入。";
        group.append(note);
      }
      const status = document.createElement("small");
      status.textContent = plan.status === "done" ? "已完成" : plan.status === "failed" ? `失败：${plan.error || "操作失败"}` : "";
      group.append(status);
      existing.disabled = existing.dataset.unavailable === "true" || protocolPlansBusy || profileActionBusy || publishedInThisFlow || editorReadOnly;
      const savePlan = () => {
        protocolPlans.set(transport, {
          transport, action: existing.value ? "bind" : "later", reference: existing.value,
          supportedFeatures: {}, status: "pending",
        });
        renderCapabilityEditor();
        updateProtocolPlanStatus();
        invalidatePublishReview();
      };
      existing.addEventListener("change", savePlan);
      fields.protocolPlanRows.append(group);
    }
    updateProtocolPlanStatus();
    renderCapabilityEditor();
  }

  function updateProtocolPlanStatus() {
    const failed = [...protocolPlans.values()].filter((plan) => plan.status === "failed");
    fields.retryProtocolPlans.hidden = !failed.length || protocolPlansBusy;
    fields.retryProtocolPlans.disabled = protocolPlansBusy;
    if (protocolPlansBusy) fields.protocolPlanStatus.textContent = "正在处理协议计划…";
    else if (failed.length) fields.protocolPlanStatus.textContent = `型号已发布；${failed.map((plan) => `${plan.transport.toUpperCase()}协议操作失败`).join("、")}。可重试失败项。`;
    else if (publishedInThisFlow) fields.protocolPlanStatus.textContent = "型号已发布，已完成所选协议的绑定。";
    else fields.protocolPlanStatus.textContent = "未选择的类型可在创建型号后导入协议。所选协议及功能差异在型号发布后生效。";
  }

  function setPlanInputsDisabled(disabled) {
    fields.reuseProtocol.disabled = disabled || editorReadOnly || publishedInThisFlow;
    fields.protocolTypes.querySelectorAll("input").forEach((input) => { input.disabled = disabled || editorReadOnly || publishedInThisFlow; });
    fields.protocolPlanRows.querySelectorAll("select, input").forEach((input) => { input.disabled = input.dataset.unavailable === "true" || disabled || editorReadOnly || publishedInThisFlow; });
    if (creatingModelFlow) fields.capabilities.querySelectorAll("select").forEach((input) => {
      input.disabled = disabled || editorReadOnly || publishedInThisFlow;
    });
  }

  async function protocolCatalogMutation(action, body) {
    const response = await fetch(`/api/protocol-catalog/${action}`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...body, revision: protocolCatalog.revision, responseMode: 'compact' }),
    });
    const payload = await response.json();
    if (!response.ok || payload?.ok === false) throw new Error(payload?.error || `HTTP ${response.status}`);
    protocolCatalog = payload;
    await loadProtocolCatalog();
    return payload;
  }

  async function processProtocolPlans(targetModelId, failedOnly = false) {
    if (!targetModelId || protocolPlansBusy || !fields.reuseProtocol.checked) return;
    const selectedTypes = new Set([...fields.protocolTypes.querySelectorAll("input:checked")].map((input) => input.value));
    const pending = [...protocolPlans.values()].filter((plan) => selectedTypes.has(plan.transport)
      && plan.action !== "later" && (failedOnly ? plan.status === "failed" : plan.status !== "done"));
    if (!pending.length) { updateProtocolPlanStatus(); return; }
    protocolPlansBusy = true;
    renderProtocolPlans();
    try {
      for (const plan of pending) {
        plan.status = "running"; plan.error = ""; protocolPlans.set(plan.transport, plan); renderProtocolPlans();
        try {
          if (plan.action === "bind") {
            const reference = JSON.parse(plan.reference || "null");
            if (reference?.transport !== plan.transport || !protocolForReference(reference)) throw new Error("所选协议已不在可复用目录中，请刷新后重新选择");
            try {
              await protocolCatalogMutation("bind", {
                modelId: targetModelId, transport: plan.transport, reference,
                supportedFeatures: plan.supportedFeatures || {},
              });
              plan.status = "done";
            } catch (error) {
              await loadProtocolCatalog();
              const matches = (protocolCatalog.catalog?.bindings || []).filter((item) => item.modelId === targetModelId
                && item.reference?.transport === plan.transport
                && (reference.kind === "builtin"
                  ? (protocolCatalog.catalog?.published || []).some((published) => published.adapterId === item.reference?.adapterId
                    && published.transport === plan.transport && published.version === item.reference?.version
                    && ["kind", "adapterId", "transport", "version", "sourceModelId"].every((key) => published.metadata?.builtinSource?.[key] === reference[key]))
                  : item.reference?.adapterId === reference.adapterId && item.reference?.version === reference.version)
                && Object.entries(plan.supportedFeatures || {}).every(([id, status]) => item.supportedFeatures?.[id] === status));
              if (matches.length === 1) plan.status = "done";
              else throw error;
            }
          }
        } catch (error) {
          plan.status = "failed";
          plan.error = error.message || String(error);
        }
        protocolPlans.set(plan.transport, plan);
        renderProtocolPlans();
      }
    } finally {
      protocolPlansBusy = false;
      renderProtocolPlans();
      window.dispatchEvent(new CustomEvent("protocol-catalog-changed"));
      window.dispatchEvent(new CustomEvent("model-protocol-refresh"));
    }
  }

  function renderManagementList() {
    if (!fields.pageList) return;
    fields.pageList.replaceChildren();
    const nav = modelNavigationState(profiles, selectedManagementModelId, sharedManagementMode, protocolCatalog.catalog || {});
    selectedManagementModelId = nav.selectedModelId;
    sharedManagementMode = nav.sharedMode;
    if (!sharedManagementMode && (!selectedManagementTransport || !nav.groups.some((group) => group.id === selectedManagementTransport && group.entries.some((entry) => entry.modelId === selectedManagementModelId)))) {
      selectedManagementTransport = nav.groups.find((group) => group.entries.some((entry) => entry.modelId === selectedManagementModelId))?.id || "";
    }
    const entries = nav.entries;
    fields.pageMessage.textContent = loadError || (!entries.length ? "暂无型号" : "");
    const managementSelection = `${selectedManagementTransport}:${selectedManagementModelId}:${sharedManagementMode}`;
    if (managementSelection !== lastExpandedManagementSelection && !sharedManagementMode && selectedManagementModelId) {
      const selectedGroup = nav.groups.find((group) => group.id === selectedManagementTransport && group.entries.some((entry) => entry.modelId === selectedManagementModelId));
      if (selectedGroup) collapsedManagementGroups.delete(selectedGroup.id);
    }
    lastExpandedManagementSelection = managementSelection;
    for (const group of nav.groups) {
      if (!group.entries.length) continue;
      const branch = document.createElement("div");
      branch.className = "case-tree-branch";
      const parent = document.createElement("button");
      parent.type = "button";
      parent.className = "case-tree-parent";
      parent.textContent = group.displayName || group.id.toUpperCase();
      const activeGroup = !sharedManagementMode && selectedManagementTransport === group.id;
      parent.classList.toggle("active", activeGroup);
      parent.setAttribute("aria-pressed", String(activeGroup));
      const expanded = !collapsedManagementGroups.has(group.id);
      parent.setAttribute("aria-expanded", String(expanded));
      const children = document.createElement("div");
      children.className = "case-tree-children";
      children.hidden = !expanded;
      parent.addEventListener("click", () => {
        const expanded = children.hidden;
        if (expanded) collapsedManagementGroups.delete(group.id);
        else collapsedManagementGroups.add(group.id);
        parent.setAttribute("aria-expanded", String(expanded));
        children.hidden = !expanded;
      });
      for (const entry of group.entries) {
        const profile = entry.editable;
        const row = document.createElement("button");
        row.type = "button";
        row.dataset.transport = group.id;
        row.className = "case-model-button";
        row.textContent = profile.displayName || profile.modelId;
        const selected = selectedManagementModelId === profile.modelId && selectedManagementTransport === group.id;
        const status = entry.draft && entry.published ? "有未发布修改" : isPublishedProfile(profile) ? "已发布" : "草稿";
        row.setAttribute("aria-label", `型号 ${profile.displayName || profile.modelId}，ID ${profile.modelId}，${status}`);
        row.title = `ID ${profile.modelId} · ${status}`;
        row.setAttribute("aria-pressed", String(selected));
        row.classList.toggle("active", selected);
        row.addEventListener("click", () => selectManagementModel(profile.modelId, group.id));
        children.append(row);
      }
      branch.append(parent, children);
      fields.pageList.append(branch);
    }
    el("modelProtocolShared")?.classList.toggle("active", sharedManagementMode);
    el("modelProtocolShared")?.setAttribute("aria-pressed", String(sharedManagementMode));
    renderManagementDetails();
    syncModelProtocolSelection();
  }

  function syncModelProtocolSelection() {
    const selection = JSON.stringify({ modelId: selectedManagementModelId, sharedMode: sharedManagementMode, transport: selectedManagementTransport });
    if (selection === lastSelectionEvent) return;
    lastSelectionEvent = selection;
    window.dispatchEvent(new CustomEvent("model-protocol-selection-change", {
      detail: { modelId: selectedManagementModelId, sharedMode: sharedManagementMode, transport: selectedManagementTransport },
    }));
  }

  function selectManagementModel(modelId, transport = selectedManagementTransport) {
    if (modelId !== selectedManagementModelId || transport !== selectedManagementTransport) {
      protocolFeaturePage = 1;
      protocolFeatureQuery = "";
      const search = el("modelProtocolFeatureSearch");
      if (search) search.value = "";
    }
    selectedManagementModelId = modelId;
    selectedManagementTransport = modelId ? transport : "";
    sharedManagementMode = !modelId;
    if (sharedManagementMode) {
      el("modelProtocolProtocols").hidden = false;
      el("modelProtocolFeatureSection").hidden = true;
      el("modelProtocolFeatureActions").hidden = true;
    } else {
      el("modelProtocolProtocols").hidden = true;
      el("modelProtocolFeatureSection").hidden = false;
      el("modelProtocolFeatureActions").hidden = false;
    }
    renderManagementList();
  }

  async function renderManagementDetails() {
    const requestId = ++featureListRequest;
    const entry = profileEditorEntries(profiles).find((item) => item.modelId === selectedManagementModelId);
    const profile = entry?.published || entry?.editable;
    const transportLabel = selectedManagementTransport === "__unassigned__" ? "待分配"
      : protocolTypes().find((item) => item.id === selectedManagementTransport)?.displayName || selectedManagementTransport.toUpperCase();
    if (el("modelProtocolContext")) el("modelProtocolContext").textContent = sharedManagementMode ? "协议目录" : `${transportLabel} 协议`;
    if (el("modelProtocolHeading")) el("modelProtocolHeading").textContent = sharedManagementMode ? "未关联型号的协议" : profile?.displayName || profile?.modelId || "型号与协议管理";
    el("modelProtocolProtocols").hidden = !sharedManagementMode;
    el("modelProtocolFeatureSection").hidden = sharedManagementMode;
    el("modelProtocolFeatureActions").hidden = sharedManagementMode;
    const status = sharedManagementMode ? "" : !profile ? "暂无型号，请新增型号。" : `${entry?.draft && entry?.published ? "有未发布修改" : isPublishedProfile(profile) ? "已发布" : "草稿"}${!isPublishedProfile(profile) ? " · 请先发布型号后再创建或导入协议" : ""}`;
    if (el("modelProtocolStatus")) el("modelProtocolStatus").textContent = status;
    const root = el("modelProtocolFeatureList");
    if (!root) return;
    root.replaceChildren();
    const editModel = el("modelProtocolEditFeatures");
    editModel.hidden = !profile;
    el("modelProtocolModelActions").hidden = sharedManagementMode || !profile;
    editModel.disabled = !profile;
    editModel.textContent = globalThis.SMARTLOCK_CLOUD?.role === "user" ? "查看型号" : "编辑型号";
    el("modelProtocolDeleteModel")?.remove();
    if (profile) {
      const remove = recycleButton({ kind: "model", modelId: profile.modelId, label: profile.displayName || profile.modelId },
        (message) => { el("modelProtocolStatus").textContent = message; });
      remove.id = "modelProtocolDeleteModel"; editModel.after(remove);
    }
    let result = { items: [], total: 0, page: 1, pages: 1 };
    el('modelProtocolFeatureSummary').textContent = profile && !sharedManagementMode ? '正在读取协议功能…' : '';
    try {
      if (profile && !sharedManagementMode) result = await managementQuery('features', {
        modelId: profile.modelId, transport: selectedManagementTransport, page: protocolFeaturePage,
        pageSize: protocolFeaturePageSize, q: protocolFeatureQuery,
      });
      if (requestId !== featureListRequest) return;
    } catch (error) {
      if (requestId === featureListRequest) { el('modelProtocolFeatureSummary').textContent = error.message; el('modelProtocolFeaturePagination').hidden = true; }
      return;
    }
    const filtered = result.items;
    el("modelProtocolFeatureHead").hidden = filtered.length === 0;
    root.hidden = filtered.length === 0;
    const pageCount = result.pages;
    protocolFeaturePage = result.page;
    for (const feature of filtered) {
      const row = document.createElement("li");
      row.className = `management-row protocol-feature-row ${feature.kind}`;
      row.setAttribute("role", "listitem");
      const title = document.createElement("div"); title.className = "protocol-feature-title";
      const featureName = document.createElement("strong"); featureName.textContent = feature.label;
      const category = document.createElement("span"); category.className = "protocol-feature-category"; category.textContent = feature.category || "其他";
      title.append(featureName, category);
      const source = document.createElement("span"); source.textContent = feature.source;
      const featureStatus = document.createElement("span"); featureStatus.className = "management-status";
      const featureDraft = findFeatureEditDraft(profile, selectedManagementTransport, feature);
      const isPending = feature.isPending;
      const pendingDefinition = isPending ? featureDraft?.fields?.featureDefinitions?.[feature.id] : null;
      const displayedStatus = pendingDefinition?.supportStatus || feature.status;
      const statusLabel = displayedStatus === "supported" ? "支持" : displayedStatus === "unsupported" ? "不支持" : "待确认";
      featureStatus.textContent = `${statusLabel}${isPending ? " · 待审核修改" : ""}`;
      const actions = document.createElement("div"); actions.className = "management-actions";
      if (feature.kind === "published") {
        const view = document.createElement("button"); view.type = "button"; view.textContent = "查看协议";
        view.setAttribute("aria-label", `查看协议 ${feature.source}`);
        view.addEventListener("click", () => window.dispatchEvent(new CustomEvent("protocol-open-published", {
          detail: { adapterId: feature.adapterId, transport: feature.transport, version: feature.version },
        })));
        actions.append(view);
      }
      const edit = document.createElement("button"); edit.type = "button"; edit.textContent = "编辑";
      edit.setAttribute("aria-label", `编辑功能 ${feature.label}`);
      edit.addEventListener("click", () => openFeatureEditor(profile, feature, featureDraft));
      actions.append(edit);
      actions.append(recycleButton({ kind: "feature", modelId: profile.modelId, transport: feature.transport,
        itemId: feature.id, label: feature.label, source: { kind: feature.kind, adapterId: feature.adapterId || "", version: feature.version || "legacy" } },
        (message) => { el("modelProtocolStatus").textContent = message; }));
      row.append(title, source, featureStatus, actions);
      root.append(row);
    }
    groupManagementRows(root, filtered.map(item => item.category), `${selectedManagementTransport}:${profile?.modelId}`);
    const draftRoot = el("modelProtocolDraftList");
    draftRoot.replaceChildren();
    const drafts = modelProtocolDraftRows(profile?.modelId, selectedManagementTransport, protocolCatalog.catalog?.drafts || []);
    const draftSection = draftRoot.closest?.(".protocol-draft-features");
    if (draftSection) draftSection.hidden = drafts.length === 0;
    for (const draft of drafts) {
      const row = document.createElement("li"); row.className = "management-row protocol-feature-row draft"; row.setAttribute("role", "listitem");
      const title = document.createElement("strong"); title.textContent = draft.label;
      const source = document.createElement("span"); source.textContent = `${draft.source} · 待审核`;
      const featureStatus = document.createElement("span"); featureStatus.className = "management-status"; featureStatus.textContent = "待审核";
      const actions = document.createElement("div"); actions.className = "management-actions";
      const edit = document.createElement("button"); edit.type = "button"; edit.textContent = globalThis.SMARTLOCK_CLOUD?.role === "user" ? "查看草稿" : "编辑草稿";
      edit.setAttribute("aria-label", `${edit.textContent} ${draft.label || draft.source}`);
      edit.addEventListener("click", () => window.dispatchEvent(new CustomEvent("protocol-open-draft", { detail: { draftId: draft.draftId } })));
      actions.append(edit, recycleButton({ kind: "draft", itemId: draft.draftId, label: draft.label },
        message => { el("modelProtocolFeatureSummary").textContent = message; }));
      row.append(title, source, featureStatus, actions); draftRoot.append(row);
    }
    const summary = el("modelProtocolFeatureSummary");
    summary.textContent = filtered.length ? "" : protocolFeatureQuery ? "没有匹配的协议功能。" : profile ? "当前类型暂无可展示的协议功能。" : "暂无型号，请新增型号。";
    const count = el("modelProtocolFeaturePageSummary"); if (count) count.textContent = `共 ${result.total} 条`;
    const number = el("modelProtocolFeaturePageNumber"); if (number) number.textContent = `第 ${protocolFeaturePage} / ${pageCount} 页`;
    const previous = el("modelProtocolFeaturePrevious"); if (previous) previous.disabled = protocolFeaturePage <= 1;
    const next = el("modelProtocolFeatureNext"); if (next) next.disabled = protocolFeaturePage >= pageCount;
    const size = el("modelProtocolFeaturePageSize"); if (size) size.value = String(protocolFeaturePageSize);
    const pagination = el("modelProtocolFeaturePagination"); if (pagination) pagination.hidden = filtered.length === 0;
  }

  function protocolTypes() {
    return protocolCatalog.catalog?.protocolTypes?.length
      ? protocolCatalog.catalog.protocolTypes
      : [{ id: "ble", displayName: "BLE" }, { id: "mqtt", displayName: "MQTT" }];
  }

  function renderProtocolTypeChoices(selected = []) {
    fields.protocolTypes.replaceChildren();
    for (const type of protocolTypes()) {
      const label = document.createElement("label");
      const input = document.createElement("input");
      input.type = "checkbox";
      input.value = type.id;
      input.checked = selected.includes(type.id);
      input.disabled = profileActionBusy || publishedInThisFlow || editorReadOnly;
      const text = document.createElement("span");
      text.textContent = type.displayName || type.id;
      label.append(input, text);
      fields.protocolTypes.append(label);
    }
  }

  async function loadProtocolCatalog() {
    const requestId = ++protocolLoadRequestId;
    try {
      const payload = await managementQuery(fields.dialog.open ? 'editor-context' : 'context');
      if (requestId !== protocolLoadRequestId) return;
      protocolCatalog = payload;
      protocolCatalogError = "";
      const selectedTypes = [...fields.protocolTypes.querySelectorAll("input:checked")].map((input) => input.value);
      renderProtocolTypeChoices(selectedTypes);
    } catch (error) {
      if (requestId !== protocolLoadRequestId) return;
      protocolCatalog = { revision: 0, catalog: { published: [], bindings: [] } };
      protocolCatalogError = `协议目录加载失败：${error.message || error}`;
      fields.protocolBindingStatus.textContent = protocolCatalogError;
    }
    renderProtocolPlans();
    renderCases();
    renderSelectors();
    updateExecutionUi();
    renderManagementList();
    renderManagementDetails();
  }

  function showFeatureVariant(index, { cacheCurrent = true } = {}) {
    const target = featureEditTarget;
    if (!target?.operationVariants?.length) return;
    const current = target.operationVariants[target.variantIndex];
    const requestId = target.feature.transport === "ble" ? "protocolFeatureBleRequest" : "protocolFeatureRequestParameters";
    const responseId = target.feature.transport === "ble" ? "protocolFeatureBleResponse" : "protocolFeatureResponseParameters";
    if (cacheCurrent && current) {
      current.label = el("protocolFeatureOperationName").value.trim() || current.label;
      if (target.feature.transport === "ble" && target.whitelistDecoded) syncWhitelistFormToJson();
      const request = JSON.parse(el(requestId).value || "null");
      const expectedResponse = JSON.parse(el(responseId).value || "null");
      for (const value of [request, expectedResponse]) {
        if (value !== null && typeof value !== "object") throw new Error("须为 JSON 对象、数组或留空");
      }
      current.request = request;
      current.expectedResponse = expectedResponse;
      if (target.feature.transport === "mqtt") {
        current.requestTopic = el("protocolFeatureRequestTopic").value;
        current.responseTopic = el("protocolFeatureResponseTopic").value;
      }
    }
    target.variantIndex = index;
    const selected = target.operationVariants[index];
    if (!selected) return;
    el("protocolFeatureOperationName").value = selected.label || selected.id || "";
    el(requestId).value = selected.request == null ? "" : JSON.stringify(selected.request, null, 2);
    el(responseId).value = selected.expectedResponse == null ? "" : JSON.stringify(selected.expectedResponse, null, 2);
    if (target.feature.transport === "mqtt") {
      el("protocolFeatureRequestTopic").value = selected.requestTopic || "";
      el("protocolFeatureResponseTopic").value = selected.responseTopic || "";
    }
    if (target.feature.transport === "ble") {
      target.whitelistDecoded = null;
      let request = selected.request;
      if (request == null && target.legacyBle) request = selected.request;
      renderWhitelistForm(request, selected.expectedResponse);
    }
    const pending = Array.isArray(selected.pendingFields) ? selected.pendingFields : [];
    el("protocolFeatureEditStatus").textContent = target.whitelistDecoded && !pending.length ? "" : [target.baseStatus, pending.length ? `待确认：${pending.join("、")}` : ""].filter(Boolean).join("；");
    renderFeatureUpgradeConfig();
  }

  function renderFeatureUpgradeConfig() {
    const parent = el("protocolFeatureUpgradeConfig"), target = featureEditTarget;
    parent.replaceChildren();
    if (!target || !["mqtt", "ble"].includes(target.feature.transport) || target.whitelistDecoded) return;
    const input = el(target.feature.transport === "ble" ? "protocolFeatureBleRequest" : "protocolFeatureRequestParameters");
    renderUpgradeConfigReuse(parent, {
      transport: target.feature.transport,
      readRequest: () => input.value.trim() ? JSON.parse(input.value) : null,
      writeRequest: (next) => { input.value = JSON.stringify(next, null, 2); input.dispatchEvent(new Event("input", { bubbles: true })); },
      isReadOnly: () => featureEditTarget !== target || !target.loaded || input.disabled,
    });
  }

  function legacyFeatureVariants(definition, transport) {
    const operations = transport === "ble" ? definition.bleRequest?.operations : definition.requestParameters?.operations;
    if (!Array.isArray(operations)) return [];
    const replies = transport === "ble" && Array.isArray(definition.bleResponse?.operations)
      ? new Map(definition.bleResponse.operations.map((item) => [item.caseId || item.id, item])) : new Map();
    const legacyBleDataHex = (item) => {
      const caseId = String(item.caseId || item.id || "");
      if (/password|credential/i.test(caseId) || /^(net\.|resource\.|upgradeFirmware\.)/.test(caseId)
          || /^(config\.setTime|config\.setBleAdvertise|config\.openTimeout)/.test(caseId)
          || ["bind.bindApp", "bind.unbindApp", "appBinding.bind", "appBinding.unbind", "restore.factoryConfig", "restore.reboot"].includes(caseId)) return null;
      if (typeof item.dataHex === "string" && item.dataHex.replace(/\s+/g, "")) {
        return item.dataHex.replace(/\s+/g, "").toUpperCase();
      }
      if (!Array.isArray(item.tlv)) return "";
      try {
        return item.tlv.map((entry) => {
          const tag = Number(entry.tag ?? (entry.tagHex ? Number.parseInt(String(entry.tagHex).replace(/^0x/i, ""), 16) : NaN));
          if (!Number.isInteger(tag) || tag < 0 || tag > 255) throw new Error("invalid TLV tag");
          let bytes;
          if (entry.valueHex != null) {
            const raw = String(entry.valueHex).replace(/^0x/i, "").replace(/\s+/g, "");
            if (raw.length % 2 || !/^[\da-f]*$/i.test(raw)) throw new Error("invalid TLV HEX");
            bytes = raw.match(/../g) || [];
          } else if (Number.isInteger(entry.value)) {
            if (entry.value < 0 || entry.value > 255) throw new Error("invalid TLV byte");
            bytes = [entry.value.toString(16).padStart(2, "0")];
          } else if (typeof entry.value === "boolean") {
            bytes = [entry.value ? "01" : "00"];
          } else if (entry.value == null || typeof entry.value === "string") {
            bytes = [...new TextEncoder().encode(String(entry.value ?? ""))].map((byte) => byte.toString(16).padStart(2, "0"));
          } else {
            throw new Error("unsupported TLV value");
          }
          if (bytes.length > 255) throw new Error("oversized TLV");
          return `${tag.toString(16).padStart(2, "0")}${bytes.length.toString(16).padStart(2, "0")}${bytes.join("")}`;
        }).join("").toUpperCase();
      } catch { return null; }
    };
    return operations.map((item) => {
      const id = item.caseId || item.id || "operation";
      if (transport === "ble") {
        const expected = replies.get(id)?.expected || item.expectedResponse || {};
        const hasExpected = Object.keys(expected).length > 0;
        const dataHex = legacyBleDataHex(item);
        const rawCommand = Number(item.command);
        const rawCommandHex = typeof item.commandHex === "string" ? item.commandHex.trim() : "";
        const commandHex = /^0x[\da-f]{1,2}$/i.test(rawCommandHex)
          ? `0x${Number.parseInt(rawCommandHex.slice(2), 16).toString(16).padStart(2, "0").toUpperCase()}` : Number.isInteger(rawCommand) && rawCommand >= 0 && rawCommand <= 255
            ? `0x${rawCommand.toString(16).padStart(2, "0").toUpperCase()}` : null;
        return { id, label: item.label || item.title || id,
        request: commandHex ? { commandHex, ...(dataHex === null ? {} : { dataHex }) } : null,
        expectedResponse: {
          ...(Number(expected.responseCommand) >= 0 ? { commandHex: `0x${Number(expected.responseCommand).toString(16).padStart(2, "0").toUpperCase()}` } : {}),
          ...(expected.expectedStatus != null ? { statusHex: String(expected.expectedStatus) } : {}),
          ...(expected.expectedDataHex != null ? { dataHex: expected.expectedDataHex } : {}),
          ...(expected.expectedTlvs != null ? { tlvs: expected.expectedTlvs } : {}),
        }, pendingFields: [
          ...(!commandHex ? ["request.commandHex"] : []),
          ...(dataHex === null ? ["request.dataHex"] : []),
          ...(!hasExpected ? ["expectedResponse"] : []),
        ] };
      }
      const cmd = item.cmd || id;
      const request = { serialNo: "${serialNo}", uuid: "${uuid}", cmd, time: "${time}", sign: "" };
      if (Object.hasOwn(item, "data")) request.data = item.data;
      return { id, label: item.label || item.title || id, requestTopic: item.topic || definition.requestTopic || "",
        responseTopic: item.responseTopic || definition.responseTopic || "",
        request, expectedResponse: { serialNo: "${serialNo}", uuid: "${uuid}", cmd,
          ...(item.expected?.expectedCode ? { code: item.expected.expectedCode } : {}) },
        ...(item.expected?.expectedCode ? {} : { pendingFields: ["expectedResponse.code"] }) };
    });
  }

  function featureEditBase(profile, transport, feature) {
    return { kind: feature.kind, modelId: profile?.modelId, transport,
      adapterId: feature.adapterId || "", version: feature.version || "legacy" };
  }

  function findFeatureEditDraft(profile, transport, feature) {
    const base = featureEditBase(profile, transport, feature);
    return (protocolCatalog.catalog?.drafts || []).find((draft) => {
      const draftBase = draft.fields?.featureEditBase;
      return draftBase && Object.keys(base).every((key) => draftBase[key] === base[key]);
    });
  }

  async function openFeatureEditor(profile, feature) {
    const loadId = ++featureEditLoadId;
    el("protocolFeatureUpgradeConfig").replaceChildren();
      featureEditTarget = { profile, feature, revision: null, loadId, legacyBle: false };
      featureEditTarget.dirty = false;
    const mqtt = feature.transport === "mqtt";
    const ble = feature.transport === "ble";
    const editable = globalThis.SMARTLOCK_CLOUD?.role !== "user";
    el("protocolFeatureEditKicker").hidden = true;
    el("protocolFeatureBleForm").hidden = true;
    el("protocolFeatureBleReplySummary").hidden = true;
    el("protocolFeatureBleRaw").hidden = !ble;
    el("protocolFeatureBleRaw").open = false;
    el("protocolFeatureVariantLabel").hidden = true;
    const structuredControls = el("protocolFeatureBleForm").querySelectorAll("input, select");
    for (const control of structuredControls) control.disabled = true;
    el("protocolFeatureVariant").disabled = true;
    const topicIds = ["protocolFeatureRequestTopic", "protocolFeatureResponseTopic"];
    const genericIds = ["protocolFeatureRequestParameters", "protocolFeatureResponseParameters"];
    const bleIds = ["protocolFeatureBleRequest", "protocolFeatureBleResponse"];
    for (const id of topicIds) { const label = el(id).closest?.("label"); if (label) label.hidden = !mqtt; }
    for (const id of genericIds) { const label = el(id).closest?.("label"); if (label) label.hidden = ble; }
    for (const id of bleIds) { const label = el(id).closest?.("label"); if (label) label.hidden = !ble; }
    for (const id of [...topicIds, ...genericIds, ...bleIds, "protocolFeatureResultCodes", "protocolFeatureSupportStatus"]) el(id).disabled = true;
    el("protocolFeatureEditSave").disabled = true;
    el("protocolFeatureValidate").disabled = true;
    el("protocolFeatureConfirm").disabled = true;
    el("protocolFeaturePublish").disabled = true;
    el("protocolFeatureConfirmCheck").checked = false;
    el("protocolFeatureIssues").replaceChildren();
    el("protocolFeatureReviewData")?.removeAttribute("open");
    el("protocolFeatureRollback").hidden = true;
    el("protocolFeatureRollback").disabled = true;
    el("protocolFeatureEditTitle").textContent = `编辑功能：${feature.label}`;
    el("protocolFeatureEditContext").textContent = `${profile.displayName || profile.modelId} · ${feature.transport.toUpperCase()} · ${feature.source}${feature.kind === "published" ? ` · ${feature.version}` : ""}`;
    el("protocolFeatureEditStatus").textContent = "正在载入当前协议定义…";
    for (const id of [...topicIds, ...genericIds, ...bleIds, "protocolFeatureResultCodes"]) el(id).value = "";
    el("protocolFeatureEditDialog").showModal();
    try {
      const response = await fetch("/api/protocol-catalog/feature-definition", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ modelId: profile.modelId, transport: feature.transport, featureId: feature.id,
          source: { kind: feature.kind, adapterId: feature.adapterId || "", version: feature.version || "legacy" } }),
      });
      const payload = await response.json();
      if (!response.ok || payload?.ok === false) throw new Error(payload?.error || `HTTP ${response.status}`);
      if (featureEditTarget?.loadId !== loadId || !el("protocolFeatureEditDialog").open) return;
      const definition = payload.definition || {};
      featureEditTarget.revision = payload.revision;
      featureEditTarget.draftId = payload.draftId || "";
      featureEditTarget.confirmationId = payload.confirmationId || "";
      featureEditTarget.featureRelease = payload.featureRelease || null;
      featureEditTarget.featureVersions = payload.featureVersions || [];
      featureEditTarget.originalDefinition = payload.originalDefinition || definition;
      featureEditTarget.baseStatus = payload.isPending ? "已载入待审核修订。" : [payload.sourceLabel, definition.mappingStatus].filter(Boolean).join("；") || "留空表示待确认。";
      el("protocolFeatureLabel").value = definition.featureLabel || feature.label || "";
      featureEditTarget.operationVariants = Array.isArray(definition.operationVariants) ? structuredClone(definition.operationVariants) : legacyFeatureVariants(definition, feature.transport);
      featureEditTarget.variantIndex = -1;
      const variantLabel = el("protocolFeatureVariantLabel");
      const variantSelect = el("protocolFeatureVariant");
      variantLabel.hidden = !featureEditTarget.operationVariants.length;
      variantSelect.replaceChildren();
      for (const [index, variant] of featureEditTarget.operationVariants.entries()) {
        const option = document.createElement("option");
        option.value = String(index);
        option.textContent = variant.label || variant.id || `操作 ${index + 1}`;
        variantSelect.append(option);
      }
      el("protocolFeatureOperationName").value = featureEditTarget.operationVariants[0]?.label || "";
      const versions = el("protocolFeatureVersionSelect"); versions.replaceChildren();
      if (featureEditTarget.featureVersions.length) {
        const originalOption = document.createElement("option"); originalOption.value = "builtin"; originalOption.textContent = "原始协议定义"; versions.append(originalOption);
      }
      for (const version of featureEditTarget.featureVersions) { const option = document.createElement("option"); option.value = version.revisionId; option.textContent = version.label || version.version || version.revisionId; versions.append(option); }
      el("protocolFeatureRollback").hidden = !featureEditTarget.featureVersions.length;
      el("protocolFeatureRollback").disabled = !featureEditTarget.featureVersions.length;
      el("protocolFeatureReview").hidden = !editable;
      el("protocolFeatureOriginalDefinition").textContent = JSON.stringify(featureEditTarget.originalDefinition, null, 2);
      el("protocolFeaturePendingDefinition").textContent = JSON.stringify(definition, null, 2);
      featureEditTarget.legacyBle = ble && !("bleRequest" in definition) && ("requestParameters" in definition || "responseParameters" in definition);
      if (mqtt) {
        el("protocolFeatureRequestTopic").value = definition.requestTopic?.value ?? definition.requestTopic ?? "";
        el("protocolFeatureResponseTopic").value = definition.responseTopic?.value ?? definition.responseTopic ?? "";
        el("protocolFeatureRequestParameters").value = definition.requestParameters == null ? "" : JSON.stringify(definition.requestParameters, null, 2);
        el("protocolFeatureResponseParameters").value = definition.responseParameters == null ? "" : JSON.stringify(definition.responseParameters, null, 2);
      } else if (ble) {
        const request = definition.bleRequest ?? (featureEditTarget.legacyBle ? definition.requestParameters : null);
        const reply = definition.bleResponse ?? (featureEditTarget.legacyBle ? definition.responseParameters : null);
        el("protocolFeatureBleRequest").value = request == null ? "" : JSON.stringify(request, null, 2);
        el("protocolFeatureBleResponse").value = reply == null ? "" : JSON.stringify(reply, null, 2);
      } else {
        el("protocolFeatureRequestParameters").value = definition.requestParameters == null ? "" : JSON.stringify(definition.requestParameters, null, 2);
        el("protocolFeatureResponseParameters").value = definition.responseParameters == null ? "" : JSON.stringify(definition.responseParameters, null, 2);
      }
      if (featureEditTarget.operationVariants.length) {
        variantSelect.value = "0";
        showFeatureVariant(0, { cacheCurrent: false });
      }
      if (ble && !featureEditTarget.operationVariants.length) {
        const request = definition.bleRequest ?? (featureEditTarget.legacyBle ? definition.requestParameters : null);
        renderWhitelistForm(request, definition.bleResponse);
        // renderWhitelistForm chooses structured or raw BLE presentation.
      }
      el("protocolFeatureResultCodes").value = definition.resultCodes == null ? "" : JSON.stringify(definition.resultCodes, null, 2);
      el("protocolFeatureSupportStatus").value = definition.supportStatus || feature.status || "unknown";
      for (const id of [...topicIds, ...genericIds, ...bleIds, "protocolFeatureResultCodes", "protocolFeatureSupportStatus"]) el(id).disabled = !editable;
      for (const control of structuredControls) control.disabled = !editable;
      el("protocolFeatureVariant").disabled = !editable;
      featureEditTarget.loaded = true;
      renderFeatureUpgradeConfig();
      if (!featureEditTarget.operationVariants.length) el("protocolFeatureEditStatus").textContent = featureEditTarget.whitelistDecoded ? "" : featureEditTarget.baseStatus;
      el("protocolFeatureEditSave").disabled = !editable;
      el("protocolFeatureValidate").disabled = !editable || !featureEditTarget.draftId;
      el("protocolFeatureConfirm").disabled = true;
      el("protocolFeaturePublish").disabled = true;
      void refreshFeatureBlePreview();
      const firstField = el(featureEditTarget.whitelistDecoded ? (featureEditTarget.whitelistDecoded.mode === "record" ? "bleWhitelistCredentialType" : "bleWhitelistSimpleType") : ble ? "protocolFeatureBleRequest" : mqtt ? "protocolFeatureRequestTopic" : "protocolFeatureRequestParameters");
      firstField.focus();
      firstField.setSelectionRange?.(0, 0);
      firstField.scrollTop = 0;
    } catch (error) {
      if (featureEditTarget?.loadId !== loadId) return;
      el("protocolFeatureEditStatus").textContent = `载入失败：${error.message || error}。保存已禁用，请关闭后重试。`;
    }
  }

  function featureActionBody(target) {
    const feature = target.feature;
    return { revision: target.revision, draftId: target.draftId, confirmationId: target.confirmationId,
      modelId: target.profile.modelId, transport: feature.transport, featureId: feature.id,
      source: { kind: feature.kind, adapterId: feature.adapterId || "", version: feature.version || "legacy" },
      revisionId: el("protocolFeatureVersionSelect").value === "builtin" ? "" : el("protocolFeatureVersionSelect").value,
      confirmed: el("protocolFeatureConfirmCheck").checked };
  }

  async function runFeatureAction(action) {
    const target = featureEditTarget;
    if (!target || !target.revision || (action !== "rollback-feature" && !target.draftId)
        || (action === "validate-feature" && target.dirty)) return;
    const status = el("protocolFeatureEditStatus");
    for (const id of ["protocolFeatureValidate", "protocolFeatureConfirm", "protocolFeaturePublish", "protocolFeatureRollback"]) el(id).disabled = true;
    try {
      const response = await fetch(`/api/protocol-catalog/${action}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...featureActionBody(target), responseMode: 'compact' }) });
      const payload = await response.json();
      if (!response.ok || payload?.ok === false) throw new Error(payload?.error || `HTTP ${response.status}`);
      protocolCatalog = payload; target.revision = payload.revision ?? target.revision;
      if (action === "validate-feature") {
        target.issues = payload.issues || []; target.validated = target.issues.length === 0;
        el("protocolFeatureIssues").replaceChildren(...target.issues.map((issue) => { const li = document.createElement("li"); li.textContent = typeof issue === "string" ? issue : issue.message || JSON.stringify(issue); return li; }));
        status.textContent = target.validated ? "校验通过，请核对内容并勾选确认。" : "存在校验问题，请先修改草稿。";
      } else if (action === "confirm-feature") {
        target.confirmationId = payload.confirmationId || ""; status.textContent = "审核确认已记录；如继续编辑，需重新校验和确认。";
      } else if (action === "publish-feature") {
        const { profile, feature } = target;
        window.dispatchEvent(new CustomEvent("protocol-catalog-changed"));
        el("protocolFeatureEditDialog").close();
        setTimeout(() => void openFeatureEditor(profile, feature), 0);
      } else {
        status.textContent = "已回退到所选历史版本。"; window.dispatchEvent(new CustomEvent("protocol-catalog-changed"));
        el("protocolFeatureEditDialog").close();
      }
      el("protocolFeatureConfirm").disabled = !(target.validated && el("protocolFeatureConfirmCheck").checked && !target.issues?.length);
      el("protocolFeaturePublish").disabled = !target.confirmationId;
    } catch (error) { status.textContent = `操作失败：${error.message || error}`; }
    finally { if (featureEditTarget === target) { el("protocolFeatureValidate").disabled = false; el("protocolFeatureRollback").disabled = !el("protocolFeatureVersionSelect").value; } }
  }

  async function refreshFeatureBlePreview() {
    const target = featureEditTarget; const preview = el("protocolFeatureBleFrames");
    if (!target || target.feature.transport !== "ble") { preview.hidden = true; return; }
    preview.hidden = false;
    const operation = target.operationVariants?.[target.variantIndex] || {};
    let request, expectedResponse;
    try {
      request = JSON.parse(el("protocolFeatureBleRequest").value || "null");
      expectedResponse = JSON.parse(el("protocolFeatureBleResponse").value || "null");
      const response = await fetch("/api/protocol-catalog/preview-ble-frames", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ request, expectedResponse }) });
      const payload = await response.json();
      if (!response.ok || payload?.ok === false) throw new Error(payload?.error || `HTTP ${response.status}`);
      if (featureEditTarget !== target) return;
      for (const [key, frame] of [["Request", payload.requestFrame], ["Response", payload.responseFrame]]) {
        el(`protocolFeatureBle${key}Frame`).textContent = frame?.hex || (frame?.pending?.length ? `待确认：${frame.pending.join("、")}` : "无法计算完整帧");
        el(`protocolFeatureBle${key}FrameNote`).textContent = frame?.pending?.length ? `待确认字段：${frame.pending.join("、")}` : frame?.kind || "";
      }
    } catch (error) {
      if (featureEditTarget === target) { el("protocolFeatureBleRequestFrame").textContent = `预览不可用：${error.message || error}`; el("protocolFeatureBleResponseFrame").textContent = "待确认"; }
    }
  }

  async function saveFeatureEdit(event) {
    event.preventDefault();
    const target = featureEditTarget;
    if (!target?.loaded || globalThis.SMARTLOCK_CLOUD?.role === "user") return;
    const parseJson = (id) => {
      const value = el(id).value.trim();
      if (!value) return null;
      const parsed = JSON.parse(value);
      if (parsed !== null && typeof parsed !== "object") throw new Error("参数和结果码须为 JSON 对象、数组，或留空待确认。");
      return parsed;
    };
    const status = el("protocolFeatureEditStatus");
    const save = el("protocolFeatureEditSave");
    save.disabled = true;
    try {
      if (target.feature.transport === "ble" && target.whitelistDecoded) syncWhitelistFormToJson();
      const feature = target.feature;
      const operationVariants = target.operationVariants || [];
      const legacy = target.originalDefinition || {};
      const hasOperationVariantsField = operationVariants.length > 0 || Array.isArray(legacy.operationVariants);
      const variantsToSave = [...operationVariants];
      if (hasOperationVariantsField && operationVariants.length === 0) {
        const request = parseJson(feature.transport === "ble" ? "protocolFeatureBleRequest" : "protocolFeatureRequestParameters");
        const expectedResponse = parseJson(feature.transport === "ble" ? "protocolFeatureBleResponse" : "protocolFeatureResponseParameters");
        variantsToSave.push({ id: "pending-operation", label: "待确认操作", request, expectedResponse,
          ...(feature.transport === "mqtt" ? { requestTopic: el("protocolFeatureRequestTopic").value, responseTopic: el("protocolFeatureResponseTopic").value } : {}),
          pendingFields: [...(request == null ? ["request"] : []), ...(expectedResponse == null ? ["expectedResponse"] : [])] });
      }
      const hasOperationVariants = variantsToSave.length > 0;
      const hasLegacyBleShape = ["bleRequest", "bleResponse", "requestParameters", "responseParameters", "resultCodes"]
        .some((key) => Object.hasOwn(legacy, key));
      if (operationVariants.length) showFeatureVariant(target.variantIndex);
      if (operationVariants.length && operationVariants[target.variantIndex] && el("protocolFeatureOperationName").value.trim()) operationVariants[target.variantIndex].label = el("protocolFeatureOperationName").value.trim();
      const definition = feature.transport === "ble" ? {
        featureLabel: el("protocolFeatureLabel").value.trim(),
        ...(legacy.bleRequest !== undefined ? { bleRequest: hasOperationVariants ? legacy.bleRequest : parseJson("protocolFeatureBleRequest") } :
          !hasOperationVariantsField && !hasLegacyBleShape && !target.legacyBle ? { bleRequest: parseJson("protocolFeatureBleRequest") } : {}),
        ...(legacy.bleResponse !== undefined ? { bleResponse: hasOperationVariants ? legacy.bleResponse : parseJson("protocolFeatureBleResponse") } :
          !hasOperationVariantsField && !hasLegacyBleShape && !target.legacyBle ? { bleResponse: parseJson("protocolFeatureBleResponse") } : {}),
        ...(legacy.requestParameters !== undefined ? { requestParameters: legacy.requestParameters } : {}),
        ...(legacy.responseParameters !== undefined ? { responseParameters: legacy.responseParameters } : {}),
        ...(legacy.resultCodes !== undefined ? { resultCodes: hasOperationVariants ? legacy.resultCodes : parseJson("protocolFeatureResultCodes") } :
          !hasOperationVariantsField && !hasLegacyBleShape && !target.legacyBle ? { resultCodes: parseJson("protocolFeatureResultCodes") } : {}),
        ...(target.legacyBle ? {
          requestTopic: el("protocolFeatureRequestTopic").value,
          responseTopic: el("protocolFeatureResponseTopic").value,
          requestParameters: hasOperationVariants && legacy.requestParameters !== undefined ? legacy.requestParameters : parseJson("protocolFeatureBleRequest"),
          responseParameters: hasOperationVariants && legacy.responseParameters !== undefined ? legacy.responseParameters : parseJson("protocolFeatureBleResponse"),
          resultCodes: hasOperationVariants && legacy.resultCodes !== undefined ? legacy.resultCodes : parseJson("protocolFeatureResultCodes"),
        } : {}),
        ...(hasOperationVariantsField ? { operationVariants: variantsToSave } : {}), supportStatus: el("protocolFeatureSupportStatus").value,
      } : {
        featureLabel: el("protocolFeatureLabel").value.trim(),
        ...(legacy.requestParameters !== undefined ? { requestParameters: operationVariants.length ? legacy.requestParameters : parseJson("protocolFeatureRequestParameters") } : {}),
        ...(legacy.responseParameters !== undefined ? { responseParameters: operationVariants.length ? legacy.responseParameters : parseJson("protocolFeatureResponseParameters") } : {}),
        ...(feature.transport === "mqtt" ? { requestTopic: el("protocolFeatureRequestTopic").value, responseTopic: el("protocolFeatureResponseTopic").value } : {}),
        ...(legacy.resultCodes !== undefined ? { resultCodes: parseJson("protocolFeatureResultCodes") } : {}),
        ...(hasOperationVariantsField ? { operationVariants: variantsToSave } : {}), supportStatus: el("protocolFeatureSupportStatus").value,
      };
      const response = await fetch("/api/protocol-catalog/save-feature-draft", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ responseMode: 'compact', revision: target.revision, modelId: target.profile.modelId,
          transport: feature.transport, featureId: feature.id,
          source: { kind: feature.kind, adapterId: feature.adapterId || "", version: feature.version || "legacy" },
          definition }),
      });
      const payload = await response.json();
      if (!response.ok || payload?.ok === false) throw new Error(payload?.error || `HTTP ${response.status}`);
      protocolCatalog = payload;
      if (featureEditTarget === target) {
        status.textContent = "单功能修改已保存为待审核草稿，未改动已发布协议或型号能力。";
        target.draftId = payload.draftId || target.draftId;
        target.revision = payload.revision; target.confirmationId = ""; target.validated = false;
        target.dirty = false;
        el("protocolFeatureEditSave").disabled = globalThis.SMARTLOCK_CLOUD?.role === "user";
        el("protocolFeatureValidate").disabled = !target.draftId;
        target.definition = definition;
        el("protocolFeaturePendingDefinition").textContent = JSON.stringify(definition, null, 2);
        el("protocolFeatureConfirmCheck").checked = false;
        el("protocolFeatureConfirm").disabled = true; el("protocolFeaturePublish").disabled = true;
        el("protocolFeatureReview").hidden = false;
      }
      window.dispatchEvent(new CustomEvent("protocol-catalog-changed"));
    } catch (error) {
      if (featureEditTarget !== target) return;
      status.textContent = `保存失败：${error.message || error}`;
      save.disabled = globalThis.SMARTLOCK_CLOUD?.role === "user";
    }
  }

  function renderProtocolBindings() {
    if (!fields.protocolBindings) return;
    fields.protocolBindings.replaceChildren();
    if (creatingModelFlow) {
      fields.protocolSection.classList.add("hidden");
      fields.recognitionSection.classList.add("hidden");
      renumberProfileSteps();
      return;
    }
    fields.protocolBindingNotice.textContent = "协议与功能状态保存在平台目录；未接入适配器的版本会阻止设备测试。";
    const profile = publishedProfiles().find((item) => item.modelId === fields.modelId.value);
    const entry = profileEditorEntries(profiles)
      .find((item) => item.modelId === fields.modelId.value);
    const hasBleBinding = (protocolCatalog.catalog?.bindings || []).some((item) => (
      item.modelId === fields.modelId.value && item.reference?.transport === "ble"
    ));
    const visibleSteps = profileManagementStepIds({
      isPublished: Boolean(profile),
      hasExistingProfile: Boolean(entry),
      hasBleBinding,
      hasManufacturerId: Boolean(fields.manufacturerIds.value.trim()),
    });
    fields.protocolSection.classList.toggle("hidden", !visibleSteps.includes("protocolBindings"));
    fields.recognitionSection.classList.toggle(
      "hidden",
      !visibleSteps.includes("recognition"),
    );
    renumberProfileSteps();
    if (!profile) {
      return;
    }
    const bindings = protocolCatalog.catalog?.bindings || [];
    for (const { id: transport, displayName } of protocolTypes()) {
      const currentBinding = bindings.find((item) => item.modelId === profile.modelId && item.reference?.transport === transport);
      const current = currentBinding?.reference;
      const row = document.createElement("div");
      row.className = "profile-field-grid";
      const label = document.createElement("label");
      label.textContent = `${displayName} 协议`;
      const select = document.createElement("select");
      select.setAttribute("aria-label", `${displayName} 协议`);
      const compatible = reusableProtocols(transport);
      const empty = document.createElement("option");
      empty.value = "";
      empty.textContent = compatible.length ? "选择已有协议" : "暂无可复用协议";
      select.append(empty);
      compatible.forEach((item) => {
        const option = document.createElement("option");
        option.value = JSON.stringify(item.reference);
        option.textContent = `${item.metadata?.displayName || item.adapterId} · ${item.reference.kind === "builtin" ? "内置" : item.version}${current?.adapterId === item.adapterId && current?.version === item.version ? "（当前）" : ""}`;
        select.append(option);
      });
      if (current) select.value = JSON.stringify({ adapterId: current.adapterId, transport, version: current.version, kind: current.kind || "published" });
      label.append(select);
      const featureControls = document.createElement("div");
      featureControls.className = "protocol-feature-controls";
      const renderFeatures = () => {
        featureControls.replaceChildren();
        if (!select.value) return;
        let selectedReference;
        try { selectedReference = JSON.parse(select.value); } catch { return; }
        const selectedProfile = protocolForReference(selectedReference);
        const features = selectedProfile?.metadata?.features || [];
        const sameBinding = current?.adapterId === selectedReference.adapterId
          && current?.version === selectedReference.version;
        const savedStatuses = sameBinding ? currentBinding?.supportedFeatures || {} : {};
        if (!features.length) {
          const note = document.createElement("p");
          note.textContent = "该协议未声明功能列表。";
          featureControls.append(note);
          return;
        }
        const heading = document.createElement("p");
        heading.textContent = "该协议的功能支持状态";
        featureControls.append(heading);
        features.forEach((feature) => {
          if (!feature?.id) return;
          const featureLabel = document.createElement("label");
          featureLabel.textContent = feature.label || feature.id;
          const status = document.createElement("select");
          status.dataset.protocolFeature = feature.id;
          status.setAttribute("aria-label", `${feature.label || feature.id}支持状态`);
          status.innerHTML = '<option value="supported">支持</option><option value="unsupported">不支持</option>';
          status.value = savedStatuses[feature.id] === "unsupported" ? "unsupported" : "supported";
          featureLabel.append(status);
          featureControls.append(featureLabel);
        });
      };
      select.addEventListener("change", renderFeatures);
      renderFeatures();
      const bind = document.createElement("button");
      bind.type = "button";
      bind.textContent = current ? "绑定 / 回滚" : "绑定";
      bind.disabled = globalThis.SMARTLOCK_CLOUD?.role === "user" || !compatible.length;
      bind.addEventListener("click", () => {
        const supportedFeatures = Object.fromEntries(
          [...featureControls.querySelectorAll("[data-protocol-feature]")]
            .map((control) => [control.dataset.protocolFeature, control.value]),
        );
        changeProtocolBinding("bind", profile.modelId, transport, select.value, supportedFeatures);
      });
      const unbind = document.createElement("button");
      unbind.type = "button";
      unbind.textContent = "解绑（恢复旧路径）";
      unbind.disabled = globalThis.SMARTLOCK_CLOUD?.role === "user" || !current;
      unbind.addEventListener("click", () => changeProtocolBinding("unbind", profile.modelId, transport));
      row.append(label, featureControls, bind, unbind);
      fields.protocolBindings.append(row);
    }
  }

  function renumberProfileSteps() {
    let number = 0;
    for (const section of fields.dialog.querySelectorAll(".profile-manager-scroll > .profile-step")) {
      if (section.classList.contains("hidden")) continue;
      number += 1;
      const label = section.querySelector("[data-profile-step-number]");
      if (label) label.textContent = String(number);
      else section.querySelector(".profile-step-number")?.replaceChildren(String(number));
    }
  }

  async function changeProtocolBinding(action, modelId, transport, referenceValue = "", supportedFeatures = {}) {
    try {
      if (action === "bind" && !referenceValue) throw new Error("请选择已发布协议");
      const body = { modelId, transport, revision: protocolCatalog.revision };
      if (action === "bind") {
        body.reference = JSON.parse(referenceValue);
        body.supportedFeatures = supportedFeatures;
      }
      const response = await fetch(`/api/protocol-catalog/${action}`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...body, responseMode: 'compact' }),
      });
      const payload = await response.json();
      if (!response.ok || payload?.ok === false) throw new Error(payload?.error || `HTTP ${response.status}`);
      protocolCatalog = payload;
      fields.protocolBindingStatus.textContent = action === "bind" ? "协议绑定已保存。" : "已解绑，恢复旧协议路径。";
      renderProtocolBindings();
      renderManagementList();
      renderCases();
      updateAutomationModeUi();
      updateExecutionUi();
      window.dispatchEvent(new CustomEvent("protocol-binding-changed"));
    } catch (error) {
      fields.protocolBindingStatus.textContent = `协议操作失败：${error.message || error}`;
    }
  }

  function templateDisplayName(template) {
    if (template?.historical) return "当前型号原有基础";
    const name = template?.displayName || template?.modelId || "型号";
    return template?.modelId && name !== template.modelId
      ? `${name}（ID ${template.modelId}）` : name;
  }

  function capabilityDisplayName(capability) {
    return capabilityCatalog.capabilities
      .find((definition) => definition.id === capability)?.label || capability;
  }

  function capabilityStatusLabel(status) {
    return CAPABILITY_STATUS_LABELS[status] || status;
  }

  function executionStatusLabel(status) {
    if (status === "not-supported") return "不支持，不会发送";
    if (status === "blocked") return "待确认，已阻止";
    if (status === "allowed") return "可以执行";
    return status;
  }

  function selectedMqttProfile() {
    return mqttPublishedProfiles().find((profile) => profile.modelId === fields.mqttProfile.value) || null;
  }

  function selectedBleProfile() {
    // Resolve the connected device against the latest catalog, not a previous
    // selection or a capability snapshot captured before a profile was updated.
    return profileForBleDevice(connectedBleDevice(), publishedProfiles())
      || bleConnectedProfile;
  }

  function currentExecutionProfile() {
    return state.protocol === "ble" ? selectedBleProfile() : selectedMqttProfile();
  }

  function currentProtocolBinding(profile = currentExecutionProfile()) {
    return (protocolCatalog.catalog?.bindings || []).find((item) =>
      item.modelId === profile?.modelId && item.reference?.transport === state.protocol)?.reference || null;
  }

  function evaluateCase(item) {
    const profile = currentExecutionProfile();
    const binding = currentProtocolBinding(profile);
    const eligibility = evaluateCaseCapabilities(
      item,
      profile ? { ...profile, effectiveCapabilities: {
        ...(profile.effectiveCapabilities || profile.capabilities || {}),
        ...(item?.protocolCapabilities || {}),
      } } : null,
      state.protocol === "ble" ? "broadcast" : "manual",
    );
    if (!caseMatchesModelProtocol(item, profile, binding) || eligibility.status === "not-supported") {
      return { ...eligibility, status: "not-supported", sendAllowed: false,
        reasons: ["此测试项不属于当前型号的协议目录"] };
    }
    if (item?.generated && !item.generatedExecutionReason && !item.needsProtocolReview) {
      const configured = (protocolCatalog.catalog?.bindings || []).find(row => row.modelId === profile?.modelId && row.reference?.transport === state.protocol);
      const unsupported = configured?.supportedFeatures?.[item.featureId] === 'unsupported';
      return { ...eligibility, status: unsupported ? 'not-supported' : 'supported', sendAllowed: !unsupported,
        reasons: unsupported ? ['当前型号不支持此协议功能'] : [] };
    }
    if (binding || item?.needsProtocolReview || item?.generated) return {
      status: "blocked", sendAllowed: false, modelId: profile?.modelId || "",
      profileVersion: profile?.profileVersion || "", source: binding ? "protocol-binding" : "protocol-review",
      protocolReference: binding,
      requiredCapabilities: item?.requiredCapabilities || [], capabilityDecisions: [],
      resultStatuses: ["blocked"], reasons: [
        ...(item?.generated ? [item.generatedExecutionReason || "用例需重新审核"] : []),
        ...(item?.needsProtocolReview ? ["协议操作定义已变更，请重新审核并回查关联用例后再执行"] : []),
        ...(binding && !item?.generated ? ["此测试项不适用于当前绑定协议"] : []),
      ],
    };
    return eligibility;
  }

  function requireExecutionProfile() {
    if (currentExecutionProfile() && (!currentProtocolBinding() || state.cases.some(item => evaluateCase(item).sendAllowed))) return true;
    setStatus(
      currentProtocolBinding()
        ? "当前协议没有已审核且支持执行的测试项"
        : state.protocol === "mqtt"
        ? "请先选择有效的已发布型号"
        : "广播未唯一识别到有效的已发布型号，执行已阻止",
      "warn",
    );
    return false;
  }

  function addSkippedRecord(item, message, eligibilityStatus = "skipped", eligibility = null) {
    const profile = currentExecutionProfile();
    appendResultRecord({
      id: `${Date.now()}-${state.records.length + 1}`,
      caseId: item?.id || "",
      protocol: state.protocol,
      time: new Date().toLocaleString(),
      name: item?.title || "",
      category: item?.category || "",
      cmd: item?.cmd || "",
      uuid: state.protocol === "ble"
        ? connectedBleDevice()?.sn || connectedBleDevice()?.address || "BLE"
        : fields.uuid.value.trim(),
      status: eligibilityStatus === "skipped" ? "已跳过" : eligibilityStatus === "not-supported" ? "不支持" : eligibilityStatus === "blocked" ? "已阻止" : "失败",
      message,
      resultStage: "执行前检查",
      replyCode: "",
      elapsedMs: 0,
      broker: maskBroker(readMqttConnection("protocol")),
      sent: { topic: "未发送", payload: { 原因: message } },
      replyTopic: "未发送",
      received: [],
      error: message,
      profileEvidence: eligibility || {
        status: eligibilityStatus,
        modelId: profile?.modelId || "",
        profileVersion: profile?.profileVersion || "",
        reasons: [message],
      },
    });
  }

  function updateExecutionUi() {
    const profile = currentExecutionProfile();
    const bleProfile = selectedBleProfile();
    const device = connectedBleDevice();
    fields.bleDetectedProfile.textContent = bleProfile
      ? `${bleProfile.displayName || bleProfile.modelId}${bleProfile.profileVersion ? ` · v${bleProfile.profileVersion}` : ""}`
      : device ? "未知型号（执行已阻止）" : "未扫描";
    fields.mqttProfile.disabled = state.running || Boolean(state.liveListenSessionId);
    fields.runSelected.disabled = state.protocol === "mqtt"
      ? state.running || !profile || (Boolean(currentProtocolBinding(profile)) && !state.cases.some(item => evaluateCase(item).sendAllowed))
      : state.running || !state.bleSessionId || !profile || Boolean(currentProtocolBinding(profile));
  }

  function setConnectedBleProfile(profile) {
    bleConnectedProfile = profile ? normalizeProfile(profile) : null;
  }

  function clearConnectedBleProfile() {
    bleConnectedProfile = null;
  }

  function setBusy(busy) {
    fields.openDialog.disabled = busy;
  }

  async function openManager(modelId = "") {
    if (profileActionBusy || protocolPlansBusy) {
      setStatus("型号或协议计划正在保存，请稍后再打开型号管理。", "warn");
      return;
    }
    if (state.running || state.liveListenSessionId) {
      setStatus("请先停止当前任务再管理型号", "warn");
      return;
    }
    try {
      const payload = await managementQuery('editor-context');
      protocolCatalog = payload;
      templates = normalizeProfileCatalog(payload).templates;
      if (modelId) {
        const detail = await managementQuery('profile', { modelId });
        profiles = profiles.filter(p => p.modelId !== modelId).concat(detail.profiles.map(normalizeProfile));
      }
    } catch (error) { setStatus(`无法打开型号：${error.message}`, 'bad'); return; }
    creatingModelFlow = !modelId;
    publishedInThisFlow = false;
    protocolPlanTargetId = "";
    protocolPlans.clear();
    fields.reuseProtocol.checked = false;
    fields.protocolPlanStatus.textContent = "";
    fields.retryProtocolPlans.hidden = true;
    editingProfileId = modelId;
    editorReadOnly = Boolean(modelId && globalThis.SMARTLOCK_CLOUD?.role === "user");
    if (modelId) loadIntoEditor();
    else resetEditor();
    el("deviceProfileDialogTitle").textContent = modelId ? (editorReadOnly ? "查看型号" : "编辑型号") : "新增型号";
    setEditorReadOnly(editorReadOnly);
    fields.dialog.showModal();
    void loadProtocolCatalog().then(() => { renderProtocolBindings(); setEditorReadOnly(editorReadOnly); });
  }

  function closeManager() {
    fields.dialog.close();
  }

  function setEditorReadOnly(readOnly) {
    fields.form.querySelectorAll("input, select, textarea, button").forEach((control) => {
      if (control === fields.closeDialog || control === fields.cancelDialog) return;
      if (readOnly) {
        if (control.dataset.readOnlyDisabled === undefined) control.dataset.readOnlyDisabled = String(control.disabled);
        control.disabled = true;
      } else if (control.dataset.readOnlyDisabled !== undefined) {
        control.disabled = control.dataset.readOnlyDisabled === "true";
        delete control.dataset.readOnlyDisabled;
      }
    });
    fields.saveDraft.hidden = readOnly || globalThis.SMARTLOCK_CLOUD?.role === "user";
    fields.publish.hidden = readOnly || globalThis.SMARTLOCK_CLOUD?.role === "user";
    fields.saveDraft.disabled = readOnly || profileActionBusy || publishedInThisFlow;
    fields.publish.disabled = readOnly || profileActionBusy || publishedInThisFlow;
  }

  function resetEditor() {
    fields.modelId.value = "";
    fields.modelId.disabled = false;
    fields.displayName.value = "";
    renderProtocolTypeChoices([]);
    fields.manufacturerIds.value = "";
    fields.capabilities.innerHTML = "";
    editorCapabilityOverrides = {};
    capabilityFilter = "differences";
    editingProfileId = "";
    renderSelectors();
    fields.template.value = templates.some((template) => template.modelId === BLANK_TEMPLATE_ID)
      ? BLANK_TEMPLATE_ID : "";
    renderCapabilityEditor();
    invalidatePublishReview();
    fields.preview.textContent = "填写完成后点击“检查并发布”。";
    fields.editorStatus.textContent = loadError || "未保存";
    renderProtocolBindings();
    setEditorReadOnly(false);
  }

  function loadIntoEditor() {
    const profile = profileEditorEntries(profiles)
      .find((entry) => entry.modelId === editingProfileId)?.editable;
    if (!profile) {
      resetEditor();
      return;
    }
    editingProfileId = profile.modelId;
    fields.modelId.value = profile.modelId;
    fields.modelId.disabled = true;
    fields.displayName.value = profile.displayName || "";
    renderProtocolTypeChoices(effectiveProtocolTypes(profile, protocolCatalog.catalog || {}));
    renderSelectors();
    fields.manufacturerIds.value = (profile.manufacturerIds || []).join(", ");
    editorCapabilityOverrides = compactCapabilityOverrides(
      selectedTemplate(),
      profile.capabilityOverrides || profile.overrides || {},
    );
    capabilityFilter = "differences";
    renderCapabilityEditor();
    invalidatePublishReview();
    fields.editorStatus.textContent = profile.lifecycleStatus === "published" ? "当前为已发布版本" : "当前为未发布草稿";
  }

  function currentCapabilityOverrides() {
    return compactCapabilityOverrides(
      selectedTemplate(),
      editorCapabilityOverrides,
    );
  }

  function selectedTemplate() {
    return templateChoices.find((template) => (
      (template.historical ? "__historical_template__" : template.modelId) === fields.template.value
    )) || null;
  }

  function renderCapabilityEditor() {
    el("deviceProfileTemplateLabel").hidden = creatingModelFlow;
    el("deviceProfileCapabilityToolbar").hidden = creatingModelFlow;
    el("deviceProfileCapabilityHint").textContent = creatingModelFlow
      ? "所选协议的功能默认全部支持，不支持的功能可逐项修改。"
      : "可从空白型号开始，或继承一套已确认配置后只修改差异。";
    fields.capabilitySection.classList.remove("hidden");
    if (creatingModelFlow) {
      renderPlannedFeatures();
      renumberProfileSteps();
      return;
    }
    const template = selectedTemplate();
    fields.capabilities.innerHTML = "";
    if (!template) {
      updateCapabilityFilterUi({ all: 0, differences: 0, pending: 0 });
      fields.capabilities.innerHTML = "<p>请先选择空白型号或已有型号。</p>";
      return;
    }
    if (template.modelId === BLANK_TEMPLATE_ID) {
      updateCapabilityFilterUi({ all: 0, differences: 0, pending: 0 });
      fields.capabilities.innerHTML = '<p class="profile-capability-empty">空白型号没有功能声明。</p>';
      editorCapabilityOverrides = {};
      return;
    }
    const editor = capabilityEditorGroups(
      capabilityCatalog,
      template,
      editorCapabilityOverrides,
      capabilityFilter,
    );
    editorCapabilityOverrides = Object.fromEntries(
      editor.capabilities.flatMap((capability) => (
        capability.overrideStatus ? [[capability.id, capability.overrideStatus]] : []
      )),
    );
    updateCapabilityFilterUi(editor.counts);
    if (!editor.counts.all) {
      fields.capabilities.innerHTML = '<p class="profile-capability-empty">暂无可调整功能。</p>';
      return;
    }
    if (!editor.groups.length) {
      const empty = document.createElement("div");
      empty.className = "profile-capability-empty";
      const title = document.createElement("strong");
      const message = document.createElement("p");
      const showAll = document.createElement("button");
      showAll.type = "button";
      showAll.dataset.profileCapabilityShowAll = "true";
      if (capabilityFilter === "differences") {
        title.textContent = "全部功能都跟随基础型号";
        message.textContent = "当前没有型号差异，无需逐项设置。";
        showAll.textContent = "查看全部功能";
      } else {
        title.textContent = "没有待确认功能";
        message.textContent = "当前没有待确认的支持状态；实测结果仍需结合固件版本核对。";
        showAll.textContent = "查看全部功能";
      }
      empty.append(title, message, showAll);
      fields.capabilities.appendChild(empty);
      return;
    }
    editor.groups.forEach((group) => {
      const section = document.createElement("section");
      section.className = "profile-capability-group";
      const header = document.createElement("header");
      header.className = "profile-capability-group-head";
      const heading = document.createElement("div");
      const title = document.createElement("h4");
      title.textContent = group.label;
      const count = document.createElement("small");
      count.textContent = capabilityFilter === "all"
        ? `${group.totalCount} 项`
        : `当前显示 ${group.capabilities.length} / ${group.totalCount} 项`;
      heading.append(title, count);
      const batchLabel = document.createElement("label");
      batchLabel.className = "profile-capability-batch";
      const batchText = document.createElement("span");
      batchText.textContent = "整组设为";
      const batch = document.createElement("select");
      batch.dataset.profileCapabilityGroup = group.id;
      batch.setAttribute("aria-label", `${group.label}整组设置`);
      batch.innerHTML = [
        '<option value="">选择操作</option>',
        '<option value="supported">支持</option>',
        '<option value="unsupported">不支持</option>',
      ].join("");
      batchLabel.append(batchText, batch);
      header.append(heading, batchLabel);
      const list = document.createElement("div");
      list.className = "profile-capability-group-list";
      group.capabilities.forEach((capability) => {
        const row = document.createElement("div");
        row.className = `profile-capability-item${
          capability.isDifference ? " is-difference" : ""
        }${capability.isPending ? " is-pending" : ""}`;
        const description = document.createElement("span");
        description.className = "profile-capability-description";
        const headingLine = document.createElement("span");
        headingLine.className = "profile-capability-title";
        const title = document.createElement("strong");
        title.textContent = capability.label;
        const scope = document.createElement("span");
        scope.className = `profile-capability-scope scope-${capability.scope}`;
        scope.textContent = CAPABILITY_SCOPE_LABELS[capability.scope] || capability.scope;
        headingLine.append(title, scope);
        const baselineText = document.createElement("small");
        baselineText.textContent = `${capability.id} · 基础型号：${capabilityStatusLabel(capability.baselineStatus)}`;
        description.append(headingLine, baselineText);
        const select = document.createElement("select");
        select.dataset.profileCapability = capability.id;
        select.setAttribute("aria-label", `${capability.label}功能支持状态`);
        select.innerHTML = [
          '<option value="supported">支持</option>',
          '<option value="unsupported">不支持</option>',
        ].join("");
        select.value = capability.effectiveStatus;
        if (capability.isPending) baselineText.textContent += " · 当前待确认，请选择支持或不支持";
        row.append(description, select);
        list.appendChild(row);
      });
      section.append(header, list);
      fields.capabilities.appendChild(section);
    });
  }

  function renderPlannedFeatures() {
    fields.capabilities.replaceChildren();
    const selectedTypes = [...fields.protocolTypes.querySelectorAll("input:checked")].map((input) => input.value);
    const plans = selectedTypes.map((transport) => protocolPlans.get(transport))
      .filter((plan) => fields.reuseProtocol.checked && plan?.action === "bind");
    fields.capabilitySection.classList.toggle("hidden", !plans.length);
    for (const plan of plans) {
      let reference;
      try { reference = JSON.parse(plan.reference); } catch { continue; }
      const protocol = protocolForReference(reference);
      if (!protocol) continue;
      const section = document.createElement("fieldset");
      const title = document.createElement("legend");
      title.textContent = `${plan.transport.toUpperCase()} · ${protocol.metadata?.displayName || protocol.adapterId}`;
      section.append(title);
      const features = (protocol.metadata?.features || []).filter((feature) => feature?.id);
      plan.supportedFeatures = Object.fromEntries(features.map((feature) => [
        feature.id, plan.supportedFeatures?.[feature.id] === "unsupported" ? "unsupported" : "supported",
      ]));
      if (!features.length) {
        const empty = document.createElement("p");
        empty.textContent = "该协议未声明功能列表。";
        section.append(empty);
      }
      for (const feature of features) {
        const label = document.createElement("label");
        label.textContent = feature.label || feature.id;
        const status = document.createElement("select");
        status.setAttribute("aria-label", `${plan.transport.toUpperCase()} ${feature.label || feature.id}支持状态`);
        status.innerHTML = '<option value="supported">支持</option><option value="unsupported">不支持</option>';
        status.value = plan.supportedFeatures[feature.id];
        status.disabled = protocolPlansBusy || profileActionBusy || publishedInThisFlow || editorReadOnly;
        status.addEventListener("change", () => {
          plan.supportedFeatures[feature.id] = status.value;
          invalidatePublishReview();
        });
        label.append(status);
        section.append(label);
      }
      fields.capabilities.append(section);
    }
  }

  function updateCapabilityFilterUi(counts) {
    fields.capabilityFilters.forEach((button) => {
      const filter = button.dataset.profileCapabilityFilter;
      const label = filter === "all" ? "全部" : filter === "pending" ? "待确认" : "差异";
      button.textContent = `${label} ${counts[filter] || 0}`;
      const active = filter === capabilityFilter;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    });
  }

  function readDraft() {
    const template = selectedTemplate();
    return buildProfileDraft({
      modelId: fields.modelId.value,
      displayName: fields.displayName.value || fields.modelId.value,
      protocolTypes: [...fields.protocolTypes.querySelectorAll("input:checked")].map((input) => input.value),
      templateId: template?.modelId || "",
      templateVersion: template?.profileVersion || "",
      capabilityOverrides: currentCapabilityOverrides(),
      templateCapabilities: template?.capabilities || {},
      manufacturerIds: fields.manufacturerIds.value,
    });
  }

  function validateDraft(draft) {
    if (!draft.modelId) throw new Error("请填写型号编号");
    if (!draft.protocolTypes.length) throw new Error("请至少选择一个协议类型");
    if (!draft.templateId || !draft.templateVersion) throw new Error("请选择空白型号或已有型号");
  }

  function validateProtocolPlans() {
    if (!creatingModelFlow || !fields.reuseProtocol.checked) return;
    for (const transport of [...fields.protocolTypes.querySelectorAll("input:checked")].map((input) => input.value)) {
      const plan = protocolPlans.get(transport);
      if (plan?.action !== "bind") continue;
      let reference;
      try { reference = JSON.parse(plan.reference || "null"); } catch { throw new Error(`${transport.toUpperCase()}协议计划请选择有效的已发布版本`); }
      if (reference?.transport !== transport || !protocolForReference(reference)) {
        throw new Error(`${transport.toUpperCase()}协议计划请选择当前目录中的协议`);
      }
    }
  }

  function protocolPlanSummary() {
    return [...fields.protocolTypes.querySelectorAll("input:checked")].map((input) => {
      const plan = protocolPlans.get(input.value) || { action: "later" };
      if (creatingModelFlow && fields.reuseProtocol.checked && plan.action === "bind") {
        let reference = {};
        try { reference = JSON.parse(plan.reference || "{}"); } catch { /* validation shows the actionable error */ }
        const item = protocolForReference(reference);
        return { transport: input.value, action: "bind", displayName: item?.metadata?.displayName || item?.adapterId || "已选版本", reference, supportedFeatures: plan.supportedFeatures || {} };
      }
      return { transport: input.value, action: "later" };
    });
  }

  function renderPreview(preview, draft) {
    const effective = preview?.effectiveCapabilities
      || preview?.resolvedCapabilities
      || Object.fromEntries(
        capabilityEditorGroups(
          capabilityCatalog,
          selectedTemplate(),
          draft.capabilityOverrides,
          "all",
        ).capabilities.map((capability) => [capability.id, capability.effectiveStatus]),
      );
    const differences = capabilityEditorGroups(
      capabilityCatalog,
      selectedTemplate(),
      draft.capabilityOverrides,
      "differences",
    ).capabilities.filter((capability) => capability.isDifference);
    const summary = capabilityDraftSummary(
      capabilityCatalog,
      selectedTemplate(),
      draft.capabilityOverrides,
      preview,
    );
    const lines = [
      `型号：${draft.displayName}（编号 ${draft.modelId}）`,
      `型号基础：${templateDisplayName(selectedTemplate())}`,
      "",
      "功能摘要：",
      `  继承功能：${summary.inheritedCount} 项`,
      `  型号差异：${summary.differenceCount} 项`,
      `  待确认：${summary.pendingCount} 项`,
      `  受影响用例：${summary.affectedCaseCount === null ? "后端暂未提供统计" : `${summary.affectedCaseCount} 条`}`,
      "",
      "发布后的协议计划：",
      ...protocolPlanSummary().map((plan) => plan.action === "bind"
        ? `  ${plan.transport.toUpperCase()}：绑定 ${plan.displayName}`
        : `  ${plan.transport.toUpperCase()}：创建后导入协议`),
      ...differences.map((capability) => (
        `    ${capability.label}：${capabilityStatusLabel(capability.effectiveStatus)}`
      )),
      `BLE 识别：${draft.manufacturerIds.length ? draft.manufacturerIds.join("、") : "待 BLE 协议和适配器确认后配置"}`,
      "MQTT：完成协议和执行适配后才会进入测试页型号选择",
      "",
      "安全规则：",
      "  不支持的功能不会发送指令。",
      "  待确认的功能会保持 blocked，不会发送指令。",
    ];
    if (draft.templateId === BLANK_TEMPLATE_ID) {
      lines.push("空白型号没有任何 Capability，发布后不可执行设备用例。后续需定义、确认并发布该型号的能力映射，同时接入对应适配器；发布协议本身不会启用执行。", "");
    }
    const unknownCapabilities = Object.entries(effective)
      .filter(([, status]) => status === "unknown")
      .map(([capability]) => capabilityDisplayName(capability));
    if (unknownCapabilities.length) {
      lines.push(`  当前仍有待确认功能：${unknownCapabilities.join("、")}`);
    }
    const impacts = (preview?.caseImpacts || preview?.impacts || []).filter((impact) => {
      const status = String(impact?.status || impact?.result || "").toLowerCase();
      const resultStatuses = Array.isArray(impact?.resultStatuses)
        ? impact.resultStatuses.map((item) => String(item).toLowerCase())
        : [];
      return !["allowed", "supported"].includes(status)
        || resultStatuses.some((item) => ["not-supported", "blocked"].includes(item));
    });
    if (impacts.length) {
      lines.push("", "受影响用例：");
      impacts.forEach((impact) => {
        const statuses = impact.resultStatuses?.length
          ? impact.resultStatuses
          : [impact.status || impact.result].filter(Boolean);
        lines.push(
          `  ${impact.caseId || impact.name || "用例"}：${
            statuses.map(executionStatusLabel).join("、")
          }`,
        );
      });
    }
    fields.preview.textContent = lines.join("\n");
  }

  function invalidatePublishReview() {
    pendingPublishSignature = "";
    fields.reviewSection.classList.add("hidden");
    fields.publish.textContent = creatingModelFlow && selectedTemplate()?.modelId === BLANK_TEMPLATE_ID ? "创建型号" : "检查并发布";
  }

  async function requestApi(path, body = {}) {
    const response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const payload = await response.json();
    if (!response.ok || payload?.ok === false) throw new Error(payload?.error || `HTTP ${response.status}`);
    return payload;
  }

  async function saveDraft() {
    if (editorReadOnly || globalThis.SMARTLOCK_CLOUD?.role === "user" || profileActionBusy || publishedInThisFlow) return;
    profileActionBusy = true;
    let modelResetSucceeded = false;
    fields.saveDraft.disabled = fields.publish.disabled = true;
    setPlanInputsDisabled(true);
    try {
      const draft = readDraft();
      validateDraft(draft);
      if (creatingModelFlow) {
        const preparation = await prepareModelCreation(draft.modelId);
        if (!preparation.allowed) return;
        modelResetSucceeded = preparation.reset;
      }
      await requestApi("/api/device-profiles/drafts", { draft });
      await load();
      selectManagementModel(draft.modelId);
      editingProfileId = draft.modelId;
      loadIntoEditor();
      renderProtocolBindings();
      fields.editorStatus.textContent = creatingModelFlow
        ? "型号草稿已保存；复用协议的选择保留在当前窗口，发布后生效。"
        : "草稿已保存，尚未用于自动化执行";
      window.dispatchEvent(new CustomEvent("profile-catalog-changed"));
    } catch (error) {
      fields.editorStatus.textContent = `${modelResetSucceeded ? '旧型号已清理，新草稿尚未保存' : '保存失败'}：${error.message || error}`;
    } finally {
      profileActionBusy = false;
      fields.saveDraft.disabled = editorReadOnly || publishedInThisFlow;
      fields.publish.disabled = editorReadOnly || publishedInThisFlow;
      setPlanInputsDisabled(false);
    }
  }

  async function publishDraft() {
    if (editorReadOnly || globalThis.SMARTLOCK_CLOUD?.role === "user" || profileActionBusy || publishedInThisFlow) return;
    profileActionBusy = true;
    let modelPublishSucceeded = false;
    let modelResetSucceeded = false;
    fields.saveDraft.disabled = fields.publish.disabled = true;
    setPlanInputsDisabled(true);
    try {
      const draft = readDraft();
      validateDraft(draft);
      if (creatingModelFlow) {
        const preparation = await prepareModelCreation(draft.modelId);
        if (!preparation.allowed) return;
        modelResetSucceeded = preparation.reset;
      }
      if (creatingModelFlow && fields.reuseProtocol.checked) protocolCatalog = await managementQuery('editor-context');
      validateProtocolPlans();
      const signature = JSON.stringify({ draft, protocolPlans: protocolPlanSummary() });
      const preview = await requestApi("/api/device-profiles/preview", { draft });
      renderPreview(preview.preview || preview, draft);
      const newBlankModel = creatingModelFlow && draft.templateId === BLANK_TEMPLATE_ID;
      if (newBlankModel) pendingPublishSignature = signature;
      if (!newBlankModel && pendingPublishSignature !== signature) {
        pendingPublishSignature = signature;
        fields.reviewSection.classList.remove("hidden");
        fields.publish.textContent = "确认发布";
        fields.editorStatus.textContent = "检查完成，请确认上方信息";
        fields.reviewSection.scrollIntoView({ behavior: "smooth", block: "nearest" });
        return;
      }
      validateProtocolPlans();
      if (pendingPublishSignature !== JSON.stringify({ draft, protocolPlans: protocolPlanSummary() })) {
        invalidatePublishReview();
        fields.editorStatus.textContent = "型号或协议计划已变化，请重新检查并确认发布。";
        return;
      }
      await requestApi(`/api/device-profiles/${encodeURIComponent(draft.modelId)}/publish`, { draft });
      modelPublishSucceeded = true;
      const runProtocolPlans = creatingModelFlow;
      if (runProtocolPlans) {
        publishedInThisFlow = true;
        protocolPlanTargetId = draft.modelId;
      }
      await load();
      selectManagementModel(draft.modelId);
      editingProfileId = draft.modelId;
      loadIntoEditor();
      renderProtocolBindings();
      fields.editorStatus.textContent = `${draft.displayName} 已发布，可在型号页面导入协议。`;
      renderCases();
      window.dispatchEvent(new CustomEvent("profile-catalog-changed"));
      if (runProtocolPlans) await processProtocolPlans(draft.modelId);
      if (runProtocolPlans && !fields.reuseProtocol.checked) {
        closeManager();
        setStatus(`${draft.displayName} 已创建，请在当前型号页面导入新协议。`, "ok");
      }
    } catch (error) {
      fields.editorStatus.textContent = modelPublishSucceeded || publishedInThisFlow
        ? `型号已发布；后续刷新或协议操作失败：${error.message || error}`
        : `${modelResetSucceeded ? '旧型号已清理，新型号尚未创建' : '发布失败'}：${error.message || error}`;
    } finally {
      profileActionBusy = false;
      fields.saveDraft.disabled = editorReadOnly || publishedInThisFlow;
      fields.publish.disabled = editorReadOnly || publishedInThisFlow;
      setPlanInputsDisabled(false);
    }
  }

  return {
    addSkippedRecord,
    bindActions,
    clearConnectedBleProfile,
    currentExecutionProfile,
    evaluateCase,
    load,
    mqttProfileField: fields.mqttProfile,
    requireExecutionProfile,
    selectedMqttProfile,
    setBusy,
    setConnectedBleProfile,
    updateExecutionUi,
  };
}

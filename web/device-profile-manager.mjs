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
import { modelNavigationState, isPublishedProfile, effectiveProtocolTypes } from "./model-protocol-domain.mjs";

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
    editorSelect: el("deviceProfileEditorSelect"),
    modelId: el("deviceProfileModelId"),
    displayName: el("deviceProfileDisplayName"),
    protocolTypes: el("deviceProfileProtocolTypes"),
    newProtocolTypeId: el("deviceProfileNewTypeId"),
    newProtocolTypeName: el("deviceProfileNewTypeName"),
    protocolTypeStatus: el("deviceProfileTypeStatus"),
    template: el("deviceProfileTemplate"),
    manufacturerIds: el("deviceProfileManufacturerIds"),
    capabilities: el("deviceProfileCapabilities"),
    capabilitySummary: el("deviceProfileCapabilitySummary"),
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
  let selectedManagementModelId = "";
  let selectedManagementTransport = "";
  let sharedManagementMode = false;
  const collapsedManagementGroups = new Set();
  let lastExpandedManagementSelection = "";
  let profileLoadRequestId = 0;
  let protocolLoadRequestId = 0;
  let lastSelectionEvent = "";
  let modelFeaturePage = 1;
  let boundFeaturePage = 1;
  let modelFeaturePageSize = 20;
  let boundFeaturePageSize = 20;

  function bindActions() {
    document.body.append(fields.dialog);
    el("openDeviceProfilePageDialog")?.addEventListener("click", () => openManager());
    fields.mqttProfile.addEventListener("change", () => {
      renderCases();
      updateAutomationModeUi();
      updateExecutionUi();
    });
    fields.openDialog.addEventListener("click", () => window.DEVICE_TEST_SET_WORKSPACE?.("model-management"));
    el("openDeviceProfilePageDialogHeader")?.addEventListener("click", () => openManager(selectedManagementModelId));
    el("modelProtocolEditFeatures")?.addEventListener("click", () => openManager(selectedManagementModelId));
    el("modelProtocolShared")?.addEventListener("click", () => selectManagementModel(""));
    for (const kind of ["modelFeature", "boundFeature"]) {
      el(`${kind}PageSize`)?.addEventListener("change", (event) => {
        if (kind === "modelFeature") { modelFeaturePageSize = Number(event.target.value) || 20; modelFeaturePage = 1; }
        else { boundFeaturePageSize = Number(event.target.value) || 20; boundFeaturePage = 1; }
        renderManagementDetails();
      });
      el(`${kind}Previous`)?.addEventListener("click", () => { if (kind === "modelFeature") modelFeaturePage -= 1; else boundFeaturePage -= 1; renderManagementDetails(); });
      el(`${kind}Next`)?.addEventListener("click", () => { if (kind === "modelFeature") modelFeaturePage += 1; else boundFeaturePage += 1; renderManagementDetails(); });
    }
    document.querySelectorAll("[data-model-protocol-tab]").forEach((button) => button.addEventListener("click", () => {
      const features = button.dataset.modelProtocolTab === "features";
      el("modelProtocolProtocols").hidden = features;
      el("modelProtocolFeatures").hidden = !features;
      document.querySelectorAll("[data-model-protocol-tab]").forEach((tab) => tab.setAttribute("aria-selected", String(tab === button)));
    }));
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
    fields.editorSelect.addEventListener("change", () => {
      renderSelectors();
      loadIntoEditor();
      invalidatePublishReview();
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
    fields.newProtocolTypeId.addEventListener("input", invalidatePublishReview);
    fields.newProtocolTypeName.addEventListener("input", invalidatePublishReview);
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
    fields.editorSelect.addEventListener("change", renderProtocolBindings);
    fields.modelId.addEventListener("input", renderProtocolBindings);
  }

  async function load() {
    const requestId = ++profileLoadRequestId;
    try {
      const response = await fetch("/api/device-profiles");
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const catalog = normalizeProfileCatalog(await response.json());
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
    return publishedProfiles().filter((profile) => ["001", "002"].includes(profile.modelId));
  }

  function renderSelectors() {
    const selectedModelId = fields.mqttProfile.value;
    const selectedEditorId = fields.editorSelect.value;
    const previousTemplate = selectedTemplate();
    const editingProfile = profileEditorEntries(profiles)
      .find((entry) => entry.modelId === fields.editorSelect.value)?.editable;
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

    fields.editorSelect.innerHTML = '<option value="">新增一个型号</option>';
    profileEditorEntries(profiles).forEach((entry) => {
      const profile = entry.editable;
      const option = document.createElement("option");
      option.value = profile.modelId;
      option.textContent = entry.draft && entry.published
        ? `${profile.displayName || profile.modelId}（有未发布修改）`
        : `${profile.displayName || profile.modelId}（${profile.lifecycleStatus === "published" ? "已发布" : "草稿"}${
          profile.profileVersion ? `，版本 ${profile.profileVersion}` : ""
        }）`;
      fields.editorSelect.appendChild(option);
    });
    if ([...fields.editorSelect.options].some((option) => option.value === selectedEditorId)) {
      fields.editorSelect.value = selectedEditorId;
    }

    const selectedTypes = [...fields.protocolTypes.querySelectorAll("input:checked")].map((input) => input.value);
    const templateSelection = profileTemplateSelection(editingProfile, templates);
    templateChoices = templateSelection.choices.filter((template) => (
      template.modelId === BLANK_TEMPLATE_ID || template.historical
      || (selectedTypes.length > 0 && selectedTypes.every((type) => effectiveProtocolTypes(template, protocolCatalog.catalog || {}).includes(type)))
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
    if (selected) {
      fields.template.value = selected.historical ? "__historical_template__" : selected.modelId;
    } else if (!editingProfile && !previousTemplate && templates.some((template) => template.modelId === BLANK_TEMPLATE_ID)) {
      fields.template.value = BLANK_TEMPLATE_ID;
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
      parent.setAttribute("aria-expanded", String(!collapsedManagementGroups.has(group.id)));
      const children = document.createElement("div");
      children.className = "case-tree-children";
      children.hidden = collapsedManagementGroups.has(group.id);
      parent.addEventListener("click", () => {
        if (collapsedManagementGroups.has(group.id)) collapsedManagementGroups.delete(group.id);
        else collapsedManagementGroups.add(group.id);
        const expanded = !collapsedManagementGroups.has(group.id);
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
    if (modelId !== selectedManagementModelId || transport !== selectedManagementTransport) { modelFeaturePage = 1; boundFeaturePage = 1; }
    selectedManagementModelId = modelId;
    selectedManagementTransport = modelId ? transport : "";
    sharedManagementMode = !modelId;
    if (sharedManagementMode) {
      el("modelProtocolProtocols").hidden = false;
      el("modelProtocolFeatures").hidden = true;
      document.querySelectorAll("[data-model-protocol-tab]").forEach((tab) => {
        const protocols = tab.dataset.modelProtocolTab === "protocols";
        tab.setAttribute("aria-selected", String(protocols));
        if (!protocols) tab.disabled = true;
        else tab.disabled = false;
      });
    }
    renderManagementList();
  }

  function renderManagementDetails() {
    const entry = profileEditorEntries(profiles).find((item) => item.modelId === selectedManagementModelId);
    const profile = entry?.published || entry?.editable;
    const transportLabel = selectedManagementTransport === "__unassigned__" ? "待分配"
      : protocolTypes().find((item) => item.id === selectedManagementTransport)?.displayName || selectedManagementTransport.toUpperCase();
    if (el("modelProtocolContext")) el("modelProtocolContext").textContent = sharedManagementMode ? "协议目录" : `${transportLabel} 协议`;
    if (el("modelProtocolHeading")) el("modelProtocolHeading").textContent = sharedManagementMode ? "未关联型号的协议" : profile?.displayName || profile?.modelId || "型号与协议管理";
    const status = sharedManagementMode ? "" : !profile ? "暂无型号，请新增型号。" : `${entry?.draft && entry?.published ? "有未发布修改" : isPublishedProfile(profile) ? "已发布" : "草稿"}${!isPublishedProfile(profile) ? " · 请先发布型号后再创建或导入协议" : ""}`;
    if (el("modelProtocolStatus")) el("modelProtocolStatus").textContent = status;
    document.querySelectorAll("[data-model-protocol-tab]").forEach((tab) => {
      if (tab.dataset.modelProtocolTab === "features") tab.disabled = sharedManagementMode;
    });
    if (el("openDeviceProfilePageDialogHeader")) {
      el("openDeviceProfilePageDialogHeader").hidden = !profile;
      el("openDeviceProfilePageDialogHeader").textContent = globalThis.SMARTLOCK_CLOUD?.role === "user" ? "查看型号" : "查看 / 编辑型号";
    }
    const root = el("modelProtocolFeatureList");
    if (!root) return;
    root.replaceChildren();
    const blank = profile?.templateSnapshot?.templateId === BLANK_TEMPLATE_ID;
    const effective = profile?.capabilities || {};
    const capabilitiesForTransport = (capabilityCatalog.capabilities || []).filter((item) => (
      !selectedManagementTransport || item.scope === "shared" || item.scope === selectedManagementTransport
    ));
    const allowedIds = new Set(capabilitiesForTransport.map((item) => item.id));
    const ids = new Set(blank ? [] : Object.keys(effective).filter((id) => !allowedIds.size || allowedIds.has(id)));
    const bindings = (protocolCatalog.catalog?.bindings || []).filter((item) => item.modelId === profile?.modelId
      && (!selectedManagementTransport || item.reference?.transport === selectedManagementTransport));
    const boundFeatureRows = [];
    for (const binding of bindings) {
      const protocol = (protocolCatalog.catalog?.published || []).find((item) => item.adapterId === binding.reference?.adapterId
        && item.transport === binding.reference?.transport && item.version === binding.reference?.version);
      (protocol?.metadata?.features || []).forEach((feature) => {
        const id = feature.id || feature.name || feature;
        const supported = binding.supportedFeatures || {};
        boundFeatureRows.push({ id, label: feature.label || feature.name || id, transport: binding.reference?.transport || "未知", status: supported[id] || "unknown" });
      });
    }
    const byId = new Map((capabilityCatalog.capabilities || []).map((item) => [item.id, item]));
    const capabilities = [...ids].map((id) => byId.get(id) || { id, label: id });
    el("modelProtocolFeatureSummary").textContent = !profile ? "暂无型号，请新增型号。" : !isPublishedProfile(profile) ? "此型号尚未发布，型号能力未生效。" : !capabilities.length ? blank ? "空白型号暂无型号功能。" : "暂无有效型号能力记录。" : `${capabilities.length} 项有效型号能力记录`;
    renderPagedFeatures(root, capabilities, "modelFeature", modelFeaturePageSize, (item) => {
      const row = document.createElement("div"); row.className = "management-row"; row.setAttribute("role", "listitem");
      const title = document.createElement("strong"); title.textContent = item.label || item.id;
      const status = document.createElement("span"); status.textContent = ({ supported: "型号能力：支持", unsupported: "型号能力：不支持", unknown: "型号能力：待确认" })[effective[item.id]] || "型号能力：待确认";
      row.append(title, status); return row;
    });
    const boundRoot = el("modelProtocolBoundFeatures");
    boundRoot.replaceChildren();
    el("modelProtocolBoundFeatureSummary").textContent = boundFeatureRows.length
      ? `${boundFeatureRows.length} 项协议功能支持状态`
      : bindings.length ? "已关联协议尚无功能记录。" : "此型号尚未关联已发布协议。";
    renderPagedFeatures(boundRoot, boundFeatureRows, "boundFeature", boundFeaturePageSize, (feature) => {
      const row = document.createElement("div"); row.className = "management-row"; row.setAttribute("role", "listitem");
      const title = document.createElement("strong"); title.textContent = feature.label;
      const source = document.createElement("span"); source.textContent = `协议功能 · ${feature.transport.toUpperCase()}`;
      const status = document.createElement("span"); status.textContent = ({ supported: "支持", unsupported: "不支持", unknown: "待确认" })[feature.status] || "待确认";
      row.append(title, source, status); return row;
    });
    el("modelProtocolEditFeatures").hidden = !profile || globalThis.SMARTLOCK_CLOUD?.role === "user";
    el("modelProtocolEditFeatures").disabled = !profile || globalThis.SMARTLOCK_CLOUD?.role === "user";
  }

  function renderPagedFeatures(root, rows, prefix, pageSize, makeRow) {
    const pageKey = prefix === "modelFeature" ? "model" : "bound";
    const maxPage = Math.max(1, Math.ceil(rows.length / pageSize));
    if (pageKey === "model") modelFeaturePage = Math.min(modelFeaturePage, maxPage);
    else boundFeaturePage = Math.min(boundFeaturePage, maxPage);
    const page = pageKey === "model" ? modelFeaturePage : boundFeaturePage;
    const start = (page - 1) * pageSize;
    rows.slice(start, start + pageSize).forEach((item) => root.append(makeRow(item)));
    const total = el(`${prefix}PageSummary`);
    const number = el(`${prefix}PageNumber`);
    const previous = el(`${prefix}Previous`);
    const next = el(`${prefix}Next`);
    const size = el(`${prefix}PageSize`);
    const nav = el(prefix === "modelFeature" ? "modelFeaturePagination" : "boundFeaturePagination");
    if (total) total.textContent = `共 ${rows.length} 项`;
    if (number) number.textContent = `第 ${page} / ${maxPage} 页`;
    if (previous) previous.disabled = page <= 1;
    if (next) next.disabled = page >= maxPage;
    if (size) size.value = String(pageSize);
    if (nav) nav.hidden = rows.length === 0;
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
      const text = document.createElement("span");
      text.textContent = type.displayName || type.id;
      label.append(input, text);
      fields.protocolTypes.append(label);
    }
  }

  async function loadProtocolCatalog() {
    const requestId = ++protocolLoadRequestId;
    try {
      const response = await fetch("/api/protocol-catalog");
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const payload = await response.json();
      if (requestId !== protocolLoadRequestId) return;
      protocolCatalog = payload;
      const selectedTypes = [...fields.protocolTypes.querySelectorAll("input:checked")].map((input) => input.value);
      renderProtocolTypeChoices(selectedTypes);
    } catch (error) {
      if (requestId !== protocolLoadRequestId) return;
      protocolCatalog = { revision: 0, catalog: { published: [], bindings: [] } };
      fields.protocolBindingStatus.textContent = `协议目录加载失败：${error.message || error}`;
    }
    renderCases();
    updateExecutionUi();
    renderManagementList();
  }

  function renderProtocolBindings() {
    if (!fields.protocolBindings) return;
    fields.protocolBindings.replaceChildren();
    fields.protocolBindingNotice.textContent = "协议版本与功能状态保存在平台目录；未接入适配器的版本会阻止设备测试。";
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
    const published = protocolCatalog.catalog?.published || [];
    const bindings = protocolCatalog.catalog?.bindings || [];
    for (const { id: transport, displayName } of protocolTypes()) {
      const currentBinding = bindings.find((item) => item.modelId === profile.modelId && item.reference?.transport === transport);
      const current = currentBinding?.reference;
      const row = document.createElement("div");
      row.className = "profile-field-grid";
      const label = document.createElement("label");
      label.textContent = `${displayName} 协议版本`;
      const select = document.createElement("select");
      select.setAttribute("aria-label", `${displayName} 协议版本`);
      const compatible = published.filter((item) => item.transport === transport);
      const empty = document.createElement("option");
      empty.value = "";
      empty.textContent = compatible.length ? "选择已发布版本" : "暂无已发布版本";
      select.append(empty);
      compatible.forEach((item) => {
        const option = document.createElement("option");
        option.value = JSON.stringify({ adapterId: item.adapterId, transport, version: item.version, kind: "published" });
        option.textContent = `${item.adapterId} · ${item.version}${current?.adapterId === item.adapterId && current?.version === item.version ? "（当前）" : ""}`;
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
        const selectedProfile = compatible.find((item) => item.adapterId === selectedReference.adapterId
          && item.version === selectedReference.version);
        const features = selectedProfile?.metadata?.features || [];
        const sameBinding = current?.adapterId === selectedReference.adapterId
          && current?.version === selectedReference.version;
        const savedStatuses = sameBinding ? currentBinding?.supportedFeatures || {} : {};
        if (!features.length) {
          const note = document.createElement("p");
          note.textContent = "该协议版本未声明功能列表。";
          featureControls.append(note);
          return;
        }
        const heading = document.createElement("p");
        heading.textContent = "该协议版本的功能支持状态";
        featureControls.append(heading);
        features.forEach((feature) => {
          if (!feature?.id) return;
          const featureLabel = document.createElement("label");
          featureLabel.textContent = feature.label || feature.id;
          const status = document.createElement("select");
          status.dataset.protocolFeature = feature.id;
          status.setAttribute("aria-label", `${feature.label || feature.id}支持状态`);
          status.innerHTML = '<option value="unknown">待确认</option><option value="supported">支持</option><option value="unsupported">不支持</option>';
          status.value = ["supported", "unsupported", "unknown"].includes(savedStatuses[feature.id])
            ? savedStatuses[feature.id] : "unknown";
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
      if (action === "bind" && !referenceValue) throw new Error("请选择已发布协议版本");
      const body = { modelId, transport, revision: protocolCatalog.revision };
      if (action === "bind") {
        body.reference = JSON.parse(referenceValue);
        body.supportedFeatures = supportedFeatures;
      }
      const response = await fetch(`/api/protocol-catalog/${action}`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      const payload = await response.json();
      if (!response.ok || payload?.ok === false) throw new Error(payload?.error || `HTTP ${response.status}`);
      protocolCatalog = payload;
      fields.protocolBindingStatus.textContent = action === "bind" ? "协议版本绑定已保存。" : "已解绑，恢复旧协议路径。";
      renderProtocolBindings();
      renderManagementList();
      renderCases();
      updateAutomationModeUi();
      updateExecutionUi();
      window.dispatchEvent(new CustomEvent("protocol-binding-changed"));
    } catch (error) {
      fields.protocolBindingStatus.textContent = `协议版本操作失败：${error.message || error}`;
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
    if (binding) return {
      status: "blocked", sendAllowed: false, modelId: profile.modelId,
      profileVersion: profile.profileVersion, source: "protocol-binding",
      protocolReference: binding,
      requiredCapabilities: item?.requiredCapabilities || [], capabilityDecisions: [],
      resultStatuses: ["blocked"], reasons: ["当前型号绑定的新协议版本尚无适配器，未发送设备命令"],
    };
    return evaluateCaseCapabilities(
      item,
      profile,
      state.protocol === "ble" ? "broadcast" : "manual",
    );
  }

  function requireExecutionProfile() {
    if (currentExecutionProfile() && !currentProtocolBinding()) return true;
    setStatus(
      currentProtocolBinding()
        ? "当前型号绑定的新协议版本尚无适配器，执行已阻止"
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
    fields.runSelected.disabled = state.protocol === "mqtt"
      ? state.running || !profile || Boolean(currentProtocolBinding(profile))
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

  function openManager(modelId = "") {
    if (state.running || state.liveListenSessionId) {
      setStatus("请先停止当前任务再管理型号", "warn");
      return;
    }
    fields.editorSelect.value = modelId;
    if (modelId) loadIntoEditor();
    else resetEditor();
    fields.dialog.showModal();
    void loadProtocolCatalog().then(renderProtocolBindings);
  }

  function closeManager() {
    fields.dialog.close();
  }

  function resetEditor() {
    fields.modelId.value = "";
    fields.modelId.disabled = false;
    fields.displayName.value = "";
    fields.newProtocolTypeId.value = "";
    fields.newProtocolTypeName.value = "";
    fields.protocolTypeStatus.textContent = "";
    renderProtocolTypeChoices([]);
    fields.manufacturerIds.value = "";
    fields.capabilities.innerHTML = "";
    editorCapabilityOverrides = {};
    capabilityFilter = "differences";
    fields.editorSelect.value = "";
    renderSelectors();
    fields.template.value = templates.some((template) => template.modelId === BLANK_TEMPLATE_ID)
      ? BLANK_TEMPLATE_ID : "";
    renderCapabilityEditor();
    invalidatePublishReview();
    fields.preview.textContent = "填写完成后点击“检查并发布”。";
    fields.editorStatus.textContent = loadError || "未保存";
    renderProtocolBindings();
  }

  function loadIntoEditor() {
    const profile = profileEditorEntries(profiles)
      .find((entry) => entry.modelId === fields.editorSelect.value)?.editable;
    if (!profile) {
      resetEditor();
      return;
    }
    fields.modelId.value = profile.modelId;
    fields.modelId.disabled = true;
    fields.displayName.value = profile.displayName || "";
    fields.newProtocolTypeId.value = "";
    fields.newProtocolTypeName.value = "";
    fields.protocolTypeStatus.textContent = "";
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
    const template = selectedTemplate();
    fields.capabilities.innerHTML = "";
    if (!template) {
      fields.capabilitySummary.textContent = "选择已有型号后可查看功能。";
      updateCapabilityFilterUi({ all: 0, differences: 0, pending: 0 });
      fields.capabilities.innerHTML = "<p>请先选择空白型号或已有型号。</p>";
      return;
    }
    if (template.modelId === BLANK_TEMPLATE_ID) {
      fields.capabilitySummary.textContent = "空白型号不继承任何 Capability；发布后仍不能执行设备用例。后续需定义、确认并发布该型号的能力映射，同时接入对应适配器。";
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
    fields.capabilitySummary.textContent = editor.counts.all
      ? `共 ${editor.counts.all} 项功能；当前 ${editor.counts.differences} 项差异，${editor.counts.pending} 项支持状态待确认。支持声明不代表已通过当前固件实测。`
      : "服务端暂未提供功能目录，当前基础型号也没有可调整功能。";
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

  async function registerInlineProtocolType() {
    const id = fields.newProtocolTypeId.value.trim().toLowerCase();
    const displayName = fields.newProtocolTypeName.value.trim();
    if (!id && !displayName) return;
    if (!id || !displayName) throw new Error("新增协议类型需同时填写 ID 和名称");
    const known = protocolCatalog.catalog?.protocolTypes || [];
    if (!known.some((type) => type.id === id)) {
      const response = await fetch("/api/protocol-catalog/add-type", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ revision: protocolCatalog.revision, id, displayName }),
      });
      const payload = await response.json();
      if (!response.ok || payload?.ok === false) throw new Error(payload?.error || `HTTP ${response.status}`);
      protocolCatalog = payload;
      window.dispatchEvent(new CustomEvent("protocol-catalog-changed"));
    }
    const selected = [...fields.protocolTypes.querySelectorAll("input:checked")].map((input) => input.value);
    selected.push(id);
    renderProtocolTypeChoices([...new Set(selected)]);
    renderSelectors();
    fields.protocolTypeStatus.textContent = `类型 ${id} 已注册并选中。`;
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
    fields.publish.textContent = "检查并发布";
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
    try {
      await registerInlineProtocolType();
      const draft = readDraft();
      validateDraft(draft);
      await requestApi("/api/device-profiles/drafts", { draft });
      await load();
      selectManagementModel(draft.modelId);
      fields.editorSelect.value = draft.modelId;
      loadIntoEditor();
      renderProtocolBindings();
      fields.editorStatus.textContent = "草稿已保存，尚未用于自动化执行";
      window.dispatchEvent(new CustomEvent("profile-catalog-changed"));
    } catch (error) {
      fields.editorStatus.textContent = `保存失败：${error.message || error}`;
    }
  }

  async function publishDraft() {
    try {
      await registerInlineProtocolType();
      const draft = readDraft();
      validateDraft(draft);
      const signature = JSON.stringify(draft);
      const preview = await requestApi("/api/device-profiles/preview", { draft });
      renderPreview(preview.preview || preview, draft);
      if (pendingPublishSignature !== signature) {
        pendingPublishSignature = signature;
        fields.reviewSection.classList.remove("hidden");
        fields.publish.textContent = "确认发布";
        fields.editorStatus.textContent = "检查完成，请确认上方信息";
        fields.reviewSection.scrollIntoView({ behavior: "smooth", block: "nearest" });
        return;
      }
      await requestApi(`/api/device-profiles/${encodeURIComponent(draft.modelId)}/publish`, { draft });
      await load();
      selectManagementModel(draft.modelId);
      fields.editorSelect.value = draft.modelId;
      loadIntoEditor();
      renderProtocolBindings();
      fields.editorStatus.textContent = `${draft.displayName} 已发布；MQTT 页面现在可以选择此型号`;
      renderCases();
      window.dispatchEvent(new CustomEvent("profile-catalog-changed"));
    } catch (error) {
      fields.editorStatus.textContent = `发布失败：${error.message || error}`;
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

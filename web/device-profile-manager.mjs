import {
  CAPABILITY_STATES,
  buildProfileDraft,
  capabilityNames,
  effectiveCapabilities,
  evaluateCaseCapabilities,
  normalizeProfile,
  normalizeProfileCatalog,
  profileEditorEntries,
  profileForBleDevice,
} from "./device-profile-domain.mjs";

const el = (id) => document.getElementById(id);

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
    dialog: el("deviceProfileDialog"),
    form: el("deviceProfileForm"),
    closeDialog: el("closeDeviceProfileDialog"),
    cancelDialog: el("cancelDeviceProfileDialog"),
    editorSelect: el("deviceProfileEditorSelect"),
    modelId: el("deviceProfileModelId"),
    displayName: el("deviceProfileDisplayName"),
    template: el("deviceProfileTemplate"),
    manufacturerIds: el("deviceProfileManufacturerIds"),
    capabilities: el("deviceProfileCapabilities"),
    preview: el("deviceProfilePreview"),
    editorStatus: el("deviceProfileEditorStatus"),
    previewButton: el("previewDeviceProfile"),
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
  let bleConnectedProfile = null;
  let loadError = "";

  function bindActions() {
    fields.mqttProfile.addEventListener("change", () => {
      renderCases();
      updateAutomationModeUi();
      updateExecutionUi();
    });
    fields.openDialog.addEventListener("click", openManager);
    fields.closeDialog.addEventListener("click", closeManager);
    fields.cancelDialog.addEventListener("click", closeManager);
    fields.dialog.addEventListener("click", (event) => {
      if (event.target === fields.dialog) closeManager();
    });
    fields.editorSelect.addEventListener("change", loadIntoEditor);
    fields.template.addEventListener("change", renderCapabilityEditor);
    fields.previewButton.addEventListener("click", previewDraft);
    fields.saveDraft.addEventListener("click", saveDraft);
    fields.publish.addEventListener("click", publishDraft);
  }

  async function load() {
    try {
      const response = await fetch("/api/device-profiles");
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const catalog = normalizeProfileCatalog(await response.json());
      profiles = catalog.profiles;
      templates = catalog.templates;
      loadError = "";
    } catch (error) {
      profiles = [];
      templates = [];
      loadError = `Device Profile 加载失败（${error.message || error}）。请关闭旧版测试面板服务并重新启动。`;
      setStatus(loadError, "bad");
      console.warn("读取 Device Profile 失败，执行保持阻止状态", error);
    }
    renderSelectors();
    updateAutomationModeUi();
    updateExecutionUi();
  }

  function publishedProfiles() {
    return profiles.filter((profile) => (
      profile.lifecycleStatus === "published"
      || profile.lifecycleStatus === "已发布"
      || Boolean(profile.profileVersion && !profile.lifecycleStatus)
    ));
  }

  function renderSelectors() {
    const selectedModelId = fields.mqttProfile.value;
    fields.mqttProfile.innerHTML = `<option value="">${loadError ? "型号加载失败，请重启服务" : "请选择型号"}</option>`;
    publishedProfiles().forEach((profile) => {
      const option = document.createElement("option");
      option.value = profile.modelId;
      option.textContent = `${profile.displayName || profile.modelId}${profile.profileVersion ? ` · v${profile.profileVersion}` : ""}`;
      fields.mqttProfile.appendChild(option);
    });
    if ([...fields.mqttProfile.options].some((option) => option.value === selectedModelId)) {
      fields.mqttProfile.value = selectedModelId;
    }

    fields.editorSelect.innerHTML = '<option value="">新增型号</option>';
    profileEditorEntries(profiles).forEach((entry) => {
      const profile = entry.editable;
      const option = document.createElement("option");
      option.value = profile.modelId;
      option.textContent = entry.draft && entry.published
        ? `${profile.displayName || profile.modelId} · draft v${entry.draft.profileVersion}（published v${entry.published.profileVersion}）`
        : `${profile.displayName || profile.modelId} · ${profile.lifecycleStatus || "draft"}${profile.profileVersion ? ` v${profile.profileVersion}` : ""}`;
      fields.editorSelect.appendChild(option);
    });

    fields.template.innerHTML = '<option value="">请选择已确认模板</option>';
    templates.forEach((template) => {
      const option = document.createElement("option");
      option.value = template.modelId;
      option.textContent = `${template.displayName || template.modelId}${template.profileVersion ? ` · v${template.profileVersion}` : ""}`;
      fields.template.appendChild(option);
    });
  }

  function selectedMqttProfile() {
    return publishedProfiles().find((profile) => profile.modelId === fields.mqttProfile.value) || null;
  }

  function selectedBleProfile() {
    return bleConnectedProfile
      || profileForBleDevice(connectedBleDevice(), publishedProfiles());
  }

  function currentExecutionProfile() {
    return state.protocol === "ble" ? selectedBleProfile() : selectedMqttProfile();
  }

  function evaluateCase(item) {
    return evaluateCaseCapabilities(
      item,
      currentExecutionProfile(),
      state.protocol === "ble" ? "broadcast" : "manual",
    );
  }

  function requireExecutionProfile() {
    if (currentExecutionProfile()) return true;
    setStatus(
      state.protocol === "mqtt"
        ? "请先选择有效的已发布型号"
        : "广播未唯一识别到有效的已发布型号，执行已阻止",
      "warn",
    );
    return false;
  }

  function addSkippedRecord(item, message, eligibilityStatus = "failed", eligibility = null) {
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
      status: eligibilityStatus === "not-supported" ? "不支持" : eligibilityStatus === "blocked" ? "已阻止" : "失败",
      message,
      replyCode: "",
      elapsedMs: 0,
      broker: maskBroker({
        host: fields.host.value.trim(),
        port: Number(fields.port.value || 1883),
        username: fields.username.value.trim(),
        password: fields.password.value,
      }),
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
    const device = connectedBleDevice();
    fields.bleDetectedProfile.textContent = profile
      ? `${profile.displayName || profile.modelId}${profile.profileVersion ? ` · v${profile.profileVersion}` : ""}`
      : device ? "未知型号（执行已阻止）" : "未扫描";
    fields.runSelected.disabled = state.protocol === "mqtt"
      ? state.running || !profile
      : state.running || !state.bleSessionId || !profile;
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

  function openManager() {
    if (state.running || state.liveListenSessionId) {
      setStatus("请先停止当前任务再管理型号", "warn");
      return;
    }
    fields.editorSelect.value = "";
    resetEditor();
    fields.dialog.showModal();
  }

  function closeManager() {
    fields.dialog.close();
  }

  function resetEditor() {
    fields.modelId.value = "";
    fields.modelId.disabled = false;
    fields.displayName.value = "";
    fields.template.value = "";
    fields.manufacturerIds.value = "";
    fields.capabilities.innerHTML = "<p>请选择基础模板。</p>";
    fields.form.dataset.capabilityOverrides = "{}";
    fields.preview.textContent = "请选择模板并填写型号信息后预览。";
    fields.editorStatus.textContent = loadError || "未保存";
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
    fields.template.value = String(profile.templateId || profile.baseTemplateId || "");
    fields.manufacturerIds.value = (profile.manufacturerIds || []).join(", ");
    fields.form.dataset.capabilityOverrides = JSON.stringify(
      profile.capabilityOverrides || profile.overrides || {},
    );
    renderCapabilityEditor();
    fields.editorStatus.textContent = profile.lifecycleStatus || "draft";
    fields.preview.textContent = "点击“预览”查看本次编辑的最终结果。";
  }

  function currentCapabilityOverrides() {
    return Object.fromEntries(
      [...fields.capabilities.querySelectorAll("[data-profile-capability]")].flatMap((select) => (
        select.value ? [[select.dataset.profileCapability, select.value]] : []
      )),
    );
  }

  function selectedTemplate() {
    return templates.find((template) => template.modelId === fields.template.value) || null;
  }

  function renderCapabilityEditor() {
    const retained = currentCapabilityOverrides();
    const stored = JSON.parse(fields.form.dataset.capabilityOverrides || "{}");
    const overrides = { ...stored, ...retained };
    const template = selectedTemplate();
    const names = capabilityNames(template, { capabilityOverrides: overrides });
    fields.capabilities.innerHTML = "";
    if (!template) {
      fields.capabilities.innerHTML = "<p>请选择基础模板。</p>";
      return;
    }
    if (!names.length) {
      fields.capabilities.innerHTML = "<p>模板未声明 Capability；发布前请确认产品事实。</p>";
      return;
    }
    names.forEach((capability) => {
      const label = document.createElement("label");
      const baseline = template.capabilities[capability] || "unknown";
      label.textContent = `${capability}（模板：${baseline}）`;
      const select = document.createElement("select");
      select.dataset.profileCapability = capability;
      select.innerHTML = [
        '<option value="">继承模板</option>',
        ...CAPABILITY_STATES
          .filter((status) => status !== "unknown")
          .map((status) => `<option value="${status}">${status}</option>`),
      ].join("");
      select.value = overrides[capability] || "";
      label.appendChild(select);
      fields.capabilities.appendChild(label);
    });
    fields.form.dataset.capabilityOverrides = "{}";
  }

  function readDraft() {
    const template = selectedTemplate();
    return buildProfileDraft({
      modelId: fields.modelId.value,
      displayName: fields.displayName.value,
      templateId: template?.modelId || "",
      templateVersion: template?.profileVersion || "",
      capabilityOverrides: currentCapabilityOverrides(),
      manufacturerIds: fields.manufacturerIds.value,
    });
  }

  function validateDraft(draft) {
    if (!draft.modelId) throw new Error("请填写型号稳定标识");
    if (!draft.displayName) throw new Error("请填写显示名称");
    if (!draft.templateId || !draft.templateVersion) throw new Error("请选择带发布版本的已确认基础模板");
  }

  function renderPreview(preview, draft) {
    const effective = preview?.effectiveCapabilities
      || preview?.resolvedCapabilities
      || effectiveCapabilities(selectedTemplate(), draft.capabilityOverrides);
    const lines = [
      `型号：${draft.displayName}（${draft.modelId}）`,
      `模板快照：${draft.templateId} · v${draft.templateVersion}`,
      `BLE Manufacturer ID：${draft.manufacturerIds.join("、") || "未配置"}`,
      "显式差异：",
      ...Object.entries(draft.capabilityOverrides).map(([capability, status]) => `  ${capability}: ${status}`),
      "最终 Capability：",
      ...Object.entries(effective).map(([capability, status]) => `  ${capability}: ${status}`),
    ];
    if (!Object.keys(draft.capabilityOverrides).length) lines.splice(4, 0, "  （无，全部继承模板快照）");
    const impacts = preview?.caseImpacts || preview?.impacts || [];
    if (impacts.length) {
      lines.push("用例影响：");
      impacts.forEach((impact) => lines.push(
        `  ${impact.caseId || impact.name || "用例"}: ${
          (impact.resultStatuses || []).join(" + ")
          || impact.status
          || impact.result
        }`,
      ));
    }
    fields.preview.textContent = lines.join("\n");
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

  async function previewDraft() {
    try {
      const draft = readDraft();
      validateDraft(draft);
      const response = await requestApi("/api/device-profiles/preview", { draft });
      renderPreview(response.preview || response, draft);
      fields.editorStatus.textContent = "预览完成，尚未发布";
    } catch (error) {
      fields.preview.textContent = `无法预览：${error.message || error}`;
      fields.editorStatus.textContent = "预览失败";
    }
  }

  async function saveDraft() {
    try {
      const draft = readDraft();
      validateDraft(draft);
      await requestApi("/api/device-profiles/drafts", { draft });
      fields.editorStatus.textContent = "草稿已保存；当前已发布版本不受影响";
      await load();
    } catch (error) {
      fields.editorStatus.textContent = `保存失败：${error.message || error}`;
    }
  }

  async function publishDraft() {
    try {
      const draft = readDraft();
      validateDraft(draft);
      const preview = await requestApi("/api/device-profiles/preview", { draft });
      renderPreview(preview.preview || preview, draft);
      await requestApi(`/api/device-profiles/${encodeURIComponent(draft.modelId)}/publish`, { draft });
      fields.editorStatus.textContent = "发布成功";
      await load();
      renderCases();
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

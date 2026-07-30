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
const CAPABILITY_LABELS = {
  "resource.type2": "Type 2 资源升级",
};
const CAPABILITY_STATUS_LABELS = {
  supported: "支持",
  unsupported: "不支持（不会发送）",
  unknown: "待确认（不会发送）",
};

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
  let bleConnectedProfile = null;
  let loadError = "";
  let pendingPublishSignature = "";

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
    fields.editorSelect.addEventListener("change", () => {
      loadIntoEditor();
      invalidatePublishReview();
    });
    fields.template.addEventListener("change", () => {
      renderCapabilityEditor();
      invalidatePublishReview();
    });
    fields.form.addEventListener("input", invalidatePublishReview);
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
    const selectedTemplateId = fields.template.value;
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

    fields.template.innerHTML = '<option value="">请选择参考配置</option>';
    templates.forEach((template) => {
      const option = document.createElement("option");
      option.value = template.modelId;
      option.textContent = `${templateDisplayName(template)}${
        template.profileVersion ? `（版本 ${template.profileVersion}）` : ""
      }`;
      fields.template.appendChild(option);
    });
    if ([...fields.template.options].some((option) => option.value === selectedTemplateId)) {
      fields.template.value = selectedTemplateId;
    } else if (templates.length === 1) {
      fields.template.value = templates[0].modelId;
    }
  }

  function templateDisplayName(template) {
    return template?.modelId === "LOCK_BASELINE"
      ? "默认功能配置"
      : template?.displayName || template?.modelId || "参考配置";
  }

  function capabilityDisplayName(capability) {
    return CAPABILITY_LABELS[capability] || `功能：${capability}`;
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
    fields.manufacturerIds.value = "";
    fields.capabilities.innerHTML = "";
    fields.form.dataset.capabilityOverrides = "{}";
    fields.template.value = templates.length === 1 ? templates[0].modelId : "";
    renderCapabilityEditor();
    invalidatePublishReview();
    fields.preview.textContent = "填写完成后点击“检查并发布”。";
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
    fields.template.value = String(
      profile.templateId
      || profile.baseTemplateId
      || profile.templateSnapshot?.templateId
      || "",
    );
    fields.manufacturerIds.value = (profile.manufacturerIds || []).join(", ");
    fields.form.dataset.capabilityOverrides = JSON.stringify(
      profile.capabilityOverrides || profile.overrides || {},
    );
    renderCapabilityEditor();
    invalidatePublishReview();
    fields.editorStatus.textContent = profile.lifecycleStatus === "published" ? "当前为已发布版本" : "当前为未发布草稿";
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
      fields.capabilities.innerHTML = "<p>请先选择参考配置。</p>";
      return;
    }
    if (!names.length) {
      fields.capabilities.innerHTML = "<p>这套参考配置暂时没有可调整的功能。</p>";
      return;
    }
    names.forEach((capability) => {
      const label = document.createElement("label");
      label.className = "profile-capability-item";
      const baseline = template.capabilities[capability] || "unknown";
      const description = document.createElement("span");
      const title = document.createElement("strong");
      title.textContent = capabilityDisplayName(capability);
      const baselineText = document.createElement("small");
      baselineText.textContent = `参考配置：${capabilityStatusLabel(baseline)}`;
      description.append(title, baselineText);
      const select = document.createElement("select");
      select.dataset.profileCapability = capability;
      select.innerHTML = [
        '<option value="">与参考配置一致</option>',
        ...CAPABILITY_STATES
          .filter((status) => status !== "unknown")
          .map((status) => `<option value="${status}">${capabilityStatusLabel(status)}</option>`),
      ].join("");
      select.value = overrides[capability] || "";
      label.append(description, select);
      fields.capabilities.appendChild(label);
    });
    fields.form.dataset.capabilityOverrides = "{}";
  }

  function readDraft() {
    const template = selectedTemplate();
    return buildProfileDraft({
      modelId: fields.modelId.value,
      displayName: fields.displayName.value || fields.modelId.value,
      templateId: template?.modelId || "",
      templateVersion: template?.profileVersion || "",
      capabilityOverrides: currentCapabilityOverrides(),
      manufacturerIds: fields.manufacturerIds.value,
    });
  }

  function validateDraft(draft) {
    if (!draft.modelId) throw new Error("请填写型号编号");
    if (!draft.templateId || !draft.templateVersion) throw new Error("请选择有效的参考配置");
  }

  function renderPreview(preview, draft) {
    const effective = preview?.effectiveCapabilities
      || preview?.resolvedCapabilities
      || effectiveCapabilities(selectedTemplate(), draft.capabilityOverrides);
    const differences = Object.entries(draft.capabilityOverrides);
    const lines = [
      `型号：${draft.displayName}（编号 ${draft.modelId}）`,
      `参考配置：${templateDisplayName(selectedTemplate())}（版本 ${draft.templateVersion}）`,
      `功能差异：${differences.length ? `${differences.length} 项` : "无，全部与参考配置一致"}`,
      ...differences.map(([capability, status]) => `  ${capabilityDisplayName(capability)}：${capabilityStatusLabel(status)}`),
      `BLE 自动识别：${draft.manufacturerIds.length ? draft.manufacturerIds.join("、") : "未配置，仅可在 MQTT 页面手动选择"}`,
      "MQTT：发布后可在“已发布型号”中手动选择",
      "",
      "安全规则：",
      "  不支持的功能不会发送指令。",
      "  待确认的功能会保持 blocked，不会发送指令。",
    ];
    const unknownCapabilities = Object.entries(effective)
      .filter(([, status]) => status === "unknown")
      .map(([capability]) => capabilityDisplayName(capability));
    if (unknownCapabilities.length) {
      lines.push(`  当前仍有待确认功能：${unknownCapabilities.join("、")}`);
    }
    const impacts = preview?.caseImpacts || preview?.impacts || [];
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
      const draft = readDraft();
      validateDraft(draft);
      await requestApi("/api/device-profiles/drafts", { draft });
      await load();
      fields.editorSelect.value = draft.modelId;
      loadIntoEditor();
      fields.editorStatus.textContent = "草稿已保存，尚未用于自动化执行";
    } catch (error) {
      fields.editorStatus.textContent = `保存失败：${error.message || error}`;
    }
  }

  async function publishDraft() {
    try {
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
      fields.editorSelect.value = draft.modelId;
      loadIntoEditor();
      fields.editorStatus.textContent = `${draft.displayName} 已发布；MQTT 页面现在可以选择此型号`;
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

import { caseFeatureCategory, compareCases, caseDangerous, automationCaseOrder } from './management-categories.mjs';
import { generatedAutomationCases } from "./automation-case-scope.mjs";
import { recycleItem, refreshRecycleState, isCaseRecycled } from "./catalog-recycle.mjs";
import { setUpgradeConfigReader } from "./upgrade-config-reuse.mjs";
import { createTestImages, materializeImagePreset } from "./test-images.mjs";
import { createMqttTestPasswords, materializeMqttTestData } from "./mqtt-test-passwords.mjs";
import { createBleTestPasswords } from "./test-passwords.mjs";
import { formatMqttExchange, renderProtocolLog } from "./protocol-flow-format.mjs";
import {
  accessResultMatchesRule,
  mqttUpgradeSkipResult,
  upgradeSkippedVerdict,
  configSectionData,
  extractConfigValue,
  firmwareVersionFromFilename,
  firmwareVersionFromUrl,
  hasOwn,
  isTransientLocalFetchError,
  jsonSubsetMismatches,
  mqttUpgradeFailureEvent,
  permissionDataIsEmpty,
  selectCaseBaseVerdict,
  serialMatches,
  upgradeConfigChanges,
  valuesEqual,
  verificationConfigValue,
} from "./domain.mjs";
import { resultCategory, resultCategoryLabel, resultDiagnosticText, summarizeResults, verdictFields, verdictStatus, verificationLabels } from "./result-diagnostics.mjs";
import { md5Bytes } from "./crypto.mjs";
import { createClientId } from "./client-id.mjs";
import {
  bleBindingStates,
  bleAppBindingState,
  bleEmptyQueryMessage,
  bleProvisionReplyMeaning,
  bleBindingInputIssue,
  bleResourceFileType,
  judgeBleVerificationPayloads,
  judgeBleWifiList,
  judgeBleCalibration,
  resolveBleFirmwareProfile,
  selectBleReplyPayload,
} from "./ble-domain.mjs";
import { bleExpectedCodeForCase, buildBlePreparationRequests, buildBleRestorationRequests, buildBleVerificationRequests } from "./ble-workflows.mjs";
import { bindPersistentFields, loadBleResourceRecords, restorePersistentFields, saveBleResourceRecord, setPageConfigScope } from "./persistence.mjs";
import { classifyCaseRetry, shouldRetryReadOnlyStep } from "./retry-policy.mjs";
import { CaseDependencyError, failedCaseDependencies, resolveCaseExecutionPlan } from "./case-dependencies.mjs";
import {
  customMqttCaseMetadata,
  customMqttCommandIsDangerous,
  customMqttPreset,
  parseCustomMqttJson,
  loadMqttCaseCatalog,
  readMqttCaseCatalog,
  saveMqttCaseCatalog,
} from "./mqtt-case-catalog.mjs";
import { customBleCaseMetadata, customBlePreset, customBleWorkflowStepRequest, judgeCustomBleData, loadBleCaseCatalog, readBleCaseCatalog } from "./ble-case-catalog.mjs";
import { createBleCaseManager } from "./ble-case-manager.mjs";
import { createGeneratedCaseDraftManager } from "./generated-case-drafts.mjs";
import { saveParameterGroup } from "./parameter-groups.mjs";
import { createDeviceProfileManager } from "./device-profile-manager.mjs";
import { mqttFirmwareTarget } from "./device-profile-domain.mjs";
import { hiddenCaseKey, isCaseHidden } from "./case-ownership.mjs";
import { readMqttConnection, setConnectionParameterSchema } from "./shared-connection-parameters.mjs";
import * as automationJudgement from "./automation-judgement.mjs";
import { blePlainText, bleTagName, formatBleStructuredPlain, hexToBytes } from "./ble-plain-format.mjs";

const state = {
  protocol: "mqtt",
  mqttSuite: "protocol",
  bleSuite: "protocol",
  reportSuite: "",
  presets: {},
  cases: [],
  caseSelection: { mode: "default", ids: [], protocol: "mqtt", modelId: "" },
  mqttSourcePresets: {},
  mqttSourceCases: [],
  bleSourcePresets: {},
  bleSourceCases: [],
  records: [],
  running: false,
  plannedTotal: 0,
  stopRequested: false,
  currentController: null,
  mqttSessionId: "",
  liveListenSessionId: "",
  liveListenItems: [],
  liveListenTimer: null,
  seenLiveMessages: new Set(),
  selectedRecordId: "",
  bleSessionId: "",
  bleDevices: [],
  bleResources: {},
  bleFirmwareProfiles: {},
  executionLog: [],
  protocolResults: { mqtt: null, ble: null },
  runtimeConfig: {
    mqttKeepalive: 30,
    mqttSessionReadyTimeout: 10,
    bleScanTimeout: 8,
  },
};

const el = (id) => document.getElementById(id);
const RESULT_CODE_MESSAGES = Object.freeze({
  "000000": "成功执行指令",
  "100000": "未知错误",
  "100001": "设备已被禁用",
  "100002": "设备正忙，请稍后再试",
  "100003": "签名检验失败",
  "100004": "超时错误",
  "100005": "设备离线",
  "200000": "data 参数错误",
  "300001": "设备 JSON 打包失败",
  "300002": "网络配置保存失败",
  "300003": "MQTT 配置保存失败",
  "300004": "蓝牙配置保存失败",
  "300005": "系统时间配置保存失败",
  "300006": "door 配置保存失败",
  "300007": "数据已存在",
  "300008": "数据已存满",
  "300009": "数据存储失败",
  "300010": "权限类型越界",
});

const MQTT_TERMINAL_CASE_ORDER = Object.freeze(["control.reboot", "control.reset"]);
const MQTT_WRITE_SETTLE_MS = 500;
const CONFIG_REQUIRED_FIELDS = Object.freeze({
  sysInfo: ["sysTime", "version", "releaseTime", "deviceName", "battery", "mac", "subVersion1", "subVersion2", "subVersion3"],
  netInfo: ["type", "ssid", "pwd", "dhcp", "ip", "gateway", "subnetMask", "dns0", "dns1", "mac", "ntp", "ntpAddr"],
  mqttInfo: ["mqttAddr", "mqttPort", "clientId", "mqttName", "password", "qos"],
  doorInfo: ["openMode", "openTimeout", "sound", "lock", "unlock", "keyboard", "lockStatus", "doorStatus"],
});
const fields = {
  testImagePanel: el("testImagePanel"),
  mqttTestResources: el('mqttTestResources'),
  mqttTab: el("mqttTab"),
  bleTab: el("bleTab"),
  automationSuiteSwitch: el("automationSuiteSwitch"),
  protocolSuite: el("protocolSuite"),
  suiteDescription: el("suiteDescription"),
  mqttOpenCustomCaseDialog: el("mqttOpenCustomCaseDialog"),
  bleOpenCustomCaseDialog: el("bleOpenCustomCaseDialog"),
  mqttCustomCaseDialog: el("mqttCustomCaseDialog"),
  mqttCloseCustomCaseDialog: el("mqttCloseCustomCaseDialog"),
  mqttCancelCustomCaseDialog: el("mqttCancelCustomCaseDialog"),
  mqttCustomCaseForm: el("mqttCustomCaseForm"),
  mqttCustomModelId: el("mqttCustomModelId"),
  mqttCustomTitle: el("mqttCustomTitle"),
  mqttCustomCategory: el("mqttCustomCategory"),
  mqttCustomCaseType: el("mqttCustomCaseType"),
  mqttSingleCaseFields: el("mqttSingleCaseFields"),
  mqttWorkflowCaseFields: el("mqttWorkflowCaseFields"),
  mqttWorkflowSteps: el("mqttWorkflowSteps"),
  mqttAddWorkflowMainStep: el("mqttAddWorkflowMainStep"),
  mqttAddWorkflowCleanupStep: el("mqttAddWorkflowCleanupStep"),
  mqttCustomCmd: el("mqttCustomCmd"),
  mqttCustomExpectedCode: el("mqttCustomExpectedCode"),
  mqttCustomData: el("mqttCustomData"),
  mqttCustomExpectedData: el("mqttCustomExpectedData"),
  mqttParameterGroupJson: el("mqttParameterGroupJson"),
  mqttCustomProtocolSuite: el("mqttCustomProtocolSuite"),
  mqttCustomAllowInvalid: el("mqttCustomAllowInvalid"),
  mqttCustomDangerous: el("mqttCustomDangerous"),
  mqttDeleteCaseSelect: el("mqttDeleteCaseSelect"),
  mqttDeleteCase: el("mqttDeleteCase"),
  mqttRestoreCaseSelect: el("mqttRestoreCaseSelect"),
  mqttRestoreCase: el("mqttRestoreCase"),
  subtitle: el("subtitle"),
  mqttConfig: el("mqttConfig"),
  mqttUpgradePanel: el("mqttUpgradePanel"),
  bleConfig: el("bleConfig"),
  pageTitle: el("pageTitle"),
  commandPanel: el("commandPanel"),
  commandPanelTitle: el("commandPanelTitle"),
  commandPanelDescription: el("commandPanelDescription"),
  reportPanel: el("reportPanel"),
  host: el("host"),
  port: el("port"),
  username: el("username"),
  password: el("password"),
  wifiSsid: el("wifiSsid"),
  wifiPassword: el("wifiPassword"),
  bleMqttHost: el("bleMqttHost"),
  bleMqttPort: el("bleMqttPort"),
  bleMqttUsername: el("bleMqttUsername"),
  bleMqttPassword: el("bleMqttPassword"),
  bleMqttQos: el("bleMqttQos"),
  bleMqttKeepAlive: el("bleMqttKeepAlive"),
  bleMqttTls: el("bleMqttTls"),
  timeout: el("timeout"),
  firmwareReconnectTimeout: el("firmwareReconnectTimeout"),
  firmwareType0Url: el("firmwareType0Url"),
  firmwareType0Md5: el("firmwareType0Md5"),
  firmwareType1Url: el("firmwareType1Url"),
  firmwareType1Md5: el("firmwareType1Md5"),
  firmwareType2Url: el("firmwareType2Url"),
  firmwareType2Md5: el("firmwareType2Md5"),
  mqttFirmwareType0Label: el("mqttFirmwareType0Label"),
  mqttFirmwareType1Label: el("mqttFirmwareType1Label"),
  mqttFirmwareType2Label: el("mqttFirmwareType2Label"),
  uuid: el("uuid"),
  bleSearchSn: el("bleSearchSn"),
  bleDeviceSelect: el("bleDeviceSelect"),
  bleAuthKey: el("bleAuthKey"),
  bleAuthKeyHistory: el("bleAuthKeyHistory"),
  bleTimeout: el("bleTimeout"),
  bleAdvertisePanel: el("bleAdvertisePanel"),
  bleAdvertiseMin: el("bleAdvertiseMin"),
  bleAdvertiseMax: el("bleAdvertiseMax"),
  bleBindingPanel: el("bleBindingPanel"),
  bleBindingTargetSn: el("bleBindingTargetSn"),
  bleBindingTargetMac: el("bleBindingTargetMac"),
  bleResourcePanel: el("bleResourcePanel"),
  bleResourceType0FileField: el("bleResourceType0FileField"),
  bleResourceType1FileField: el("bleResourceType1FileField"),
  bleResourceType2FileField: el("bleResourceType2FileField"),
  bleScan: el("bleScan"),
  bleConnect: el("bleConnect"),
  bleDisconnect: el("bleDisconnect"),
  bleConnectionStatus: el("bleConnectionStatus"),
  caseList: el("caseList"),
  reportCaseList: el("reportCaseList"),
  eventReplyOption: el('eventReplyOption'),
  selectAll: el("selectAll"),
  selectNormal: el("selectNormal"),
  selectAbnormal: el("selectAbnormal"),
  selectAllSafe: el("selectAllSafe"),
  selectNone: el("selectNone"),
  selectAllReports: el("selectAllReports"),
  selectNoReports: el("selectNoReports"),
  runSelected: el("runSelected"),
  startLiveListen: el("startLiveListen"),
  stopLiveListen: el("stopLiveListen"),
  stopRun: el("stopRun"),
  exportReport: el("exportReport"),
  clearReport: el("clearReport"),
  summaryText: el("summaryText"),
  clearEventLog: el("clearEventLog"),
  resultRows: el("resultRows"),
  detailTitle: el("detailTitle"),
  sentPayloadLabel: el("sentPayloadLabel"),
  receivedPayloadLabel: el("receivedPayloadLabel"),
  sentPayload: el("sentPayload"),
  receivedPayload: el("receivedPayload"),
  eventLog: el("eventLog"),
  status: el("status"),
};

const deviceProfileManager = createDeviceProfileManager({ state, appendResultRecord, connectedBleDevice, maskBroker, renderCases, setStatus, updateAutomationModeUi });
setUpgradeConfigReader((transport) => {
  if (transport === "mqtt") return [0, 1, 2].map((type) => {
    const config = firmwareInputsForType(type);
    return { id: String(type), label: `MQTT · ${config.label}`, url: config.url.value.trim(),
      md5: config.md5.value.trim(), version: firmwareVersionFromUrl(config.url.value) };
  });
  if (transport === "ble") return Object.values(state.bleResources).filter((file) => [0, 1, 2].includes(file.fileType))
    .map((file) => ({ id: String(file.fileType), label: `BLE · 固件 0x${file.fileType.toString(16).padStart(2, "0")} · ${file.name}`,
      md5: file.md5, size: file.size, version: file.expectedVersion }));
  return [];
});
const generatedCaseDraftManager = createGeneratedCaseDraftManager({ getTransport: () => state.protocol });
const testImages = createTestImages(fields.testImagePanel);
let bleCaseManager = null;
fields.subtitle.textContent = "";
init();

async function init() {
  bindActions();
  bleCaseManager = createBleCaseManager({
    isBusy: () => state.running || Boolean(state.liveListenSessionId),
    getModelId: () => connectedBleDevice()?.modelId || "",
    notify: setStatus,
    onChanged: async () => {
      applyBleCaseCatalog();
      renderCases();
      updateAutomationModeUi();
    },
  });
  generatedCaseDraftManager.bindActions();
  await loadServerConfiguration();
  restorePersistentFields(persistentPageFields());
  window.dispatchEvent(new CustomEvent("shared-ble-connection-sync-request"));
  const resourceRestore = restoreBleResources().then((count) => {
    if (count > 0) setStatus(`已恢复页面配置和 ${count} 个 BLE 资源文件`, "ok");
  }).catch(() => setStatus("BLE 资源恢复失败，需要时请重新选择文件", "warn"));
  await Promise.all([deviceProfileManager.load(), loadCases()]);
  updateMqttUpgradeUi();
  updateAutomationModeUi();
  renderCases();
  renderSummary();
  renderDetail(null);
  renderExecutionLog();
  updateBleConnectionUi();
  void resourceRestore;
}

function bindActions() {
  window.addEventListener("platform-workspace-change", (event) => {
    const workspace = event.detail?.workspace;
    if (workspace === "mqtt" || workspace === "ble") updateAutomationModeUi();
    fields.subtitle.textContent = "";
  });
  [fields.mqttTab, fields.bleTab].forEach((button) => {
    button.addEventListener("click", (event) => {
      if ((state.running || state.liveListenSessionId) && button.dataset.workspace !== state.protocol) {
        event.preventDefault();
        setStatus("请先停止当前任务再切换协议", "warn");
        return;
      }
      switchProtocol(button.dataset.workspace);
    }, { capture: true });
  });
  fields.protocolSuite.addEventListener("click", () => switchAutomationSuite("protocol"));
  fields.selectAll.addEventListener("click", () => setCaseSelection("all"));
  fields.selectNormal.addEventListener("click", () => setCaseSelection("normal"));
  fields.selectAbnormal.addEventListener("click", () => setCaseSelection("abnormal"));
  fields.selectAllSafe.addEventListener("click", () => setCaseSelection("safe"));
  fields.selectNone.addEventListener("click", () => setCaseSelection("none"));
  fields.caseList.addEventListener("change", (event) => {
    if (event.target?.matches?.("[data-case-id]")) {
      state.caseSelection = { mode: "custom", ids: selectedCaseIds(), protocol: state.protocol, modelId: deviceProfileManager.currentExecutionProfile()?.modelId || "" };
      updateBleAdvertiseUi();
    }
  });
  fields.bleBindingTargetSn?.addEventListener("input", updateBleAdvertiseUi);
  fields.selectAllReports.addEventListener("click", () => setReportCaseSelection(() => true));
  fields.selectNoReports.addEventListener("click", () => setReportCaseSelection(() => false));
  fields.runSelected.addEventListener("click", runSelectedCases);
  fields.startLiveListen.addEventListener("click", startLiveListen);
  fields.stopLiveListen.addEventListener("click", stopLiveListen);
  fields.stopRun.addEventListener("click", stopRun);
  fields.exportReport.addEventListener("click", exportReport);
  fields.clearReport.addEventListener("click", clearReport);
  fields.clearEventLog.addEventListener("click", () => resetExecutionLog());
  window.addEventListener("shared-ble-connection-change", syncSharedBleConnection);
  fields.bleDeviceSelect.addEventListener("change", () => {
    deviceProfileManager.clearConnectedBleProfile();
    if (state.protocol === "ble") void loadCases(connectedBleDevice()?.modelId || "").then((loaded) => {
      if (loaded) { renderCases(); updateAutomationModeUi(); }
    }).catch((error) => setStatus(`BLE 型号用例加载失败：${error.message || error}`, "bad"));
    renderCases();
    updateAutomationModeUi();
    updateBleUpgradeUi();
    deviceProfileManager.updateExecutionUi();
  });
  deviceProfileManager.bindActions();
  let protocolCasesDirty = false;
  const refreshProtocolCases = async () => {
    if (el("protocolWorkspace").classList.contains("hidden")) { protocolCasesDirty = true; return; }
    if (state.running) return;
    protocolCasesDirty = false;
    try { if (await loadCases()) { renderCases(); updateAutomationModeUi(); deviceProfileManager.updateExecutionUi(); } }
    catch (error) { setStatus(`协议用例加载失败：${error.message}`, "bad"); }
  };
  el("mqttDeviceProfile")?.addEventListener("change", () => {
    state.caseSelection = { mode: "default", ids: [], protocol: state.protocol, modelId: deviceProfileManager.selectedMqttProfile()?.modelId || "" };
    void refreshProtocolCases();
  });
  window.addEventListener("platform-workspace-change", () => { if (protocolCasesDirty && !el("protocolWorkspace").classList.contains("hidden")) void refreshProtocolCases(); });
  window.addEventListener("protocol-catalog-changed", refreshProtocolCases);
  window.addEventListener("generated-cases-changed", refreshProtocolCases);
  deviceProfileManager.mqttProfileField.addEventListener("change", updateMqttUpgradeUi);
  fields.mqttOpenCustomCaseDialog.addEventListener("click", () => {
    window.DEVICE_TEST_SET_WORKSPACE?.("case-management");
    window.dispatchEvent(new CustomEvent("platform-case-management-select-transport", { detail: { transport: "mqtt" } }));
  });
  fields.mqttCloseCustomCaseDialog.addEventListener("click", closeCustomMqttCaseDialog);
  fields.mqttCancelCustomCaseDialog.addEventListener("click", closeCustomMqttCaseDialog);
  fields.mqttCustomCaseType.addEventListener("change", updateCustomMqttCaseTypeUi);
  fields.mqttAddWorkflowMainStep.addEventListener("click", () => appendCustomMqttWorkflowStep("main"));
  fields.mqttAddWorkflowCleanupStep.addEventListener("click", () => appendCustomMqttWorkflowStep("cleanup"));
  fields.mqttCustomCaseDialog.addEventListener("click", closeCustomMqttDialogFromBackdrop);
  fields.mqttCustomCaseForm.addEventListener("submit", addCustomMqttCase);
  window.addEventListener("platform-case-management-edit", (event) => {
    if (event.detail?.transport === "mqtt") void editCustomMqttCase(event.detail.caseId, event.detail.record);
  });
  window.addEventListener("platform-case-management-create", async (event) => {
    if (event.detail?.transport !== "mqtt") return;
    if (state.running || state.liveListenSessionId) return setStatus("请先停止当前任务再新增用例", "warn");
    try { await loadMqttCaseCatalog(); }
    catch (error) { return setStatus(`MQTT 用例目录加载失败：${error.message || error}`, "bad"); }
    resetCustomMqttCaseForm();
    fields.mqttCustomModelId.value = event.detail.modelId || "";
    fields.mqttCustomCaseDialog.querySelector("[data-generated-case-draft-panel]").open = false;
    fields.mqttCustomCaseDialog.showModal();
    window.dispatchEvent(new CustomEvent("platform-generated-case-drafts-load", { detail: { transport: "mqtt" } }));
  });
  fields.mqttDeleteCase.addEventListener("click", deleteSelectedMqttCase);
  fields.mqttRestoreCase.addEventListener("click", restoreSelectedMqttCase);
  bindPersistentFields(persistentPageFields());
  document.querySelectorAll("[data-ble-resource-file]").forEach((input) => {
    input.addEventListener("change", () => loadBleResourceFile(input));
  });
  document.querySelectorAll("[data-ble-resource-file-trigger]").forEach((button) => {
    button.addEventListener("click", () => {
      const fileType = String(button.dataset.bleResourceFileTrigger || "");
      const input = document.querySelector(`[data-ble-resource-file="${fileType}"]`);
      input?.click();
    });
  });
}

function persistentPageFields() {
  return [
    fields.host,
    fields.port,
    fields.username,
    fields.password,
    fields.uuid,
    deviceProfileManager.mqttProfileField,
    fields.timeout,
    fields.firmwareReconnectTimeout,
    fields.firmwareType0Url,
    fields.firmwareType0Md5,
    fields.firmwareType1Url,
    fields.firmwareType1Md5,
    fields.firmwareType2Url,
    fields.firmwareType2Md5,
    fields.wifiSsid,
    fields.wifiPassword,
    fields.bleMqttHost,
    fields.bleMqttPort,
    fields.bleMqttUsername,
    fields.bleMqttPassword,
    fields.bleMqttQos,
    fields.bleMqttKeepAlive,
    fields.bleMqttTls,
    fields.bleSearchSn,
    fields.bleAuthKey,
    fields.bleTimeout,
    fields.bleAdvertiseMin,
    fields.bleAdvertiseMax,
    fields.bleBindingTargetSn,
  ].filter(Boolean);
}

async function loadServerConfiguration() {
  try {
    const response = await fetch("/api/config");
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    setPageConfigScope(data.environment || "default");
    const configuredFields = data.fields && typeof data.fields === "object" ? data.fields : {};
    persistentPageFields().forEach((field) => {
      if (Object.prototype.hasOwnProperty.call(configuredFields, field.id)) {
        field.value = String(configuredFields[field.id] ?? "");
      }
    });
    if (data.runtime && typeof data.runtime === "object") {
      state.runtimeConfig = { ...state.runtimeConfig, ...data.runtime };
    }
    setConnectionParameterSchema(data.parameterSchema);
  } catch (error) {
    console.warn("读取服务配置失败，继续使用页面内置默认值", error);
  }
}

function runtimeNumber(key, fallback) {
  const value = Number(state.runtimeConfig?.[key]);
  return Number.isFinite(value) && value > 0 ? value : fallback;
}

function protocolMqttConnection(extra = {}) {
  return { ...readMqttConnection("protocol"), ...extra };
}

async function restoreBleResources() {
  try {
    const resources = await loadBleResourceRecords();
    let restored = 0;
    resources.forEach((resource) => {
      const fileType = String(Number(resource.fileType));
      const bytes = resource.bytes instanceof Uint8Array
        ? resource.bytes
        : new Uint8Array(resource.bytes || []);
      if (!resource.name || !bytes.length) return;
      state.bleResources[fileType] = {
        name: String(resource.name),
        fileType: Number(resource.fileType),
        size: Number(resource.size || bytes.length),
        md5: String(resource.md5 || md5Bytes(bytes)),
        bytes,
        expectedVersion: String(resource.expectedVersion || ""),
      };
      updateBleResourceFileName(fileType, resource.name);
      updateBleResourceVersionHint(fileType, String(resource.expectedVersion || ""));
      restored += 1;
    });
    return restored;
  } catch (error) {
    console.warn("恢复 BLE 资源文件失败", error);
    return 0;
  }
}

let caseLoadVersion = 0;

async function loadCases(selectedBleModelId = state.bleConnectedDevice?.modelId || "") {
  const version = ++caseLoadVersion;
  const protocol = state.protocol;
  const isCurrent = () => version === caseLoadVersion && protocol === state.protocol;
  const bleModelId = selectedBleModelId;
  state.cases = [];
  state.presets = {};
  renderCases();
  updateAutomationModeUi();
  const [response, catalogDocument, draftResponse] = await Promise.all([fetch(protocol === "ble"
    ? bleModelId ? `/api/ble/presets?modelId=${encodeURIComponent(bleModelId)}` : "/api/ble/presets"
    : `/api/presets?modelId=${encodeURIComponent(deviceProfileManager.selectedMqttProfile()?.modelId || "")}`), refreshRecycleState(), fetch(`/api/generated-case-drafts?${new URLSearchParams({ modelId: protocol === "ble" ? bleModelId : deviceProfileManager.selectedMqttProfile()?.modelId || "", transport: protocol })}`)]);
  if (response.ok === false || draftResponse.ok === false) throw new Error("型号用例目录读取失败，请重试");
  const [data, drafts] = await Promise.all([response.json(), draftResponse.json()]);
  if (!isCurrent()) return false;
  const checks = new Map((drafts.reviewChecks || []).map(check => [JSON.stringify([check.modelId, check.caseId]), check]));
  state.generatedAutomationDrafts = (drafts.drafts || []).map(draft => ({...draft,
    closure: checks.get(JSON.stringify([draft.modelId, draft.caseId]))?.closure,
    crud: checks.get(JSON.stringify([draft.modelId, draft.caseId]))?.crud,
    executionReason: checks.get(JSON.stringify([draft.modelId, draft.caseId]))?.executionReason ?? '尚未取得服务端执行校验结果'}));
  state.automationProtocolCatalog = catalogDocument?.catalog;
  state.dangerousCases = drafts.dangerousCases || {};
  if (protocol === "mqtt") {
    state.mqttSourcePresets = data.presets || {};
    state.mqttSourceCases = data.cases || [];
    await loadMqttCaseCatalog();
    if (!isCurrent()) return false;
    applyMqttCaseCatalog();
    return true;
  }
  state.bleSourcePresets = data.presets || {};
  state.bleSourceCases = data.cases || [];
  await loadBleCaseCatalog();
  if (!isCurrent()) return false;
  applyBleCaseCatalog();
  state.bleFirmwareProfiles = data.firmwareProfiles || {};
  updateBleUpgradeUi();
  return true;
}

function applyBleCaseCatalog() {
  const catalog = readBleCaseCatalog();
  const modelId = state.bleConnectedDevice?.modelId || "";
  const customCases = catalog.cases.map(customBleCaseMetadata);
  const customPresets = Object.fromEntries(catalog.cases.map((record) => [record.id, customBlePreset(record)]));
  state.presets = { ...state.bleSourcePresets, ...customPresets };
  state.cases = [...state.bleSourceCases, ...customCases, ...generatedAutomationCases(state.generatedAutomationDrafts || [], "ble", modelId, state.automationProtocolCatalog)]
    .filter((item) => !isCaseRecycled(modelId, "ble", item.id))
    .filter((item) => !isCaseHidden(catalog.hiddenCaseIds, modelId, item.id))
    .map((item) => ({ ...item, category: caseFeatureCategory(item) || item.category, dangerous: caseDangerous(item, state.dangerousCases, modelId, state.protocol) }));
  bleCaseManager?.setSourceCases(state.bleSourceCases);
}

function openCustomMqttCaseDialog() {
  if (state.running || state.liveListenSessionId) {
    setStatus("请先停止当前任务再新增用例", "warn");
    return;
  }
  resetCustomMqttCaseForm();
  fields.mqttCustomCaseDialog.showModal();
  fields.mqttCustomCaseDialog.querySelector("[data-generated-case-draft-panel] summary")?.focus();
}

function closeCustomMqttCaseDialog() {
  fields.mqttCustomCaseDialog.close();
}

function closeCustomMqttDialogFromBackdrop(event) {
  if (event.target === fields.mqttCustomCaseDialog) closeCustomMqttCaseDialog();
}

function resetCustomMqttCaseForm() {
  fields.mqttCustomCaseForm.reset();
  delete fields.mqttCustomCaseForm.dataset.editingCaseId;
  fields.mqttCustomCaseForm.querySelector('[type="submit"]').textContent = "添加用例";
  fields.mqttCustomCaseDialog.querySelector(".case-management-heading").textContent = "手动新增用例";
  fields.mqttCustomCategory.value = "自定义协议";
  fields.mqttCustomExpectedCode.value = "000000";
  fields.mqttCustomProtocolSuite.checked = true;
  fields.mqttCustomDangerous.checked = false;
  fields.mqttCustomCaseType.value = "single";
  fields.mqttWorkflowSteps.innerHTML = "";
  appendCustomMqttWorkflowStep("main", { label: "主流程步骤 1" });
  appendCustomMqttWorkflowStep("main", { label: "主流程步骤 2" });
  updateCustomMqttCaseTypeUi();
}

async function editCustomMqttCase(caseId, providedRecord) {
  try { if (!providedRecord) await loadMqttCaseCatalog(); }
  catch (error) { return setStatus(`MQTT 用例目录加载失败：${error.message || error}`, "bad"); }
  const record = providedRecord || readMqttCaseCatalog().cases.find((item) => item.id === caseId);
  if (!record) { setStatus(`未找到 MQTT 手动用例：${caseId}`, "bad"); return; }
  resetCustomMqttCaseForm();
  fields.mqttCustomCaseForm.dataset.editingCaseId = caseId;
  fields.mqttCustomCaseForm.querySelector('[type="submit"]').textContent = "保存修改";
  fields.mqttCustomCaseDialog.querySelector(".case-management-heading").textContent = "编辑手动用例";
  fields.mqttCustomTitle.value = record.title || "";
  fields.mqttCustomModelId.value = record.modelId || "";
  fields.mqttCustomCategory.value = record.category || "自定义协议";
  fields.mqttCustomDangerous.checked = Boolean(record.dangerous);
  fields.mqttCustomAllowInvalid.checked = Boolean(record.allowInvalid);
  fields.mqttCustomCaseType.value = record.caseType === "workflow" ? "workflow" : "single";
  if (record.caseType === "workflow") {
    fields.mqttWorkflowSteps.replaceChildren();
    (record.workflowSteps || []).forEach((step) => appendCustomMqttWorkflowStep(step.phase || "main", step));
  } else {
    fields.mqttCustomCmd.value = record.cmd || "";
    fields.mqttCustomExpectedCode.value = record.expectedCode || "000000";
    fields.mqttCustomData.value = record.data == null ? "" : JSON.stringify(record.data, null, 2);
    fields.mqttCustomExpectedData.value = record.customExpectedDataConfigured
      ? JSON.stringify(record.customExpectedData, null, 2) : "";
    fields.mqttParameterGroupJson.value = "";
  }
  updateCustomMqttCaseTypeUi();
  fields.mqttCustomCaseDialog.querySelector("[data-generated-case-draft-panel]").open = false;
  fields.mqttCustomCaseDialog.showModal();
  fields.mqttCustomTitle.focus();
}

function updateCustomMqttCaseTypeUi() {
  const workflow = fields.mqttCustomCaseType.value === "workflow";
  fields.mqttSingleCaseFields.classList.toggle("hidden", workflow);
  fields.mqttWorkflowCaseFields.classList.toggle("hidden", !workflow);
}

function appendCustomMqttWorkflowStep(phase, initial = {}) {
  const card = document.createElement("article");
  card.className = "workflow-step";
  card.dataset.stepId = initial.id || `step-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
  card.innerHTML = `
    <div class="workflow-step-head">
      <strong>${phase === "cleanup" ? "清理步骤" : "主流程步骤"}</strong>
      <div>
        <button type="button" data-workflow-move="up" title="上移">↑</button>
        <button type="button" data-workflow-move="down" title="下移">↓</button>
        <button type="button" data-workflow-remove class="danger">删除</button>
      </div>
    </div>
    <div class="workflow-step-grid">
      <label>步骤名称<input class="workflow-step-label" maxlength="80" autocomplete="off" /></label>
      <label>阶段
        <select class="workflow-step-phase">
          <option value="main">主流程</option>
          <option value="cleanup">清理</option>
        </select>
      </label>
      <label>CMD<input class="workflow-step-cmd" maxlength="64" autocomplete="off" /></label>
      <label>预期 code<input class="workflow-step-expected-code" maxlength="6" autocomplete="off" /></label>
      <label class="json-field">发送 data（JSON；留空表示不发送 data）<textarea class="workflow-step-data" rows="4"></textarea></label>
      <label class="json-field">预期回复 data 子集（JSON；可不填）<textarea class="workflow-step-expected-data" rows="4"></textarea></label>
    </div>
  `;
  card.querySelector(".workflow-step-label").value = initial.label || "";
  card.querySelector(".workflow-step-phase").value = phase;
  card.querySelector(".workflow-step-cmd").value = initial.cmd || "";
  card.querySelector(".workflow-step-expected-code").value = initial.expectedCode || "000000";
  card.querySelector(".workflow-step-data").value = initial.data === undefined || initial.data === null
    ? ""
    : JSON.stringify(initial.data, null, 2);
  card.querySelector(".workflow-step-expected-data").value = initial.customExpectedDataConfigured
    ? JSON.stringify(initial.customExpectedData, null, 2)
    : "";
  card.querySelector("[data-workflow-remove]").addEventListener("click", () => card.remove());
  card.querySelector('[data-workflow-move="up"]').addEventListener("click", () => {
    const previous = card.previousElementSibling;
    if (previous) fields.mqttWorkflowSteps.insertBefore(card, previous);
  });
  card.querySelector('[data-workflow-move="down"]').addEventListener("click", () => {
    const next = card.nextElementSibling;
    if (next) fields.mqttWorkflowSteps.insertBefore(next, card);
  });
  card.querySelector(".workflow-step-phase").addEventListener("change", updateWorkflowStepHeading);
  fields.mqttWorkflowSteps.appendChild(card);
  updateWorkflowStepHeading({ target: card.querySelector(".workflow-step-phase") });
}

function updateWorkflowStepHeading(event) {
  const card = event.target.closest(".workflow-step");
  card.querySelector(".workflow-step-head strong").textContent = event.target.value === "cleanup" ? "清理步骤" : "主流程步骤";
}

function readCustomMqttWorkflowSteps() {
  return [...fields.mqttWorkflowSteps.querySelectorAll(".workflow-step")].map((card, index) => {
    const label = card.querySelector(".workflow-step-label").value.trim() || `步骤 ${index + 1}`;
    const phase = card.querySelector(".workflow-step-phase").value;
    const cmd = card.querySelector(".workflow-step-cmd").value.trim();
    const expectedCode = card.querySelector(".workflow-step-expected-code").value.trim();
    if (!cmd || cmd.length > 64) throw new Error(`${label}：CMD 必须是 1~64 位非空字符串`);
    if (!/^\d{6}$/.test(expectedCode)) throw new Error(`${label}：预期 code 必须是 6 位数字字符串`);
    const data = parseCustomMqttJson(card.querySelector(".workflow-step-data").value, `${label}的发送 data`);
    const expectedData = parseCustomMqttJson(card.querySelector(".workflow-step-expected-data").value, `${label}的预期回复 data`);
    return {
      id: card.dataset.stepId,
      label,
      phase,
      cmd,
      data: data.value,
      expectedCode,
      customExpectedDataConfigured: expectedData.configured,
      customExpectedData: expectedData.value,
    };
  });
}

function applyMqttCaseCatalog() {
  const catalog = readMqttCaseCatalog();
  const modelId = deviceProfileManager.selectedMqttProfile()?.modelId || "";
  const customCases = catalog.cases.map(customMqttCaseMetadata);
  const customPresets = Object.fromEntries(catalog.cases.map((record) => [record.id, customMqttPreset(record)]));
  state.presets = { ...state.mqttSourcePresets, ...customPresets };
  state.cases = [...state.mqttSourceCases, ...customCases, ...generatedAutomationCases(state.generatedAutomationDrafts || [], "mqtt", modelId, state.automationProtocolCatalog)]
    .filter((item) => !isCaseRecycled(modelId, "mqtt", item.id))
    .filter((item) => !isCaseHidden(catalog.hiddenCaseIds, modelId, item.id))
    .map((item) => ({ ...item, category: caseFeatureCategory(item) || item.category, dangerous: caseDangerous(item, state.dangerousCases, modelId, state.protocol) }));
  for (const item of state.cases.filter(row => row.generated)) state.presets[item.id] = { data: item.request?.data, allowInvalid: item.allowInvalid };
  renderMqttCaseManager();
}

function renderMqttCaseManager() {
  if (!fields.mqttDeleteCaseSelect || !fields.mqttRestoreCaseSelect) return;
  const catalog = readMqttCaseCatalog();
  const modelId = fields.mqttCustomModelId.value || deviceProfileManager.selectedMqttProfile()?.modelId || "";
  const allCases = [
    ...state.mqttSourceCases,
    ...catalog.cases.filter((item) => item.modelId === modelId).map(customMqttCaseMetadata),
  ].map((item) => ({ ...item }));
  fillMqttCaseManagerSelect(
    fields.mqttDeleteCaseSelect,
    allCases.filter((item) => !isCaseHidden(catalog.hiddenCaseIds, modelId, item.id)),
    "没有可删除的用例",
  );
  fillMqttCaseManagerSelect(
    fields.mqttRestoreCaseSelect,
    allCases.filter((item) => isCaseHidden(catalog.hiddenCaseIds, modelId, item.id)),
    "没有已删除的用例",
  );
  fields.mqttDeleteCase.disabled = !fields.mqttDeleteCaseSelect.value;
  fields.mqttRestoreCase.disabled = !fields.mqttRestoreCaseSelect.value;
}

function fillMqttCaseManagerSelect(select, cases, emptyLabel) {
  const previous = select.value;
  select.innerHTML = "";
  if (!cases.length) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = emptyLabel;
    select.appendChild(option);
    return;
  }
  [...cases]
    .sort((left, right) => `${left.category}${left.title}`.localeCompare(`${right.category}${right.title}`, "zh-CN"))
    .forEach((item) => {
      const option = document.createElement("option");
      option.value = item.id;
      option.textContent = `${item.category}｜${item.title}${item.custom ? "（自定义）" : ""}`;
      select.appendChild(option);
    });
  if ([...select.options].some((option) => option.value === previous)) select.value = previous;
}

async function addCustomMqttCase(event) {
  event.preventDefault();
  if (state.running || state.liveListenSessionId) {
    setStatus("请先停止当前任务再新增用例", "warn");
    return;
  }
  try {
    const title = fields.mqttCustomTitle.value.trim();
    const category = fields.mqttCustomCategory.value.trim() || "自定义协议";
    if (!title) throw new Error("请填写用例名称");
    if (!fields.mqttCustomModelId.value) throw new Error("请先选择用例所属型号");
    const suites = ["protocol"];
    if (!suites.length) throw new Error("请至少选择一套 MQTT 自动化方案");
    const caseType = fields.mqttCustomCaseType.value === "workflow" ? "workflow" : "single";
    await loadMqttCaseCatalog();
    const catalog = readMqttCaseCatalog();
    const editingId = fields.mqttCustomCaseForm.dataset.editingCaseId;
    const original = editingId ? catalog.cases.find((item) => item.id === editingId) : null;
    if (editingId && !original) throw new Error("正在编辑的 MQTT 用例已不存在，请重新打开后再试");
    let commandFields;
    let caseRecords;
    let catalogSaved = false;
    if (caseType === "workflow") {
      const workflowSteps = readCustomMqttWorkflowSteps();
      if (workflowSteps.filter((step) => step.phase === "main").length < 2) {
        throw new Error("逻辑闭环至少需要两个主流程步骤");
      }
      commandFields = {
        workflowSteps,
        dangerous: workflowSteps.some((step) => customMqttCommandIsDangerous(step.cmd, step.data)),
      };
    } else {
      const cmd = fields.mqttCustomCmd.value.trim();
      if (!cmd || cmd.length > 64) throw new Error("CMD 必须是 1~64 位非空字符串");
      caseRecords = editingId ? null : await saveParameterGroup({
        text: fields.mqttParameterGroupJson.value,
        transport: "mqtt",
        existingCases: catalog.cases,
        runOrder: 90000 + catalog.cases.length,
        baseCase: {
          title,
          category,
          modelId: fields.mqttCustomModelId.value,
          cmd,
          dangerous: fields.mqttCustomDangerous.checked,
          allowInvalid: fields.mqttCustomAllowInvalid.checked,
          suites,
        },
        decorateCase: (record) => ({
          ...record,
          dangerous: record.dangerous || customMqttCommandIsDangerous(cmd, record.data),
        }),
        save: (cases) => saveMqttCaseCatalog({ ...catalog, cases }),
      });
      if (caseRecords) {
        catalogSaved = true;
      } else {
        const expectedCode = fields.mqttCustomExpectedCode.value.trim();
        if (!/^\d{6}$/.test(expectedCode)) throw new Error("预期 code 必须是 6 位数字字符串");
        const data = parseCustomMqttJson(fields.mqttCustomData.value, "发送 data");
        const expectedData = parseCustomMqttJson(fields.mqttCustomExpectedData.value, "预期回复 data");
        commandFields = {
          cmd,
          data: data.value,
          expectedCode,
          customExpectedDataConfigured: expectedData.configured,
          customExpectedData: expectedData.value,
          dangerous: customMqttCommandIsDangerous(cmd, data.value),
        };
      }
    }
    caseRecords ||= [{
      ...(original || {}),
      id: original?.id || `custom.mqtt.${Date.now().toString(36)}.${Math.random().toString(36).slice(2, 8)}`,
      title,
      category,
      modelId: fields.mqttCustomModelId.value,
      caseType,
      ...commandFields,
      dangerous: fields.mqttCustomDangerous.checked || commandFields.dangerous,
      allowInvalid: fields.mqttCustomAllowInvalid.checked,
      suites,
      runOrder: original?.runOrder ?? 90000 + catalog.cases.length,
    }];
    if (!catalogSaved) {
      if (original) catalog.cases = catalog.cases.map((item) => item.id === editingId ? caseRecords[0] : item);
      else catalog.cases.push(...caseRecords);
      await saveMqttCaseCatalog(catalog);
    }
    applyMqttCaseCatalog();
    renderCases();
    updateAutomationModeUi();
    closeCustomMqttCaseDialog();
    setStatus(editingId ? `已更新自定义 MQTT 用例：${caseRecords[0].title}` : caseRecords.length > 1
      ? `已添加 MQTT 参数组：${caseRecords.length} 条独立用例`
      : `已添加自定义 MQTT ${caseType === "workflow" ? "逻辑闭环" : "用例"}：${caseRecords[0].title}`, "ok");
  } catch (error) {
    setStatus(error?.message || String(error), "bad");
  }
}

async function deleteSelectedMqttCase() {
  if (state.running || state.liveListenSessionId) {
    setStatus("请先停止当前任务再删除用例", "warn");
    return;
  }
  const caseId = fields.mqttDeleteCaseSelect.value;
  if (!caseId) return;
  const catalog = readMqttCaseCatalog();
  const customCase = catalog.cases.find((item) => item.id === caseId);
  const modelId = fields.mqttCustomModelId.value || deviceProfileManager.selectedMqttProfile()?.modelId || "";
  try {
    if (!await recycleItem({ kind: "case", modelId, transport: "mqtt", itemId: caseId, label: customCase?.title || caseId })) return;
    await refreshRecycleState();
  } catch (error) {
    setStatus(error?.message || String(error), "bad");
    await loadMqttCaseCatalog();
    applyMqttCaseCatalog();
    return;
  }
  applyMqttCaseCatalog();
  renderCases();
  updateAutomationModeUi();
  setStatus(
    "用例已移入回收站，可在用例管理中恢复",
    "ok",
  );
}

async function restoreSelectedMqttCase() {
  if (state.running || state.liveListenSessionId) {
    setStatus("请先停止当前任务再恢复用例", "warn");
    return;
  }
  const caseId = fields.mqttRestoreCaseSelect.value;
  if (!caseId) return;
  const catalog = readMqttCaseCatalog();
  const modelId = fields.mqttCustomModelId.value || deviceProfileManager.selectedMqttProfile()?.modelId || "";
  catalog.hiddenCaseIds = catalog.hiddenCaseIds.filter((id) => id !== caseId && id !== hiddenCaseKey(modelId, caseId));
  try {
    await saveMqttCaseCatalog(catalog);
  } catch (error) {
    setStatus(error?.message || String(error), "bad");
    await loadMqttCaseCatalog();
    applyMqttCaseCatalog();
    return;
  }
  applyMqttCaseCatalog();
  renderCases();
  updateAutomationModeUi();
  setStatus("用例已恢复到测试列表", "ok");
}

async function switchProtocol(protocol) {
  if ((state.running || state.liveListenSessionId) && protocol !== state.protocol) {
    setStatus("请先停止当前任务再切换协议", "warn");
    return;
  }
  if (protocol === state.protocol) return;
  state.protocolResults[state.protocol] = {
    records: state.records,
    plannedTotal: state.plannedTotal,
    selectedRecordId: state.selectedRecordId,
    reportSuite: state.reportSuite,
    executionLog: state.executionLog,
  };
  state.protocol = protocol;
  fields.testImagePanel.hidden = protocol !== 'mqtt';
  fields.mqttTestResources.classList.toggle('hidden', protocol !== 'mqtt');
  const savedResults = state.protocolResults[protocol];
  state.records = savedResults?.records || [];
  state.plannedTotal = savedResults?.plannedTotal || 0;
  state.selectedRecordId = savedResults?.selectedRecordId || "";
  state.reportSuite = savedResults?.reportSuite || "";
  state.executionLog = savedResults?.executionLog || [];
  state.presets = {};
  state.cases = [];
  fields.mqttTab.classList.toggle("active", protocol === "mqtt");
  fields.bleTab.classList.toggle("active", protocol === "ble");
  fields.mqttConfig.classList.toggle("hidden", protocol !== "mqtt");
  fields.mqttUpgradePanel.classList.toggle("hidden", protocol !== "mqtt");
  fields.bleConfig.classList.toggle("hidden", protocol !== "ble");
  fields.bleResourcePanel.classList.toggle("hidden", protocol !== "ble");
  fields.reportPanel.classList.toggle("hidden", false);
  fields.startLiveListen.classList.toggle("hidden", false);
  fields.stopLiveListen.classList.toggle("hidden", false);
  if (!await loadCases()) return;
  updateAutomationModeUi();
  renderCases();
  renderSummary();
  renderDetail(state.records.find((record) => record.id === state.selectedRecordId) || null);
  renderExecutionLog();
  setStatus(`已切换到${suiteLabel()}`, "ok");
  updateBleConnectionUi();
}

function activeSuite() {
  return "protocol";
}

function switchAutomationSuite(suite) {
  if (state.running || state.liveListenSessionId) {
    setStatus(`请先停止当前任务再切换 ${state.protocol.toUpperCase()} 测试方案`, "warn");
    return;
  }
  if (!["protocol"].includes(suite) || activeSuite() === suite) return;
  if (state.protocol === "ble") {
    state.bleSuite = suite;
  } else {
    state.mqttSuite = suite;
  }
  resetExecutionLog();
  updateAutomationModeUi();
  renderCases();
  setStatus(`已切换到${suiteLabel(state.protocol, suite)}`, "ok");
}

function suiteLabel(protocol = state.protocol) {
  return `${protocol.toUpperCase()} 协议自动化`;
}

function updateAutomationModeUi() {
  const mqttMode = state.protocol === "mqtt";
  const suite = activeSuite();
  fields.automationSuiteSwitch.classList.remove("hidden");
  fields.protocolSuite.textContent = `${state.protocol.toUpperCase()} 纯协议自动化`;
  fields.protocolSuite.classList.toggle("active", suite === "protocol");
  fields.mqttOpenCustomCaseDialog.classList.toggle("hidden", !mqttMode);
  fields.bleOpenCustomCaseDialog.classList.toggle("hidden", mqttMode);
  fields.mqttOpenCustomCaseDialog.disabled = fields.bleOpenCustomCaseDialog.disabled = state.running || Boolean(state.liveListenSessionId);
  const label = suiteLabel();
  const visibleCases = state.cases.filter(
    (item) => !isMonitorCase(item)
      && caseSupportsActiveSuite(item)
      && deviceProfileManager.evaluateCase(item).status !== "not-supported",
  );
  const executableCount = visibleCases.filter((item) => deviceProfileManager.evaluateCase(item).sendAllowed).length;
  if (!document.getElementById("protocolWorkspace").classList.contains("hidden")) fields.pageTitle.textContent = label;
  fields.commandPanelTitle.textContent = label;
  fields.commandPanelDescription.textContent = `共 ${visibleCases.length} 项，当前型号可执行 ${executableCount} 项，全部为纯协议测试。`;
  fields.suiteDescription.textContent = fields.commandPanelDescription.textContent;
  fields.runSelected.textContent = "执行选中协议测试";
}

function syncSharedBleConnection(event) {
  const detail = event.detail || {};
  const previousModelId = state.bleConnectedDevice?.modelId || "";
  const nextModelId = detail.connected
    ? detail.matchedDevice?.modelId || detail.profile?.modelId || ""
    : "";
  if (state.protocol === "ble" && previousModelId !== nextModelId) {
    state.caseSelection = { mode: "default", ids: [], protocol: "ble", modelId: nextModelId };
  }
  state.bleSessionId = detail.connected ? String(detail.sessionId || "") : "";
  window.sharedBleSessionId = state.bleSessionId;
  state.bleConnectedDevice = detail.connected ? {
    ...(detail.matchedDevice || {}),
    address: detail.address || detail.matchedDevice?.address || "",
    modelId: detail.matchedDevice?.modelId || detail.profile?.modelId || "",
    deviceType: detail.matchedDevice?.deviceType || detail.profile?.modelId || "",
  } : null;
  if (state.bleConnectedDevice?.address) {
    upsertBleDevice(state.bleConnectedDevice);
    fields.bleDeviceSelect.value = state.bleConnectedDevice.address;
  }
  if (detail.connected && detail.profile) deviceProfileManager.setConnectedBleProfile(detail.profile);
  else deviceProfileManager.clearConnectedBleProfile();
  if (state.protocol === "ble") void loadCases().then((loaded) => {
    if (loaded) { renderCases(); updateAutomationModeUi(); }
  }).catch((error) => setStatus(`BLE 型号用例加载失败：${error.message || error}`, "bad"));
  renderCases();
  updateAutomationModeUi();
  updateBleConnectionUi();
  updateBleUpgradeUi();
}

function updateBleConnectionUi() {
  const connected = Boolean(state.bleSessionId);
  fields.bleScan.disabled = connected || state.running;
  fields.bleConnect.disabled = connected || state.running;
  fields.bleDisconnect.disabled = !connected || state.running;
  if (state.protocol === "ble") {
    fields.runSelected.disabled = !connected || state.running;
  }
  if (connected) {
    const device = connectedBleDevice();
    setBleConnectionStatus(`已连接：${device ? formatBleDeviceLabel(device) : "已认证设备"}`, "ok");
  } else if (!fields.bleConnectionStatus.textContent || fields.bleConnectionStatus.classList.contains("ok")) {
    setBleConnectionStatus("未连接", "");
  }
  deviceProfileManager.updateExecutionUi();
}

function setBleConnectionStatus(text, kind = "") {
  fields.bleConnectionStatus.textContent = text;
  fields.bleConnectionStatus.title = text;
  fields.bleConnectionStatus.className = `ble-connection-status ${kind}`.trim();
}

function buildBleConfig(extra = {}) {
  const device = connectedBleDevice();
  return {
    address: fields.bleDeviceSelect.value || "",
    deviceType: device?.deviceType || "",
    authKey: fields.bleAuthKey.value.trim(),
    headerMode: "none",
    timeout: Number(fields.bleTimeout.value || 8),
    scanTimeout: runtimeNumber("bleScanTimeout", 8),
    writeWithResponse: true,
    ...extra,
  };
}

function renderBleDevices() {
  fields.bleDeviceSelect.innerHTML = "";
  if (!state.bleDevices.length) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "未扫描";
    fields.bleDeviceSelect.appendChild(option);
    return;
  }
  state.bleDevices.forEach((device, index) => {
    const option = document.createElement("option");
    option.value = device.address || "";
    option.textContent = formatBleDeviceLabel(device);
    if (index === 0) option.selected = true;
    fields.bleDeviceSelect.appendChild(option);
  });
}

function upsertBleDevice(device) {
  if (!device?.address) return;
  const index = state.bleDevices.findIndex((item) => item.address === device.address);
  if (index >= 0) {
    state.bleDevices[index] = device;
  } else {
    state.bleDevices.unshift(device);
  }
  renderBleDevices();
}

function formatBleDeviceLabel(device) {
  const parts = [
    device.deviceType || "SmartLock",
    device.sn || device.name || "",
    device.address || "",
    Number.isFinite(device.rssi) ? `${device.rssi}dBm` : "",
  ].filter(Boolean);
  return parts.join(" · ");
}

function deviceLabelByAddress(address) {
  const device = state.bleDevices.find((item) => item.address === address);
  return device ? formatBleDeviceLabel(device) : "";
}

function connectedBleDevice() {
  if (state.bleSessionId) return state.bleConnectedDevice || null;
  const address = fields.bleDeviceSelect.value || "";
  return state.bleDevices.find((item) => item.address === address) || null;
}

function bleFirmwareLabels() {
  return resolveBleFirmwareProfile(
    connectedBleDevice()?.deviceType || "",
    state.bleFirmwareProfiles,
  );
}

function updateBleUpgradeUi() {
  const labels = bleFirmwareLabels();
  const type0Label = fields.bleResourceType0FileField?.querySelector("[data-ble-resource-label]");
  const type1Label = fields.bleResourceType1FileField?.querySelector("[data-ble-resource-label]");
  const type2Label = fields.bleResourceType2FileField?.querySelector("[data-ble-resource-label]");
  if (type0Label) {
    type0Label.textContent = `0x00 ${labels.type0}`;
  }
  if (type1Label) {
    type1Label.textContent = `0x01 ${labels.type1}`;
  }
  if (type2Label) {
    type2Label.textContent = `0x02 ${labels.type2}`;
  }
  const type0Case = state.cases.find((item) => item.id === "resource.type0.full");
  const type1Case = state.cases.find((item) => item.id === "resource.type1.full");
  const type2Case = state.cases.find((item) => item.id === "resource.type2.full");
  fields.bleResourceType2FileField?.classList.toggle(
    "hidden",
    !type2Case || !deviceProfileManager.evaluateCase(type2Case).sendAllowed,
  );
  fields.bleResourceType1FileField?.classList.toggle(
    "hidden", !type1Case || !deviceProfileManager.evaluateCase(type1Case).sendAllowed,
  );
  if (type0Case) type0Case.title = `升级${labels.type0}`;
  if (type1Case) type1Case.title = `升级${labels.type1}`;
  if (type2Case) type2Case.title = `升级${labels.type2}`;
  if (state.protocol === "ble") renderCases();
}

async function loadBleResourceFile(input) {
  const fileType = String(input.dataset.bleResourceFile || "");
  const file = input.files?.[0];
  if (!file) return;
  const buffer = await file.arrayBuffer();
  const bytes = new Uint8Array(buffer);
  const firmwareFile = [0, 1, 2].includes(Number(fileType));
  const expectedVersion = firmwareFile ? firmwareVersionFromFilename(file.name) : "";
  const previousResource = state.bleResources[fileType];
  state.bleResources[fileType] = {
    name: file.name,
    fileType: Number(fileType),
    size: file.size,
    md5: md5Bytes(bytes),
    bytes,
    expectedVersion,
  };
  try {
    await saveBleResourceRecord(state.bleResources[fileType]);
  } catch (error) {
    if (window.SMARTLOCK_CLOUD) {
      if (previousResource) state.bleResources[fileType] = previousResource;
      else delete state.bleResources[fileType];
      input.value = "";
      setStatus(`云端资源保存失败：${error?.message || error}`, "bad");
      return;
    }
    setStatus(`资源已载入，但刷新持久化失败：${error?.message || error}`, "warn");
  }
  updateBleResourceFileName(fileType, file.name);
  updateBleResourceVersionHint(fileType, expectedVersion);
  const resourceLabel = `资源 0x${Number(fileType).toString(16).padStart(2, "0").toUpperCase()}`;
  if (firmwareFile && !expectedVersion) {
    setStatus(`${resourceLabel} 已选择，但未从文件名识别到版本号：${file.name}`, "bad");
    return;
  }
  setStatus(
    `${resourceLabel} 已选择：${file.name}，${file.size} 字节${expectedVersion ? `，识别版本 ${expectedVersion}` : ""}`,
    "ok",
  );
}

function updateBleResourceFileName(fileType, fileName) {
  const name = document.querySelector(`[data-ble-resource-file-name="${String(fileType)}"]`);
  if (!name) return;
  name.textContent = fileName || "未选择任何文件";
  name.title = fileName || "";
}

function updateBleResourceVersionHint(fileType, expectedVersion) {
  const hint = document.querySelector(`[data-ble-resource-version="${String(fileType)}"]`);
  if (!hint) return;
  const selected = expectedVersion !== null;
  hint.textContent = expectedVersion
    ? `已识别版本：${expectedVersion}`
    : selected ? "文件名中未识别到版本号" : "选择固件后自动识别版本";
  hint.classList.toggle("detected", Boolean(expectedVersion));
  hint.classList.toggle("invalid", selected && !expectedVersion);
}

function buildBleResourcePayload(caseId) {
  const preset = state.presets[caseId] || {};
  const fileType = bleResourceFileType(caseId, preset);
  const file = state.bleResources[String(fileType)];
  const payload = {
    fileType,
    chunkSize: 128,
    reconnectTimeout: 90,
    communicationRecoveryDelay: 5,
    name: file?.name || "",
    expectedVersion: file?.expectedVersion || "",
  };
  if (!file) return payload;
  return {
    ...payload,
    name: file.name,
    size: file.size,
    md5: file.md5,
    fileHex: bytesToHex(file.bytes),
  };
}

function bytesToHex(bytes) {
  return [...bytes].map((value) => value.toString(16).padStart(2, "0")).join("").toUpperCase();
}

function renderCases() {
  if (fields.eventReplyOption) fields.eventReplyOption.hidden = state.protocol !== 'mqtt' || !state.cases.some(item => item.direction === 'event' && item.generated);
  const commandCases = state.cases.filter(
    (item) => !isMonitorCase(item)
      && caseSupportsActiveSuite(item)
      // Unsupported means the operation has no implementation for this
      // model/protocol; keep unknown and blocked entries visible for diagnosis.
      && deviceProfileManager.evaluateCase(item).status !== "not-supported",
  );
  renderCommandCaseGroups(fields.caseList, commandCases);
  updateBleAdvertiseUi();
  renderCaseGroups(
    fields.reportCaseList,
    state.cases.filter((item) => isMonitorCase(item)
      && deviceProfileManager.evaluateCase(item).status !== "not-supported"),
    "report",
  );
}

function caseSupportsActiveSuite(item) {
  const suites = Array.isArray(item?.suites) && item.suites.length
    ? item.suites
    : ["protocol"];
  return suites.includes(activeSuite());
}

function renderCommandCaseGroups(container, cases) {
  container.innerHTML = "";
  const terminalIds = state.protocol === 'mqtt' ? MQTT_TERMINAL_CASE_ORDER : [];
  const ordered = automationCaseOrder(cases, terminalIds);
  appendCasePartition(container, "正常测试", ordered.filter(item => !item.allowInvalid && !terminalIds.includes(item.id)), "normal");
  appendCasePartition(container, "异常测试", ordered.filter(item => item.allowInvalid && !terminalIds.includes(item.id)), "abnormal");
  appendCasePartition(container, "重启 / 重置（最后执行）", ordered.filter(item => terminalIds.includes(item.id)), "terminal");
  bindCaseGroupActions(container);
}

function appendCasePartition(container, title, cases, variant) {
  if (!cases.length) return;
  const partition = document.createElement("section");
  partition.className = `case-partition ${variant}`;
  partition.innerHTML = `
    <div class="case-partition-head">
      <h3>${escapeHtml(title)}</h3>
      <span>${cases.length} 项</span>
    </div>
  `;
  appendCaseGroups(partition, cases, "case", variant);
  container.appendChild(partition);
}

function renderCaseGroups(container, cases, kind) {
  container.innerHTML = "";
  appendCaseGroups(container, [...cases].sort(compareCases), kind, "all");
  bindCaseGroupActions(container);
}

function appendCaseGroups(container, cases, kind, variant) {
  const groups = new Map();
  cases.forEach((item) => {
    if (!groups.has(item.category)) groups.set(item.category, []);
    groups.get(item.category).push(item);
  });

  for (const [category, items] of groups.entries()) {
    const section = document.createElement("section");
    section.className = "case-group";
    section.innerHTML = `
      <div class="case-group-head">
        <h3>${escapeHtml(category)}</h3>
        <div>
          <button type="button" data-select-category="${escapeHtml(category)}" data-case-kind="${kind}" data-case-variant="${variant}">选择本类</button>
          <button type="button" data-clear-category="${escapeHtml(category)}" data-case-kind="${kind}" data-case-variant="${variant}">清空本类</button>
        </div>
      </div>
    `;
    items.forEach((item) => {
      const eligibility = kind === "case" || item.generated ? deviceProfileManager.evaluateCase(item) : { status: "allowed", sendAllowed: true, reasons: [] };
      const row = document.createElement("label");
      row.className = `case-row ${item.dangerous ? "danger" : ""} ${eligibility.sendAllowed ? "" : "disabled"}`.trim();
      const dependencyText = dependencyLabel(item);
      const tags = [
        item.generated ? `<em class="${item.review?.status === 'confirmed' ? 'custom-tag' : 'workflow-tag'}">${item.review?.status === 'confirmed' ? '已审核' : '待审核'}</em>` : item.custom ? '<em class="custom-tag">自定义</em>' : "",
        item.caseType === "workflow" ? '<em class="workflow-tag">闭环</em>' : "",
        item.generated && item.review?.status === 'confirmed' && !item.crud && item.closure?.kind === 'manual' ? '<em class="workflow-tag">需人工验证</em>' : '',
        eligibility.status === "not-supported" ? '<em class="danger-tag">型号不支持</em>' : "",
        !eligibility.sendAllowed && (!item.generated || item.review?.status === 'confirmed') && eligibility.status !== 'not-supported' ? '<em class="danger-tag">需完善</em>' : '',
        item.dangerous ? '<em class="danger-tag">危险</em>' : "",
      ].filter(Boolean).join("");
      const eligibilityText = eligibility.sendAllowed ? "" : ` · ${eligibility.reasons.join("；")}`;
      row.innerHTML = `
        <input type="checkbox" ${caseIdAttribute(kind)}="${escapeHtml(item.id)}" ${kind === "case" && caseShouldBeSelected(item, eligibility.sendAllowed) ? "checked" : ""} ${eligibility.sendAllowed ? "" : "disabled"} />
        <span>
          <strong>${escapeHtml(item.title)}</strong>
          <small>${escapeHtml(item.cmd)} · ${item.direction === "command" ? "平台->设备" : "设备->平台"}${dependencyText}${escapeHtml(eligibilityText)}</small>
          <span class="case-tags">${tags}</span>
        </span>
      `;
      section.appendChild(row);
    });
    container.appendChild(section);
  }
}

function bindCaseGroupActions(container) {
  container.querySelectorAll("[data-select-category]").forEach((button) => {
    button.addEventListener("click", () => setCategorySelection(button.dataset.selectCategory, button.dataset.caseKind, true, button.dataset.caseVariant));
  });
  container.querySelectorAll("[data-clear-category]").forEach((button) => {
    button.addEventListener("click", () => setCategorySelection(button.dataset.clearCategory, button.dataset.caseKind, false, button.dataset.caseVariant));
  });
}

function caseIdAttribute(kind) {
  return kind === "report" ? "data-report-case-id" : "data-case-id";
}

function dependencyLabel(item) {
  if (!item.dependencies?.length) return "";
  const titles = item.dependencies.map((id) => state.cases.find((caseItem) => caseItem.id === id)?.title || id);
  return ` · 依赖：${titles.join("、")}`;
}

function setCaseSelection(mode) {
  state.caseSelection = { mode, ids: [], protocol: state.protocol, modelId: deviceProfileManager.currentExecutionProfile()?.modelId || "" };
  document.querySelectorAll("[data-case-id]").forEach((checkbox) => {
    const item = state.cases.find((caseItem) => caseItem.id === checkbox.dataset.caseId);
    checkbox.checked = !checkbox.disabled && Boolean(item && caseSelectionMatches(mode, item));
  });
  updateBleAdvertiseUi();
}

function caseSelectionMatches(mode, item) {
  const selection = state.caseSelection || { mode: "default", ids: [] };
  if (selection.protocol && selection.protocol !== state.protocol) mode = "default";
  if (selection.modelId && selection.modelId !== deviceProfileManager.currentExecutionProfile()?.modelId) {
    mode = "default";
  }
  if (mode === "all") return true;
  if (mode === "normal") return !item.allowInvalid;
  if (mode === "abnormal") return Boolean(item.allowInvalid);
  if (mode === "safe") return Boolean(item.defaultSelected);
  if (mode === "custom") return selection.ids.includes(item.id);
  if (mode === "default") return Boolean(item.defaultSelected);
  return false;
}

function caseShouldBeSelected(item, sendAllowed) {
  return Boolean(sendAllowed && caseSelectionMatches(state.caseSelection?.mode || "default", item));
}

function setReportCaseSelection(predicate) {
  document.querySelectorAll("[data-report-case-id]").forEach((checkbox) => {
    const item = state.cases.find((caseItem) => caseItem.id === checkbox.dataset.reportCaseId);
    checkbox.checked = !checkbox.disabled && Boolean(item && predicate(item));
  });
}

function setCategorySelection(category, kind, checked, variant = "all") {
  const selector = kind === "report" ? "[data-report-case-id]" : "[data-case-id]";
  document.querySelectorAll(selector).forEach((checkbox) => {
    const id = kind === "report" ? checkbox.dataset.reportCaseId : checkbox.dataset.caseId;
    const item = state.cases.find((caseItem) => caseItem.id === id);
    const terminal = state.protocol === 'mqtt' && MQTT_TERMINAL_CASE_ORDER.includes(id);
    const matchesVariant = variant === 'all' || (variant === 'terminal' ? terminal : !terminal && (variant === 'abnormal' ? item?.allowInvalid : !item?.allowInvalid));
    if (!checkbox.disabled && item?.category === category && matchesVariant) {
      checkbox.checked = checked;
    }
  });
  if (kind === "case") {
    state.caseSelection = { mode: "custom", ids: selectedCaseIds(), protocol: state.protocol, modelId: deviceProfileManager.currentExecutionProfile()?.modelId || "" };
  }
  updateBleAdvertiseUi();
}

function updateBleAdvertiseUi() {
  fields.bleAdvertisePanel?.classList.toggle(
    "hidden",
    state.protocol !== "ble" || !selectedCaseIds().includes("config.setBleAdvertise")
      || !deviceProfileManager.evaluateCase(state.cases.find(item => item.id === "config.setBleAdvertise")).sendAllowed,
  );
  fields.bleBindingPanel?.classList.toggle(
    "hidden", state.protocol !== "ble" || !selectedCaseIds().some(id => ["bind.bindApp", "bind.unbindApp"].includes(id)),
  );
  const targetSn = String(fields.bleBindingTargetSn?.value || "").trim().toUpperCase();
  if (fields.bleBindingTargetMac) {
    fields.bleBindingTargetMac.value = /^[0-9A-F]{6}$/.test(targetSn) ? `D85F77${targetSn}` : "";
  }
}

function selectedCaseIds() {
  return [...document.querySelectorAll("[data-case-id]:checked")].map((checkbox) => checkbox.dataset.caseId);
}

function selectedReportCaseIds() {
  return [...document.querySelectorAll("[data-report-case-id]:checked")].map((checkbox) => checkbox.dataset.reportCaseId);
}

async function startLiveListen() {
  if (!deviceProfileManager.requireExecutionProfile()) return;
  if (state.protocol === "ble") {
    return startBleLiveListen();
  }
  const items = selectedReportCaseIds()
    .map((id) => state.cases.find((caseItem) => caseItem.id === id))
    .filter((item) => isMonitorCase(item));
  if (!items.length) {
    setStatus("请先选择告警上报或通行上报测试项", "warn");
    return;
  }

  state.records = [];
  state.plannedTotal = items.length;
  state.selectedRecordId = "";
  state.reportSuite = `${suiteLabel()} · 设备主动上报`;
  state.liveListenItems = items;
  state.seenLiveMessages = new Set();
  resetExecutionLog("开始 MQTT 主动上报监听");
  renderSummary();
  renderDetail(null);
  setStatus("正在启动上报监听...", "warn");

  state.mqttListenStarting = true;
  fields.startLiveListen.disabled = true;
  updateMqttExecutionSelection();
  let response;
  try {
    response = await postJson("/api/listen/start", buildListenRequest(items));
  } finally {
    state.mqttListenStarting = false;
    fields.startLiveListen.disabled = state.running || Boolean(state.liveListenSessionId);
    updateMqttExecutionSelection();
  }
  if (!response.ok) {
    setStatus(response.error || "监听启动失败", "bad");
    return;
  }
  state.liveListenSessionId = response.sessionId;
  updateMqttExecutionSelection();
  fields.startLiveListen.disabled = true;
  fields.stopLiveListen.disabled = false;
  setStatus(`${response.executionLocation === 'bridge' ? '本机设备桥' : globalThis.SMARTLOCK_CLOUD ? '云服务器' : '本机服务'}监听中：${response.listenTopic}，请触发设备`, "ok");
  state.liveListenTimer = window.setInterval(pollLiveListen, 700);
  await pollLiveListen();
}

async function startBleLiveListen() {
  if (!state.bleSessionId) {
    setStatus("请先连接 BLE 设备", "warn");
    return;
  }
  const items = selectedReportCaseIds()
    .map((id) => state.cases.find((caseItem) => caseItem.id === id))
    .filter((item) => isMonitorCase(item));
  if (!items.length) {
    setStatus("请先选择 BLE 设备主动上报测试项", "warn");
    return;
  }
  state.records = [];
  state.plannedTotal = items.length;
  state.selectedRecordId = "";
  state.liveListenItems = items;
  state.seenLiveMessages = new Set();
  resetExecutionLog("开始 BLE 主动上报监听");
  renderSummary();
  renderDetail(null);
  state.liveListenSessionId = `ble:${state.bleSessionId}`;
  fields.startLiveListen.disabled = true;
  fields.stopLiveListen.disabled = false;
  setStatus("BLE Notify 监听中，请触发设备主动上报", "ok");
  state.liveListenTimer = window.setInterval(pollLiveListen, 700);
  await pollLiveListen();
}

async function pollLiveListen() {
  if (!state.liveListenSessionId) return;
  if (state.protocol === "ble") {
    const result = await postJson("/api/ble/listen/poll", { sessionId: state.bleSessionId });
    if (!result.ok) {
      setStatus(result.error || "BLE 监听已停止", "bad");
      await stopLiveListen({ silent: true });
      return;
    }
    await addLiveMonitorRecords(state.liveListenItems, result);
    return;
  }
  const result = await postJson("/api/listen/poll", { sessionId: state.liveListenSessionId });
  if (!result.ok) {
    setStatus(result.error || "监听已停止", "bad");
    await stopLiveListen({ silent: true });
    return;
  }
  await addLiveMonitorRecords(state.liveListenItems, result);
}

async function stopLiveListen(options = {}) {
  if (state.liveListenTimer) {
    window.clearInterval(state.liveListenTimer);
    state.liveListenTimer = null;
  }
  if (state.liveListenSessionId) {
    if (state.protocol !== "ble") {
      await postJson("/api/listen/stop", { sessionId: state.liveListenSessionId });
    }
  }
  state.liveListenSessionId = "";
  updateMqttExecutionSelection();
  fields.startLiveListen.disabled = false;
  fields.stopLiveListen.disabled = true;
  if (!options.silent) {
    const completed = new Set(state.records.map(record => record.caseId));
    for (const item of (state.liveListenItems || []).filter(item => item.generated && !completed.has(item.id))) {
      addMonitorRecord(item, {}, {payload:null, eventVerdict:{passed:false, resultCategory:'not-observed', message:'监听已停止，尚未观察到此上报'}});
    }
    const summary = reportSummary();
    setStatus(`监听已停止：成功 ${summary.passed}，失败 ${summary.failed}，未观察到 ${summary.skipped}`, summary.failed ? "bad" : "ok");
  }
}

async function runSelectedCases() {
  if (!deviceProfileManager.requireExecutionProfile()) return;
  if (state.protocol === "ble" && !state.bleSessionId) {
    setStatus("请先连接 BLE 设备", "warn");
    return;
  }
  let ids;
  try {
    ids = normalizeSelectedCaseIds(selectedCaseIds());
  } catch (error) {
    setStatus(error.message || "用例依赖配置错误", "bad");
    return;
  }
  if (!ids.length) {
    setStatus("请先选择测试项", "warn");
    return;
  }

  try {
    if (state.protocol === 'mqtt') {
      state.testImages = testImages.snapshot();
      for (const id of ids) materializeImagePreset(state.presets[id], state.testImages);
    }
    state.testPasswords = state.protocol === "ble" ? createBleTestPasswords() : createMqttTestPasswords(state.presets);
  } catch (error) {
    setStatus(error.message || "无法生成本轮测试密码", "bad");
    return;
  }
  state.records = [];
  state.plannedTotal = 0;
  state.selectedRecordId = "";
  state.stopRequested = false;
  state.reportSuite = suiteLabel();
  resetExecutionLog(`开始执行${state.reportSuite}：${ids.length} 条已选测试`);
  if (state.lastDependencyPlan?.autoIncluded?.length) {
    const titles = state.lastDependencyPlan.autoIncluded.map(
      (caseId) => state.cases.find((item) => item.id === caseId)?.title || caseId,
    );
    appendExecutionLog(`自动加入前置用例：${titles.join("、")}`);
  }
  appendExecutionLog('执行顺序：' + ids.map((id, index) => `${index + 1}. ${state.cases.find(item => item.id === id)?.title || id}`).join(' → '));
  renderSummary();
  renderDetail(null);
  setBusy(true);

  try {
    let completed = 0;
    const commandIds = ids.filter((id) => {
      const item = state.cases.find((caseItem) => caseItem.id === id);
      return item && !isMonitorCase(item);
    });
    await startMqttBatchSession();

    state.plannedTotal = commandIds.length;
    renderSummary();
    setStatus(`执行中：0/${commandIds.length}`, "warn");

    state.crudRunId = createClientId().replaceAll('-', '');
    const caseOutcomes = new Map();
    for (const id of commandIds) {
      if (state.stopRequested) {
        break;
      }
      const item = state.cases.find((caseItem) => caseItem.id === id);
      const eligibility = deviceProfileManager.evaluateCase(item);
      if (!eligibility.sendAllowed) {
        deviceProfileManager.addSkippedRecord(
          item,
          eligibility.reasons.join("；") || "型号能力判定未通过",
          eligibility.status,
          eligibility,
        );
        caseOutcomes.set(id, false);
        completed += 1;
        setStatus(`执行中：${completed}/${commandIds.length}`, "warn");
        continue;
      }
      const failedDependencies = failedCaseDependencies(item, caseOutcomes);
      const bindingIssue = state.protocol === "ble" ? bleBindingInputIssue(id, fields.bleBindingTargetSn?.value) : "";
      if (bindingIssue) {
        deviceProfileManager.addSkippedRecord(item, bindingIssue, "skipped");
        appendExecutionLog(`跳过${item.title}：${bindingIssue}`, "warn");
        caseOutcomes.set(id, false);
        completed += 1;
        setStatus(`执行中：${completed}/${commandIds.length}，${bindingIssue}`, "warn");
        continue;
      }
      if (failedDependencies.length) {
        const dependencyNames = failedDependencies.map(
          (caseId) => state.cases.find((caseItem) => caseItem.id === caseId)?.title || caseId,
        );
        deviceProfileManager.addSkippedRecord(item, `前置用例失败，未发送设备命令：${dependencyNames.join("、")}`, "skipped");
        caseOutcomes.set(id, false);
        completed += 1;
        setStatus(`执行中：${completed}/${commandIds.length}`, "warn");
        continue;
      }
      const firmwareCheck = validateFirmwareInputs(item);
      if (!firmwareCheck.ok) {
        deviceProfileManager.addSkippedRecord(item, firmwareCheck.message, "skipped");
        caseOutcomes.set(id, false);
        completed += 1;
        setStatus(`执行中：${completed}/${commandIds.length}`, "warn");
        continue;
      }
      if (state.stopRequested) {
        break;
      }
      try {

        const execution = await runCaseWithRecoveryRetry(id, item);
        addRecord(item, execution.request, execution.built, execution.result);
        caseOutcomes.set(id, state.records.at(-1)?.status === "成功");
        if (execution.result?.connectionRecovery?.status === "ok") {
          appendExecutionLog(
            `BLE 自动重连成功，耗时 ${execution.result.connectionRecovery.elapsedMs || 0}ms，继续执行 ${item?.title || id}`,
            "ok",
          );
        }
        if (execution.result?.stopBatch) {
          state.stopRequested = true;
          appendExecutionLog(execution.result.error || "BLE 自动重连失败，已终止剩余 BLE 用例", "bad");
        }

      } catch (error) {
        const execution = error?.execution;
        const restorations = execution?.result?.restorations || [];

        if (execution?.result) execution.result.restorations = restorations;

        if (error.name === "AbortError" || state.stopRequested) {
          const result = execution?.result || {};
          const hasExecutionEvidence = result.mainRequestExecuted !== false
            || Boolean(result.published)
            || Boolean(result.advancedSteps?.length)
            || Boolean(result.received?.length);
          if (execution?.request && hasExecutionEvidence) {
            addRecord(item, execution.request, execution.built || { ok: false }, execution.result || {});
          }
          break;
        }
        if (execution?.request) {
          addRecord(item, execution.request, execution.built || { ok: false }, execution.result || {});
        } else {
          addErrorRecord(item, error);
        }
        caseOutcomes.set(id, false);
      }
      completed += 1;
      setStatus(`执行中：${completed}/${commandIds.length}`, "warn");
      const postDelayMs = bleCaseDelayMs(item, "postDelayMs", 0);
      if (state.protocol === "ble" && postDelayMs > 120 && !state.stopRequested) {
        setStatus(`等待设备动作完成：${Math.round(postDelayMs / 1000)} 秒`, "warn");
      }
      await sleep(Math.max(120, postDelayMs));
    }
    const summary = reportSummary();
    if (state.stopRequested) {
      setStatus(`已终止：已显示 ${summary.completed} 条，成功 ${summary.passed}，失败 ${summary.failed}，跳过 ${summary.skipped}，不支持 ${summary.notSupported}，阻止 ${summary.blocked}，待人工验证 ${summary.manualVerification || 0}`, "warn");
    } else {
      setStatus(`完成：成功 ${summary.passed}，失败 ${summary.failed}，跳过 ${summary.skipped}，不支持 ${summary.notSupported}，阻止 ${summary.blocked}，待人工验证 ${summary.manualVerification || 0}`, summary.failed ? "bad" : summary.skipped + summary.notSupported + summary.blocked + summary.manualVerification ? "warn" : "ok");
    }
  } catch (error) {
    if (error.name === "AbortError" || state.stopRequested) {
      state.plannedTotal = state.records.length;
      const summary = reportSummary();
      setStatus(`已终止：已显示 ${summary.completed} 条，成功 ${summary.passed}，失败 ${summary.failed}，跳过 ${summary.skipped}，不支持 ${summary.notSupported}，阻止 ${summary.blocked}，待人工验证 ${summary.manualVerification || 0}`, "warn");
    } else {
      setStatus(error.message || String(error), "bad");
    }
  } finally {
    await stopMqttBatchSession();
    state.currentController = null;
    state.crudRunId = '';
    setBusy(false);
  }
}

async function startMqttBatchSession() {
  if (state.protocol !== "mqtt") return;
  setStatus("正在建立批次级 MQTT 命令会话并确认订阅...", "warn");
  const result = await postJson("/api/mqtt/session/start", {
    modelId: deviceProfileManager.selectedMqttProfile()?.modelId || "",
    broker: protocolMqttConnection({
      keepalive: runtimeNumber("mqttKeepalive", 30),
    }),
    timeout: runtimeNumber("mqttSessionReadyTimeout", 10),
  });
  if (!result.ok || result.status !== "ready" || !result.sessionId) {
    throw new Error(result.error || "批次级 MQTT 命令会话启动失败");
  }
  state.mqttSessionId = result.sessionId;
  appendExecutionLog(
    `${result.executionLocation === 'bridge' ? '本机设备桥' : globalThis.SMARTLOCK_CLOUD ? '云服务器' : '本机服务'} MQTT 会话已就绪：持续订阅 ${result.subscriptions?.join("、") || "命令回复和设备事件"}`,
    "ok",
  );
}

async function stopMqttBatchSession() {
  const sessionId = state.mqttSessionId;
  state.mqttSessionId = "";
  if (!sessionId) return;
  try {
    await postJson("/api/mqtt/session/stop", { sessionId });
  } catch (_error) {
    // 本地服务退出时无需用会话清理错误覆盖本轮测试结果。
  }
}

function sleep(ms) {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

function bleCaseDelayMs(item, key, fallback = 0) {
  if (state.protocol !== "ble") return 0;
  const preset = state.presets[item?.id] || {};
  const raw = item?.[key] ?? preset?.[key] ?? fallback;
  const value = Number(raw || 0);
  return Number.isFinite(value) && value > 0 ? value : 0;
}

function isMonitorCase(item) {
  return item?.direction === "event";
}

function monitorGroupKey(item) {
  return "access_device/v1/event";
}

function normalizeSelectedCaseIds(ids) {
  const uniqueIds = [...new Set(ids)];
  const baseOrder = automationCaseOrder(state.cases, state.protocol === 'mqtt' ? MQTT_TERMINAL_CASE_ORDER : []).map(item => item.id);
  const orderIndex = new Map(baseOrder.map((caseId, index) => [caseId, index]));
  const compareIds = (left, right) => (
    (orderIndex.get(left) ?? 99999) - (orderIndex.get(right) ?? 99999)
  );
  const plan = resolveCaseExecutionPlan(uniqueIds, state.cases, {
    activeSuite: activeSuite(),
    compareIds,
  });
  if (plan.errors.length) throw new CaseDependencyError(plan.errors);
  state.lastDependencyPlan = plan;
  return plan.ids;
}

async function stopRun() {
  if (!state.running) return;
  state.stopRequested = true;
  if (state.currentController) {
    state.currentController.abort();
  }
  await stopMqttBatchSession();
  setStatus("正在终止当前测试...", "warn");
}

function buildRequest(caseId) {
  const generated = state.cases?.find(item => item.id === caseId && item.generated);
  if (generated) return { caseId, generated: true, modelId: generated.modelId,
    ...(generated.crud && state.crudRunId ? {crudRunId: state.crudRunId} : {}),
    uuid: fields.uuid.value.trim(), broker: protocolMqttConnection(), timeout: Number(fields.timeout.value || 5),
    testImages: state.testImages, expectedCode: String(generated.expectedResponse?.code || ''), cmd: generated.cmd };
  const preset = state.protocol === 'mqtt' ? materializeImagePreset(state.presets[caseId], state.testImages) : state.presets[caseId];
  if (state.protocol === "ble") {
    const command = Number(preset.command);
    const netMqtt = caseId === "net.configWifiMqtt" ? buildBleNetMqttConfig() : null;

    const device = connectedBleDevice();
    const advertise = caseId === "config.setBleAdvertise" ? readBleAdvertiseIntervals() : null;
    const targetSn = String(fields.bleBindingTargetSn?.value || "").trim().toUpperCase();
    if (caseId === "bind.bindApp" && !/^[0-9A-F]{6}$/.test(targetSn)) {
      throw new Error("请填写 6 位十六进制绑定目标 SN，保留前导零");
    }
    return {
      caseId,
      protocolRevision: preset.protocolRevision || null,
      direction: "ble",
      testPasswords: state.testPasswords,
      modelId: device?.modelId || "",
      cmd: command < 0 ? "*" : `0x${command.toString(16).padStart(2, "0").toUpperCase()}`,
      uuid: String(device?.sn || fields.uuid.value || "").trim(),
      timeout: Number(fields.bleTimeout.value || 5),
      sessionId: state.bleSessionId,
      ble: buildBleConfig(),
      netMqtt,
      resource: caseId.startsWith("resource.") ? buildBleResourcePayload(caseId) : null,
      allowInvalid: Boolean(preset.allowInvalid),
      customCommand: Boolean(preset.customCommand),
      customWorkflow: Boolean(preset.customWorkflow),
      customWorkflowSteps: Array.isArray(preset.customWorkflowSteps)
        ? preset.customWorkflowSteps.map((step) => ({ ...step }))
        : [],
      customExpectedDataHex: String(preset.expectedDataHex || ""),
      customBlePreset: preset.customCommand ? {
        command: Number(preset.command),
        dataHex: String(preset.dataHex || ""),
        expectedStatus: String(preset.expectedStatus || "0x00"),
        expectedDataHex: String(preset.expectedDataHex || ""),
        requiredCapabilities: [...(preset.requiredCapabilities || [])],
      } : null,
      expectedCode: String(bleExpectedCodeForCase(caseId) || preset.expectedCode || preset.expectedStatus || "0x00"),
      data: {},

      rejectionReason: preset.rejectionReason || "",
      silencePolicy: preset.silencePolicy || "success",
      silenceTimeout: Number(preset.silenceTimeout || 5),
      broker: protocolMqttConnection(),
      advancedGroup: preset.advancedGroup || "",
      ...(advertise || {}),
      ...(caseId === "bind.bindApp" ? { bleBindingTargetSn: targetSn } : {}),
    };
  }
  const cmd = preset.cmd || caseId;
  if (!preset.expectedCode) {
    throw new Error(`测试用例 ${caseId} 未定义预期结果码`);
  }
  const data = cloneWithUuid(materializeMqttTestData({ ...preset, cmd }, state.testPasswords).data);
  const firmware = cmd === "upgradeFirmware" && !preset.allowInvalid ? firmwareInputsForType(data?.type) : null;
  return {
    caseId,
    protocolRevision: preset.protocolRevision || null,
    testPasswords: state.testPasswords,
    modelId: deviceProfileManager.selectedMqttProfile()?.modelId || "",
    uuid: fields.uuid.value.trim(),
    direction: preset.direction || "command",
    cmd,
    data,
    allowInvalid: Boolean(preset.allowInvalid),
    customCommand: Boolean(preset.customCommand),
    customWorkflow: Boolean(preset.customWorkflow),
    customWorkflowSteps: Array.isArray(preset.customWorkflowSteps)
      ? preset.customWorkflowSteps.map((step) => ({ ...step, data: cloneWithUuid(step.data), customExpectedData: cloneWithUuid(step.customExpectedData) }))
      : [],
    customExpectedDataConfigured: Boolean(preset.customExpectedDataConfigured),
    customExpectedData: preset.customExpectedDataConfigured ? cloneWithUuid(preset.customExpectedData) : null,
    expectedCode: String(preset.expectedCode),
    expectEmptyPermissionData: Boolean(preset.expectEmptyPermissionData),
    waitForEvent: preset.waitForEvent ? cloneWithUuid(preset.waitForEvent) : null,
    waitForEvents: Array.isArray(preset.waitForEvents) ? cloneWithUuid(preset.waitForEvents) : [],
    eventTimeout: firmware
      ? Number(fields.firmwareReconnectTimeout.value || preset.eventTimeout || 300)
      : Number(preset.eventTimeout || 0),
    expectedUpgradeVersion: firmware ? firmwareVersionFromUrl(firmware.url.value) : "",
    upgradeVersionKey: firmware?.versionKey || "",
    duringUpgrade: preset.duringUpgrade ? cloneWithUuid(preset.duringUpgrade) : null,
    expectedConfigKey: preset.expectedConfigKey || "",

    silencePolicy: preset.silencePolicy || "success",
    silenceTimeout: Number(preset.silenceTimeout || 5),
    expectPermissionData: ["getPermission", "getPermission.byType"].includes(caseId),
    timeout: Number(fields.timeout.value || 15),
    broker: protocolMqttConnection(),
    advancedGroup: preset.advancedGroup || "",
  };
}

function readBleAdvertiseIntervals() {
  const minimum = Number(fields.bleAdvertiseMin?.value);
  const maximum = Number(fields.bleAdvertiseMax?.value);
  if (!Number.isInteger(minimum) || !Number.isInteger(maximum)
    || minimum < 1 || maximum > 65535 || minimum > maximum) {
    throw new Error("广播间隔须为 1~65535 的整数，且最小值不能大于最大值");
  }
  return { bleAdvertiseMin: minimum, bleAdvertiseMax: maximum };
}

function buildBleNetMqttConfig() {
  const ssid = fields.wifiSsid.value.trim();
  const host = fields.bleMqttHost.value.trim();
  if (!ssid) throw new Error("配置 WiFi 和 MQTT 前请填写 WiFi SSID");
  if (!host) throw new Error("配置 WiFi 和 MQTT 前请填写 MQTT 地址");
  return {
    wifiSsid: ssid,
    wifiPassword: fields.wifiPassword.value,
    mqttHost: host,
    mqttPort: Number(fields.bleMqttPort.value || 1883),
    mqttUsername: fields.bleMqttUsername.value.trim(),
    mqttPassword: fields.bleMqttPassword.value,
    qos: Number(fields.bleMqttQos.value || 0),
    keepAlive: Number(fields.bleMqttKeepAlive.value || 60),
    tls: Number(fields.bleMqttTls.value || 0),
  };
}

async function runCaseWithClosure(caseId, item) {
  const context = {
    request: null,
    built: null,
    result: {
      ok: false,
      received: [],
      preparations: [],
      verifications: [],
      restorations: [],
      mainRequestExecuted: false,
    },
  };
  try {
    return await executeCaseWithClosure(caseId, item, context);
  } catch (error) {
    const executionError = error instanceof Error ? error : new Error(String(error || "执行异常"));
    const result = context.result && typeof context.result === "object" ? context.result : {};
    result.ok = false;
    result.received = result.received || [];
    result.preparations = result.preparations || [];
    result.verifications = result.verifications || [];
    result.restorations = result.restorations || [];
    result.executionError = executionError.message;
    result.error = result.error || executionError.message;
    executionError.execution = {
      request: context.request,
      built: context.built || { ok: false },
      result,
    };
    throw executionError;
  }
}

async function runCaseWithRecoveryRetry(caseId, item) {
  let firstExecution;
  let firstError = null;
  try {
    firstExecution = await runCaseWithClosure(caseId, item);
  } catch (error) {
    firstError = error;
    firstExecution = error?.execution || null;
  }
  const decision = classifyCaseRetry({
    protocol: state.protocol,
    caseId,
    request: firstExecution?.request || {},
    result: firstExecution?.result || {},
    error: firstError,
  });
  if (!decision.retry || state.stopRequested) {
    if (firstError) throw firstError;
    return firstExecution;
  }

  appendExecutionLog(
    `${item?.title || caseId}首次执行失败：${decision.reason}（${decision.code || decision.category}），准备自动重试 1 次`,
    "warn",
  );
  const recoveries = [];
  setStatus(
    `${item?.title || caseId}：等待稳定后重试`,
    "warn",
  );
  await sleep(1000);
  if (state.stopRequested) return firstExecution;

  let secondExecution;
  try {
    secondExecution = await runCaseWithClosure(caseId, item);
  } catch (error) {
    if (error?.execution?.result) {
      error.execution.result.caseRetry = {
        attempted: true,
        maxRetries: 1,
        reasonCode: decision.code,
        reason: decision.reason,
        attempts: [{ number: 1, ...(firstExecution || {}) }],
        recoveries,
        finalAttempt: 2,
      };
    }
    throw error;
  }
  secondExecution.result.caseRetry = {
    attempted: true,
    maxRetries: 1,
    reasonCode: decision.code,
    reason: decision.reason,
    attempts: [{ number: 1, ...(firstExecution || {}) }],
    recoveries,
    finalAttempt: 2,
  };
  appendExecutionLog(`${item?.title || caseId}自动重试执行完成，按第二次完整结果判定`, "info");
  return secondExecution;
}

async function executeCaseWithClosure(caseId, item, context) {
  const request = buildRequest(caseId);

  context.request = request;
  if (request.generated) {
    const result = await postJson('/api/run', { ...request, mqttSessionId: state.mqttSessionId }, { abortable: true });
    context.result = result;
    context.built = { ok: result.ok, topic: result.published?.topic, payload: result.published?.payload };
    return { request, built: context.built, result };
  }
  const buildUrl = state.protocol === "ble" ? "/api/ble/build" : "/api/build";
  const runUrl = state.protocol === "ble" ? "/api/ble/run" : "/api/run";
  if (request.advancedGroup) {
    const result = await postJson("/api/advanced/run-case", {
      ...request,
      modelId: deviceProfileManager.selectedMqttProfile()?.modelId || "",
      bleSessionId: state.bleSessionId,
      mqttSessionId: state.mqttSessionId,
      eventTimeout: Number(request.eventTimeout || 10),
    }, { abortable: true });
    context.result = result;
    context.built = { ok: true, topic: result.published?.topic, payload: result.published?.payload };
    return { request, built: context.built, result };
  }
  if (request.customWorkflow) {
    return runCustomMqttWorkflowCase(request, item, context, buildUrl, runUrl);
  }
  const preparations = [];
  context.result.preparations = preparations;
  {}
  const built = await postJson(buildUrl, request);
  context.built = built;
  if (!built.ok) throw new Error(built.error || "构造消息失败");
  for (const preparation of buildPreparationRequests(item, request)) {
    const preparationRecord = await executeMqttPreparationStep(
      preparation,
      buildUrl,
      runUrl,
      preparations,
    );
    if (!preparationRecord.built?.ok) {
      throw new Error(`${preparation.label}构造失败：${preparationRecord.built?.error || "未知错误"}`);
    }
    if (preparationRecord.confirmation && !preparationRecord.confirmation.built?.ok) {
      throw new Error(
        `${preparation.confirmation.label}构造失败：${preparationRecord.confirmation.built?.error || "未知错误"}`,
      );
    }
    if (state.stopRequested) break;
  }
  if (state.stopRequested) throw new DOMException("用户终止测试", "AbortError");
  const configSnapshot = preparations.find((preparation) => preparation.kind === "actionConfigSnapshot");
  if (configSnapshot) {
    const snapshotPayload = configSnapshot.result?.published?.payload || configSnapshot.built?.payload;
    const snapshotReply = judgeResult(configSnapshot.result || {}, snapshotPayload, "000000");
    const snapshotData = firstReplyPayload(
      configSnapshot.result?.received || [],
      configSnapshot.result?.published?.payload?.serialNo,
    )?.data;
    const snapshotDataVerdict = snapshotReply.passed
      ? judgeCaseData(null, configSnapshot.request, configSnapshot.result || {})
      : snapshotReply;
    if (!snapshotReply.passed || !snapshotDataVerdict.passed || !snapshotData || typeof snapshotData !== "object") {
      throw new Error(`${configSnapshot.actionName}前配置快照失败，已取消${configSnapshot.actionName}：${snapshotReply.passed ? snapshotDataVerdict.message : snapshotReply.message}`);
    }
    request.configBeforeAction = snapshotData;
  }
  const skippedUpgrade = state.protocol === "mqtt" ? mqttUpgradeSkipResult(request, preparations) : null;
  if (skippedUpgrade) {
    context.result = skippedUpgrade;
    appendExecutionLog(`设备当前已是目标版本 ${request.expectedUpgradeVersion}，跳过重复升级`, "warn");
    return { request, built, result: skippedUpgrade };
  }
  if (expectedMqttEvents(request).length && (request.cmd === "upgradeFirmware" || (request.cmd === "control" && request.data?.command === 0))) {
    const actionName = request.cmd === "upgradeFirmware" ? "升级" : "重启";
    const completionName = expectedMqttEventNames(request).join("和");
    setStatus(`${actionName}指令执行中：回复成功后最多等待 ${request.eventTimeout} 秒${completionName}`, "warn");
  }
  beginProtocolStep(item?.title || request.cmd);
  context.result.mainRequestExecuted = true;
  let result = await postJson(runUrl, request, { abortable: true });
  result.mainRequestExecuted = true;
  result.preparations = preparations;
  result.verifications = [];
  result.restorations = [];
  context.result = result;
  logProtocolStepResult(`${item?.title || request.cmd}主请求`, result);
  result.mainRequestExecuted = true;
  result.preparations = preparations;
  context.result = result;
  result.verifications = result.duringUpgrade ? [{
    label: "升级过程中发送配置查询",
    kind: "duringUpgradeCode",
    expected: { code: request.duringUpgrade?.expectedCode || "100002" },
    request: request.duringUpgrade,
    result: result.duringUpgrade,
  }] : [];
  result.restorations = [];

  const primaryVerdict = judgeResult(result, result.published?.payload || built.payload, request.expectedCode);
  let pendingBleRestorations = [];
  const expectedEventReceived = !expectedMqttEvents(request).length || hasExpectedMqttEvent(result, request);
  if (primaryVerdict.passed && isSuccessExpectedCode(request.expectedCode) && !request.allowInvalid && expectedEventReceived) {
    if (!state.stopRequested) {
      const verificationRequests = state.protocol === "ble"
        ? buildBleVerificationRequests(item, {
          presets: state.presets,
          testPasswords: request.testPasswords,
          buildRequest,
          bleAdvertiseMin: context.request?.bleAdvertiseMin,
          bleAdvertiseMax: context.request?.bleAdvertiseMax,
        })
        : buildVerificationRequests(item, request);
      const verificationDelayMs = request.cmd === "upgradeFirmware"
        ? 1000
        : state.protocol === "mqtt" && !["getConfig", "getPermission"].includes(request.cmd)
          ? MQTT_WRITE_SETTLE_MS
        : verificationRequests.length ? bleCaseDelayMs(item, "verificationDelayMs", 0) : 0;
      if (verificationDelayMs > 0 && !state.stopRequested) {
        const delayLabel = verificationDelayMs < 1000
          ? `${verificationDelayMs} ms`
          : `${Number((verificationDelayMs / 1000).toFixed(1))} 秒`;
        setStatus(`等待设备状态稳定后回查：${delayLabel}`, "warn");
        await sleep(verificationDelayMs);
      }
      for (const verification of verificationRequests) {
        beginProtocolStep(verification.label);
        const verifyBuilt = await postJson(state.protocol === "ble" ? "/api/ble/build" : "/api/build", verification.request);
        if (!verifyBuilt.ok) throw new Error(verifyBuilt.error || "构造验证消息失败");
        const verifyResult = await runVerificationRequestWithPolling(verification);
        logProtocolStepResult(verification.label, verifyResult);
        result.verifications.push({
          label: verification.label,
          kind: verification.kind,
          expected: verification.expected,
          baseline: verification.baseline,
          request: verification.request,
          built: verifyBuilt,
          result: verifyResult,
        });
      }
    }
    pendingBleRestorations = state.protocol === "ble"
      ? buildBleRestorationRequests(item, { presets: state.presets, buildRequest })
      : [];
  }

  for (const restoration of pendingBleRestorations) {
    const restoreBuilt = await postJson("/api/ble/build", restoration.request);
    if (!restoreBuilt.ok) throw new Error(restoreBuilt.error || "构造恢复消息失败");
    beginProtocolStep(restoration.label);
    const restoreResult = await postJson("/api/ble/run", restoration.request);
    logProtocolStepResult(restoration.label, restoreResult);
    let confirmation = null;
    if (restoration.confirmation) {
      const delayMs = Number(restoration.confirmationDelayMs || 0);
      if (delayMs > 0) await sleep(delayMs);
      const confirmBuilt = await postJson("/api/ble/build", restoration.confirmation.request);
      if (!confirmBuilt.ok) throw new Error(confirmBuilt.error || "构造恢复确认消息失败");
      const confirmResult = await postJson("/api/ble/run", restoration.confirmation.request);
      logProtocolStepResult(restoration.confirmation.label, confirmResult);
      confirmation = { ...restoration.confirmation, built: confirmBuilt, result: confirmResult };
    }
    result.restorations.push({ ...restoration, built: restoreBuilt, result: restoreResult, confirmation });
  }

  return { request, built, result };
}

async function runCustomMqttWorkflowCase(request, item, context, buildUrl, runUrl) {
  const mainSteps = request.customWorkflowSteps.filter((step) => step.phase === "main");
  const cleanupSteps = request.customWorkflowSteps.filter((step) => step.phase === "cleanup");
  const executions = [];
  let mainFailed = false;

  const updateContext = () => {
    const actual = executions.filter((execution) => execution.status !== "skipped");
    const first = actual[0];
    const workflowVerdict = judgeCustomMqttWorkflow(executions);
    context.built = first?.built || { ok: false };
    context.result = {
      ok: workflowVerdict.passed,
      elapsedMs: actual.reduce((total, execution) => total + Number(execution.result?.elapsedMs || 0), 0),
      published: first?.result?.published || (first?.built?.ok ? { topic: first.built.topic, payload: first.built.payload } : { topic: "", payload: {} }),
      replyTopic: state.protocol === "ble" ? "BLE Notify(按每步命令字匹配)" : "access_device/v1/cmd/reply",
      received: actual.flatMap((execution) => execution.result?.received || []),
      preparations: [],
      verifications: [],
      restorations: [],
      customWorkflowExecutions: executions,
      mainRequestExecuted: actual.length > 0,
      error: workflowVerdict.passed ? "" : workflowVerdict.message,
      eligibility: first?.result?.eligibility || deviceProfileManager.evaluateCase(item),
      profileEvidence: first?.result?.profileEvidence || first?.result?.eligibility || deviceProfileManager.evaluateCase(item),
    };
  };

  for (const step of mainSteps) {
    if (mainFailed) {
      executions.push({
        label: step.label,
        phase: "main",
        status: "skipped",
        request: customMqttWorkflowStepRequest(request, step),
        built: { ok: false },
        result: { ok: false, received: [], elapsedMs: 0 },
        verdict: { passed: false, code: "", message: "前序主流程步骤失败，本步骤未发送" },
      });
      updateContext();
      appendExecutionLog(`跳过：${step.label}｜前序主流程步骤失败`, "warn");
      continue;
    }
    const execution = await executeCustomMqttWorkflowStep(request, step, buildUrl, runUrl);
    executions.push(execution);
    mainFailed = execution.status === "failed";
    updateContext();
  }

  for (const step of cleanupSteps) {
    if (state.stopRequested) throw new DOMException("用户终止测试", "AbortError");
    const execution = await executeCustomMqttWorkflowStep(request, step, buildUrl, runUrl);
    executions.push(execution);
    updateContext();
  }

  updateContext();
  return { request, built: context.built, result: context.result };
}

function customMqttWorkflowStepRequest(baseRequest, step) {
  if (state.protocol === "ble") return customBleWorkflowStepRequest(baseRequest, step);
  return {
    caseId: baseRequest.caseId,
    modelId: baseRequest.modelId,
    uuid: baseRequest.uuid,
    direction: "command",
    cmd: step.cmd,
    data: step.data,
    expectedCode: String(step.expectedCode || "000000"),
    allowInvalid: Boolean(baseRequest.allowInvalid),
    customCommand: true,
    customExpectedDataConfigured: Boolean(step.customExpectedDataConfigured),
    customExpectedData: step.customExpectedDataConfigured ? step.customExpectedData : null,
    timeout: baseRequest.timeout,
    broker: baseRequest.broker,
  };
}

async function executeCustomMqttWorkflowStep(baseRequest, step, buildUrl, runUrl) {
  const stepRequest = customMqttWorkflowStepRequest(baseRequest, step);
  const phaseLabel = step.phase === "cleanup" ? "清理" : "主流程";
  beginProtocolStep(`${phaseLabel}｜${step.label}`);
  let built = { ok: false };
  let result = { ok: false, received: [], elapsedMs: 0 };
  let verdict;
  try {
    built = await postJson(buildUrl, stepRequest);
    if (!built.ok) {
      verdict = { passed: false, code: "", message: built.error || "构造消息失败" };
      result.error = verdict.message;
    } else {
      result = await postJson(runUrl, stepRequest, { abortable: true });
      const replyVerdict = judgeResult(result, result.published?.payload || built.payload, stepRequest.expectedCode);
      const checkReplyData = state.protocol === "ble"
        ? Boolean(stepRequest.customExpectedDataHex)
        : Boolean(stepRequest.customExpectedDataConfigured);
      verdict = replyVerdict.passed && checkReplyData ? judgeCaseData(null, stepRequest, result) : replyVerdict;
      verdict = { ...verdict, ...verdictFields(verdict, replyVerdict.passed ? "业务数据" : "主请求") };
    }
  } catch (error) {
    if (error?.name === "AbortError" || state.stopRequested) throw error;
    verdict = { passed: false, code: "", message: error?.message || String(error || "执行失败") };
    result = { ...result, ok: false, error: verdict.message, received: result.received || [] };
  }
  logProtocolStepResult(`${phaseLabel}｜${step.label}`, result);
  appendExecutionLog(
    `${phaseLabel}判定：${step.label}｜${verdict.message}`,
    verdict.passed ? "ok" : "bad",
  );
  return {
    label: step.label,
    phase: step.phase,
    status: verdict.passed ? "passed" : "failed",
    request: stepRequest,
    built,
    result,
    verdict,
  };
}

function judgeCustomMqttWorkflow(executions) {
  const failed = executions.find((execution) => execution.status === "failed");
  if (failed) {
    return {
      passed: false,
      ...verdictFields(failed.verdict || {}, failed.phase === "cleanup" ? "清理" : "主流程", "execution-error"),
      code: failed.verdict?.code || "",
      message: `${failed.phase === "cleanup" ? "清理步骤" : "主流程步骤"}“${failed.label}”失败：${failed.verdict?.message || "未知错误"}`,
    };
  }
  const executed = executions.filter((execution) => execution.status === "passed");
  if (!executed.length) return { passed: false, code: "", message: `逻辑闭环没有执行任何 ${state.protocol.toUpperCase()} 步骤` };
  return {
    passed: true,
    code: executed.at(-1)?.verdict?.code || "000000",
    message: `逻辑闭环通过：${executed.length} 个步骤均符合预期`,
  };
}

async function executeMqttPreparationStep(step, buildUrl, runUrl, preparations) {
  beginProtocolStep(step.label);
  const built = await postJson(buildUrl, step.request);
  if (built.ok && typeof step.onBuilt === "function") step.onBuilt();
  const result = built.ok
    ? await postJson(runUrl, step.request, { abortable: true })
    : { ok: false, error: built.error || `${step.label}构造失败`, received: [] };
  logProtocolStepResult(step.label, result);
  let confirmation = null;
  if (step.confirmation && built.ok && !state.stopRequested) {
    if (state.protocol === "mqtt" && !["getConfig", "getPermission"].includes(step.request.cmd)) {
      setStatus(`等待设备写入稳定后回查：${MQTT_WRITE_SETTLE_MS} ms`, "warn");
      await sleep(MQTT_WRITE_SETTLE_MS);
    }
    beginProtocolStep(step.confirmation.label);
    const confirmBuilt = await postJson(buildUrl, step.confirmation.request);
    const confirmResult = confirmBuilt.ok
      ? state.protocol === "mqtt"
        ? await runMqttReadOnlyStepWithRetry(step.confirmation.request, step.confirmation.label)
        : await postJson(runUrl, step.confirmation.request, { abortable: true })
      : { ok: false, error: confirmBuilt.error || `${step.confirmation.label}构造失败`, received: [] };
    logProtocolStepResult(step.confirmation.label, confirmResult);
    confirmation = { ...step.confirmation, built: confirmBuilt, result: confirmResult };
  }
  const { onBuilt: _onBuilt, ...reportedStep } = step;
  const record = { ...reportedStep, built, result, confirmation };
  preparations.push(record);
  return record;
}

function buildPreparationRequests(item, request) {
  if (state.protocol === "ble") {
    return buildBlePreparationRequests(item, { presets: state.presets, testPasswords: request.testPasswords, buildRequest });
  }
  const actionName = request.cmd === "upgradeFirmware" ? "升级" : "";
  if (actionName && !request.allowInvalid) {
    return [{
      label: `${actionName}前查询完整配置快照`,
      kind: "actionConfigSnapshot",
      actionName,
      acceptableCodes: ["000000"],
      request: buildAdHocRequest("getConfig", null, request),
    }];
  }
  const id = item?.id || "";
  let permission = null;

  if (id === "insertPermission.password.duplicate") {
    permission = buildRequest("insertPermission.password").data;
  } else if (["getPermission.byType", "getPermission.byCode", "getPermission.codeAndType"].includes(id)) {
    permission = buildRequest("insertPermission.password").data;
  } else if (request.cmd === "delPermission" && !request.allowInvalid && id !== "delPermission.notFound") {
    if (id === "delPermission.byType" || id === "delPermission.missingCode") {
      permission = { type: 0, code: state.testPasswords[id === "delPermission.missingCode" ? "prepare.missingCode" : "prepare.byType"], repeat: 0 };
    } else if (id === "delPermission.byCode") {
      permission = { type: 0, code: request.data.code, repeat: 0 };
    } else if (id === "delPermission.clearAll") {
      permission = { type: 0, code: state.testPasswords["prepare.clearAll"], repeat: 0 };
    } else if (request.data && typeof request.data === "object" && request.data.code) {
      permission = { type: Number(request.data.type ?? 0), code: String(request.data.code), repeat: 0 };
    }
  }

  if (!permission) return [];
  return [{
    label: `准备权限 code=${permission.code}`,
    acceptableCodes: ["000000", "300007"],
    request: buildAdHocRequest("insertPermission", permission, request),
    confirmation: {
      label: `查询确认准备权限 code=${permission.code}`,
      kind: "permissionContains",
      expected: { codes: [permission.code] },
      request: buildAdHocRequest("getPermission", { page: 0, size: 5, type: permission.type, code: permission.code }, request),
    },
  }];
}

async function runVerificationRequestWithPolling(verification) {
  const runUrl = state.protocol === "ble" ? "/api/ble/run" : "/api/run";
  let result = state.protocol === "mqtt"
    ? await runMqttReadOnlyStepWithRetry(verification.request, verification.label)
    : await postJson(runUrl, verification.request, { abortable: true });
  const mqttUpgradeCheck = state.protocol === "mqtt" && verification.kind === "upgradeVersion";
  if (!mqttUpgradeCheck && Number(verification.timeoutMs || 0) <= 0) return result;
  const deadline = Date.now() + Number(verification.timeoutMs || 60000);
  while (!state.stopRequested && Date.now() < deadline) {
    const dataVerdict = state.protocol === "ble" ? judgeBleVerificationData({ ...verification, result }) : judgeVerificationData({ ...verification, result });
    const replyVerdict = judgeResult(result, result.published?.payload, state.protocol === "ble" ? verification.expected?.code || "0x00" : "000000");
    if (replyVerdict.passed && dataVerdict.passed) return result;
    if (mqttUpgradeCheck) {
      setStatus("设备已上报重新连接，等待 getConfig 就绪并确认升级版本...", "warn");
    } else setStatus(`${verification.label}尚未满足，继续只读查询...`, "warn");
    await sleep(Number(verification.intervalMs || 3000));
    if (state.stopRequested || Date.now() >= deadline) break;
    result = state.protocol === "mqtt"
      ? await runMqttReadOnlyStepWithRetry(verification.request, verification.label)
      : await postJson(runUrl, verification.request, { abortable: true });
  }
  return result;
}

async function runMqttReadOnlyStepWithRetry(request, label = "安全查询回查") {
  const maxAttempts = 2;
  let result = { ok: false, received: [] };
  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    result = await postJson("/api/run", request, { abortable: true });
    if (!shouldRetryReadOnlyStep("mqtt", request, result, attempt, maxAttempts)) return result;
    appendExecutionLog(`${label}未收到回复，${MQTT_WRITE_SETTLE_MS} ms 后仅重试查询，不重发写指令`, "warn");
    await sleep(MQTT_WRITE_SETTLE_MS);
  }
  return result;
}

function isSuccessExpectedCode(code) {
  return String(code || "")
    .split(/[|,]/)
    .map((item) => item.trim().toLowerCase())
    .includes("000000")
    || String(code || "")
      .split(/[|,]/)
      .map((item) => normalizeBleStatus(item).toLowerCase())
      .includes("0x00");
}

function buildVerificationRequests(item, request) {
  if (request.cmd === "upgradeFirmware" && request.expectedUpgradeVersion && request.upgradeVersionKey) {
    return [{
      label: `查询确认升级版本和配置 ${request.upgradeVersionKey}`,
      kind: "upgradeVersion",
      expected: {
        key: request.upgradeVersionKey,
        value: request.expectedUpgradeVersion,
        completionEvents: expectedMqttEvents(request),
      },
      baseline: request.configBeforeAction,
      request: buildAdHocRequest("getConfig", null, request),
      timeoutMs: 60000,
      intervalMs: 3000,
    }];
  }
  if (request.cmd === "setConfig" && request.data && typeof request.data === "object") {
    const grouped = new Map();
    for (const item of flattenConfigData(request.data)) {
      const section = configParentKey(item.key);
      if (!grouped.has(section)) grouped.set(section, []);
      grouped.get(section).push(item);
    }
    return [...grouped.entries()].map(([section, items]) => {
      if (items.length === 1) {
        const { key, value } = items[0];
        return {
          label: `查询确认 ${key}`,
          kind: key === "sysInfo.sysTime" ? "configTime" : "configEquals",
          expected: { key, value },
          request: buildAdHocRequest("getConfig", section, request),
        };
      }
      return {
        label: `查询确认 ${section} 批量配置`,
        kind: "configSubsetEquals",
        expected: { values: Object.fromEntries(items.map(({ key, value }) => [key, value])) },
        request: buildAdHocRequest("getConfig", section, request),
      };
    });
  }
  if (request.cmd === "insertPermission") {
    const codes = permissionCodesFromInsertData(request.data);
    return [{
      label: "查询确认权限已新增",
      kind: "permissionContains",
      expected: { codes },
      request: buildAdHocRequest("getPermission", { page: 0, size: 5, type: 0, ...(codes[0] ? { code: codes[0] } : {}) }, request),
    }];
  }
  if (request.cmd === "delPermission") {
    const codes = permissionCodesFromInsertData(request.data);
    const hasData = request.data && typeof request.data === "object" && Object.keys(request.data).length > 0;
    const deleteByType = hasData && request.data.type !== undefined && (!hasOwn(request.data, "code") || request.data.code === "");
    const clearAll = !hasData;
    const queryData = clearAll
      ? { page: 0, size: 5 }
      : { page: 0, size: 5, ...(request.data.type !== undefined ? { type: request.data.type } : {}), ...(codes[0] ? { code: codes[0] } : {}) };
    return [{
      label: clearAll ? "查询确认全部权限已清空" : deleteByType ? `查询确认 type=${request.data.type} 权限已清空` : "查询确认权限已删除",
      kind: clearAll || deleteByType ? "permissionEmpty" : "permissionNotContains",
      expected: { codes },
      request: buildAdHocRequest("getPermission", queryData, request),
    }];
  }
  if (request.cmd === "clearPermission") {
    return [{
      label: "查询确认权限已清空",
      kind: "permissionNotContains",
      expected: { codes: Object.values(state.testPasswords || {}) },
      request: buildAdHocRequest("getPermission", { page: 0, size: 5, type: 0 }, request),
    }];
  }
  return [];
}

function flattenConfigData(data) {
  const items = [];
  Object.entries(data || {}).forEach(([section, value]) => {
    if (!value || typeof value !== "object" || Array.isArray(value)) {
      items.push({ key: section, value });
      return;
    }
    Object.entries(value).forEach(([key, childValue]) => {
      items.push({ key: `${section}.${key}`, value: childValue });
    });
  });
  return items;
}

function configParentKey(key) {
  if (typeof key !== "string" || !key.includes(".")) return key;
  return key.split(".")[0];
}
function buildAdHocRequest(cmd, data, baseRequest = null) {
  return {
    caseId: baseRequest?.caseId || "",
    modelId: deviceProfileManager.selectedMqttProfile()?.modelId || "",
    uuid: fields.uuid.value.trim(),
    direction: "command",
    cmd,
    data,
    timeout: Number(fields.timeout.value || 15),
    broker: protocolMqttConnection(),
  };
}

function permissionCodesFromInsertData(data) {
  if (data && typeof data === "object" && typeof data.code === "string") return [data.code];
  if (typeof data === "string") return [data];
  return [];
}

function buildListenRequest(items) {
  if (items.some(item => item.generated)) return {
    modelId: deviceProfileManager.selectedMqttProfile()?.modelId || '', uuid: fields.uuid.value.trim(),
    eventCaseIds: items.map(item => item.id), replyToEvents: el('replyToEvents').checked,
    broker: protocolMqttConnection(),
  };
  return {
    uuid: fields.uuid.value.trim(),
    topic: "access_device/v1/event",
    cases: items.map((item) => ({
      id: item.id,
      title: item.title,
      category: item.category,
      cmd: item.cmd,
      matchData: item.matchData,
    })),
    broker: protocolMqttConnection(),
  };
}

function cloneWithUuid(data) {
  if (data === null || data === undefined) return undefined;
  const cloned = JSON.parse(JSON.stringify(data));
  return replacePlaceholders(cloned);
}

function replacePlaceholders(value) {
  if (value === "__NOW__") return Math.floor(Date.now() / 1000);
  if (Array.isArray(value)) return value.map((item) => replacePlaceholders(item));
  if (value && typeof value === "object") {
    const next = {};
    Object.entries(value).forEach(([key, item]) => {
      next[key] = replacePlaceholders(item);
    });
    if ("clientId" in next) next.clientId = `${fields.uuid.value.trim()}_client`;
    const firmware = firmwareInputsForType(next.type);
    if (next.url === "__FIRMWARE_URL__") next.url = firmware.url.value.trim();
    if (next.md5 === "__FIRMWARE_MD5__") next.md5 = firmware.md5.value.trim();
    return next;
  }
  return value;
}

function validateFirmwareInputs(item) {
  if (state.protocol === "ble" && item?.id?.startsWith("resource.")) {
    const resource = buildBleResourcePayload(item.id);
    if (!state.bleResources[String(resource.fileType)]) {
      return { ok: false, message: `\u8bf7\u5148\u9009\u62e9\u8d44\u6e90\u7c7b\u578b 0x${resource.fileType.toString(16).padStart(2, "0").toUpperCase()} \u5bf9\u5e94\u7684\u6587\u4ef6` };
    }
    if ([0, 1, 2].includes(Number(resource.fileType)) && !resource.expectedVersion) {
      return { ok: false, message: `资源类型 0x${resource.fileType.toString(16).padStart(2, "0").toUpperCase()} 的固件文件名中未识别到版本号` };
    }
  }
  if (item?.cmd !== "upgradeFirmware") return { ok: true };
  if (item?.allowInvalid && !state.presets[item.id]?.duringUpgrade) return { ok: true };
  const type = state.presets[item.id]?.data?.type;
  const firmware = firmwareInputsForType(type);
  const url = firmware.url.value.trim();
  const md5 = firmware.md5.value.trim();
  if (!url || !md5) {
    return { ok: false, message: `请先填写${firmware.label}的升级 URL 和 MD5` };
  }
  if (!/^https?:\/\//i.test(url)) {
    return { ok: false, message: `${firmware.label}升级 URL 必须以 http:// 或 https:// 开头` };
  }
  if (!/^[a-fA-F0-9]{32}$/.test(md5)) {
    return { ok: false, message: `${firmware.label}\u5347\u7ea7 MD5 \u5fc5\u987b\u662f 32 \u4f4d\u5341\u516d\u8fdb\u5236\u5b57\u7b26\u4e32` };
  }
  if (!firmwareVersionFromUrl(url)) {
    return { ok: false, message: `${firmware.label}升级 URL 的文件名中未识别到版本号` };
  }
  const reconnectTimeout = Number(fields.firmwareReconnectTimeout.value);
  if (!Number.isInteger(reconnectTimeout) || reconnectTimeout < 30 || reconnectTimeout > 1800) {
    return { ok: false, message: "升级完成等待秒数必须是 30~1800 的整数" };
  }
  return { ok: true };
}
function firmwareInputsForType(type) {
  const normalizedType = Number(type);
  const target = mqttFirmwareTarget(deviceProfileManager.selectedMqttProfile(), normalizedType);
  if (normalizedType === 1) {
    return { url: fields.firmwareType1Url, md5: fields.firmwareType1Md5, ...target };
  }
  if (normalizedType === 2) {
    return { url: fields.firmwareType2Url, md5: fields.firmwareType2Md5, ...target };
  }
  return { url: fields.firmwareType0Url, md5: fields.firmwareType0Md5, ...target };
}

function updateMqttUpgradeUi() {
  [0, 1, 2].forEach((type) => {
    const target = mqttFirmwareTarget(deviceProfileManager.selectedMqttProfile(), type);
    const label = fields[`mqttFirmwareType${type}Label`];
    if (label) label.textContent = `${target.label}（type=${type}）`;
  });
}

function addRecord(item, request, built, result) {
  if (request.customWorkflow) {
    addCustomMqttWorkflowRecord(item, request, result);
    return;
  }
  const received = result.received || [];

  const published = result.published || { topic: built.topic, payload: built.payload };
  const primarySent = result.mainRequestExecuted === false || result.sent === false
    ? { topic: "", payload: { 状态: "主请求未发送" } }
    : { ...published, payload: { ...(published.payload || {}) } };
  if (Array.isArray(result.steps) && result.steps.length) {
    primarySent.payload = { ...(primarySent.payload || {}), steps: result.steps };
  }
  if (result.resourceMetadata) {
    primarySent.payload = { ...(primarySent.payload || {}), resourceMetadata: result.resourceMetadata };
  }
  if (result.connectionRecovery) {
    primarySent.payload = { ...(primarySent.payload || {}), connectionRecovery: result.connectionRecovery };
  }
  if (result.caseRetry) {
    primarySent.payload = { ...(primarySent.payload || {}), caseRetry: result.caseRetry };
  }
  const preparations = result.preparations || [];
  const restorations = result.restorations || [];
  const sent = buildSentSummary(primarySent, preparations, result.verifications || [], restorations);
  const mergedReceived = buildReceivedSummary(
    received,
    preparations,
    result.verifications || [],
    restorations,
    result.mainRequestExecuted !== false,
  );
  const timeline = state.protocol === "ble"
    ? []
    : buildMqttTimeline(item, request, built, result);
  const executionVerdict = result.executionError
    ? { passed: false, resultCategory: "execution-error", code: "", message: result.executionError }
    : null;
  const preparationVerdict = request.generated ? {passed: true} : judgePreparations(preparations);
  const protocolVerdict = request.generated
    ? result.generatedVerdict || { passed: false, resultCategory: 'blocked', code: '', message: result.error || '服务端未返回执行判定' }
    : judgeResult(result, primarySent.payload, request.expectedCode);
  const integratedVerdict = request.advancedGroup
    ? {
        passed: result.advancedOk === true,
        code: result.advancedOk ? (state.protocol === "ble" ? "0x00" : "000000") : (state.protocol === "ble" ? "0x01" : "200000"),
        message: result.advancedError || `子项成功 ${result.advancedSummary?.passed || 0}，失败 ${result.advancedSummary?.failed || 0}`,
      }
    : null;
  const verdict = integratedVerdict || selectCaseBaseVerdict(
    executionVerdict,
    preparationVerdict,
    protocolVerdict,
  );
  const dataVerdict = !request.generated && !request.advancedGroup && verdict.passed
    && (isSuccessExpectedCode(request.expectedCode)
      || (request.customCommand && request.customExpectedDataConfigured)
      || (state.protocol === "ble" && request.customCommand))
    ? judgeCaseData(item, request, result)
    : verdict;
  const closedVerdict = !request.generated && dataVerdict.passed && (result.verifications || []).length
    ? judgeClosure(result.verifications || [])
    : dataVerdict;

  const restorationVerdict = judgeRestorations(restorations);
  const finalVerdict = restorationVerdict.passed ? closedVerdict : restorationVerdict;
  if (result.caseRetry?.attempted && timeline.length) {
    timeline.push({
      kind: "result",
      label: "自动重试最终结果",
      status: finalVerdict.passed ? "passed" : "failed",
      detail: `第 2 次执行${finalVerdict.passed ? "成功" : "失败"}：${finalVerdict.message}`,
      errorCode: finalVerdict.passed ? "" : finalVerdict.code || "",
    });
  }
  const record = {
    id: `${Date.now()}-${state.records.length + 1}`,
    caseId: item?.id || "",
    protocol: state.protocol,
    time: new Date().toLocaleString(),
    name: result.protocolRevision?.label || item?.title || request.cmd,
    protocolRevision: result.protocolRevision || null,
    protocolVerdict: result.protocolVerdict || null,
    functionalVerification: result.functionalVerification || null,
    category: item?.category || "",
    cmd: request.advancedGroup
      ? (result.actualCommands || []).join(" / ") || "未发送设备指令"
      : request.cmd,
    workflowId: request.advancedGroup ? item?.id || request.cmd : "",
    uuid: state.protocol === "ble" ? request.ble?.address || "BLE" : request.uuid,
    status: verdictStatus(finalVerdict),
    ...verdictFields(finalVerdict,
      !restorationVerdict.passed ? "恢复" : !preparationVerdict.passed ? "准备"
        : !verdict.passed ? "主请求" : !dataVerdict.passed ? "业务数据"
          : !closedVerdict.passed ? "回查" : "完成",
      result.executionError ? "execution-error" : "verification-mismatch"),
    message: finalVerdict.message,
    replyCode: finalVerdict.code,
    expectedCode: request.expectedCode || "000000",
    elapsedMs: Number(result.elapsedMs || 0),
    broker: state.protocol === "ble" ? maskBroker(request.ble || {}) : maskBroker(request.broker),
    sent,
    replyTopic: result.replyTopic || expectedReplyTopic(request),
    received: mergedReceived,
    timeline,
    advancedRecords: result.advancedRecords || [],
    advancedSteps: result.advancedSteps || [],
    error: result.error || "",
    profileEvidence: result.profileEvidence || result.eligibility || deviceProfileManager.evaluateCase(item),
  };
  appendResultRecord(record);
}

function addCustomMqttWorkflowRecord(item, request, result) {
  const executions = result.customWorkflowExecutions || [];
  const workflowVerdict = result.executionError
    ? { passed: false, resultCategory: "execution-error", code: "", message: result.executionError }
    : judgeCustomMqttWorkflow(executions);
  const timeline = buildCustomMqttWorkflowTimeline(executions);
  const sent = {
    topic: "按闭环步骤分别发送",
    payload: {
      用例类型: `${state.protocol.toUpperCase()} 逻辑闭环`,
      执行规则: "主流程失败后停止后续主流程；清理步骤仍执行",
      步骤: executions.map((execution, index) => ({
        序号: index + 1,
        名称: execution.label,
        阶段: execution.phase === "cleanup" ? "清理" : "主流程",
        状态: execution.status,
        topic: execution.result?.published?.topic || execution.built?.topic || "未发送",
        payload: execution.result?.published?.payload || execution.built?.payload || null,
      })),
    },
  };
  const received = executions.map((execution, index) => ({
    序号: index + 1,
    阶段: execution.phase === "cleanup" ? "清理" : "主流程",
    名称: execution.label,
    状态: execution.status,
    [state.protocol === "ble" ? "预期status" : "预期code"]: execution.request?.expectedCode || "",
    判定: execution.verdict?.message || "",
    messages: execution.result?.received || [],
  }));
  const record = {
    id: `${Date.now()}-${state.records.length + 1}`,
    caseId: item?.id || "",
    protocol: state.protocol,
    time: new Date().toLocaleString(),
    name: item?.title || `${state.protocol.toUpperCase()} 逻辑闭环`,
    category: item?.category || "",
    cmd: "workflow",
    uuid: request.uuid,
    status: verdictStatus(workflowVerdict),
    ...verdictFields(workflowVerdict, "自定义流程", "execution-error"),
    message: workflowVerdict.message,
    replyCode: workflowVerdict.code,
    expectedCode: "每步独立校验",
    elapsedMs: executions.reduce((total, execution) => total + Number(execution.result?.elapsedMs || 0), 0),
    broker: state.protocol === "ble" ? maskBroker(request.ble || {}) : maskBroker(request.broker),
    sent,
    replyTopic: state.protocol === "ble" ? "BLE Notify（按每步命令字匹配）" : "access_device/v1/cmd/reply（按每步 serialNo 匹配）",
    received,
    timeline,
    error: workflowVerdict.passed ? "" : workflowVerdict.message,
    profileEvidence: result.profileEvidence || result.eligibility || deviceProfileManager.evaluateCase(item),
  };
  appendResultRecord(record);
}

function buildCustomMqttWorkflowTimeline(executions) {
  return executions.map((execution) => {
    if (execution.status === "skipped") {
      return {
        kind: "result",
        label: `${execution.phase === "cleanup" ? "清理" : "主流程"}｜${execution.label}`,
        status: "skipped",
        detail: execution.verdict?.message || "步骤未发送",
      };
    }
    const step = mqttExchangeStep(
      `${execution.phase === "cleanup" ? "清理" : "主流程"}｜${execution.label}`,
      execution.built,
      execution.result,
    );
    if (!execution.verdict?.passed) step.error = execution.verdict?.message || step.error || "步骤判定失败";
    return step;
  });
}

function addErrorRecord(item, error) {
  // Error reporting must survive a request-construction error.
  let request = null;
  try { request = item?.id ? buildRequest(item.id) : null; } catch { /* Retain the original error. */ }
  const record = {
    id: `${Date.now()}-${state.records.length + 1}`,
    caseId: item?.id || "",
    protocol: state.protocol,
    time: new Date().toLocaleString(),
    name: item?.title || item?.id || "执行异常",
    category: item?.category || "",
    cmd: item?.cmd || request?.cmd || "",
    uuid: state.protocol === "ble" ? fields.bleDeviceSelect.value || fields.bleSearchSn.value.trim() || "BLE" : fields.uuid.value.trim(),
    status: "失败",
    message: error?.message || String(error || "执行异常"),
    resultCategory: "execution-error",
    resultStage: "执行",
    replyCode: "",
    elapsedMs: 0,
    broker: state.protocol === "ble" ? maskBroker(request?.ble || buildBleConfig()) : maskBroker(request?.broker || protocolMqttConnection()),
    sent: {
      topic: state.protocol === "ble" ? "BLE GATT Write" : request?.uuid && request?.direction === "command" ? `access_device/v1/cmd/${request.uuid}` : "未构造",
      payload: request ? { cmd: request.cmd, data: request.data, 错误: error?.message || String(error || "") } : { 错误: error?.message || String(error || "") },
    },
    replyTopic: state.protocol === "ble" ? "BLE Notify(自动发现)" : request?.direction === "command" ? "access_device/v1/cmd/reply" : "-",
    received: [],
    error: error?.message || String(error || ""),
    profileEvidence: item ? deviceProfileManager.evaluateCase(item) : null,
  };
  appendResultRecord(record);
}

function buildSentSummary(primarySent, preparations, verifications, restorations = []) {
  if (!preparations.length && !verifications.length && !restorations.length) return primarySent;
  if (state.protocol === "ble") {
    return {
      topic: primarySent.topic,
      payload: {
        ...(primarySent.payload || {}),
        preparations: preparations.map((preparation) => ({
          label: preparation.label,
          sentFrame: preparation.result?.published?.payload?.rawHex || preparation.built?.payload?.rawHex || "",
          receivedFrame: firstBleOuterFrame(preparation.result?.received || []),
        })),
        verifications: verifications.map((verification) => ({
          label: verification.label,
          sentFrame: verification.result?.published?.payload?.rawHex || verification.built?.payload?.rawHex || "",
          receivedFrame: firstBleOuterFrame(verification.result?.received || []),
        })),
        restorations: restorations.map((restoration) => ({
          label: restoration.label,
          sentFrame: restoration.result?.published?.payload?.rawHex || restoration.built?.payload?.rawHex || "",
          receivedFrame: firstBleOuterFrame(restoration.result?.received || []),
          confirmationSentFrame: restoration.confirmation?.result?.published?.payload?.rawHex || restoration.confirmation?.built?.payload?.rawHex || "",
          confirmationReceivedFrame: firstBleOuterFrame(restoration.confirmation?.result?.received || []),
        })),
      },
    };
  }
  return {
    topic: primarySent.topic,
    payload: {
      主请求: primarySent.payload,
      准备请求: preparations.map((preparation) => ({
        说明: preparation.label,
        topic: preparation.result?.published?.topic || preparation.built?.topic || "",
        payload: preparation.result?.published?.payload || preparation.built?.payload || {},
        确认请求: preparation.confirmation ? {
          说明: preparation.confirmation.label,
          topic: preparation.confirmation.result?.published?.topic || preparation.confirmation.built?.topic || "",
          payload: preparation.confirmation.result?.published?.payload || preparation.confirmation.built?.payload || {},
        } : null,
      })),
      验证请求: verifications.map((verification) => ({
        说明: verification.label,
        topic: verification.result?.published?.topic || verification.built?.topic || "",
        payload: verification.result?.published?.payload || verification.built?.payload || {},
      })),

      恢复请求: restorations.map((restoration) => ({
        说明: restoration.label,
        topic: restoration.result?.published?.topic || restoration.built?.topic || "",
        payload: restoration.result?.published?.payload || restoration.built?.payload || {},
      })),
    },
  };
}

function buildReceivedSummary(
  primaryReceived,
  preparations,
  verifications,
  restorations = [],
  mainRequestExecuted = true,
) {
  return [
    ...preparations.flatMap((preparation) => [
      {
        阶段: preparation.label,
        期望结果码: preparation.acceptableCodes,
        messages: preparation.result?.received || [],
      },
      ...(preparation.confirmation ? [{
        阶段: preparation.confirmation.label,
        expected: preparation.confirmation.expected,
        messages: preparation.confirmation.result?.received || [],
      }] : []),
    ]),
    ...(mainRequestExecuted
      ? [{ 阶段: "主请求回复", messages: primaryReceived }]
      : []),
    ...verifications.map((verification) => ({
      阶段: verification.label,
      expected: verification.expected,
      messages: verification.result?.received || [],
    })),

    ...restorations.flatMap((restoration) => [
      {
        阶段: restoration.label,
        期望结果码: restoration.acceptableCodes,
        messages: restoration.result?.received || [],
      },
      ...(restoration.confirmation ? [{
        阶段: restoration.confirmation.label,
        expected: restoration.confirmation.expected,
        messages: restoration.confirmation.result?.received || [],
      }] : []),
    ]),
  ];
}

function buildMqttTimeline(item, request, built, result) {
  if (result.caseRetry?.attempted) {
    const first = result.caseRetry.attempts?.[0];
    const currentResult = { ...result };
    delete currentResult.caseRetry;
    const firstSteps = first
      ? buildMqttTimeline(item, first.request || request, first.built || built, first.result || {})
      : [];

    return [
      ...firstSteps.map((step) => ({ ...step, label: `首次执行：${step.label || "未命名步骤"}` })),
      {
        kind: "result",
        label: "首次执行失败",
        status: "failed",
        detail: result.caseRetry.reason || "瞬时故障",
        errorCode: result.caseRetry.reasonCode || "",
      },

      ...buildMqttTimeline(item, request, built, currentResult)
        .map((step) => ({ ...step, label: `第二次执行：${step.label || "未命名步骤"}` })),
    ];
  }
  const steps = [];
  const preparations = result.preparations || [];
  const verifications = result.verifications || [];
  const restorations = result.restorations || [];

  preparations.forEach((preparation) => {
    steps.push(mqttExchangeStep(preparation.label, preparation.built, preparation.result));
    if (preparation.confirmation) {
      steps.push(mqttExchangeStep(
        preparation.confirmation.label,
        preparation.confirmation.built,
        preparation.confirmation.result,
      ));
    }
  });

  const mainLabel = item?.title || request.cmd || "主请求";
  if (result.mainRequestExecuted !== false) {
    steps.push(mqttExchangeStep(mainLabel, built, result));
  }

  verifications.forEach((verification) => {
    steps.push(mqttExchangeStep(verification.label, verification.built, verification.result));
  });

  restorations.forEach((restoration) => {
    steps.push(mqttExchangeStep(restoration.label, restoration.built, restoration.result));
    if (restoration.confirmation) {
      steps.push(mqttExchangeStep(
        restoration.confirmation.label,
        restoration.confirmation.built,
        restoration.confirmation.result,
      ));
    }
  });
  return steps.filter(Boolean);
}

function mqttExchangeStep(label, built, result) {
  const published = result?.published || {};
  return {
    kind: "mqtt",
    label: label || "MQTT 请求",
    sent: {
      topic: published.topic || built?.topic || "",
      payload: published.payload || built?.payload || {},
    },
    replyTopic: result?.replyTopic || "access_device/v1/cmd/reply",
    received: result?.received || [],
    elapsedMs: Number(result?.elapsedMs || 0),
    error: result?.error || "",
  };
}

function judgePreparations(preparations) {
  for (const preparation of preparations) {
    const sentPayload = preparation.result?.published?.payload || preparation.built?.payload;
    const codes = preparation.acceptableCodes || ["000000"];
    const verdicts = codes.map((code) => judgeResult(preparation.result || {}, sentPayload, code));
    const replyPassed = verdicts.some((verdict) => verdict.passed);
    if (!replyPassed) {
      const actual = verdicts[0]?.code || "无回复";
      return {
        passed: false,
        ...verdictFields(verdicts[0] || {}, preparation.label || "准备", "execution-error"),
        code: actual === "无回复" ? "" : actual,
        message: `${preparation.label}失败：期望 ${state.protocol === "ble" ? "status" : "code"}=${codes.join("/")}，实际 ${actual}；${verdicts[0]?.message || "未提供判定说明"}`,
      };
    }
    if (preparation.confirmation) {
      const confirmation = preparation.confirmation;
      const confirmPayload = confirmation.result?.published?.payload || confirmation.built?.payload;
      const confirmReply = judgeResult(confirmation.result || {}, confirmPayload, state.protocol === "ble" ? "0x00" : "000000");
      const confirmData = confirmReply.passed
        ? state.protocol === "ble" ? judgeBleVerificationData(confirmation) : judgeVerificationData(confirmation)
        : confirmReply;
      if (!confirmReply.passed || !confirmData.passed) {
        return {
          passed: false,
          ...verdictFields(confirmReply.passed ? confirmData : confirmReply, confirmation.label || "回查"),
          code: confirmReply.code || "",
          message: `${confirmation.label}失败：${confirmReply.passed ? confirmData.message : confirmReply.message}`,
        };
      }
      continue;
    }
  }
  return { passed: true };
}

function judgeRestorations(restorations) {
  for (const restoration of restorations) {
    const sentPayload = restoration.result?.published?.payload || restoration.built?.payload;
    const codes = restoration.acceptableCodes || [state.protocol === "ble" ? "0x00" : "000000"];
    const verdicts = codes.map((code) => judgeResult(restoration.result || {}, sentPayload, code));
    const replyPassed = verdicts.some((verdict) => verdict.passed);
    if (!replyPassed) {
      const actual = verdicts[0]?.code || "无回复";
      return {
        passed: false,
        ...verdictFields(verdicts[0] || {}, restoration.label || "恢复", "execution-error"),
        code: actual === "无回复" ? "" : actual,
        message: `${restoration.label}失败：期望 ${state.protocol === "ble" ? "status" : "code"}=${codes.join("/")}，实际 ${actual}；${verdicts[0]?.message || "未提供判定说明"}`,
      };
    }
    if (restoration.confirmation) {
      const confirmation = restoration.confirmation;
      const confirmPayload = confirmation.result?.published?.payload || confirmation.built?.payload;
      const confirmReply = judgeResult(
        confirmation.result || {},
        confirmPayload,
        state.protocol === "ble" ? "0x00" : "000000",
      );
      const confirmData = confirmReply.passed
        ? state.protocol === "ble" ? judgeBleVerificationData(confirmation) : judgeVerificationData(confirmation)
        : confirmReply;
      if (!confirmReply.passed || !confirmData.passed) {
        return {
          passed: false,
          ...verdictFields(confirmReply.passed ? confirmData : confirmReply, confirmation.label || "回查"),
          code: confirmReply.code || "",
          message: `${confirmation.label}失败：${confirmReply.passed ? confirmData.message : confirmReply.message}`,
        };
      }
    }
  }
  return { passed: true };
}

function addMonitorRecords(items, result) {
  if (!result.ok || !(result.received || []).length) {
    addMonitorStatusRecord(items, result);
    return;
  }

  const matches = [];
  for (const message of result.received || []) {
    const item = bestMonitorMatch(message, items);
    if (item) {
      matches.push({ item, message });
    }
  }

  if (!matches.length) {
    addMonitorStatusRecord(items, result, "收到设备上报，但未匹配到已选择的测试项");
    return;
  }

  matches.forEach(({ item, message }) => addMonitorRecord(item, result, message));
}

async function addLiveMonitorRecords(items, result) {
  const matches = [];
  const completedIds = new Set(state.records.map((record) => record.caseId).filter(Boolean));
  for (const message of result.received || []) {
    const key = `${message.topic}|${message.raw || JSON.stringify(message.payload || {})}`;
    if (state.seenLiveMessages.has(key)) continue;
    state.seenLiveMessages.add(key);
    const pendingItems = items.filter((item) => !completedIds.has(item.id));
    const item = bestMonitorMatch(message, pendingItems);
    if (item) {
      matches.push({ item, message });
      completedIds.add(item.id);
    }
  }
  matches.forEach(({ item, message }) => addMonitorRecord(item, result, message));
  if (matches.length) {
    const completed = new Set(state.records.map((record) => record.caseId).filter(Boolean)).size;
    if (completed >= items.length) {
      await stopLiveListen({ silent: true });
      const failed = state.records.filter(record => record.status === '失败').length;
      setStatus(`上报测试完成：${completed}/${items.length} 项，失败 ${failed} 项`, failed ? 'bad' : 'ok');
    } else {
      setStatus(`监听中：已完成 ${completed}/${items.length} 项，无超时限制`, "ok");
    }
  }
}

function addMonitorRecord(item, result, matchedMessage) {
  const ble = state.protocol === "ble";
  const record = {
    id: `${Date.now()}-${state.records.length + 1}`,
    caseId: item?.id || "",
    protocol: state.protocol,
    time: new Date().toLocaleString(),
    name: item?.title || item?.cmd || "",
    category: item?.category || "",
    cmd: item?.cmd || "",
    uuid: ble ? fields.bleDeviceSelect.value || fields.bleSearchSn.value.trim() || "BLE" : fields.uuid.value.trim(),
    status: matchedMessage.eventVerdict?.resultCategory === 'not-observed' ? '已跳过' : matchedMessage.eventVerdict ? (matchedMessage.eventVerdict.passed ? '成功' : '失败') : '成功',
    message: matchedMessage.eventVerdict?.message || '已匹配设备上报',
    replyCode: "",
    elapsedMs: result.elapsedMs || 0,
    broker: ble ? maskBroker(buildBleConfig()) : maskBroker(protocolMqttConnection()),
    sent: matchedMessage.ack || {
      topic: ble ? result.listenTopic || "BLE Notify" : result.listenTopic || "access_device/v1/event",
      payload: {
        说明: "监听设备真实上报",
        期望cmd: item?.cmd || "",
        期望数据: item?.matchData || {},
      },
    },
    replyTopic: ble ? firstBleOuterFrame([matchedMessage]) || "按 BLE Notify 帧判断" : matchedMessage.ack?.topic || (item?.eventContract?.ackRequired === false ? '协议无需回复' : '本次仅监听'),
    platformReply: matchedMessage.ack || null,
    received: [matchedMessage],
    error: result.error || "",
  };
  appendResultRecord(record);
}

function addMonitorStatusRecord(items, result, message) {
  const ble = state.protocol === "ble";
  const record = {
    id: `${Date.now()}-${state.records.length + 1}`,
    caseId: "",
    protocol: state.protocol,
    time: new Date().toLocaleString(),
    name: items?.[0]?.category ? `${items[0].category}监听` : "上报监听",
    category: items?.[0]?.category || "上报监听",
    cmd: "event",
    uuid: ble ? fields.bleDeviceSelect.value || fields.bleSearchSn.value.trim() || "BLE" : fields.uuid.value.trim(),
    status: "失败",
    message: message || result.error || "监听窗口内未收到设备上报",
    resultCategory: result.error || !result.ok ? "execution-error" : (result.received || []).length ? "verification-mismatch" : "no-reply",
    resultStage: "上报监听",
    replyCode: "",
    elapsedMs: result.elapsedMs || 0,
    broker: ble ? maskBroker(buildBleConfig()) : maskBroker(protocolMqttConnection()),
    sent: {
      topic: ble ? result.listenTopic || "BLE Notify" : result.listenTopic || "access_device/v1/event",
      payload: {
        说明: "监听设备真实上报",
        已选择项: (items || []).map((item) => item.title),
      },
    },
    replyTopic: ble ? "按 BLE Notify 帧判断" : "无需回复，按设备上报数据判断",
    received: result.received || [],
    error: result.error || "",
  };
  appendResultRecord(record);
}

function appendResultRecord(record) {
  record.message = String(record?.message || (record?.status === "成功" ? "符合用例预期" : "未提供失败原因"));
  record.replyCode = String(record?.replyCode || "");
  record.received = Array.isArray(record?.received) ? record.received : [];
  record.resultCategory = resultCategory(record);
  state.records.push(record);
  renderSummary();
}

function renderSummary() {
  const summary = reportSummary();
  fields.summaryText.innerHTML = `
    <span><strong>${summary.total}</strong> 总数</span>
    <span class="ok"><strong>${summary.passed}</strong> 成功</span>
    <span class="bad"><strong>${summary.failed}</strong> 失败<small>其中未回复 ${summary.noReply}</small></span>
    <span class="warn"><strong>${summary.skipped + summary.notSupported + summary.blocked + (summary.manualVerification || 0)}</strong> 其他结果<small>待人工验证 ${summary.manualVerification || 0} · 跳过 ${summary.skipped} · 不支持 ${summary.notSupported} · 阻止 ${summary.blocked}</small></span>
  `;
  renderRows();
}

function renderRows(selectedId, options = {}) {
  const activeId = selectedId || state.selectedRecordId;
  const previousScrollTop = fields.resultRows.scrollTop;
  fields.resultRows.innerHTML = "";
  [...state.records].reverse().forEach((record) => {
    const labels = verificationLabels(record);
    const row = document.createElement("button");
    row.className = `result-row ${recordStatusClass(record.status)} ${record.id === activeId ? "active" : ""}`;
    row.type = "button";
    row.innerHTML = `
      <span>${escapeHtml(record.name)}</span>
      <strong ${labels ? `data-verification-state="${record.protocolVerdict ? record.protocolVerdict.passed ? 'passed' : 'failed' : 'pending'}"` : ''}>${escapeHtml(labels?.protocol || resultCategoryLabel(record))}</strong>
      ${labels ? `<small class="functional-verdict">功能验证：${escapeHtml(labels.functional)}</small>` : ''}
      <small>${escapeHtml(record.message)} · ${record.elapsedMs}ms · 收到 ${record.received.length}</small>
    `;
    row.addEventListener("click", () => {
      const scrollTop = fields.resultRows.scrollTop;
      state.selectedRecordId = record.id;
      renderRows(record.id);
      fields.resultRows.scrollTop = scrollTop;
      renderDetail(record);
    });
    fields.resultRows.appendChild(row);
  });
  if (options.scrollTop) {
    fields.resultRows.scrollTop = 0;
  } else {
    fields.resultRows.scrollTop = previousScrollTop;
  }
}

function isBleRecord(record) {
  return record?.protocol === "ble" || record?.sent?.payload?.innerRawHex || String(record?.sent?.topic || "").startsWith("BLE ");
}

function setDetailMode(ble) {
  fields.sentPayloadLabel.textContent = ble ? "发送帧解析" : "完整执行流程";
  fields.receivedPayloadLabel.classList.add("hidden");
  fields.receivedPayload.classList.add("hidden");
}

function formatMqttTimeline(record) {
  const timeline = Array.isArray(record?.timeline) && record.timeline.length
    ? record.timeline
    : [{
        kind: "mqtt",
        label: record?.name || record?.cmd || "MQTT 请求",
        sent: record?.sent || {},
        replyTopic: record?.replyTopic || "",
        received: record?.received || [],
        elapsedMs: Number(record?.elapsedMs || 0),
        error: record?.error || "",
      }];
  return timeline.map((step, index) => {
    const lines = [`步骤 ${index + 1}｜${step.label || "未命名步骤"}`];
    if (step.kind === "mqtt") {
      lines.push(formatMqttExchange(step));
    } else if (step.kind === "ble") {
      lines.push("类型：BLE 指令/回复");
      lines.push(`发送目标：${step.sent?.topic || "-"}`);
      lines.push(`完整发送帧：${step.sent?.payload?.rawHex || "-"}`);
      lines.push(`接收目标：${step.replyTopic || "-"}`);
      lines.push(`接收数据（${(step.received || []).length} 条，${Number(step.elapsedMs || 0)} ms）：`);
      lines.push(JSON.stringify(step.received || [], null, 2));
      if (step.error) lines.push(`错误：${step.error}`);
    } else if (step.kind === "bleStatus") {
      lines.push(`类型：BLE 连接（${step.status || "-"}）`);
      lines.push(typeof step.detail === "string" ? step.detail : JSON.stringify(step.detail || {}, null, 2));
    } else if (step.kind === "event") {
      lines.push("类型：MQTT 通行上报/监听事件");
      if (Array.isArray(step.received) && step.received.length) {
        lines.push("上报数据：");
        lines.push(JSON.stringify(step.received, null, 2));
      } else {
        lines.push(JSON.stringify(step.detail || {}, null, 2));
      }
    } else {
      lines.push(`类型：流程判定（${step.status || "-"}）`);
      lines.push(typeof step.detail === "string" ? step.detail : JSON.stringify(step.detail || {}, null, 2));
      if (step.errorCode) lines.push(`错误码：${step.errorCode}`);
      if (Number(step.peakLoad || 0) > 0) lines.push(`峰值负载：${Number(step.peakLoad)}`);
    }
    return lines.join("\n");
  }).join("\n\n────────────────────────────────────────\n\n");
}

function cleanBleActionLabel(label, fallback = "BLE 请求") {
  let text = String(label || fallback).trim();
  if (text.startsWith("BLE ")) text = text.slice(4).trim();
  if (text.startsWith("发送")) text = text.slice(2).trim();
  return text || fallback;
}

function bleReplyStatusFromFrame(rawHex) {
  const bytes = hexToBytes(rawHex);
  if (bytes.length < 11 || bytes[0] !== 0x55 || bytes[1] !== 0xAA || bytes[2] !== 0x0F) return "";
  return `0x${bytes[10].toString(16).padStart(2, "0").toUpperCase()}`;
}

function bleFrameExchanges(record) {
  const payload = record?.sent?.payload || {};
  const exchanges = [];
  const describeReply = (action, replyPayload, raw) => {
    const provisionMeaning = bleProvisionReplyMeaning(replyPayload, raw);
    if (provisionMeaning) return provisionMeaning;
    if (!replyPayload || typeof replyPayload !== "object") {
      const status = bleReplyStatusFromFrame(raw);
      return !raw
        ? `设备未返回${action}应答`
        : status === "0x00"
          ? `设备返回${action}成功（status=0x00）`
          : status
            ? `设备返回${action}失败（status=${status}）`
            : `设备返回${action}应答`;
    }
    if (replyPayload.networkEvent && typeof replyPayload.networkEvent === "object") {
      const event = replyPayload.networkEvent;
      const code = String(event.code || "");
      const text = String(event.text || code || "未知网络状态");
      return `设备上报${text}${code ? `（code=${code}）` : ""}`;
    }
    const status = String(replyPayload.status || bleReplyStatusFromFrame(raw));
    const statusText = String(replyPayload.statusText || "");
    const emptyQuery = bleEmptyQueryMessage(replyPayload);
    const meaning = emptyQuery ? `设备返回${action}：${emptyQuery}` : status === "0x00"
      ? `设备返回${action}成功（status=0x00）`
      : status
        ? `设备返回${action}失败（status=${status}${statusText ? `，${statusText}` : ""}）`
        : `设备返回${action}应答`;
    const plain = formatBlePlain(replyPayload)
      .split("\n")
      .map((line) => line.trim())
      .filter((line) => line && line !== "(无)")
      .join("；");
    return plain ? `${meaning}；${plain}` : meaning;
  };
  const add = (label, sent, reply, replyPayloads = [], options = {}) => {
    const replies = (Array.isArray(reply) ? reply : [reply]).filter(Boolean);
    if (!sent && !replies.length && !options.allowEmpty) return;
    const action = cleanBleActionLabel(label, record?.name || "BLE 请求");
    const payloads = Array.isArray(replyPayloads) ? replyPayloads : [replyPayloads];
    const genericError = payloads.find(
      (item) => item?.command === "0xFF" && item?.status && item.status !== "0x00",
    );
    const successfulBusiness = payloads.find(
      (item) => item?.command !== "0xFF" && item?.status === "0x00",
    );
    let replyMeaning;
    if (options.replyMeaning) {
      replyMeaning = options.replyMeaning;
    } else if (genericError && successfulBusiness && !payloads.some((item) => item?.command === "0x17" || item?.networkEvent)) {
      const plain = formatBlePlain(successfulBusiness)
        .split("\n")
        .map((line) => line.trim())
        .filter((line) => line && line !== "(无)")
        .join("；");
      replyMeaning = `设备返回${action}成功（status=0x00）${plain ? `；${plain}` : ""}`;
    } else {
      replyMeaning = replies.length
        ? replies.map((raw, index) => describeReply(action, payloads[index], raw)).join("；")
        : options.waitReply === false
          ? "该中间数据包按协议允许无应答"
          : describeReply(action, null, "");
    }
    if (options.error) replyMeaning = `${replyMeaning}；错误=${options.error}`;
    exchanges.push({
      label: `发送${action}`,
      sent: sent || "",
      reply: replies.join("\n完整返回帧: "),
      sentMeaning: options.sentMeaning || `平台向设备发送${action}指令`,
      replyMeaning,
    });
  };

  const caseRetry = payload.caseRetry;
  if (caseRetry?.attempted) {
    const first = caseRetry.attempts?.[0] || {};
    const firstPayload = first.result?.published?.payload || first.built?.payload || {};
    const firstReplies = bleReplyPayloads(first.result?.received || []);
    add(
      `首次执行：${record?.name || "BLE 请求"}`,
      firstPayload.rawHex || "",
      firstReplies.map((item) => item.outerRawHex || item.rawHex).filter(Boolean),
      firstReplies,
      {
        allowEmpty: true,
        error: caseRetry.reason || first.result?.error || "",
      },
    );

  }

  (payload.preparations || []).forEach((item) => {
    const stagePayloads = bleStageReplyPayloads(record?.received, item.label);
    add(item.label || "准备请求", item.sentFrame, item.receivedFrame, stagePayloads);
  });

  if (payload.connectionRecovery && typeof payload.connectionRecovery === "object") {
    const recovery = payload.connectionRecovery;
    const reason = recovery.reason || recovery.error || "BLE 会话异常";
    add(
      "执行前 BLE 自动重连",
      "",
      "",
      [],
      {
        allowEmpty: true,
        status: recovery.status || "",
        error: recovery.status === "ok" ? "" : reason,
        elapsedMs: recovery.elapsedMs,
        replyMeaning: recovery.status === "ok"
          ? `执行前检测到 ${reason}，BLE 已重新扫描、连接、订阅 Notify 并认证`
          : "执行前 BLE 自动重连未完成",
        sentMeaning: "工具执行 BLE 连接恢复流程",
      },
    );
  }

  const allExecutionSteps = Array.isArray(payload.steps) ? payload.steps : [];
  const resourceSteps = record?.cmd === "0xA4"
    || payload.resourceMetadata
    || allExecutionSteps.some((item) => item?.sentFrame)
    ? allExecutionSteps
    : [];
  const connectionSteps = resourceSteps.length ? [] : allExecutionSteps;
  const resourceMetadata = payload.resourceMetadata;
  if (resourceSteps.length && resourceMetadata && typeof resourceMetadata === "object") {
    add(
      "资源文件校验",
      "",
      "",
      [],
      {
        allowEmpty: true,
        sentMeaning: `工具读取资源文件 ${resourceMetadata.name || "(未记录文件名)"}，类型=0x${Number(resourceMetadata.fileType || 0).toString(16).padStart(2, "0").toUpperCase()}，大小=${resourceMetadata.size || 0} 字节，MD5=${resourceMetadata.md5 || ""}`,
        replyMeaning: `文件目标版本=${resourceMetadata.expectedVersion || "(非固件资源)"}`,
      },
    );
  }
  resourceSteps.forEach((item) => {
    const sentFrame = item?.sentFrame || item?.payload || {};
    const replyPayloads = bleReplyPayloads(item?.received || []);
    add(
      item?.label || "资源传输步骤",
      typeof sentFrame === "object" ? sentFrame.rawHex : sentFrame,
      replyPayloads.map((entry) => entry.outerRawHex || entry.rawHex).filter(Boolean),
      replyPayloads,
      {
        allowEmpty: true,
        waitReply: item?.waitReply,
        status: item?.status || "",
        error: item?.error || "",
        elapsedMs: item?.elapsedMs,
        pushIntervalMs: item?.pushIntervalMs,
      },
    );
  });

  if (!resourceSteps.length && payload.rawHex) {
    const mainPayloads = bleStageReplyPayloads(record?.received, "主请求回复");
    add(
      record?.name || "主请求",
      payload.rawHex,
      mainPayloads.map((item) => item.outerRawHex || item.rawHex).filter(Boolean),
      mainPayloads,
    );
  }
  connectionSteps.forEach((item) => {
    add(
      item?.label || "BLE 后续流程",
      "",
      "",
      [],
      {
        allowEmpty: true,
        status: item?.status || "",
        elapsedMs: item?.elapsedMs,
        sentMeaning: "工具执行设备恢复后的 BLE 连接流程",
        replyMeaning: item?.status === "ok" ? "BLE 已重新扫描、连接、订阅 Notify 并认证" : "BLE 后续流程未完成",
      },
    );
  });

  if (Array.isArray(payload.verifications) && payload.verifications.length) {
    payload.verifications.forEach((item) => {
      add(
        item.label || "验证请求",
        item.sentFrame,
        item.receivedFrame,
        bleStageReplyPayloads(record?.received, item.label),
      );
    });
  }
  if (Array.isArray(payload.restorations) && payload.restorations.length) {
    payload.restorations.forEach((item) => {
      add(
        item.label || "恢复请求",
        item.sentFrame,
        item.receivedFrame,
        bleStageReplyPayloads(record?.received, item.label),
      );
      if (item.confirmationSentFrame || item.confirmationReceivedFrame) {
        add(
          `${item.label || "恢复请求"}确认`,
          item.confirmationSentFrame,
          item.confirmationReceivedFrame,
          bleStageReplyPayloads(record?.received, `${item.label || "恢复请求"}后回查确认`),
        );
      }
    });
  }
  if (caseRetry?.attempted) {
    add(
      "自动重试最终结果",
      "",
      "",
      [],
      {
        allowEmpty: true,
        sentMeaning: "工具已完成第 2 次完整用例执行",
        replyMeaning: record?.status === "成功"
          ? `第 2 次执行成功：${record?.message || "用例通过"}`
          : `第 2 次执行失败：${record?.message || record?.error || "用例未通过"}`,
      },
    );
  }
  return exchanges;
}

function formatBleSent(record) {
  const lines = bleFrameExchanges(record).map((item, index) => [
    `#${index + 1} ${item.label}`,
    `完整发送帧: ${item.sent || "无"}`,
    `解析：${item.sentMeaning}`,
    "",
    `完整返回帧: ${item.reply || "无"}`,
    `解析：${item.replyMeaning}`,
  ].join("\n"));
  return lines.length ? lines.join("\n\n") : "无发送/返回帧";
}

function formatBleTlv(tlv, payload = null) {
  if (!Array.isArray(tlv) || !tlv.length) return "  (无)";
  return tlv
    .map((item) => {
      const plain = blePlainText(payload, item);
      return `  ${item.tag || "-"} ${bleTagName(item.tag)}  L=${item.length ?? "-"}  V=${item.valueHex || "(空)"}${plain ? `  明文="${plain}"` : item.valueText ? `  文本="${item.valueText}"` : ""}`;
    })
    .join("\n");
}

function formatBlePlain(payload) {
  if (Array.isArray(payload?.businessLines)) {
    const business = payload.businessLines
      .filter((line) => String(line || "").trim())
      .map((line) => `  ${line}`)
      .join("\n");
    return business || "  (无)";
  }
  const structured = formatBleStructuredPlain(payload);
  if (structured) return structured;
  const lines = (payload?.tlv || [])
    .map((item) => {
      const plain = blePlainText(payload, item);
      return plain ? `  ${plain}` : `  ${item.tag || "-"}：原始值 ${item.valueHex || "(空)"}`;
    })
    .filter(Boolean);
  return lines.length ? lines.join("\n") : "  (无)";
}

function flattenBleReceived(received) {
  const output = [];
  (received || []).forEach((item) => {
    if (Array.isArray(item?.messages)) {
      output.push(...flattenBleReceived(item.messages));
    } else {
      output.push(item);
    }
  });
  return output;
}

function bleReplyPayloads(received) {
  return flattenBleReceived(received)
    .map((item) => item?.payload)
    .filter((payload) => payload && typeof payload === "object");
}

function bleStageReplyPayloads(received, stage) {
  const staged = (received || []).filter((item) => item?.阶段 === stage);
  if (staged.length) return bleReplyPayloads(staged);
  const direct = (received || []).filter((item) => !item?.阶段);
  return bleReplyPayloads(direct);
}

function formatBleReceived(received) {
  const messages = flattenBleReceived(received);
  if (!messages.length) return "未收到 BLE Notify";
  return messages
    .map((item, index) => {
      const payload = item?.payload || {};
      if (payload && typeof payload === "object") {
        const lines = [
          `#${index + 1}`,
          `命令字: ${payload.command || "-"}`,
          `状态: ${payload.status || "-"}`,
          `数据区: ${payload.dataHex || "(空)"}`,
          `TLV:\n${formatBleTlv(payload.tlv, payload)}`,
          `明文转换:\n${formatBlePlain(payload)}`,
          `内层返回帧: ${payload.rawHex || "-"}`,
          `完整返回帧: ${payload.outerRawHex || payload.rawHex || "-"}`,
          `BCC: ${payload.outerBcc || "-"}`,
        ];
        if (payload.error) lines.splice(2, 0, `解析错误: ${payload.error}`);
        return lines.join("\n");
      }
      return `#${index + 1}\n原始接收: ${String(payload || "")}`;
    })
    .join("\n\n");
}

function renderDetail(record) {
  const bleMode = record ? isBleRecord(record) : state.protocol === "ble";
  setDetailMode(bleMode);
  if (!record) {
    fields.detailTitle.textContent = "暂无结果";
    fields.sentPayload.textContent = "{}";
    fields.receivedPayload.textContent = "[]";
    return;
  }
  fields.detailTitle.textContent = `${verificationLabels(record)?.protocol || resultCategoryLabel(record)} · ${record.name}${record.replyCode ? ` · code=${record.replyCode}` : ""}`;
  if (bleMode) {
    fields.sentPayload.textContent = `${resultDiagnosticText(record)}\n\n${formatBleSent(record)}`;
    fields.receivedPayload.textContent = "";
    return;
  }
  fields.sentPayload.textContent = `${resultDiagnosticText(record)}\n\n${formatMqttTimeline(record)}`;
  fields.receivedPayload.textContent = "";
}

function firstBleOuterFrame(received) {
  const messages = flattenBleReceived(received);
  const found = messages.find((item) => item?.payload?.outerRawHex || item?.payload?.rawHex);
  return found?.payload?.outerRawHex || found?.payload?.rawHex || "";
}

async function exportReport() {
  if (!state.records.length) {
    setStatus("暂无结果可导出", "warn");
    return;
  }
  const response = await postJson("/api/report", {
    protocol: state.protocol,
    suite: state.reportSuite || suiteLabel(),
    summary: reportSummary(),
    records: state.records,
  });
  if (response.ok) {
    setStatus(`只读报告已导出：${response.html}`, "ok");
    if (response.viewUrl) {
      const link = document.createElement("a");
      link.href = response.viewUrl;
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = "打开 HTML 报告";
      fields.status.append(" ", link);
    }
  } else {
    setStatus(response.error || "报告导出失败", "bad");
  }
}

function clearReport() {
  state.records = [];
  state.plannedTotal = 0;
  state.selectedRecordId = "";
  state.reportSuite = "";
  resetExecutionLog();
  renderSummary();
  renderDetail(null);
  setStatus("结果已清空", "ok");
}

function reportSummary() {
  return summarizeResults(state.records, state.plannedTotal);
}

function judgeResult(result, sentPayload, expectedCode = "000000") {
  if (!result.ok) {
    if (result.sent === false && ["blocked", "not-supported", "skipped"].includes(result.status)) {
      return { passed: false, resultCategory: result.status, resultStage: "型号能力检查", code: "", message: result.error || "未发送设备指令" };
    }
    return { passed: false, resultCategory: "execution-error", code: "", message: result.error || "执行失败" };
  }
  if (result?.upgradeSkipped) return upgradeSkippedVerdict(result);
  const received = result.received || [];
  if (String(expectedCode) === "NO_REPLY") {
    return received.length
      ? { passed: false, resultCategory: "verification-mismatch", code: "", diagnosticExpected: "无应答", diagnosticActual: "收到回复", message: "期望中间资源包无应答，但收到了回复" }
      : { passed: true, code: "NO_REPLY", message: "中间资源包按预期无应答" };
  }
  if (!received.length) {
    return { passed: false, resultCategory: "no-reply", code: "", diagnosticExpected: String(expectedCode), diagnosticActual: "无回复", message: "未收到回复" };
  }

  if (state.protocol === "ble") {
    const expected = expectedBleStatuses(expectedCode);
    const payload = selectBleReplyPayload(bleReplyPayloads(received), sentPayload?.command, expected);
    if (!payload) {
      return { passed: false, resultCategory: "malformed-reply", code: "", message: "BLE 回复未解析出 status" };
    }
    const status = String(payload.status);
    const command = normalizeBleTag(sentPayload?.command);
    const sentDataHex = normalizeHexText(sentPayload?.dataHex);
    const replyDataHex = normalizeHexText(payload.dataHex);
    // 查询 APP 绑定状态允许后端识别到的短帧（0500）表示未绑定；
    // 普通回包必须包含 TLV 05，避免把任意 status=0x00 当成成功。
    if (command === "0x01" && sentDataHex === "0500") {
      if (payload.shortUnboundReply === true && expected.includes("0x00")) return { passed: true, code: status, message: "APP 未绑定" };
      if (!expected.includes(normalizeBleStatus(status))) {
        return { passed: false, resultCategory: "device-error", code: status, diagnosticExpected: expected.join(" / "), diagnosticActual: status, message: `期望 status=${expected}，实际 status=${status}` };
      }
      const bindingTlv = (payload.tlv || []).find((entry) => normalizeBleTag(entry.tag) === "0x05");
      const bindingValue = bleAppBindingState(bindingTlv);
      if (payload.command !== "0x01" || !bindingValue) {
        return { passed: false, resultCategory: "malformed-reply", code: status, message: bindingTlv ? "APP 绑定状态 TLV 05 长度或内容不符合已支持格式" : "APP 绑定状态回复缺少 TLV 05" };
      }
      const states = bleBindingStates(bindingTlv);
      const message = `APP ${states.app === "01" ? "已绑定" : "未绑定"}`;
      return { passed: true, code: status, message: states.device ? `${message}；设备${states.device === "01" ? "已绑定" : "未绑定"}` : message };
    }
    // APP 绑定/解绑（0x02）必须回显发送的数据区，防止仅凭 status=0x00 判定成功。
    if (command === "0x02" && /^01011[01]0206[0-9a-f]{12}$/i.test(sentDataHex) && normalizeBleStatus(status) === "0x00") {
      if (!expected.includes(normalizeBleStatus(status))) {
        return { passed: false, resultCategory: "device-error", code: status, diagnosticExpected: expected.join(" / "), diagnosticActual: status, message: `期望 status=${expected}，实际 status=${status}` };
      }
      if (payload.command !== "0x02" || replyDataHex !== sentDataHex) {
        return { passed: false, resultCategory: "verification-mismatch", code: status, diagnosticExpected: sentDataHex, diagnosticActual: replyDataHex || "(空)", message: `APP 绑定回包数据区未回显，期望 ${sentDataHex}，实际 ${replyDataHex || "(空)"}` };
      }
    }
    if (expected.includes(normalizeBleStatus(status))) {
      return { passed: true, code: status, message: `按预期返回 status=${status}` };
    }
    return { passed: false, resultCategory: "device-error", code: status, diagnosticExpected: expected.join(" / "), diagnosticActual: status, message: `期望 status=${expected}，实际 status=${status}` };
  }

  const serialNo = sentPayload?.serialNo;
  const matched = serialNo
    ? received.filter((item) => item?.payload && typeof item.payload === "object" && serialMatches(serialNo, item.payload.serialNo))
    : received;
  const candidates = matched.length ? matched : received;
  const payloadWithCode = candidates.find((item) => item?.payload && typeof item.payload === "object" && "code" in item.payload);

  if (!payloadWithCode) {
    return { passed: false, resultCategory: "malformed-reply", code: "", message: "回复缺少 code" };
  }

  const code = String(payloadWithCode.payload.code);
  const expected = String(expectedCode || "000000");
  const actualLabel = resultCodeLabel(code);
  const expectedLabel = resultCodeLabel(expected);
  if (code === expected) {
    return { passed: true, code, message: `按预期返回 code=${code}${actualLabel}` };
  }
  return { passed: false, resultCategory: "device-error", code, diagnosticExpected: expected, diagnosticActual: code, message: `期望 code=${expected}${expectedLabel}，实际 code=${code}${actualLabel}` };
}

function normalizeBleStatus(value) {
  return automationJudgement.normalizeBleStatus(value);
}

function expectedBleStatuses(value) {
  return automationJudgement.expectedBleStatuses(value);
}

function resultCodeLabel(code) {
  const message = RESULT_CODE_MESSAGES[String(code)];
  if (message) return `（${message}）`;
  if (/^2\d{5}$/.test(String(code))) return "（参数异常）";
  if (/^3\d{5}$/.test(String(code))) return "（其他异常）";
  return "（未定义结果码）";
}

function judgeClosure(verifications) {
  for (const verification of verifications) {
    const sentPayload = verification.result?.published?.payload || verification.built?.payload;
    const replyVerdict = judgeResult(verification.result || {}, sentPayload, verification.expected?.code || "000000");
    if (!replyVerdict.passed) {
      return { ...replyVerdict, resultStage: verification.label || "回查", message: `${verification.label}失败：${replyVerdict.message}` };
    }
    const dataVerdict = state.protocol === "ble" ? judgeBleVerificationData(verification) : judgeVerificationData(verification);
    if (!dataVerdict.passed) {
      return { ...dataVerdict, ...verdictFields(dataVerdict, verification.label || "回查"), code: replyVerdict.code, message: `${verification.label}失败：${dataVerdict.message}` };
    }
  }
  const upgrade = verifications.find((verification) => verification.kind === "upgradeVersion");
  if (upgrade) {
    const duringUpgrade = verifications.find((verification) => verification.kind === "duringUpgradeCode");
    const busyMessage = duringUpgrade ? `，升级期间其他指令按预期返回 code=${duringUpgrade.expected.code}` : "";
    const completionMessage = upgrade.expected.completionEvents
      .map((event) => event.cmd === "alarm" ? "升级成功告警" : "设备连接上报")
      .join("和");
    return { passed: true, code: "000000", message: `升级完成${busyMessage}，已收到${completionMessage}，${upgrade.expected.key}=${upgrade.expected.value}，升级前后配置一致` };
  }
  if (state.protocol === "ble") {
    if (verifications.length) return { passed: true, code: "0x00", message: "status=0x00，闭环验证通过" };
    return { passed: true, code: "0x00", message: "status=0x00" };
  }
  if (verifications.length) return { passed: true, code: "000000", message: "code=000000，闭环验证通过" };
  return { passed: true, code: "000000", message: "code=000000" };
}

function judgeCaseData(item, request, result) {
  if (state.protocol === "ble") {
    if (request.customCommand) return judgeCustomBleData(request, result);
    return judgeBleCaseData(item, request, result);
  }
  if (request.customCommand) {
    const payload = firstReplyPayload(result.received || [], result.published?.payload?.serialNo);
    if (!request.customExpectedDataConfigured) {
      return { passed: true, code: payload?.code || request.expectedCode, message: `code=${payload?.code || request.expectedCode}，自定义协议回复成功` };
    }
    const mismatches = jsonSubsetMismatches(payload?.data, request.customExpectedData);
    return mismatches.length
      ? { passed: false, code: payload?.code || request.expectedCode, message: `自定义协议回复 data 不符合预期：${mismatches.join("；")}` }
      : { passed: true, code: payload?.code || request.expectedCode, message: `code=${payload?.code || request.expectedCode}，回复 data 子集校验通过` };
  }
  const payload = firstReplyPayload(result.received || [], result.published?.payload?.serialNo);
  const data = payload?.data;
  if (request.expectEmptyPermissionData) {
    const entries = permissionEntries(data);
    if (!entries) {
      return {
        passed: false,
        code: payload?.code || request.expectedCode,
        resultCategory: "malformed-reply",
        message: "type 异常查询权限返回成功，但缺少可识别的权限列表",
      };
    }
    return entries.length
      ? {
          passed: false,
          code: payload?.code || request.expectedCode,
          message: `type 异常查询权限应返回空数据，实际返回 ${entries.length} 条权限`,
        }
      : {
          passed: true,
          code: payload?.code || request.expectedCode,
          message: `code=${payload?.code || request.expectedCode}，未查询到该异常 type 的权限，符合预期`,
        };
  }
  if (request.cmd === "getConfig" && request.allowInvalid) {
    return { passed: true, code: "000000", message: "code=000000，查询项不存在时返回空数据，符合预期" };
  }
  if (request.allowInvalid) {
    return {
      passed: true,
      code: payload?.code || request.expectedCode || "",
      message: `code=${payload?.code || request.expectedCode || ""}，异常参数按设备实际规则处理，符合预期`,
    };
  }
  if (request.cmd === "getPermission") {
    return judgePermissionQueryData(request, payload, data);
  }
  if (request.cmd === "control" && request.data?.command === 0) {
    const connected = hasExpectedMqttEvent(result, request);
    return connected
      ? { passed: true, code: payload?.code || "000000", message: "重启指令成功，且已收到设备重新连接上报" }
      : { passed: false, code: payload?.code || "000000", message: "重启指令已回复成功，但等待期间未收到设备连接上报" };
  }
  if (request.cmd === "upgradeFirmware") {
    const failure = mqttUpgradeFailureEvent(result, request);
    if (failure) {
      return {
        passed: false,
        code: payload?.code || "000000",
        message: `设备上报升级失败 alarm(type=5,value=${failure.payload.data.value})`,
      };
    }
    const completionName = expectedMqttEventNames(request).join("和");
    return hasExpectedMqttEvent(result, request)
      ? { passed: true, code: payload?.code || "000000", message: `升级指令成功，且已收到${completionName}` }
      : { passed: false, code: payload?.code || "000000", message: `升级指令已回复成功，但 ${request.eventTimeout} 秒内未收到${completionName}` };
  }
  if (request.cmd !== "getConfig") return { passed: true };
  const requested = request.data;

  if (requested === null || requested === undefined) {
    const missing = Object.entries(CONFIG_REQUIRED_FIELDS).flatMap(([sectionName, fields]) => {
      const sectionData = configSectionData(data, sectionName);
      if (!sectionData || typeof sectionData !== "object") return [sectionName];
      return fields.filter((field) => !hasOwn(sectionData, field)).map((field) => `${sectionName}.${field}`);
    });
    return missing.length
      ? { passed: false, resultCategory: "malformed-reply", code: payload?.code || "000000", message: `查询全部配置缺少：${missing.join("、")}` }
      : { passed: true, code: payload?.code || "000000", message: "code=000000，四大类配置字段完整" };
  }

  if (typeof requested !== "string") return { passed: true };
  const section = configSectionData(data, requested);
  if (!section || typeof section !== "object") {
    return { passed: false, resultCategory: "malformed-reply", code: payload?.code || "000000", message: `查询 ${requested} 成功返回，但未返回 ${requested} 数据` };
  }

  if (!Object.keys(section).length) {
    return { passed: false, code: payload?.code || "000000", message: `查询 ${requested} 成功返回，但 ${requested} 数据为空` };
  }

  const missingFields = (CONFIG_REQUIRED_FIELDS[requested] || []).filter((field) => !hasOwn(section, field));
  if (missingFields.length) {
    return { passed: false, resultCategory: "malformed-reply", code: payload?.code || "000000", message: `查询 ${requested} 缺少字段：${missingFields.join("、")}` };
  }

  if (request.expectedConfigKey) {
    let actual = extractConfigValue(data, request.expectedConfigKey);
    if ((actual === undefined || actual === null) && request.expectedConfigKey.includes(".")) {
      actual = extractConfigValue(section, request.expectedConfigKey.split(".").slice(1).join("."));
    }
    if (actual === undefined || actual === null || actual === "") {
      return { passed: false, resultCategory: "malformed-reply", code: payload?.code || "000000", message: `查询 ${requested} 成功返回，但缺少字段 ${request.expectedConfigKey}` };
    }
  }
  return { passed: true, code: payload?.code || "000000", message: "code=000000，业务数据校验通过" };
}

function judgeBleCaseData(item, request, result) {
  if (request.allowInvalid) return { passed: true };
  const payload = firstBlePayload(result.received || [], request.cmd);
  if (!payload) return { passed: false, resultCategory: "malformed-reply", code: "", message: "BLE 成功回复缺少解析数据" };
  if ((item?.id || request.caseId) === "devInfo.queryDeviceBindStatus") {
    const reply = judgeResult(result, { command: "0x01", dataHex: "0500" }, "0x00");
    if (!reply.passed) return reply;
    const binding = (payload.tlv || []).find(entry => normalizeBleTag(entry.tag) === "0x05");
    const actual = bleBindingStates(binding)?.device;
    return actual ? { passed: true, code: payload.status, message: actual === "01" ? "设备已绑定" : "设备未绑定" }
      : { passed: false, resultCategory: "malformed-reply", code: payload.status, message: "回复未提供设备绑定状态，需要完整的 14 字节绑定信息" };
  }
  if (item?.id === "devInfo.queryBindStatus") {
    return judgeResult(result, { command: "0x01", dataHex: "0500" }, "0x00");
  }
  const calibration = judgeBleCalibration(item?.id, payload);
  if (calibration) return calibration;
  const emptyQuery = bleEmptyQueryMessage(payload);
  if (emptyQuery) return { passed: true, code: payload.status, message: emptyQuery };
  if (item?.id === "restore.reboot") {
    const reconnected = (result.steps || []).some(
      (step) => step?.label === "设备重启后重新扫描连接并认证" && step?.status === "ok",
    );
    return reconnected
      ? { passed: true, code: payload.status || "0x00", message: `设备已重启并重新连接认证，操作回包 status=${payload.status || "0x00"}` }
      : { passed: false, code: payload.status || "", message: "收到设备重启操作回包，但未完成重新连接认证" };
  }
  if (item?.id === "restore.factoryConfig") {
    const operation = (payload.tlv || []).find((entry) => normalizeBleTag(entry.tag) === "0x01");
    return normalizeHexText(operation?.valueHex) === "01"
      ? { passed: true, code: payload.status || "0x00", message: `设备已返回恢复出厂配置操作确认，status=${payload.status || "0x00"}` }
      : { passed: false, code: payload.status || "", message: "设备重置回包未确认恢复出厂配置操作" };
  }
  if (item?.id === "wifi.scanOn" || item?.id === "wifi.scanOff") {
    const expected = item.id === "wifi.scanOn" ? "01" : "00";
    const actual = normalizeHexText(payload.dataHex);
    return actual === expected
      ? { passed: true, code: payload.status || "0x00", message: `status=0x00，WiFi 扫描已${expected === "01" ? "开启" : "关闭"}` }
      : { passed: false, code: payload.status || "0x00", message: `WiFi 扫描状态期望 ${expected}，实际 ${actual || "(空)"}` };
  }
  const wifiListVerdict = judgeBleWifiList(item?.id, payload);
  if (wifiListVerdict) return wifiListVerdict;
  const expectedTags = expectedBleTags(item);
  if (!expectedTags.length) {
    return { passed: true, code: payload.status || "0x00", message: "status=0x00，业务回复已解析" };
  }
  const actualTags = new Set((payload.tlv || []).filter((entry) => normalizeHexText(entry.valueHex)).map((entry) => normalizeBleTag(entry.tag)));
  const missing = expectedTags.filter((tag) => !actualTags.has(tag));
  if (missing.length) {
    return { passed: false, resultCategory: "malformed-reply", code: payload.status || "0x00", message: `status=0x00，但回复缺少 TLV ${missing.join("、")}` };
  }
  return { passed: true, code: payload.status || "0x00", message: `status=0x00，已返回 TLV ${expectedTags.join("、")}` };
}

function expectedBleTags(item) {
  if (!item || item.direction === "event") return [];
  if (item.id === "devInfo.queryAll") return ["0x01", "0x02", "0x05", "0x06", "0x07", "0x0B", "0x0D"];
  const match = Array.isArray(item.matchData) ? item.matchData : [];
  if (match.length && item.cmd === "0x07") return match.map((entry) => normalizeBleTag(entry.tag)).filter(Boolean);
  if (typeof item.matchData === "string" && item.cmd === "0x01") {
    const compact = item.matchData.replace(/\s+/g, "");
    if (compact.length === 4) return [`0x${compact.slice(0, 2).toUpperCase()}`];
  }
  return [];
}

function normalizeBleTag(value) {
  if (value === undefined || value === null || value === "") return "";
  const text = String(value).trim();
  if (/^0x[0-9a-f]+$/i.test(text)) return `0x${Number.parseInt(text.slice(2), 16).toString(16).padStart(2, "0").toUpperCase()}`;
  if (/^\d+$/.test(text)) return `0x${Number(text).toString(16).padStart(2, "0").toUpperCase()}`;
  return text;
}

function firstBlePayload(received, command = "") {
  const payloads = bleReplyPayloads(received);
  return selectBleReplyPayload(payloads, command, ["0x00"]) || payloads[0] || null;
}

function judgePermissionQueryData(request, payload, data) {
  if (data === null || data === undefined || typeof data !== "object") {
    return { passed: false, resultCategory: "malformed-reply", code: payload?.code || "000000", message: "查询权限成功返回，但缺少权限业务数据" };
  }
  const entries = permissionEntries(data);
  if (!entries) {
    return { passed: false, resultCategory: "malformed-reply", code: payload?.code || "000000", message: "查询权限成功返回，但缺少 content 权限列表" };
  }
  const requestedPage = request.data?.page;
  const requestedSize = request.data?.size;
  if (Number.isInteger(requestedPage) && hasOwn(data, "page") && Number(data.page) !== requestedPage) {
    return { passed: false, code: payload?.code || "000000", message: `查询页码期望 ${requestedPage}，实际 ${JSON.stringify(data.page)}` };
  }
  if (Number.isInteger(requestedSize) && entries.length > requestedSize) {
    return { passed: false, code: payload?.code || "000000", message: `查询返回 ${entries.length} 条，超过 size=${requestedSize}` };
  }
  const requestedCode = request.data?.code;
  if (!requestedCode) {
    if (request.expectPermissionData && permissionDataIsEmpty(data)) {
      return { passed: false, code: payload?.code || "000000", message: "查询权限成功返回，但准备好的权限未出现在查询结果中" };
    }
  } else {
    const matchingCodes = entries.filter((entry) => String(entry?.code ?? "") === String(requestedCode));
    if (requestedCode === "NO_SUCH_PERMISSION") {
      return matchingCodes.length
        ? { passed: false, code: payload?.code || "000000", message: "查询不存在的权限，但回复中仍包含该 code" }
        : { passed: true, code: payload?.code || "000000", message: "code=000000，确认不存在该权限" };
    }
    if (!matchingCodes.length) {
      return { passed: false, code: payload?.code || "000000", message: `查询权限成功返回，但未找到 code=${requestedCode}` };
    }
    if (entries.some((entry) => String(entry?.code ?? "") !== String(requestedCode))) {
      return { passed: false, code: payload?.code || "000000", message: `按 code=${requestedCode} 查询时返回了其他权限` };
    }
  }
  if (request.data?.type !== undefined) {
    const mismatched = entries.filter((entry) => Number(entry?.type) !== Number(request.data.type));
    if (mismatched.length) {
      return { passed: false, code: payload?.code || "000000", message: `按 type=${request.data.type} 查询时返回了其他类型权限` };
    }
  }
  if (requestedCode) {
    return { passed: true, code: payload?.code || "000000", message: `code=000000，已精确查询到权限 ${requestedCode}` };
  }
  if (request.data?.type !== undefined) {
    return { passed: true, code: payload?.code || "000000", message: `code=000000，返回权限均为 type=${request.data.type}` };
  }
  return { passed: true, code: payload?.code || "000000", message: `code=000000，已按 page=${requestedPage}、size=${requestedSize} 校验分页结果` };
}

function permissionEntries(data) {
  if (Array.isArray(data)) return data;
  for (const key of ["content", "items", "records", "list"]) {
    if (Array.isArray(data?.[key])) return data[key];
  }
  if (Array.isArray(data?.codes)) return data.codes.map((code) => ({ code }));
  if (Number(data?.total) === 0) return [];
  return null;
}

function hasAnyConfigSection(data, sections) {
  if (!data || typeof data !== "object") return false;
  return sections.some((section) => {
    const value = configSectionData(data, section);
    return value && typeof value === "object" && Object.keys(value).length > 0;
  });
}

function judgeBleVerificationData(verification) {
  const received = verification.result?.received || [];
  const expectedCommand = verification.request?.command ?? verification.request?.cmd ?? "";
  const payload = firstBlePayload(received, expectedCommand);
  if (!payload) return { passed: false, resultCategory: "malformed-reply", message: "验证回复为空" };
  const domainVerdict = judgeBleVerificationPayloads(
    bleReplyPayloads(received),
    verification.request,
    verification.kind,
    verification.expected,
  );
  if (domainVerdict) return domainVerdict;
  if (verification.kind === "bleStatusOnly") return { passed: true };
  const tlv = Array.isArray(payload.tlv) ? payload.tlv : [];
  if (verification.kind === "appBindingState") {
    if (payload.shortUnboundReply === true) {
      return verification.expected.valueHex === "00" ? { passed: true, message: "APP 未绑定" } : { passed: false, resultCategory: "verification-mismatch", message: "期望 APP 已绑定，实际未绑定" };
    }
    const binding = tlv.find((item) => normalizeBleTag(item.tag) === "0x05");
    const actual = bleAppBindingState(binding);
    return actual === verification.expected.valueHex ? { passed: true, message: actual === "01" ? "APP 已绑定" : "APP 未绑定" } : { passed: false, resultCategory: "verification-mismatch", message: `APP 绑定状态期望 ${verification.expected.valueHex}，实际 ${actual || "(缺失)"}` };
  }
  if (verification.kind === "bleTlvContains") {
    const actualTags = new Set(tlv.map((item) => normalizeBleTag(item.tag)));
    const missing = (verification.expected.expectedTags || []).map(normalizeBleTag).filter((tag) => !actualTags.has(tag));
    return missing.length ? { passed: false, resultCategory: "malformed-reply", message: `未找到 TLV ${missing.join("、")}` } : { passed: true };
  }
  const expectedTag = normalizeBleTag(verification.expected.tag);
  const actual = tlv.find((item) => normalizeBleTag(item.tag) === expectedTag);
  if (!actual) return { passed: false, resultCategory: "malformed-reply", message: `未找到 ${verification.expected.tag}` };
  if (verification.kind === "bleTlvExists") return { passed: true };
  const expectedHex = String(verification.expected.valueHex || "").replace(/\s+/g, "").toUpperCase();
  const actualHex = String(actual.valueHex || "").replace(/\s+/g, "").toUpperCase();
  return actualHex.startsWith(expectedHex) ? { passed: true } : { passed: false, message: `${verification.expected.tag} 期望 ${expectedHex}，实际 ${actualHex}` };
}

function normalizeHexText(value) {
  const normalized = String(value || "").replace(/[^0-9a-fA-F]/g, "").toUpperCase();
  return normalized.length % 2 === 0 ? normalized : "";
}

function judgeVerificationData(verification) {
  const payload = firstReplyPayload(verification.result?.received || [], verification.result?.published?.payload?.serialNo);
  const data = payload?.data;
  if (verification.kind === "upgradeVersion") {
    const actual = verificationConfigValue(data, verification.expected.key);
    const expected = String(verification.expected.value || "").trim();
    if (String(actual ?? "").trim() !== expected) {
      return { passed: false, message: `${verification.expected.key} 期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}` };
    }
    const changes = upgradeConfigChanges(verification.baseline, data, verification.expected.key);
    return changes.length
      ? { passed: false, message: `升级后配置发生变化：${changes.slice(0, 8).join("；")}` }
      : { passed: true };
  }
  if (verification.kind === "configEquals") {
    const actual = verificationConfigValue(data, verification.expected.key);
    return valuesEqual(actual, verification.expected.value)
      ? { passed: true }
      : { passed: false, message: `${verification.expected.key} 期望 ${JSON.stringify(verification.expected.value)}，实际 ${JSON.stringify(actual)}` };
  }
  if (verification.kind === "configSubsetEquals") {
    for (const [key, expected] of Object.entries(verification.expected.values || {})) {
      const actual = verificationConfigValue(data, key);
      if (!valuesEqual(actual, expected)) {
        return { passed: false, message: `${key} 期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}` };
      }
    }
    return { passed: true };
  }
  if (verification.kind === "configTime") {
    const actual = Number(verificationConfigValue(data, verification.expected.key));
    const expected = Number(verification.expected.value);
    return Number.isFinite(actual) && Math.abs(actual - expected) <= 10
      ? { passed: true }
      : { passed: false, message: `${verification.expected.key} 期望接近 ${expected}，实际 ${JSON.stringify(actual)}` };
  }
  if (verification.kind === "permissionContains") {
    const codes = (permissionEntries(data) || []).map((entry) => String(entry?.code ?? ""));
    const missing = (verification.expected.codes || []).filter((code) => !codes.includes(String(code)));
    return missing.length ? { passed: false, message: `未查询到权限 ${missing.join("、")}` } : { passed: true };
  }
  if (verification.kind === "permissionMatches") {
    const expected = verification.expected?.permission || {};
    const entries = permissionEntries(data) || [];
    const entry = entries.find((item) => (
      String(item?.code ?? "") === String(expected.code ?? "")
      && valuesEqual(item?.type, expected.type)
    ));
    if (!entry) return { passed: false, message: `未查询到权限 type=${expected.type}, code=${expected.code}` };
    const mismatches = Object.entries(expected)
      .filter(([key, value]) => !valuesEqual(entry?.[key], value))
      .map(([key, value]) => `${key} 期望 ${JSON.stringify(value)}，实际 ${JSON.stringify(entry?.[key])}`);
    return mismatches.length
      ? { passed: false, message: `权限限制字段不一致：${mismatches.join("；")}` }
      : { passed: true };
  }
  if (verification.kind === "permissionNotContains") {
    const codes = (permissionEntries(data) || []).map((entry) => String(entry?.code ?? ""));
    const existing = (verification.expected.codes || []).filter((code) => codes.includes(String(code)));
    return existing.length ? { passed: false, message: `权限仍存在 ${existing.join("、")}` } : { passed: true };
  }
  if (verification.kind === "permissionEmpty") {
    return permissionDataIsEmpty(data)
      ? { passed: true }
      : { passed: false, message: "查询结果中仍存在权限数据" };
  }
  return { passed: true };
}

function hasExpectedMqttEvent(result, request) {
  return automationJudgement.hasExpectedMqttEvent(result, request, jsonSubsetMismatches);
}

function expectedMqttEvents(request) {
  return automationJudgement.expectedMqttEvents(request);
}

function expectedMqttEventNames(request) {
  return expectedMqttEvents(request).map((event) => event.cmd === "alarm" ? "升级成功告警" : "设备重新连接上报");
}

function firstReplyPayload(received, serialNo) {
  return automationJudgement.firstReplyPayload(received, serialNo, serialMatches);
}

function bestMonitorMatch(message, items) {
  if (state.protocol === "ble") {
    const command = message?.payload?.command;
    return items.find((item) => item.cmd === command) || items.find((item) => item.cmd === "*") || null;
  }
  if (message?.caseId && message.eventVerdict) return items.find(item => item.generated && item.id === message.caseId) || null;
  items = items.filter(item => !item.generated);
  const expectedUuid = fields.uuid.value.trim();
  const payload = message?.payload;
  if (!payload || typeof payload !== "object") return null;
  if (expectedUuid && payload.uuid !== expectedUuid) return null;

  return items
    .filter((item) => payload.cmd === item.cmd
      && matchExpectedData(payload.data, item.matchData || {})
      && accessResultMatchesRule(payload.data?.result, item.resultRule))
    .sort((a, b) => monitorMatchScore(b) - monitorMatchScore(a))[0] || null;
}

function recordStatusClass(status) {
  if (status === "成功") return "pass";
  if (["已跳过", "不支持", "已阻止"].includes(status)) return "skip";
  return "fail";
}

function monitorMatchScore(item) {
  if (item.id === "event.access.noTag") return 40;
  if (item.id?.startsWith("event.access.") && !["event.access.success", "event.access.failed"].includes(item.id)) return 30;
  if (item.id?.startsWith("event.alarm.")) return 20 + Object.keys(item.matchData || {}).length;
  return Object.keys(item.matchData || {}).length;
}

function matchExpectedData(actual, expected) {
  return automationJudgement.matchExpectedData(actual, expected);
}

function maskBroker(broker) {
  return automationJudgement.maskBroker(broker);
}

function expectedReplyTopic(request) {
  if (state.protocol === "ble") return "BLE Notify(自动发现)";
  return request.direction === "command" ? "access_device/v1/cmd/reply" : `access_device/v1/event/${request.uuid}/reply`;
}

async function postJson(url, body, options = {}) {
  let controller = null;
  const requestBody = url === "/api/run" && state.mqttSessionId && body && typeof body === "object"
    ? { ...body, mqttSessionId: state.mqttSessionId }
    : body;
  if (options.abortable) {
    controller = new AbortController();
    state.currentController = controller;
  }
  try {
    const response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(requestBody),
      signal: controller?.signal,
    });
    return await response.json();
  } finally {
    if (state.currentController === controller) {
      state.currentController = null;
    }
  }
}

async function postJsonWithRetry(url, body, options = {}) {
  const attempts = Math.max(1, Number(options.attempts || 1));
  const delayMs = Math.max(0, Number(options.delayMs || 0));
  let lastError = null;
  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    try {
      return await postJson(url, body);
    } catch (error) {
      lastError = error;
      if (!isTransientLocalFetchError(error) || attempt >= attempts) throw error;
      if (typeof options.onRetry === "function") options.onRetry(attempt, attempts, error);
      if (delayMs > 0) await sleep(delayMs);
    }
  }
  throw lastError || new Error("本地自动化服务请求失败");
}

function setBusy(busy) {
  state.running = busy;
  updateMqttExecutionSelection();
  deviceProfileManager.setBusy(busy);
  fields.stopRun.disabled = !busy;
  [fields.runSelected, fields.exportReport, fields.clearReport, fields.selectAll, fields.selectNormal, fields.selectAbnormal, fields.selectAllSafe, fields.selectNone].forEach((button) => {
    button.disabled = busy;
  });
  fields.protocolSuite.disabled = busy;
  fields.mqttOpenCustomCaseDialog.disabled = fields.bleOpenCustomCaseDialog.disabled = busy;
  fields.mqttDeleteCase.disabled = busy || !fields.mqttDeleteCaseSelect.value;
  fields.mqttRestoreCase.disabled = busy || !fields.mqttRestoreCaseSelect.value;
  fields.startLiveListen.disabled = busy || Boolean(state.liveListenSessionId);
  updateBleConnectionUi();
  document.querySelectorAll("[data-select-category], [data-clear-category], [data-case-id], [data-report-case-id]").forEach((element) => {
    if (element.matches?.("[data-case-id]")) {
      const item = state.cases.find((caseItem) => caseItem.id === element.dataset.caseId);
      const sendAllowed = item && deviceProfileManager.evaluateCase(item).sendAllowed;
      element.disabled = busy || !sendAllowed;
    } else {
      element.disabled = busy;
    }
  });
}

function updateMqttExecutionSelection() {
  const select = document.getElementById('mqttExecutionLocation');
  if (select) select.disabled = state.running || Boolean(state.liveListenSessionId) || Boolean(state.mqttListenStarting);
}

function setStatus(text, kind, options = {}) {
  fields.status.textContent = text;
  fields.status.className = `status run-status ${kind || ""}`.trim();
  if (options.log) appendExecutionLog(text, kind || "info");
}

function beginProtocolStep(label) {
  const text = String(label || "协议步骤").trim();
  setStatus(`执行中：${text}`, "warn");
  appendExecutionLog(`开始：${text}`, "info");
}

function logProtocolStepResult(label, result) {
  const receivedCount = Array.isArray(result?.received) ? result.received.length : 0;
  const elapsed = Number(result?.elapsedMs || 0);
  const payload = (result?.received || []).find((item) => item?.payload && typeof item.payload === "object")?.payload;
  const replyCode = payload?.code ?? payload?.status ?? payload?.statusHex ?? "";
  const failed = Boolean(result?.error) || !receivedCount;
  const details = [
    replyCode !== "" ? `${state.protocol === "ble" ? "status" : "code"}=${replyCode}` : "",
    `返回 ${receivedCount} 条`,
    elapsed ? `${elapsed} ms` : "",
    result?.error || "",
  ].filter(Boolean);
  appendExecutionLog(
    `${label}｜${details.join("｜")}`,
    failed ? "bad" : "ok",
  );
}

function resetExecutionLog(initialMessage = "") {
  state.executionLog = [];
  if (initialMessage) {
    state.executionLog.push({ time: new Date(), kind: "info", message: initialMessage });
  }
  renderExecutionLog();
}

function appendExecutionLog(message, kind = "info") {
  const text = String(message || "").trim();
  if (!text || !fields.eventLog) return;
  const previous = state.executionLog[state.executionLog.length - 1];
  if (previous?.message === text && previous?.kind === kind) return;
  state.executionLog.push({ time: new Date(), kind, message: text });
  if (state.executionLog.length > 400) state.executionLog.splice(0, state.executionLog.length - 400);
  renderExecutionLog();
}

function renderExecutionLog() {
  if (fields.eventLog) renderProtocolLog(fields.eventLog, state.executionLog);
}

function escapeHtml(value) {
  return String(value).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;").replaceAll("'", "&#039;");
}

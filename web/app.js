const state = {
  protocol: "mqtt",
  presets: {},
  cases: [],
  records: [],
  running: false,
  plannedTotal: 0,
  stopRequested: false,
  currentController: null,
  liveListenSessionId: "",
  liveListenItems: [],
  liveListenTimer: null,
  seenLiveMessages: new Set(),
  selectedRecordId: "",
  bleSessionId: "",
  bleDevices: [],
  bleResource: null,
};

const el = (id) => document.getElementById(id);
const fields = {
  mqttTab: el("mqttTab"),
  bleTab: el("bleTab"),
  subtitle: el("subtitle"),
  mqttConfig: el("mqttConfig"),
  bleConfig: el("bleConfig"),
  pageTitle: el("pageTitle"),
  commandPanel: el("commandPanel"),
  reportPanel: el("reportPanel"),
  host: el("host"),
  port: el("port"),
  username: el("username"),
  password: el("password"),
  clientId: el("clientId"),
  timeout: el("timeout"),
  firmwareUrl: el("firmwareUrl"),
  firmwareMd5: el("firmwareMd5"),
  uuid: el("uuid"),
  bleSearchSn: el("bleSearchSn"),
  bleDeviceSelect: el("bleDeviceSelect"),
  bleAuthKey: el("bleAuthKey"),
  bleTimeout: el("bleTimeout"),
  bleResourceFile: el("bleResourceFile"),
  bleScan: el("bleScan"),
  bleSearchConnect: el("bleSearchConnect"),
  bleConnect: el("bleConnect"),
  bleDisconnect: el("bleDisconnect"),
  caseList: el("caseList"),
  reportCaseList: el("reportCaseList"),
  selectAll: el("selectAll"),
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
  resultRows: el("resultRows"),
  detailTitle: el("detailTitle"),
  sentTopic: el("sentTopic"),
  replyTopic: el("replyTopic"),
  sentTargetLabel: el("sentTargetLabel"),
  replyTargetLabel: el("replyTargetLabel"),
  sentPayloadLabel: el("sentPayloadLabel"),
  receivedPayloadLabel: el("receivedPayloadLabel"),
  sentPayload: el("sentPayload"),
  receivedPayload: el("receivedPayload"),
  eventLog: el("eventLog"),
  status: el("status"),
};

init();

async function init() {
  bindActions();
  await loadCases();
  renderCases();
  renderSummary();
  updateBleConnectionUi();
}

function bindActions() {
  fields.mqttTab.addEventListener("click", () => switchProtocol("mqtt"));
  fields.bleTab.addEventListener("click", () => switchProtocol("ble"));
  fields.selectAll.addEventListener("click", () => setCaseSelection(() => true));
  fields.selectAllSafe.addEventListener("click", () => setCaseSelection((item) => item.defaultSelected));
  fields.selectNone.addEventListener("click", () => setCaseSelection(() => false));
  fields.selectAllReports.addEventListener("click", () => setReportCaseSelection(() => true));
  fields.selectNoReports.addEventListener("click", () => setReportCaseSelection(() => false));
  fields.runSelected.addEventListener("click", runSelectedCases);
  fields.startLiveListen.addEventListener("click", startLiveListen);
  fields.stopLiveListen.addEventListener("click", stopLiveListen);
  fields.stopRun.addEventListener("click", stopRun);
  fields.exportReport.addEventListener("click", exportReport);
  fields.clearReport.addEventListener("click", clearReport);
  fields.bleScan.addEventListener("click", scanBleDevices);
  fields.bleSearchConnect.addEventListener("click", searchAndConnectBleDevice);
  fields.bleConnect.addEventListener("click", connectBleDevice);
  fields.bleDisconnect.addEventListener("click", disconnectBleDevice);
  fields.bleResourceFile.addEventListener("change", loadBleResourceFile);
}

async function loadCases() {
  const response = await fetch(state.protocol === "ble" ? "/api/ble/presets" : "/api/presets");
  const data = await response.json();
  state.presets = data.presets || {};
  state.cases = data.cases || [];
}

async function switchProtocol(protocol) {
  if (state.running || state.liveListenSessionId) {
    setStatus("请先停止当前任务再切换协议", "warn");
    return;
  }
  if (state.bleSessionId && protocol !== "ble") {
    setStatus("请先断开 BLE 设备再切换协议", "warn");
    return;
  }
  state.protocol = protocol;
  state.records = [];
  state.plannedTotal = 0;
  state.selectedRecordId = "";
  state.presets = {};
  state.cases = [];
  fields.mqttTab.classList.toggle("active", protocol === "mqtt");
  fields.bleTab.classList.toggle("active", protocol === "ble");
  fields.mqttConfig.classList.toggle("hidden", protocol !== "mqtt");
  fields.bleConfig.classList.toggle("hidden", protocol !== "ble");
  fields.reportPanel.classList.toggle("hidden", false);
  fields.startLiveListen.classList.toggle("hidden", false);
  fields.stopLiveListen.classList.toggle("hidden", false);
  fields.pageTitle.textContent = protocol === "ble" ? "BLE 协议测试面板" : "MQTT 协议测试面板";
  fields.subtitle.textContent = protocol === "ble" ? "BLE 指令组包、收发和应答校验" : "选择测试项，一次执行，简洁看结果";
  await loadCases();
  renderCases();
  renderSummary();
  renderDetail(null);
  setStatus(protocol === "ble" ? "已切换到 BLE 自动化" : "已切换到 MQTT 自动化", "ok");
  updateBleConnectionUi();
}

async function connectBleDevice() {
  if (state.protocol !== "ble") return;
  if (!fields.bleDeviceSelect.value && fields.bleSearchSn.value.trim()) {
    await searchAndConnectBleDevice();
    return;
  }
  if (!fields.bleDeviceSelect.value) {
    setStatus("请先扫描并选择设备，或输入 SN 后搜索连接", "warn");
    return;
  }
  setStatus("正在连接 BLE 设备...", "warn");
  fields.bleConnect.disabled = true;
  const response = await postJson("/api/ble/connect", { ble: buildBleConfig() });
  if (!response.ok || !response.connected) {
    state.bleSessionId = "";
    updateBleConnectionUi();
    setStatus(response.error || "BLE 连接失败", "bad");
    return;
  }
  state.bleSessionId = response.sessionId;
  updateBleConnectionUi();
  setStatus(`BLE 已连接：${deviceLabelByAddress(response.address) || response.address}`, "ok");
}

async function scanBleDevices() {
  if (state.protocol !== "ble") return;
  const keyword = fields.bleSearchSn.value.trim();
  setStatus(keyword ? `正在扫描 SN/名称：${keyword}` : "正在扫描 SmartLock 设备...", "warn");
  fields.bleScan.disabled = true;
  fields.bleSearchConnect.disabled = true;
  fields.bleConnect.disabled = true;
  const response = await postJson("/api/ble/scan", {
    sn: keyword,
    timeout: Number(fields.bleTimeout.value || 8),
  });
  if (!response.ok) {
    state.bleDevices = [];
    renderBleDevices();
    updateBleConnectionUi();
    setStatus(response.error || "扫描失败", "bad");
    return [];
  }
  state.bleDevices = response.devices || [];
  renderBleDevices();
  updateBleConnectionUi();
  if (!state.bleDevices.length) {
    setStatus(keyword ? `未扫描到 SN/名称包含 ${keyword} 的设备` : "未扫描到 SmartLock 设备", "warn");
    return [];
  }
  setStatus(`扫描到 ${state.bleDevices.length} 台设备`, "ok");
  return state.bleDevices;
}

async function searchAndConnectBleDevice() {
  if (state.protocol !== "ble") return;
  const keyword = fields.bleSearchSn.value.trim();
  if (!keyword) {
    setStatus("请先输入要搜索的 SN 或设备名", "warn");
    return;
  }
  setStatus(`正在搜索 BLE：${keyword}`, "warn");
  fields.bleScan.disabled = true;
  fields.bleSearchConnect.disabled = true;
  fields.bleConnect.disabled = true;
  const response = await postJson("/api/ble/connect", { ble: buildBleConfig({ address: "", scanSn: keyword }) });
  if (!response.ok || !response.connected) {
    state.bleSessionId = "";
    updateBleConnectionUi();
    setStatus(response.error || "未找到设备或连接失败", "bad");
    return;
  }
  state.bleSessionId = response.sessionId;
  if (response.matchedDevice) {
    upsertBleDevice(response.matchedDevice);
    fields.bleDeviceSelect.value = response.address || response.matchedDevice.address || "";
  }
  updateBleConnectionUi();
  setStatus(`BLE 已连接：${deviceLabelByAddress(response.address) || response.address}`, "ok");
}

async function disconnectBleDevice() {
  if (!state.bleSessionId) return;
  const sessionId = state.bleSessionId;
  state.bleSessionId = "";
  updateBleConnectionUi();
  await postJson("/api/ble/disconnect", { sessionId });
  setStatus("BLE 已断开", "ok");
}

function updateBleConnectionUi() {
  const connected = Boolean(state.bleSessionId);
  fields.bleScan.disabled = connected || state.running;
  fields.bleConnect.disabled = connected || state.running;
  fields.bleSearchConnect.disabled = connected || state.running;
  fields.bleDisconnect.disabled = !connected || state.running;
  if (state.protocol === "ble") {
    fields.runSelected.disabled = !connected || state.running;
  }
}

function buildBleConfig(extra = {}) {
  return {
    address: fields.bleDeviceSelect.value || "",
    authKey: fields.bleAuthKey.value.trim(),
    headerMode: "none",
    timeout: Number(fields.bleTimeout.value || 8),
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

async function loadBleResourceFile() {
  const file = fields.bleResourceFile.files?.[0];
  if (!file) {
    state.bleResource = null;
    return;
  }
  const buffer = await file.arrayBuffer();
  const bytes = new Uint8Array(buffer);
  const chunk = bytes.slice(0, 240);
  state.bleResource = {
    name: file.name,
    size: file.size,
    chunkHex: [...chunk].map((value) => value.toString(16).padStart(2, "0")).join("").toUpperCase(),
  };
  setStatus(`资源已选择：${file.name}，${file.size} 字节`, "ok");
}

function renderCases() {
  renderCaseGroups(
    fields.caseList,
    state.cases.filter((item) => !isMonitorCase(item)),
    "case",
  );
  if (state.protocol === "ble") {
    renderCaseGroups(
      fields.reportCaseList,
      state.cases.filter((item) => isMonitorCase(item)),
      "report",
    );
    return;
  }
  renderCaseGroups(
    fields.reportCaseList,
    state.cases.filter((item) => isMonitorCase(item)),
    "report",
  );
}

function renderCaseGroups(container, cases, kind) {
  const groups = new Map();
  cases.forEach((item) => {
    if (!groups.has(item.category)) groups.set(item.category, []);
    groups.get(item.category).push(item);
  });

  container.innerHTML = "";
  for (const [category, items] of groups.entries()) {
    const section = document.createElement("section");
    section.className = "case-group";
    section.innerHTML = `
      <div class="case-group-head">
        <h3>${escapeHtml(category)}</h3>
        <div>
          <button type="button" data-select-category="${escapeHtml(category)}" data-case-kind="${kind}">选择本类</button>
          <button type="button" data-clear-category="${escapeHtml(category)}" data-case-kind="${kind}">清空本类</button>
        </div>
      </div>
    `;
    items.forEach((item) => {
      const row = document.createElement("label");
      row.className = `case-row ${item.dangerous ? "danger" : ""}`;
      const dependencyText = dependencyLabel(item);
      row.innerHTML = `
        <input type="checkbox" ${caseIdAttribute(kind)}="${escapeHtml(item.id)}" ${kind === "case" && item.defaultSelected ? "checked" : ""} />
        <span>
          <strong>${escapeHtml(item.title)}</strong>
          <small>${escapeHtml(item.cmd)} · ${item.direction === "command" ? "平台->设备" : "设备->平台"}${dependencyText}</small>
        </span>
        ${item.dangerous ? '<em>危险</em>' : ""}
      `;
      section.appendChild(row);
    });
    container.appendChild(section);
  }
  container.querySelectorAll("[data-select-category]").forEach((button) => {
    button.addEventListener("click", () => setCategorySelection(button.dataset.selectCategory, button.dataset.caseKind, true));
  });
  container.querySelectorAll("[data-clear-category]").forEach((button) => {
    button.addEventListener("click", () => setCategorySelection(button.dataset.clearCategory, button.dataset.caseKind, false));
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

function setCaseSelection(predicate) {
  document.querySelectorAll("[data-case-id]").forEach((checkbox) => {
    const item = state.cases.find((caseItem) => caseItem.id === checkbox.dataset.caseId);
    checkbox.checked = Boolean(item && predicate(item));
  });
}

function setReportCaseSelection(predicate) {
  document.querySelectorAll("[data-report-case-id]").forEach((checkbox) => {
    const item = state.cases.find((caseItem) => caseItem.id === checkbox.dataset.reportCaseId);
    checkbox.checked = Boolean(item && predicate(item));
  });
}

function setCategorySelection(category, kind, checked) {
  const selector = kind === "report" ? "[data-report-case-id]" : "[data-case-id]";
  document.querySelectorAll(selector).forEach((checkbox) => {
    const id = kind === "report" ? checkbox.dataset.reportCaseId : checkbox.dataset.caseId;
    const item = state.cases.find((caseItem) => caseItem.id === id);
    if (item?.category === category) {
      checkbox.checked = checked;
    }
  });
}

function selectedCaseIds() {
  return [...document.querySelectorAll("[data-case-id]:checked")].map((checkbox) => checkbox.dataset.caseId);
}

function selectedReportCaseIds() {
  return [...document.querySelectorAll("[data-report-case-id]:checked")].map((checkbox) => checkbox.dataset.reportCaseId);
}

async function startLiveListen() {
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
  state.plannedTotal = 0;
  state.selectedRecordId = "";
  state.liveListenItems = items;
  state.seenLiveMessages = new Set();
  renderSummary();
  renderDetail(null);
  setStatus("正在启动上报监听...", "warn");

  const response = await postJson("/api/listen/start", buildListenRequest(items));
  if (!response.ok) {
    setStatus(response.error || "监听启动失败", "bad");
    return;
  }
  state.liveListenSessionId = response.sessionId;
  fields.startLiveListen.disabled = true;
  fields.stopLiveListen.disabled = false;
  setStatus(`监听中：${response.listenTopic}，请触发设备`, "ok");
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
  state.plannedTotal = 0;
  state.selectedRecordId = "";
  state.liveListenItems = items;
  state.seenLiveMessages = new Set();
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
    addLiveMonitorRecords(state.liveListenItems, result);
    return;
  }
  const result = await postJson("/api/listen/poll", { sessionId: state.liveListenSessionId });
  if (!result.ok) {
    setStatus(result.error || "监听已停止", "bad");
    await stopLiveListen({ silent: true });
    return;
  }
  addLiveMonitorRecords(state.liveListenItems, result);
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
  fields.startLiveListen.disabled = false;
  fields.stopLiveListen.disabled = true;
  if (!options.silent) {
    const summary = reportSummary();
    setStatus(`监听已停止：成功 ${summary.passed}，失败 ${summary.failed}`, summary.failed ? "bad" : "ok");
  }
}

async function runSelectedCases() {
  if (state.protocol === "ble" && !state.bleSessionId) {
    setStatus("请先连接 BLE 设备", "warn");
    return;
  }
  const ids = normalizeSelectedCaseIds(selectedCaseIds());
  if (!ids.length) {
    setStatus("请先选择测试项", "warn");
    return;
  }

  state.records = [];
  state.plannedTotal = 0;
  state.selectedRecordId = "";
  state.stopRequested = false;
  renderSummary();
  setBusy(true);

  try {
    let completed = 0;
    const commandIds = ids.filter((id) => {
      const item = state.cases.find((caseItem) => caseItem.id === id);
      return item && !isMonitorCase(item);
    });
    state.plannedTotal = commandIds.length;
    renderSummary();
    setStatus(`执行中：0/${commandIds.length}`, "warn");

    for (const id of commandIds) {
      if (state.stopRequested) {
        break;
      }
      const item = state.cases.find((caseItem) => caseItem.id === id);
      const firmwareCheck = validateFirmwareInputs(item);
      if (!firmwareCheck.ok) {
        addSkippedRecord(item, firmwareCheck.message);
        completed += 1;
        setStatus(`执行中：${completed}/${commandIds.length}`, "warn");
        continue;
      }
      if (!dependenciesSatisfied(item, ids, state.records)) {
        addSkippedRecord(item, "依赖用例未执行成功");
        completed += 1;
        setStatus(`执行中：${completed}/${commandIds.length}`, "warn");
        continue;
      }
      if (state.stopRequested) {
        break;
      }
      try {
        const execution = await runCaseWithClosure(id, item);
        addRecord(item, execution.request, execution.built, execution.result);
      } catch (error) {
        if (error.name === "AbortError" || state.stopRequested) {
          break;
        }
        addErrorRecord(item, error);
      }
      completed += 1;
      setStatus(`执行中：${completed}/${commandIds.length}`, "warn");
      await sleep(120);
    }
    const summary = reportSummary();
    if (state.stopRequested) {
      setStatus(`已终止：已显示 ${summary.total} 条，成功 ${summary.passed}，失败 ${summary.failed}`, "warn");
    } else {
      setStatus(`完成：成功 ${summary.passed}，失败 ${summary.failed}`, summary.failed ? "bad" : "ok");
    }
  } catch (error) {
    if (error.name === "AbortError" || state.stopRequested) {
      state.plannedTotal = state.records.length;
      const summary = reportSummary();
      setStatus(`已终止：已显示 ${summary.total} 条，成功 ${summary.passed}，失败 ${summary.failed}`, "warn");
    } else {
      setStatus(error.message || String(error), "bad");
    }
  } finally {
    state.currentController = null;
    setBusy(false);
  }
}

function sleep(ms) {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

function isMonitorCase(item) {
  return item?.direction === "event";
}

function monitorGroupKey(item) {
  return "access_device/v1/event";
}

function normalizeSelectedCaseIds(ids) {
  const selected = new Set(ids);
  for (const id of ids) {
    const item = state.cases.find((caseItem) => caseItem.id === id);
    for (const dep of item?.dependencies || []) {
      if (!selected.has(dep)) {
        selected.add(dep);
      }
    }
  }
  return [...selected].sort((a, b) => caseRunOrder(a) - caseRunOrder(b));
}

function caseRunOrder(id) {
  const item = state.cases.find((caseItem) => caseItem.id === id);
  return Number.isFinite(item?.runOrder) ? item.runOrder : 99999;
}

function dependenciesSatisfied(item, selectedIds, records) {
  for (const dep of item?.dependencies || []) {
    if (!selectedIds.includes(dep)) return false;
    const depItem = state.cases.find((caseItem) => caseItem.id === dep);
    const depRecord = records.find((record) => record.caseId === dep || record.name === depItem?.title);
    if (depRecord?.status !== "成功") return false;
  }
  return true;
}

function stopRun() {
  if (!state.running) return;
  state.stopRequested = true;
  if (state.currentController) {
    state.currentController.abort();
  }
  setStatus("正在终止当前测试...", "warn");
}

function buildRequest(caseId) {
  const preset = state.presets[caseId];
  if (state.protocol === "ble") {
    return {
      caseId,
      direction: "ble",
      cmd: `0x${Number(preset.command).toString(16).padStart(2, "0").toUpperCase()}`,
      timeout: Number(fields.bleTimeout.value || 5),
      sessionId: state.bleSessionId,
      ble: buildBleConfig(),
      resource: caseId.startsWith("resource.") ? state.bleResource : null,
    };
  }
  const cmd = preset.cmd || caseId;
  return {
    uuid: fields.uuid.value.trim(),
    direction: preset.direction || "command",
    cmd,
    data: cloneWithUuid(preset.data),
    allowInvalid: Boolean(preset.allowInvalid),
    timeout: Number(fields.timeout.value || 5),
    broker: {
      host: fields.host.value.trim(),
      port: Number(fields.port.value || 1883),
      username: fields.username.value.trim(),
      password: fields.password.value,
      clientId: fields.clientId.value.trim(),
    },
  };
}

async function runCaseWithClosure(caseId, item) {
  const request = buildRequest(caseId);
  const buildUrl = state.protocol === "ble" ? "/api/ble/build" : "/api/build";
  const runUrl = state.protocol === "ble" ? "/api/ble/run" : "/api/run";
  const built = await postJson(buildUrl, request);
  if (!built.ok) throw new Error(built.error || "构造消息失败");
  const result = await postJson(runUrl, request, { abortable: true });
  result.verifications = [];

  const primaryVerdict = judgeResult(result, result.published?.payload || built.payload);
  if (primaryVerdict.passed && !state.stopRequested) {
    const verificationRequests = state.protocol === "ble" ? buildBleVerificationRequests(item) : buildVerificationRequests(item, request);
    for (const verification of verificationRequests) {
      const verifyBuilt = await postJson(state.protocol === "ble" ? "/api/ble/build" : "/api/build", verification.request);
      if (!verifyBuilt.ok) throw new Error(verifyBuilt.error || "构造验证消息失败");
      const verifyResult = await postJson(state.protocol === "ble" ? "/api/ble/run" : "/api/run", verification.request, { abortable: true });
      result.verifications.push({
        label: verification.label,
        kind: verification.kind,
        expected: verification.expected,
        request: verification.request,
        built: verifyBuilt,
        result: verifyResult,
      });
    }
  }

  return { request, built, result };
}

function buildBleVerificationRequests(item) {
  const map = {
    "bind.registerPassword": { id: "devInfo.queryBindStatus", kind: "bleStatusOnly", label: "查询确认绑定状态" },
    "config.soundOn": { id: "config.querySound", tag: "0x02", valueHex: "01", label: "查询确认锁声音开启" },
    "config.soundOff": { id: "config.querySound", tag: "0x02", valueHex: "00", label: "查询确认锁声音关闭" },
    "config.autoUnlockOn": { id: "config.queryAutoUnlock", tag: "0x03", valueHex: "01", label: "查询确认自动开锁开启" },
    "config.autoUnlockOff": { id: "config.queryAutoUnlock", tag: "0x03", valueHex: "00", label: "查询确认自动开锁关闭" },
    "config.autoLockOn": { id: "config.queryAutoLock", tag: "0x04", valueHex: "01", label: "查询确认自动落锁开启" },
    "config.autoLockOff": { id: "config.queryAutoLock", tag: "0x04", valueHex: "00", label: "查询确认自动落锁关闭" },
    "config.keyboardOn": { id: "config.queryKeyboard", tag: "0x05", valueHex: "01", label: "查询确认键盘启用" },
    "config.keyboardOff": { id: "config.queryKeyboard", tag: "0x05", valueHex: "00", label: "查询确认键盘禁用" },
    "config.alertsOn": { id: "config.queryAlerts", tag: "0x08", valueHex: "01", label: "查询确认告警开启" },
    "config.alertsOff": { id: "config.queryAlerts", tag: "0x08", valueHex: "00", label: "查询确认告警关闭" },
    "whitelist.addPassword": { id: "whitelist.queryPassword", kind: "bleContainsHex", valueText: "123456", label: "查询确认密码白名单已新增" },
    "whitelist.deletePassword": { id: "whitelist.queryPassword", kind: "bleNotContainsHex", valueText: "123456", label: "查询确认密码白名单已删除" },
    "whitelist.updatePassword": { id: "whitelist.queryPassword", kind: "bleContainsHex", valueText: "654321", label: "查询确认密码白名单已更新" },
  };
  const spec = map[item?.id];
  if (!spec) return [];
  return [{
    label: spec.label,
    kind: spec.kind || "bleTlvEquals",
    expected: spec,
    request: buildRequest(spec.id),
  }];
}

function buildVerificationRequests(item, request) {
  if (request.cmd === "setConfig" && request.data && typeof request.data === "object") {
    return flattenConfigData(request.data).map(({ key, value }) => ({
      label: `查询确认 ${key}`,
      kind: key === "sysInfo.sysTime" ? "configTime" : "configEquals",
      expected: { key, value },
      request: buildAdHocRequest("getConfig", configParentKey(key)),
    }));
  }
  if (request.cmd === "insertPermission") {
    return [{
      label: "查询确认权限已新增",
      kind: "permissionContains",
      expected: { codes: permissionCodesFromInsertData(request.data) },
      request: buildAdHocRequest("getPermission", { page: 1, size: 20, type: 0 }),
    }];
  }
  if (request.cmd === "delPermission") {
    return [{
      label: "查询确认权限已删除",
      kind: "permissionNotContains",
      expected: { codes: request.data || [] },
      request: buildAdHocRequest("getPermission", { page: 1, size: 20, type: 0 }),
    }];
  }
  if (request.cmd === "clearPermission") {
    return [{
      label: "查询确认权限已清空",
      kind: "permissionNotContains",
      expected: { codes: ["123456", "654321", "654322", "654323", "654324", "654325", "654326"] },
      request: buildAdHocRequest("getPermission", { page: 1, size: 20, type: 0 }),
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

function buildAdHocRequest(cmd, data) {
  return {
    uuid: fields.uuid.value.trim(),
    direction: "command",
    cmd,
    data,
    timeout: Number(fields.timeout.value || 5),
    broker: {
      host: fields.host.value.trim(),
      port: Number(fields.port.value || 1883),
      username: fields.username.value.trim(),
      password: fields.password.value,
      clientId: fields.clientId.value.trim(),
    },
  };
}

function permissionCodesFromInsertData(data) {
  if (typeof data !== "string") return [];
  try {
    const parsed = JSON.parse(data);
    if (parsed && typeof parsed === "object" && typeof parsed.code === "string") return [parsed.code];
  } catch {
    // plain password string
  }
  return [data];
}

function buildListenRequest(items) {
  return {
    uuid: fields.uuid.value.trim(),
    timeout: Number(fields.timeout.value || 5),
    topic: "access_device/v1/event",
    cases: items.map((item) => ({
      id: item.id,
      title: item.title,
      category: item.category,
      cmd: item.cmd,
      matchData: item.matchData,
    })),
    broker: {
      host: fields.host.value.trim(),
      port: Number(fields.port.value || 1883),
      username: fields.username.value.trim(),
      password: fields.password.value,
      clientId: fields.clientId.value.trim(),
    },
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
    if (next.url === "__FIRMWARE_URL__") next.url = fields.firmwareUrl.value.trim();
    if (next.md5 === "__FIRMWARE_MD5__") next.md5 = fields.firmwareMd5.value.trim();
    return next;
  }
  return value;
}

function validateFirmwareInputs(item) {
  if (state.protocol === "ble" && item?.id?.startsWith("resource.") && !state.bleResource) {
    return { ok: false, message: "请先在 BLE 配置栏选择资源文件" };
  }
  if (item?.cmd !== "upgradeFirmware") return { ok: true };
  if (item?.allowInvalid) return { ok: true };
  const url = fields.firmwareUrl.value.trim();
  const md5 = fields.firmwareMd5.value.trim();
  if (!url || !md5) {
    return { ok: false, message: "请先填写升级 URL 和升级 MD5" };
  }
  if (!/^https?:\/\//.test(url)) {
    return { ok: false, message: "升级 URL 必须以 http:// 或 https:// 开头" };
  }
  if (!/^[a-fA-F0-9]{32}$/.test(md5)) {
    return { ok: false, message: "升级 MD5 必须是 32 位十六进制字符串" };
  }
  return { ok: true };
}

function addRecord(item, request, built, result) {
  const received = result.received || [];
  const primarySent = result.published || { topic: built.topic, payload: built.payload };
  const sent = buildSentSummary(primarySent, result.verifications || []);
  const mergedReceived = buildReceivedSummary(received, result.verifications || []);
  const verdict = judgeResult(result, primarySent.payload);
  const closedVerdict = verdict.passed ? judgeClosure(result.verifications || []) : verdict;
  const record = {
    id: `${Date.now()}-${state.records.length + 1}`,
    caseId: item?.id || "",
    protocol: state.protocol,
    time: new Date().toLocaleString(),
    name: item?.title || request.cmd,
    category: item?.category || "",
    cmd: request.cmd,
    uuid: state.protocol === "ble" ? request.ble?.address || "BLE" : request.uuid,
    status: closedVerdict.passed ? "成功" : "失败",
    message: closedVerdict.message,
    replyCode: closedVerdict.code,
    elapsedMs: result.elapsedMs || 0,
    broker: state.protocol === "ble" ? maskBroker(request.ble || {}) : maskBroker(request.broker),
    sent,
    replyTopic: result.replyTopic || expectedReplyTopic(request),
    received: mergedReceived,
    error: result.error || "",
  };
  state.records.push(record);
  state.selectedRecordId = record.id;
  renderSummary();
  renderRows(record.id);
  renderDetail(record);
}

function addErrorRecord(item, error) {
  const request = item?.id ? buildRequest(item.id) : null;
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
    replyCode: "",
    elapsedMs: 0,
    broker: state.protocol === "ble" ? maskBroker(request?.ble || buildBleConfig()) : maskBroker(request?.broker || {
      host: fields.host.value.trim(),
      port: Number(fields.port.value || 1883),
      username: fields.username.value.trim(),
      password: fields.password.value,
      clientId: fields.clientId.value.trim(),
    }),
    sent: {
      topic: state.protocol === "ble" ? "BLE GATT Write" : request?.uuid && request?.direction === "command" ? `access_device/v1/cmd/${request.uuid}` : "未构造",
      payload: request ? { cmd: request.cmd, data: request.data, 错误: error?.message || String(error || "") } : { 错误: error?.message || String(error || "") },
    },
    replyTopic: state.protocol === "ble" ? "BLE Notify(自动发现)" : request?.direction === "command" ? "access_device/v1/cmd/reply" : "-",
    received: [],
    error: error?.message || String(error || ""),
  };
  state.records.push(record);
  state.selectedRecordId = record.id;
  renderSummary();
  renderRows(record.id);
  renderDetail(record);
}

function buildSentSummary(primarySent, verifications) {
  if (!verifications.length) return primarySent;
  if (state.protocol === "ble") {
    return {
      topic: primarySent.topic,
      payload: {
        ...(primarySent.payload || {}),
        verifications: verifications.map((verification) => ({
          label: verification.label,
          sentFrame: verification.result?.published?.payload?.rawHex || verification.built?.payload?.rawHex || "",
          receivedFrame: firstBleOuterFrame(verification.result?.received || []),
        })),
      },
    };
  }
  return {
    topic: primarySent.topic,
    payload: {
      主请求: primarySent.payload,
      验证请求: verifications.map((verification) => ({
        说明: verification.label,
        topic: verification.result?.published?.topic || verification.built?.topic || "",
        payload: verification.result?.published?.payload || verification.built?.payload || {},
      })),
    },
  };
}

function buildReceivedSummary(primaryReceived, verifications) {
  if (!verifications.length) return primaryReceived;
  return [
    { 阶段: "主请求回复", messages: primaryReceived },
    ...verifications.map((verification) => ({
      阶段: verification.label,
      expected: verification.expected,
      messages: verification.result?.received || [],
    })),
  ];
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

function addLiveMonitorRecords(items, result) {
  const matches = [];
  for (const message of result.received || []) {
    const key = `${message.topic}|${message.raw}`;
    if (state.seenLiveMessages.has(key)) continue;
    state.seenLiveMessages.add(key);
    const item = bestMonitorMatch(message, items);
    if (item) {
      matches.push({ item, message });
    }
  }
  matches.forEach(({ item, message }) => addMonitorRecord(item, result, message));
  if (matches.length) {
    state.plannedTotal = state.records.length;
    setStatus(`监听中：已收到 ${state.records.length} 条匹配上报`, "ok");
  }
}

function addMonitorRecord(item, result, matchedMessage) {
  const record = {
    id: `${Date.now()}-${state.records.length + 1}`,
    caseId: item?.id || "",
    protocol: state.protocol,
    time: new Date().toLocaleString(),
    name: item?.title || item?.cmd || "",
    category: item?.category || "",
    cmd: item?.cmd || "",
    uuid: fields.uuid.value.trim(),
    status: "成功",
    message: "已匹配设备上报",
    replyCode: "",
    elapsedMs: result.elapsedMs || 0,
    broker: maskBroker({
      host: fields.host.value.trim(),
      port: Number(fields.port.value || 1883),
      username: fields.username.value.trim(),
      password: fields.password.value,
      clientId: fields.clientId.value.trim(),
    }),
    sent: {
      topic: result.listenTopic || "access_device/v1/event",
      payload: {
        说明: "监听设备真实上报",
        期望cmd: item?.cmd || "",
        期望数据: item?.matchData || {},
      },
    },
    replyTopic: "无需回复，按设备上报数据判断",
    received: [matchedMessage],
    error: result.error || "",
  };
  state.records.push(record);
  state.selectedRecordId = record.id;
  renderSummary();
  renderRows(record.id);
  renderDetail(record);
}

function addMonitorStatusRecord(items, result, message) {
  const record = {
    id: `${Date.now()}-${state.records.length + 1}`,
    caseId: "",
    protocol: state.protocol,
    time: new Date().toLocaleString(),
    name: items?.[0]?.category ? `${items[0].category}监听` : "上报监听",
    category: items?.[0]?.category || "上报监听",
    cmd: "event",
    uuid: fields.uuid.value.trim(),
    status: "失败",
    message: message || result.error || "监听窗口内未收到设备上报",
    replyCode: "",
    elapsedMs: result.elapsedMs || 0,
    broker: maskBroker({
      host: fields.host.value.trim(),
      port: Number(fields.port.value || 1883),
      username: fields.username.value.trim(),
      password: fields.password.value,
      clientId: fields.clientId.value.trim(),
    }),
    sent: {
      topic: result.listenTopic || "access_device/v1/event",
      payload: {
        说明: "监听设备真实上报",
        已选择项: (items || []).map((item) => item.title),
      },
    },
    replyTopic: "无需回复，按设备上报数据判断",
    received: result.received || [],
    error: result.error || "",
  };
  state.records.push(record);
  state.selectedRecordId = record.id;
  renderSummary();
  renderRows(record.id);
  renderDetail(record);
}

function addSkippedRecord(item, message) {
  const record = {
    id: `${Date.now()}-${state.records.length + 1}`,
    caseId: item?.id || "",
    protocol: state.protocol,
    time: new Date().toLocaleString(),
    name: item?.title || "",
    category: item?.category || "",
    cmd: item?.cmd || "",
    uuid: fields.uuid.value.trim(),
    status: "失败",
    message,
    replyCode: "",
    elapsedMs: 0,
    broker: maskBroker({
      host: fields.host.value.trim(),
      port: Number(fields.port.value || 1883),
      username: fields.username.value.trim(),
      password: fields.password.value,
      clientId: fields.clientId.value.trim(),
    }),
    sent: { topic: "未发送", payload: { 原因: message } },
    replyTopic: "未发送",
    received: [],
    error: message,
  };
  state.records.push(record);
  state.selectedRecordId = record.id;
  renderSummary();
  renderRows(record.id);
  renderDetail(record);
}

function renderSummary() {
  const summary = reportSummary();
  fields.summaryText.innerHTML = `
    <span><strong>${summary.total}</strong> 总数</span>
    <span class="ok"><strong>${summary.passed}</strong> 成功</span>
    <span class="bad"><strong>${summary.failed}</strong> 失败</span>
    <span class="warn"><strong>${summary.noReply}</strong> 未收到</span>
  `;
  renderRows();
}

function renderRows(selectedId) {
  const activeId = selectedId || state.selectedRecordId;
  fields.resultRows.innerHTML = "";
  [...state.records].reverse().forEach((record) => {
    const row = document.createElement("button");
    row.className = `result-row ${recordStatusClass(record.status)} ${record.id === activeId ? "active" : ""}`;
    row.type = "button";
    row.innerHTML = `
      <span>${escapeHtml(record.name)}</span>
      <strong>${record.status}</strong>
      <small>${escapeHtml(record.message)} · ${record.elapsedMs}ms · 收到 ${record.received.length}</small>
    `;
    row.addEventListener("click", () => {
      state.selectedRecordId = record.id;
      renderRows(record.id);
      renderDetail(record);
    });
    fields.resultRows.appendChild(row);
  });
  if (selectedId) fields.resultRows.scrollTop = 0;
}

function isBleRecord(record) {
  return record?.protocol === "ble" || record?.sent?.payload?.innerRawHex || String(record?.sent?.topic || "").startsWith("BLE ");
}

function setDetailMode(ble) {
  fields.sentTargetLabel.textContent = ble ? "发送帧" : "发送/监听 Topic";
  fields.replyTargetLabel.textContent = ble ? "返回帧" : "期望回复/判断方式";
  fields.sentPayloadLabel.textContent = ble ? "发送帧" : "发送/期望数据";
  fields.receivedPayloadLabel.textContent = ble ? "接收帧" : "接收数据";
}

function formatBleSent(record) {
  const payload = record?.sent?.payload || {};
  const lines = [
    `测试项: ${record?.name || "-"}`,
    `命令字: ${payload.command || record?.cmd || "-"}`,
    `内层包头: ${payload.headerHex || "(无)"}`,
    `数据区: ${payload.dataHex || "(空)"}`,
    `内层帧: ${payload.innerRawHex || "-"}`,
    `外层透传帧: ${payload.rawHex || "-"}`,
    `BCC: ${payload.bcc || "-"}`,
  ];
  if (Array.isArray(payload.verifications) && payload.verifications.length) {
    lines.push("", "闭环验证:");
    payload.verifications.forEach((item, index) => {
      lines.push(`#${index + 1} ${item.label || ""}`);
      lines.push(`验证发送帧: ${item.sentFrame || "-"}`);
      lines.push(`验证返回帧: ${item.receivedFrame || "-"}`);
    });
  }
  return lines.join("\n");
}

function formatBleTlv(tlv) {
  if (!Array.isArray(tlv) || !tlv.length) return "  (无)";
  return tlv
    .map((item) => `  ${item.tag || "-"} ${bleTagName(item.tag)}  L=${item.length ?? "-"}  V=${item.valueHex || "(空)"}${item.valueText ? `  文本="${item.valueText}"` : ""}`)
    .join("\n");
}

function bleTagName(tag) {
  const names = {
    "0x01": "主字段/状态",
    "0x02": "版本/参数/数据",
    "0x03": "类型/结果",
    "0x04": "控制/端口",
    "0x05": "键盘/索引",
    "0x06": "时间",
    "0x07": "时区",
    "0x08": "告警",
    "0x0D": "门状态",
    "0xFF": "全部",
  };
  return names[tag] ? `(${names[tag]})` : "";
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
          `TLV:\n${formatBleTlv(payload.tlv)}`,
          `内层返回帧: ${payload.rawHex || "-"}`,
          `完整返回帧: ${payload.outerRawHex || payload.rawHex || "-"}`,
          `BCC: ${payload.outerBcc || "-"}`,
        ];
        if (payload.error) lines.splice(2, 0, `解析错误: ${payload.error}`);
        return lines.join("\n");
      }
      return `#${index + 1}\n通知特征: ${item?.topic || "-"}\n原始数据: ${String(payload || "")}`;
    })
    .join("\n\n");
}

function renderDetail(record) {
  const bleMode = record ? isBleRecord(record) : state.protocol === "ble";
  setDetailMode(bleMode);
  if (!record) {
    fields.detailTitle.textContent = "暂无结果";
    fields.sentTopic.textContent = "-";
    fields.replyTopic.textContent = "-";
    fields.sentPayload.textContent = "{}";
    fields.receivedPayload.textContent = "[]";
    return;
  }
  fields.detailTitle.textContent = `${record.status} · ${record.name}${record.replyCode ? ` · code=${record.replyCode}` : ""}`;
  if (bleMode) {
    fields.sentTopic.textContent = record.sent?.payload?.rawHex || "-";
    fields.replyTopic.textContent = firstBleOuterFrame(record.received) || "-";
    fields.sentPayload.textContent = formatBleSent(record);
    fields.receivedPayload.textContent = formatBleReceived(record.received);
    return;
  }
  fields.sentTopic.textContent = record.sent.topic || "-";
  fields.replyTopic.textContent = record.replyTopic || "-";
  fields.sentPayload.textContent = JSON.stringify(record.sent.payload || {}, null, 2);
  fields.receivedPayload.textContent = JSON.stringify(record.received || [], null, 2);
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
  const response = await postJson("/api/report", { protocol: state.protocol, summary: reportSummary(), records: state.records });
  if (response.ok) {
    setStatus(`报告已导出：${response.markdown}`, "ok");
  } else {
    setStatus(response.error || "报告导出失败", "bad");
  }
}

function clearReport() {
  state.records = [];
  state.plannedTotal = 0;
  state.selectedRecordId = "";
  renderSummary();
  renderDetail(null);
  setStatus("结果已清空", "ok");
}

function reportSummary() {
  const total = state.plannedTotal || state.records.length;
  const completed = state.records.length;
  const passed = state.records.filter((record) => record.status === "成功").length;
  const noReply = state.records.filter((record) => record.message === "未收到回复" || record.message === "监听窗口内未收到设备上报").length;
  const failed = state.records.filter((record) => record.status === "失败").length;
  return { total, completed, passed, failed, noReply };
}

function judgeResult(result, sentPayload) {
  if (!result.ok) {
    return { passed: false, code: "", message: result.error || "执行失败" };
  }
  const received = result.received || [];
  if (!received.length) {
    return { passed: false, code: "", message: "未收到回复" };
  }

  if (state.protocol === "ble") {
    const parsed = received.find((item) => item?.payload && typeof item.payload === "object" && "status" in item.payload);
    if (!parsed) {
      return { passed: false, code: "", message: "BLE 回复未解析出 status" };
    }
    const status = String(parsed.payload.status);
    if (status === "0x00") {
      return { passed: true, code: status, message: "status=0x00" };
    }
    return { passed: false, code: status, message: `status=${status}` };
  }

  const serialNo = sentPayload?.serialNo;
  const matched = serialNo
    ? received.filter((item) => item?.payload && typeof item.payload === "object" && item.payload.serialNo === serialNo)
    : received;
  const candidates = matched.length ? matched : received;
  const payloadWithCode = candidates.find((item) => item?.payload && typeof item.payload === "object" && "code" in item.payload);

  if (!payloadWithCode) {
    return { passed: false, code: "", message: "回复缺少 code" };
  }

  const code = String(payloadWithCode.payload.code);
  if (code === "000000") {
    return { passed: true, code, message: "code=000000" };
  }
  return { passed: false, code, message: `code=${code}` };
}

function judgeClosure(verifications) {
  for (const verification of verifications) {
    const sentPayload = verification.result?.published?.payload || verification.built?.payload;
    const replyVerdict = judgeResult(verification.result || {}, sentPayload);
    if (!replyVerdict.passed) {
      return { passed: false, code: replyVerdict.code, message: `${verification.label}失败：${replyVerdict.message}` };
    }
    const dataVerdict = state.protocol === "ble" ? judgeBleVerificationData(verification) : judgeVerificationData(verification);
    if (!dataVerdict.passed) {
      return { passed: false, code: replyVerdict.code, message: `${verification.label}失败：${dataVerdict.message}` };
    }
  }
  if (state.protocol === "ble") {
    if (verifications.length) return { passed: true, code: "0x00", message: "status=0x00，闭环验证通过" };
    return { passed: true, code: "0x00", message: "status=0x00" };
  }
  if (verifications.length) return { passed: true, code: "000000", message: "code=000000，闭环验证通过" };
  return { passed: true, code: "000000", message: "code=000000" };
}

function judgeBleVerificationData(verification) {
  const received = verification.result?.received || [];
  const payload = received.find((item) => item?.payload && typeof item.payload === "object")?.payload;
  if (!payload) return { passed: false, message: "验证回复为空" };
  if (verification.kind === "bleStatusOnly") return { passed: true };
  const haystack = JSON.stringify(payload).toUpperCase();
  if (verification.kind === "bleContainsHex") {
    const expected = textToHex(verification.expected.valueText);
    return haystack.includes(expected) ? { passed: true } : { passed: false, message: `未找到 ${verification.expected.valueText}` };
  }
  if (verification.kind === "bleNotContainsHex") {
    const expected = textToHex(verification.expected.valueText);
    return haystack.includes(expected) ? { passed: false, message: `${verification.expected.valueText} 仍存在` } : { passed: true };
  }
  const tlv = Array.isArray(payload.tlv) ? payload.tlv : [];
  const actual = tlv.find((item) => item.tag === verification.expected.tag);
  if (!actual) return { passed: false, message: `未找到 ${verification.expected.tag}` };
  const expectedHex = String(verification.expected.valueHex || "").replace(/\s+/g, "").toUpperCase();
  const actualHex = String(actual.valueHex || "").replace(/\s+/g, "").toUpperCase();
  return actualHex === expectedHex ? { passed: true } : { passed: false, message: `${verification.expected.tag} 期望 ${expectedHex}，实际 ${actualHex}` };
}

function textToHex(text) {
  return [...String(text || "")]
    .map((char) => char.charCodeAt(0).toString(16).padStart(2, "0"))
    .join("")
    .toUpperCase();
}

function judgeVerificationData(verification) {
  const payload = firstReplyPayload(verification.result?.received || [], verification.result?.published?.payload?.serialNo);
  const data = payload?.data;
  if (verification.kind === "configEquals") {
    const actual = extractConfigValue(data, verification.expected.key);
    return valuesEqual(actual, verification.expected.value)
      ? { passed: true }
      : { passed: false, message: `${verification.expected.key} 期望 ${JSON.stringify(verification.expected.value)}，实际 ${JSON.stringify(actual)}` };
  }
  if (verification.kind === "configTime") {
    const actual = Number(extractConfigValue(data, verification.expected.key));
    const expected = Number(verification.expected.value);
    return Number.isFinite(actual) && Math.abs(actual - expected) <= 10
      ? { passed: true }
      : { passed: false, message: `${verification.expected.key} 期望接近 ${expected}，实际 ${JSON.stringify(actual)}` };
  }
  if (verification.kind === "permissionContains") {
    const haystack = JSON.stringify(data ?? "");
    const missing = (verification.expected.codes || []).filter((code) => !haystack.includes(String(code)));
    return missing.length ? { passed: false, message: `未查询到权限 ${missing.join("、")}` } : { passed: true };
  }
  if (verification.kind === "permissionNotContains") {
    const haystack = JSON.stringify(data ?? "");
    const existing = (verification.expected.codes || []).filter((code) => haystack.includes(String(code)));
    return existing.length ? { passed: false, message: `权限仍存在 ${existing.join("、")}` } : { passed: true };
  }
  return { passed: true };
}

function firstReplyPayload(received, serialNo) {
  const matched = serialNo
    ? received.find((item) => item?.payload && typeof item.payload === "object" && item.payload.serialNo === serialNo)
    : null;
  return matched?.payload || received.find((item) => item?.payload && typeof item.payload === "object")?.payload || null;
}

function extractConfigValue(data, dottedKey) {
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

function valuesEqual(actual, expected) {
  if (actual === expected) return true;
  if (Number.isFinite(Number(actual)) && Number.isFinite(Number(expected))) return Number(actual) === Number(expected);
  return String(actual) === String(expected);
}

function bestMonitorMatch(message, items) {
  if (state.protocol === "ble") {
    const command = message?.payload?.command;
    return items.find((item) => item.cmd === "*" || item.cmd === command) || items[0] || null;
  }
  const expectedUuid = fields.uuid.value.trim();
  const payload = message?.payload;
  if (!payload || typeof payload !== "object") return null;
  if (expectedUuid && payload.uuid !== expectedUuid) return null;

  return items
    .filter((item) => payload.cmd === item.cmd && matchExpectedData(payload.data, item.matchData || {}))
    .sort((a, b) => monitorMatchScore(b) - monitorMatchScore(a))[0] || null;
}

function recordStatusClass(status) {
  if (status === "成功") return "pass";
  return "fail";
}

function monitorMatchScore(item) {
  if (item.id === "event.access.noTag") return 40;
  if (item.id?.startsWith("event.access.") && !["event.access.success", "event.access.failed"].includes(item.id)) return 30;
  if (item.id?.startsWith("event.alarm.")) return 20 + Object.keys(item.matchData || {}).length;
  return Object.keys(item.matchData || {}).length;
}

function matchExpectedData(actual, expected) {
  if (!expected || Object.keys(expected).length === 0) return true;
  if (!actual || typeof actual !== "object") return false;
  for (const [key, value] of Object.entries(expected)) {
    if (value === undefined || value === null) continue;
    if (value === "__ABSENT__") {
      if (key in actual) return false;
      continue;
    }
    if (!(key in actual)) return false;
    if (actual[key] !== value) return false;
  }
  return true;
}

function maskBroker(broker) {
  return {
    host: broker.host || "",
    address: broker.address || "",
    port: broker.port || "",
    username: broker.username || "",
    password: broker.password ? "******" : "",
    authKey: broker.authKey ? "******" : "",
    clientId: broker.clientId || "",
  };
}

function expectedReplyTopic(request) {
  if (state.protocol === "ble") return "BLE Notify(自动发现)";
  return request.direction === "command" ? "access_device/v1/cmd/reply" : `access_device/v1/event/${request.uuid}/reply`;
}

async function postJson(url, body, options = {}) {
  let controller = null;
  if (options.abortable) {
    controller = new AbortController();
    state.currentController = controller;
  }
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: controller?.signal,
  });
  if (state.currentController === controller) {
    state.currentController = null;
  }
  return response.json();
}

function setBusy(busy) {
  state.running = busy;
  fields.stopRun.disabled = !busy;
  [fields.runSelected, fields.exportReport, fields.clearReport, fields.selectAll, fields.selectAllSafe, fields.selectNone].forEach((button) => {
    button.disabled = busy;
  });
  fields.startLiveListen.disabled = busy || Boolean(state.liveListenSessionId);
  updateBleConnectionUi();
  document.querySelectorAll("[data-select-category], [data-clear-category], [data-case-id], [data-report-case-id]").forEach((element) => {
    element.disabled = busy;
  });
}

function setStatus(text, kind) {
  fields.status.textContent = text;
  fields.status.className = `status ${kind || ""}`.trim();
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

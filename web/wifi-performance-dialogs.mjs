function visiblePanel(workspace) {
  return [...workspace.querySelectorAll("[data-performance-page]")].find((panel) => !panel.classList.contains("hidden"));
}

function configurableNodes(panel) {
  const directParameters = [...panel.children].filter((node) => node.classList?.contains("performance-form-grid"));
  const groupedParameters = [...panel.querySelectorAll(":scope > .performance-config-groups > .performance-config-group:not(.performance-config-thresholds)")];
  return [...directParameters, ...groupedParameters];
}

export function initWifiPerformanceDialogs({ workspace, saveForm }) {
  const bleDialog = document.getElementById("wifiBleConnectionDialog");
  const bleOpen = document.getElementById("openWifiBleDialog");
  const bleSummary = bleOpen?.querySelector("[data-wifi-ble-summary]");
  const configDialog = document.getElementById("wifiConfigDialog");
  const configContent = configDialog?.querySelector("[data-wifi-config-content]");
  const configTitle = configDialog?.querySelector("[data-wifi-config-title]");
  const configMessage = configDialog?.querySelector("[data-wifi-config-message]");
  const multiControl = document.getElementById("wifiMultiDeviceControl");
  if (!workspace || !bleDialog || !bleOpen || !configDialog || !configContent) return null;

  const entries = new Map();
  workspace.querySelectorAll("[data-performance-page]").forEach((panel) => {
    const nodes = configurableNodes(panel);
    if (!nodes.length) return;
    const anchors = nodes.map((node) => {
      const anchor = document.createComment(`wifi-config-${panel.id}`);
      node.before(anchor);
      node.classList.add("performance-dialog-source");
      return { node, anchor };
    });
    entries.set(panel, anchors);

    const summary = document.createElement("section");
    summary.className = "performance-config-summary";
    const inputCount = nodes.reduce((total, node) => total + node.querySelectorAll("input,select,textarea").length, 0);
    summary.innerHTML = `<div><strong>测试参数</strong><span>${inputCount} 项执行参数</span></div>`;
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "打开设置";
    button.addEventListener("click", () => openConfig(panel));
    const summaryActions = document.createElement("div");
    summaryActions.className = "performance-config-summary-actions";
    summaryActions.append(button);
    summary.append(summaryActions);
    const summaryTarget = nodes[0].parentElement?.classList.contains("performance-config-groups") ? nodes[0].parentElement : nodes[0];
    summaryTarget.before(summary);
  });

  function placeMultiControl(panel = visiblePanel(workspace)) {
    const actions = panel?.querySelector(":scope > .performance-config-summary .performance-config-summary-actions");
    if (actions && multiControl) actions.append(multiControl);
  }
  workspace.querySelectorAll("[data-performance-panel]").forEach((button) => {
    button.addEventListener("click", () => placeMultiControl(document.getElementById(button.dataset.performancePanel)));
  });
  placeMultiControl();

  let openedPanel = null;
  function restoreNodes() {
    if (!openedPanel) return;
    (entries.get(openedPanel) || []).forEach(({ node, anchor }) => {
      anchor.after(node);
      node.classList.add("performance-dialog-source");
    });
    openedPanel = null;
  }

  function openConfig(panel = visiblePanel(workspace)) {
    if (!panel || !entries.has(panel)) return;
    restoreNodes();
    openedPanel = panel;
    configTitle.textContent = `${panel.querySelector("h2")?.textContent || "当前测试项"} · 测试参数`;
    (entries.get(panel) || []).forEach(({ node }) => {
      node.classList.remove("performance-dialog-source");
      configContent.append(node);
    });
    configMessage.textContent = "修改会自动保存。";
    configDialog.showModal();
    requestAnimationFrame(() => configContent.querySelector("input,select,textarea")?.focus());
  }

  configDialog.addEventListener("close", () => {
    saveForm();
    restoreNodes();
  });
  configDialog.querySelector("[data-wifi-config-apply]")?.addEventListener("click", () => {
    configMessage.textContent = "已保存。";
  });

  bleOpen.addEventListener("click", () => {
    bleDialog.showModal();
    requestAnimationFrame(() => bleDialog.querySelector("input,select,button")?.focus());
  });
  bleDialog.addEventListener("close", () => bleOpen.focus());
  window.addEventListener("shared-ble-connection-change", (event) => {
    const connected = Boolean(event.detail?.connected);
    bleSummary.textContent = connected ? "已连接" : "未连接";
    bleOpen.classList.toggle("is-connected", connected);
  });
  bleSummary.textContent = window.sharedBleSessionId ? "已连接" : "未连接";

  return { openConfig };
}

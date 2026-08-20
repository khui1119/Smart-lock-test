function visiblePanel(workspace) {
  return [...workspace.querySelectorAll("[data-performance-page]")].find((panel) => !panel.classList.contains("hidden"));
}

function configurableNodes(panel) {
  return [...panel.children].filter((node) =>
    node.classList?.contains("performance-config-groups")
    || node.classList?.contains("performance-form-grid")
    || node.classList?.contains("performance-thresholds"));
}

export function initWifiPerformanceDialogs({ workspace, saveForm }) {
  const bleDialog = document.getElementById("wifiBleConnectionDialog");
  const bleOpen = document.getElementById("openWifiBleDialog");
  const bleSummary = bleOpen?.querySelector("[data-wifi-ble-summary]");
  const configDialog = document.getElementById("wifiConfigDialog");
  const configContent = configDialog?.querySelector("[data-wifi-config-content]");
  const configTitle = configDialog?.querySelector("[data-wifi-config-title]");
  const configMessage = configDialog?.querySelector("[data-wifi-config-message]");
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
    const thresholdCount = nodes.reduce((total, node) => total + node.querySelectorAll(".performance-config-thresholds input, .performance-thresholds input").length, 0);
    summary.innerHTML = `<div><strong>测试参数与结果判定</strong><span>${inputCount} 项参数${thresholdCount ? ` · ${thresholdCount} 项阈值` : ""}</span></div>`;
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "打开设置";
    button.addEventListener("click", () => openConfig(panel));
    summary.append(button);
    anchors[0].anchor.before(summary);
  });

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
    configTitle.textContent = `${panel.querySelector("h2")?.textContent || "当前测试项"} · 参数与结果判定`;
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
    configMessage.textContent = "已应用并保存。";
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

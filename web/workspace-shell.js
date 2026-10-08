(() => {
  const byId = (id) => document.getElementById(id);
  const workspaces = {
    mqtt: "protocolWorkspace",
    ble: "protocolWorkspace",
    consistency: "consistencyWorkspace",
    "model-management": "protocolManagementWorkspace",
    "protocol-management": "protocolManagementWorkspace",
    "model-protocol-management": "protocolManagementWorkspace",
    "case-management": "caseManagementWorkspace",
    "wifi-performance": "wifiPerformanceWorkspace",
    "ble-performance": "blePerformanceWorkspace",
    "report-aggregate": "reportAggregateWorkspace",
    "embedded-broker": "embeddedBrokerWorkspace",
    "user-management": "userManagementWorkspace",
  };
  const headings = {
    mqtt: ["MQTT 协议测试面板", "选择测试项，一次执行，简洁看结果"],
    ble: ["BLE 协议测试面板", "选择测试项，一次执行，简洁看结果"],
    consistency: ["BLE/MQTT 一致性验证", "配置与权限跨协议验证，逐步查看发送、回复和校验结果"],
    "model-protocol-management": ["型号与协议管理", ""],
    "case-management": ["用例管理", "查看内置、手动和协议生成的 MQTT/BLE 用例"],
    "wifi-performance": ["WiFi 性能测试", "Ping、iperf2 TCP/UDP、WiFi压测、MQTT消息堵塞和业务并发"],
    "ble-performance": ["蓝牙性能测试", "ESP32执行连接计时、稳定性、循环连接和压测"],
    "report-aggregate": ["报告汇总", "汇总 BLE 与 WiFi 性能报告"],
    "embedded-broker": ["MQTT Broker", "Mosquitto 运行管理、客户端状态与原生链路耗时追踪"],
    "user-management": ["用户管理", "创建、编辑平台账号并重置密码"],
  };
  const buttons = [...document.querySelectorAll("[data-workspace]")];

  ["mqttCustomCaseDialog", "bleCustomCaseDialog"].forEach((id) => {
    const dialog = byId(id);
    if (dialog?.parentElement !== document.body) document.body.append(dialog);
  });

  function setWorkspace(workspace, announce = true) {
    if (!workspaces[workspace]) return;
    if (["model-management", "protocol-management"].includes(workspace)) workspace = "model-protocol-management";
    const visibleId = workspaces[workspace];
    new Set(Object.values(workspaces)).forEach((id) => byId(id)?.classList.toggle("hidden", id !== visibleId));
    buttons.forEach((button) => button.classList.toggle("active", button.dataset.workspace === workspace));
    buttons.forEach((button) => {
      if (button.dataset.workspace === workspace) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    });
    const managementMenu = byId("protocolCaseNavigation");
    if (managementMenu && (workspace === "protocol-management" || workspace === "case-management")) managementMenu.open = true;
    const heading = headings[workspace];
    if (heading) {
      byId("pageTitle").textContent = heading[0];
      byId("subtitle").textContent = heading[1];
    }
    if (announce) window.dispatchEvent(new CustomEvent("platform-workspace-change", { detail: { workspace } }));
  }

  buttons.forEach((button) => button.addEventListener("click", (event) => {
    if (!event.defaultPrevented) setWorkspace(button.dataset.workspace);
  }));
  window.DEVICE_TEST_SET_WORKSPACE = setWorkspace;
  setWorkspace("mqtt", false);
})();

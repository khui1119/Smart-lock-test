import { renderBase64Input } from "./base64-input.mjs";
import { renderUpgradeConfigReuse } from "./upgrade-config-reuse.mjs";

export function renderManualTransportForm(root, transport) {
  const mqtt = transport === "mqtt";
  const ble = transport === "ble";
  root.querySelectorAll("[data-manual-mqtt-feature]").forEach((row) => { row.hidden = !mqtt; });
  root.querySelectorAll("[data-manual-request-label]").forEach((label) => { label.textContent = ble ? "BLE 命令 / 发送 JSON" : "发送 JSON"; });
  root.querySelectorAll("[data-manual-response-label]").forEach((label) => { label.textContent = ble ? "预期回复状态 / JSON" : "预期响应 JSON"; });
  root.querySelectorAll("[data-manual-result-meaning-field]").forEach((field) => { field.hidden = !mqtt && !ble; });
  root.querySelectorAll("[data-manual-upgrade-config]").forEach((parent) => {
    parent.replaceChildren();
    if (!mqtt && !ble) return;
    const input = parent.parentElement.querySelector("[data-manual-request]");
    for (const render of [renderBase64Input, renderUpgradeConfigReuse]) render(parent, {
      transport,
      readRequest: () => input.value.trim() ? JSON.parse(input.value) : null,
      writeRequest: next => { input.value = JSON.stringify(next, null, 2); input.dispatchEvent(new Event("input", { bubbles: true })); },
      isReadOnly: () => input.disabled || globalThis.SMARTLOCK_CLOUD?.role === "user",
    });
  });
}

export function addManualFeature(template, container, transport, createId, onRemove) {
  const row = template.content.firstElementChild.cloneNode(true);
  row.dataset.manualFeatureId = createId();
  row.dataset.manualOperationId = createId();
  row.querySelector("[data-manual-remove-feature]").addEventListener("click", () => onRemove(row));
  container.append(row);
  renderManualTransportForm(container, transport);
  return row;
}

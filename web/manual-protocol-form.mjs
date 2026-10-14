export function renderManualTransportForm(root, transport) {
  const mqtt = transport === "mqtt";
  const ble = transport === "ble";
  root.querySelectorAll("[data-manual-mqtt-feature]").forEach((row) => { row.hidden = !mqtt; });
  root.querySelectorAll("[data-manual-request-label]").forEach((label) => { label.textContent = ble ? "BLE 命令 / 发送 JSON" : "发送 JSON"; });
  root.querySelectorAll("[data-manual-response-label]").forEach((label) => { label.textContent = ble ? "预期回复状态 / JSON" : "预期响应 JSON"; });
  root.querySelectorAll("[data-manual-result-meaning-field]").forEach((field) => { field.hidden = !mqtt && !ble; });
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

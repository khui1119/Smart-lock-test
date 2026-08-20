const byId = (id) => document.getElementById(id);

const FALLBACK_SCHEMA = Object.freeze({
  mqtt: Object.freeze([
    { key: "host", label: "MQTT 地址" },
    { key: "port", label: "MQTT 端口" },
    { key: "username", label: "用户名" },
    { key: "password", label: "密码" },
    { key: "uuid", label: "设备 UUID" },
    { key: "modelId", label: "已发布型号" },
    { key: "timeout", label: "等待回复秒数" },
  ]),
  ble: Object.freeze([
    { key: "keyword", label: "设备 SN/名称" },
    { key: "address", label: "扫描到的设备" },
    { key: "authKey", label: "认证秘钥" },
    { key: "timeout", label: "等待回复秒数" },
  ]),
});

export const MQTT_CONNECTION_GROUPS = Object.freeze([
  { id: "protocol", name: "MQTT 协议自动化", fields: { host: "host", port: "port", username: "username", password: "password", uuid: "uuid", modelId: "mqttDeviceProfile", timeout: "timeout" } },
  { id: "ble-provisioning", name: "BLE 设备入网参数", fields: { host: "bleMqttHost", port: "bleMqttPort", username: "bleMqttUsername", password: "bleMqttPassword" } },
  { id: "consistency", name: "BLE/MQTT 一致性", fields: { host: "consistencyBroker", port: "consistencyBrokerPort", username: "consistencyUsername", password: "consistencyPassword", uuid: "consistencyUuid", modelId: "consistencyDeviceProfile", timeout: "consistencyTimeout" } },
  { id: "mqtt-blocking", name: "MQTT 消息堵塞", fields: { host: "wifiBlockingBroker", port: "wifiBlockingBrokerPort", username: "wifiBlockingUsername", password: "wifiBlockingPassword", uuid: "wifiBlockingUuid" } },
  { id: "mqtt-concurrency", name: "MQTT 业务并发", fields: { host: "wifiMqttBroker", port: "wifiMqttBrokerPort", username: "wifiMqttUsername", password: "wifiMqttPassword", uuid: "wifiMqttUuid" } },
  { id: "wifi-stability", name: "WiFi 稳定性", fields: { host: "wifiStabilityBroker", port: "wifiStabilityBrokerPort", username: "wifiStabilityUsername", password: "wifiStabilityPassword", uuid: "wifiStabilityUuid" } },
]);

const BLE_FIELD_SELECTORS = Object.freeze({
  keyword: "[data-shared-ble-keyword]",
  address: "[data-shared-ble-device]",
  authKey: "[data-shared-ble-auth]",
  timeout: "[data-shared-ble-timeout]",
});

let schema = FALLBACK_SCHEMA;

function groupDefinition(groupId) {
  const group = MQTT_CONNECTION_GROUPS.find((item) => item.id === groupId);
  if (!group) throw new Error(`未知 MQTT 连接参数组：${groupId}`);
  return group;
}

function dispatchFieldChange(field) {
  field.dispatchEvent(new Event("input", { bubbles: true }));
  field.dispatchEvent(new Event("change", { bubbles: true }));
}

export function readMqttConnection(groupId) {
  const group = groupDefinition(groupId);
  const value = {};
  Object.entries(group.fields).forEach(([key, id]) => {
    const field = byId(id);
    if (!field) return;
    if (key === "port" || key === "timeout") value[key] = Number(field.value);
    else if (key === "password") value[key] = String(field.value || "");
    else value[key] = String(field.value || "").trim();
  });
  return value;
}

export function hydrateMqttConnectionDefaults(targetGroupId, sourceGroupId = "protocol") {
  const target = groupDefinition(targetGroupId);
  const source = groupDefinition(sourceGroupId);
  ["host", "port", "username", "password", "uuid", "modelId"].forEach((key) => {
    const targetField = byId(target.fields[key]);
    const sourceField = byId(source.fields[key]);
    if (!targetField || !sourceField || String(targetField.value || "").trim()) return;
    targetField.value = sourceField.value;
    dispatchFieldChange(targetField);
  });
}

export function applyMqttBrokerConnection(config, { persistPassword = true } = {}) {
  const applied = [];
  MQTT_CONNECTION_GROUPS.forEach((group) => {
    const host = byId(group.fields.host);
    if (!host) return;
    const values = { host: config.host, port: config.port, username: config.username };
    if (persistPassword && config.password !== undefined) values.password = config.password;
    Object.entries(values).forEach(([key, value]) => {
      const field = byId(group.fields[key]);
      if (!field) return;
      field.value = String(value ?? "");
      dispatchFieldChange(field);
    });
    applied.push(group.name);
  });
  return applied;
}

export function enforceConnectionFieldOrder(root = document) {
  const mqttOrder = new Map((schema.mqtt || FALLBACK_SCHEMA.mqtt).map((item, index) => [item.key, index]));
  MQTT_CONNECTION_GROUPS.forEach((group) => {
    const nodes = Object.entries(group.fields).map(([key, id]) => ({ key, node: root.getElementById?.(id)?.closest("label") || byId(id)?.closest("label") })).filter((item) => item.node);
    const parents = new Set(nodes.map((item) => item.node.parentElement));
    parents.forEach((parent) => {
      const ordered = nodes.filter((item) => item.node.parentElement === parent).sort((left, right) => (mqttOrder.get(left.key) ?? 999) - (mqttOrder.get(right.key) ?? 999)).map((item) => item.node);
      parent.prepend(...ordered);
    });
  });
  const bleOrder = new Map((schema.ble || FALLBACK_SCHEMA.ble).map((item, index) => [item.key, index]));
  root.querySelectorAll?.("[data-shared-ble-connection]").forEach((card) => {
    const nodes = Object.entries(BLE_FIELD_SELECTORS)
      .map(([key, selector]) => ({ key, node: card.querySelector(selector)?.closest("label") }))
      .filter((item) => item.node);
    const parents = new Set(nodes.map((item) => item.node.parentElement));
    parents.forEach((parent) => {
      const ordered = nodes.filter((item) => item.node.parentElement === parent).sort((left, right) => (bleOrder.get(left.key) ?? 999) - (bleOrder.get(right.key) ?? 999)).map((item) => item.node);
      parent.prepend(...ordered);
    });
  });
}

export function setConnectionParameterSchema(value) {
  const mqtt = Array.isArray(value?.mqtt) && value.mqtt.length ? value.mqtt : FALLBACK_SCHEMA.mqtt;
  const ble = Array.isArray(value?.ble) && value.ble.length ? value.ble : FALLBACK_SCHEMA.ble;
  schema = { mqtt, ble };
  enforceConnectionFieldOrder();
  window.dispatchEvent(new CustomEvent("shared-connection-parameter-schema", { detail: schema }));
}

export function connectionParameterSchema() {
  return schema;
}

enforceConnectionFieldOrder();

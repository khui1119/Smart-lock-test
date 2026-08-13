export async function runMqttConcurrentQuery({
  fields,
  requireProfile,
  modelId,
  runtimeNumber,
  postJson,
  appendExecutionLog,
  setStatus,
}) {
  if (!requireProfile()) return;
  const button = fields.mqttConcurrentQuery;
  button.disabled = true;
  fields.mqttConcurrentQueryMessage.textContent = "并发查询中…";
  try {
    const result = await postJson("/api/mqtt/concurrent-query", {
      modelId: modelId() || "",
      uuid: fields.uuid.value.trim(),
      timeout: runtimeNumber("timeout", 15),
      broker: {
        host: fields.host.value.trim(),
        port: Number(fields.port.value || 1883),
        username: fields.username.value.trim(),
        password: fields.password.value,
        keepalive: runtimeNumber("mqttKeepalive", 30),
      },
      queries: [
        { caseId: "getConfig.doorInfo", cmd: "getConfig", data: "doorInfo" },
        { caseId: "getPermission", cmd: "getPermission", data: { page: 0, size: 5 } },
      ],
    });
    const summary = result.summary || {};
    const message = result.ok
      ? `成功：${summary.received}/${summary.requested}，无串包、无丢失`
      : `失败：收到 ${summary.received || 0}/${summary.requested || 2}，丢失 ${summary.missing || 0}，重复 ${summary.duplicate || 0}，异常应答 ${summary.unrelated || 0}`;
    fields.mqttConcurrentQueryMessage.textContent = message;
    appendExecutionLog(`MQTT 并发查询：${message}`, result.ok ? "ok" : "bad");
    setStatus(message, result.ok ? "ok" : "bad");
  } catch (error) {
    const message = error.message || String(error);
    fields.mqttConcurrentQueryMessage.textContent = message;
    appendExecutionLog(`MQTT 并发查询失败：${message}`, "bad");
    setStatus(message, "bad");
  } finally {
    button.disabled = false;
  }
}

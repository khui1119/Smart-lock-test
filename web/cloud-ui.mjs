const byId = (id) => document.getElementById(id);
let loggedIn = false;
let pairExpires = 0;
async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json", "X-Smartlock-Request": "1" }, body: JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok) {
    if (response.status === 401) showLogin();
    throw new Error(result.error || "请求失败");
  }
  return result;
}
function showLogin() { loggedIn = false; byId("loginPanel").hidden = false; byId("workspace").hidden = true; }
function message(value = "") { byId("message").textContent = value; }
async function refreshStatus() {
  try {
    const status = await api("/cloud/status");
    const first = !loggedIn;
    loggedIn = true;
    byId("loginPanel").hidden = true;
    byId("workspace").hidden = false;
    byId("account").textContent = status.user;
    byId("computer").textContent = status.agent || "尚未配对";
    byId("connection").textContent = status.online ? "在线 · 可以开始测试" : "离线 · 不接收测试请求";
    byId("openPlatform").hidden = !status.online;
    byId("offlineHint").hidden = status.online;
    byId("pair").disabled = status.online;
    if (status.online || Date.now() >= pairExpires) byId("pairBox").hidden = true;
    if (first) await Promise.all([reports(), history()]);
  } catch (error) { if (loggedIn) message(error.message); }
}
async function reports() {
  const result = await api("/cloud/reports");
  byId("reports").replaceChildren();
  for (const file of result.files) {
    const li = document.createElement("li");
    const link = document.createElement("a");
    link.textContent = file.name; link.href = file.url; link.target = "_blank"; link.rel = "noopener";
    if (!file.name.endsWith(".html")) link.download = file.name;
    li.append(link); byId("reports").append(li);
  }
  if (!result.files.length) byId("reports").textContent = "暂无报告";
}
async function history() {
  const result = await api("/cloud/history");
  const labels = { queued: "等待执行", delivered: "已送达", completed: "已完成", failed: "失败", unknown: "结果未知", "not-sent": "未发送" };
  byId("history").replaceChildren();
  for (const job of result.jobs) {
    const row = document.createElement("tr");
    for (const value of [new Date(job.created * 1000).toLocaleString(), job.path, labels[job.state] || job.state]) {
      const cell = document.createElement("td"); cell.textContent = value; row.append(cell);
    }
    byId("history").append(row);
  }
}
async function action(button, operation) {
  button.disabled = true; message();
  try { await operation(); } catch (error) { message(error.message); }
  finally { button.disabled = false; }
}
byId("loginForm").addEventListener("submit", (event) => {
  event.preventDefault();
  action(event.submitter, async () => {
    await api("/cloud/login", { username: byId("username").value.trim(), password: byId("password").value });
    byId("password").value = ""; await refreshStatus();
  });
});
byId("logout").addEventListener("click", (event) => action(event.target, async () => { await api("/cloud/logout", {}); showLogin(); }));
byId("pair").addEventListener("click", (event) => action(event.target, async () => {
  const result = await api("/cloud/pair", {}); pairExpires = Date.now() + result.expiresIn * 1000;
  byId("pairCode").textContent = result.code; byId("pairBox").hidden = false;
}));
byId("refreshReports").addEventListener("click", (event) => action(event.target, reports));
byId("refreshHistory").addEventListener("click", (event) => action(event.target, history));
await refreshStatus();
setInterval(refreshStatus, 5000);

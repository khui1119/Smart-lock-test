const byId = (id) => document.getElementById(id);
let loggedIn = false;
let pairExpires = 0;
let currentStatus;
async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json", "X-Smartlock-Request": "1", ...(currentStatus ? {"X-Smartlock-Account": String(currentStatus.userId)} : {}) }, body: JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok) {
    if (response.status === 401) showLogin();
    throw new Error(result.error || "请求失败");
  }
  return result;
}
async function get(path) { return api(path); }
function showLogin() { loggedIn = false; byId("loginPanel").hidden = false; byId("workspace").hidden = true; }
function message(value = "") { byId("message").textContent = value; }
async function refreshStatus() {
  try {
    const status = await api("/cloud/status");
    const first = !loggedIn;
    loggedIn = true;
    currentStatus = status;
    byId("loginPanel").hidden = true;
    byId("workspace").hidden = false;
    byId("account").textContent = status.user;
    byId("computer").textContent = status.agent || "尚未配对";
    byId("connection").textContent = status.online ? "在线 · 可以开始测试" : "离线 · 不接收测试请求";
    byId("openPlatform").hidden = false;
    byId("offlineHint").hidden = status.online;
    byId("pair").disabled = status.online;
    byId("adminPanel").hidden = status.role !== "admin";
    if (status.role === "admin" && first) await users();
    if (status.online || Date.now() >= pairExpires) byId("pairBox").hidden = true;
    if (first) await Promise.all([reports(), history()]);
  } catch (error) { if (loggedIn) message(error.message); }
}
async function users() { const result = await get("/cloud/users"); byId("users").replaceChildren(...(result.users || []).map((user) => { const row = document.createElement("tr"); [user.id, user.name, user.role === "admin" ? "管理员" : "测试人员"].forEach((value) => { const cell = document.createElement("td"); cell.textContent = value; row.append(cell); }); const cell = document.createElement("td"); const button = document.createElement("button"); button.type = "button"; button.textContent = "查看"; button.addEventListener("click", () => action(button, () => inspectUser(user))); cell.append(button); row.append(cell); return row; })); }
function reportLinks(files, target) {
  target.replaceChildren();
  for (const file of files) {
    const li = document.createElement("li"), link = document.createElement("a");
    link.textContent = file.name; link.href = file.url; link.target = "_blank"; link.rel = "noopener";
    li.append(link); target.append(li);
  }
  if (!files.length) target.textContent = "暂无报告";
}
async function inspectUser(user) {
  const query = `?user=${encodeURIComponent(user.id)}`;
  const [preferences, historyResult, reportsResult] = await Promise.all([
    get(`/cloud/preferences${query}`), get(`/cloud/history${query}`), get(`/cloud/reports${query}`),
  ]);
  byId("userInspector").hidden = false;
  byId("inspectedUser").textContent = `账号详情：${user.name} · 只读`;
  byId("userPreferences").replaceChildren();
  for (const key of Object.keys(preferences.preferences || {})) {
    const row = document.createElement("tr");
    for (const value of [key, "••••••", preferences.preferenceVersions[key] || 0]) {
      const cell = document.createElement("td"); cell.textContent = value; row.append(cell);
    }
    byId("userPreferences").append(row);
  }
  byId("userHistory").replaceChildren();
  for (const job of historyResult.jobs || []) {
    const row = document.createElement("p");
    row.textContent = `${new Date(job.created * 1000).toLocaleString()} · ${job.path} · ${job.state}`;
    appendResultLink(row, job, user.id); byId("userHistory").append(row);
  }
  reportLinks(reportsResult.files || [], byId("userReports"));
}
function appendResultLink(parent, job, owner = currentStatus.userId) {
  if (!["completed", "failed"].includes(job.state)) return;
  const link = document.createElement("a");
  link.textContent = " 查看已保存结果";
  link.href = `/cloud/result?id=${encodeURIComponent(job.id)}&user=${owner}`;
  link.target = "_blank"; link.rel = "noopener"; parent.append(link);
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
    appendResultLink(row.lastElementChild, job);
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
byId("refreshUsers").addEventListener("click", (event) => action(event.target, users));
byId("createUserForm").addEventListener("submit", (event) => { event.preventDefault(); action(event.submitter, async () => { await api("/cloud/users", { name: byId("newUserName").value.trim(), password: byId("newUserPassword").value, role: byId("newUserRole").value }); event.target.reset(); await users(); }); });
let publicVersion = null;
byId("publicProtocol").addEventListener("change", () => { publicVersion = null; byId("publishCases").disabled = true; byId("publicCases").value = ""; });
byId("loadPublicCases").addEventListener("click", (event) => action(event.target, async () => {
  const result = await api(`/cloud/public-cases?protocol=${byId("publicProtocol").value}`);
  publicVersion = result.publicVersion;
  byId("publicCases").value = JSON.stringify({cases: result.publicCatalog.cases, hiddenCaseIds: result.publicCatalog.hiddenCaseIds}, null, 2);
  byId("publishCases").disabled = false;
}));
byId("publishCases").addEventListener("click", (event) => action(event.target, async () => {
  if (publicVersion === null) throw new Error("请先加载当前版本");
  const catalog = JSON.parse(byId("publicCases").value);
  const result = await api("/cloud/public-cases", {protocol: byId("publicProtocol").value, version: publicVersion, catalog});
  publicVersion = result.publicVersion; message("公共用例已发布，请刷新测试页面加载新版本");
}));
await refreshStatus();
setInterval(refreshStatus, 5000);

const cloud = window.SMARTLOCK_CLOUD;
const byId = (id) => document.getElementById(id);

if (cloud) {
  const accountButton = byId("cloudAccountButton");
  const accountDialog = byId("cloudAccountDialog");
  const adminTab = byId("userManagementTab");
  let publicCasesVersion = null;

  async function api(path, body) {
    const response = await fetch(path, body === undefined ? {} : {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const result = await response.json().catch(() => ({}));
    if (response.status === 401) {
      location.replace("/");
      throw new Error("登录已失效，请重新登录");
    }
    if (!response.ok || result.ok === false) throw new Error(result.error || "请求失败");
    return result;
  }

  function setMessage(target, text = "", error = false) {
    target.textContent = text;
    target.dataset.state = error ? "error" : "info";
  }

  function renderStatus(status) {
    Object.assign(cloud, status);
    byId("cloudAccountName").textContent = status.user;
    byId("cloudAccountValue").textContent = `${status.user}（${status.role === "admin" ? "管理员" : "测试人员"}）`;
    byId("cloudAgentValue").textContent = status.agent || "尚未配对";
    byId("cloudConnectionValue").textContent = status.online ? "在线，可以运行设备测试" : "离线，仅可查看和编辑云端数据";
    byId("cloudOnlineDot").classList.toggle("online", status.online);
    byId("cloudPairButton").disabled = status.online;
    byId("cloudPairHint").textContent = status.online ? "执行端已连接。更换电脑前先关闭当前执行端并等待约 45 秒。" : "运行设备测试前，请在自己的 Windows 电脑上启动执行端。";
  }

  async function refreshStatus(showFailure = false) {
    try { renderStatus(await api("/cloud/status")); }
    catch (error) { if (showFailure) setMessage(byId("cloudAccountMessage"), error.message, true); }
  }

  function userRow(user) {
    const row = document.createElement("tr");
    const nameCell = document.createElement("td");
    const roleCell = document.createElement("td");
    const passwordCell = document.createElement("td");
    const actionCell = document.createElement("td");
    const name = document.createElement("strong");
    const role = document.createElement("select");
    const password = document.createElement("input");
    const save = document.createElement("button");
    name.textContent = user.name;
    nameCell.append(name);
    role.setAttribute("aria-label", `${user.name} 的角色`);
    role.append(new Option("测试人员", "user"), new Option("管理员", "admin"));
    role.value = user.role;
    role.disabled = user.id === cloud.userId;
    roleCell.append(role);
    password.type = "password";
    password.autocomplete = "new-password";
    password.placeholder = "留空则不修改";
    password.setAttribute("aria-label", `重置 ${user.name} 的密码`);
    passwordCell.append(password);
    save.type = "button";
    save.textContent = "保存";
    save.addEventListener("click", async () => {
      const payload = { action: "update", id: user.id };
      if (role.value !== user.role) payload.role = role.value;
      if (password.value) payload.password = password.value;
      save.disabled = true;
      setMessage(byId("cloudUsersMessage"));
      try {
        if (!("role" in payload) && !("password" in payload)) throw new Error("没有需要保存的修改");
        await api("/cloud/users", payload);
        if (user.id === cloud.userId && payload.password) {
          location.replace("/");
          return;
        }
        setMessage(byId("cloudUsersMessage"), `已更新账号 ${user.name}`);
        await loadUsers();
      } catch (error) { setMessage(byId("cloudUsersMessage"), error.message, true); }
      finally { save.disabled = false; }
    });
    actionCell.append(save);
    row.append(nameCell, roleCell, passwordCell, actionCell);
    return row;
  }

  async function loadUsers() {
    const result = await api("/cloud/users");
    byId("cloudUsers").replaceChildren(...result.users.map(userRow));
  }

  accountButton.classList.remove("hidden");
  renderStatus(cloud);
  accountButton.addEventListener("click", () => { accountDialog.showModal(); refreshStatus(true); });
  byId("cloudPairButton").addEventListener("click", async (event) => {
    event.currentTarget.disabled = true;
    setMessage(byId("cloudAccountMessage"));
    try {
      const result = await api("/cloud/pair", {});
      const output = byId("cloudPairCode");
      output.textContent = result.code;
      output.hidden = false;
      byId("cloudPairHint").textContent = "请在 Windows 执行端输入此配对码，5 分钟内有效且仅可使用一次。";
    } catch (error) { setMessage(byId("cloudAccountMessage"), error.message, true); }
    finally { event.currentTarget.disabled = Boolean(cloud.online); }
  });
  byId("cloudLogoutButton").addEventListener("click", async (event) => {
    event.currentTarget.disabled = true;
    try { await api("/cloud/logout", {}); location.replace("/"); }
    catch (error) { setMessage(byId("cloudAccountMessage"), error.message, true); event.currentTarget.disabled = false; }
  });

  if (cloud.role === "admin") {
    adminTab.classList.remove("hidden");
    adminTab.addEventListener("click", () => loadUsers().catch(error => setMessage(byId("cloudUsersMessage"), error.message, true)));
    byId("refreshCloudUsers").addEventListener("click", (event) => {
      event.currentTarget.disabled = true;
      loadUsers().catch(error => setMessage(byId("cloudUsersMessage"), error.message, true)).finally(() => { event.currentTarget.disabled = false; });
    });
    byId("createCloudUserForm").addEventListener("submit", async (event) => {
      event.preventDefault();
      const submit = event.submitter;
      submit.disabled = true;
      setMessage(byId("cloudUsersMessage"));
      try {
        await api("/cloud/users", { name: byId("newCloudUserName").value.trim(), password: byId("newCloudUserPassword").value, role: byId("newCloudUserRole").value });
        event.currentTarget.reset();
        setMessage(byId("cloudUsersMessage"), "账号已创建");
        await loadUsers();
      } catch (error) { setMessage(byId("cloudUsersMessage"), error.message, true); }
      finally { submit.disabled = false; }
    });
    byId("cloudPublicProtocol").addEventListener("change", () => {
      publicCasesVersion = null;
      byId("cloudPublicCases").value = "";
      byId("publishCloudPublicCases").disabled = true;
    });
    byId("loadCloudPublicCases").addEventListener("click", async (event) => {
      event.currentTarget.disabled = true;
      try {
        const result = await api(`/cloud/public-cases?protocol=${byId("cloudPublicProtocol").value}`);
        publicCasesVersion = result.publicVersion;
        byId("cloudPublicCases").value = JSON.stringify(result.publicCatalog, null, 2);
        byId("publishCloudPublicCases").disabled = false;
      } catch (error) { setMessage(byId("cloudUsersMessage"), error.message, true); }
      finally { event.currentTarget.disabled = false; }
    });
    byId("publishCloudPublicCases").addEventListener("click", async (event) => {
      event.currentTarget.disabled = true;
      try {
        if (publicCasesVersion === null) throw new Error("请先加载当前版本");
        const result = await api("/cloud/public-cases", { protocol: byId("cloudPublicProtocol").value, version: publicCasesVersion, catalog: JSON.parse(byId("cloudPublicCases").value) });
        publicCasesVersion = result.publicVersion;
        setMessage(byId("cloudUsersMessage"), "公共用例已发布");
      } catch (error) { setMessage(byId("cloudUsersMessage"), error.message, true); }
      finally { event.currentTarget.disabled = false; }
    });
  }

  setInterval(() => refreshStatus(false), 15000);
}

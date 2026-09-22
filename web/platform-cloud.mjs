const cloud = window.SMARTLOCK_CLOUD;
const byId = (id) => document.getElementById(id);

if (cloud) {
  const accountDialog = byId("cloudAccountDialog");
  const adminTab = byId("userManagementTab");
  let usersLoaded = false;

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

  function openDialog(dialog, focusTarget) {
    if (!dialog.open) dialog.showModal();
    requestAnimationFrame(() => focusTarget?.focus());
  }

  function renderStatus(status) {
    Object.assign(cloud, status);
    byId("cloudAccountName").textContent = status.user;
    byId("cloudAccountValue").textContent = `${status.user}（${status.role === "admin" ? "管理员" : "测试人员"}）`;
    byId("cloudAgentValue").textContent = status.agent || "尚未配对";
    byId("cloudConnectionValue").textContent = status.online ? "在线，可以运行设备测试" : "离线";
    byId("cloudOnlineDot").classList.toggle("online", status.online);
    byId("cloudPairButton").disabled = status.online;
    byId("cloudPairHint").textContent = status.online
      ? "当前执行端已连接。更换电脑前请先关闭旧执行端。"
      : "使用一次性配对码，将当前电脑的执行端连接到此账号。";
  }

  async function refreshStatus(showFailure = false) {
    try { renderStatus(await api("/cloud/status")); }
    catch (error) { if (showFailure) setMessage(byId("cloudAccountMessage"), error.message, true); }
  }

  function openEditDialog(user) {
    byId("editCloudUserId").value = String(user.id);
    byId("editCloudUserName").value = user.name;
    byId("editCloudUserRole").value = user.role;
    byId("editCloudUserRole").disabled = user.id === cloud.userId;
    setMessage(byId("editCloudUserMessage"));
    openDialog(byId("editCloudUserDialog"), byId("editCloudUserName"));
  }

  function openResetDialog(user) {
    byId("resetCloudPasswordUserId").value = String(user.id);
    byId("resetCloudPasswordAccount").textContent = `账号：${user.name}`;
    byId("resetCloudPasswordValue").value = "";
    setMessage(byId("resetCloudPasswordMessage"));
    openDialog(byId("resetCloudPasswordDialog"), byId("resetCloudPasswordValue"));
  }

  function userRow(user) {
    const row = document.createElement("tr");
    const nameCell = document.createElement("td");
    const roleCell = document.createElement("td");
    const actionCell = document.createElement("td");
    const name = document.createElement("strong");
    const role = document.createElement("span");
    const actions = document.createElement("div");
    const edit = document.createElement("button");
    const reset = document.createElement("button");
    name.textContent = user.name;
    role.className = `cloud-role-badge ${user.role}`;
    role.textContent = user.role === "admin" ? "admin" : "测试人员";
    actions.className = "cloud-user-actions";
    edit.type = reset.type = "button";
    edit.textContent = "编辑";
    reset.textContent = "重置密码";
    edit.addEventListener("click", () => openEditDialog(user));
    reset.addEventListener("click", () => openResetDialog(user));
    nameCell.append(name);
    roleCell.append(role);
    actions.append(edit, reset);
    actionCell.append(actions);
    row.append(nameCell, roleCell, actionCell);
    return row;
  }

  async function loadUsers() {
    setMessage(byId("cloudUsersMessage"), "正在加载用户…");
    try {
      const result = await api("/cloud/users");
      byId("cloudUsers").replaceChildren(...result.users.map(userRow));
      usersLoaded = true;
      setMessage(byId("cloudUsersMessage"));
    } catch (error) {
      setMessage(byId("cloudUsersMessage"), error.message, true);
      throw error;
    }
  }

  byId("cloudAccountButton").classList.remove("hidden");
  renderStatus(cloud);
  byId("cloudAccountButton").addEventListener("click", () => {
    setMessage(byId("cloudAccountMessage"));
    openDialog(accountDialog);
    refreshStatus(true);
  });
  byId("closeCloudAccountDialog").addEventListener("click", () => accountDialog.close());
  byId("cloudPairButton").addEventListener("click", async (event) => {
    event.currentTarget.disabled = true;
    setMessage(byId("cloudAccountMessage"));
    try {
      const result = await api("/cloud/pair", {});
      const output = byId("cloudPairCode");
      output.textContent = result.code;
      output.hidden = false;
      byId("cloudPairHint").textContent = "请在 Windows 执行端输入此配对码，5 分钟内有效且只能使用一次。";
    } catch (error) { setMessage(byId("cloudAccountMessage"), error.message, true); }
    finally { event.currentTarget.disabled = Boolean(cloud.online); }
  });
  byId("cloudLogoutButton").addEventListener("click", async (event) => {
    event.currentTarget.disabled = true;
    try { await api("/cloud/logout", {}); location.replace("/"); }
    catch (error) { setMessage(byId("cloudAccountMessage"), error.message, true); event.currentTarget.disabled = false; }
  });

  document.querySelectorAll("[data-close-cloud-dialog]").forEach((button) => {
    button.addEventListener("click", () => button.closest("dialog")?.close());
  });

  if (cloud.role === "admin") {
    adminTab.classList.remove("hidden");
    adminTab.addEventListener("click", () => { if (!usersLoaded) loadUsers().catch(() => {}); });
    byId("refreshCloudUsers").addEventListener("click", async (event) => {
      event.currentTarget.disabled = true;
      try { await loadUsers(); } finally { event.currentTarget.disabled = false; }
    });
    byId("openCreateCloudUser").addEventListener("click", () => {
      byId("createCloudUserForm").reset();
      setMessage(byId("createCloudUserMessage"));
      openDialog(byId("createCloudUserDialog"), byId("newCloudUserName"));
    });
    byId("createCloudUserForm").addEventListener("submit", async (event) => {
      event.preventDefault();
      const submit = event.submitter;
      submit.disabled = true;
      setMessage(byId("createCloudUserMessage"));
      try {
        await api("/cloud/users", { name: byId("newCloudUserName").value.trim(), password: byId("newCloudUserPassword").value, role: byId("newCloudUserRole").value });
        byId("createCloudUserDialog").close();
        await loadUsers();
        setMessage(byId("cloudUsersMessage"), "账号已创建");
      } catch (error) { setMessage(byId("createCloudUserMessage"), error.message, true); }
      finally { submit.disabled = false; }
    });
    byId("editCloudUserForm").addEventListener("submit", async (event) => {
      event.preventDefault();
      const submit = event.submitter;
      const id = Number(byId("editCloudUserId").value);
      submit.disabled = true;
      setMessage(byId("editCloudUserMessage"));
      try {
        const payload = { action: "update", id, name: byId("editCloudUserName").value.trim() };
        if (id !== cloud.userId) payload.role = byId("editCloudUserRole").value;
        await api("/cloud/users", payload);
        byId("editCloudUserDialog").close();
        await Promise.all([loadUsers(), refreshStatus(false)]);
        setMessage(byId("cloudUsersMessage"), "用户信息已保存");
      } catch (error) { setMessage(byId("editCloudUserMessage"), error.message, true); }
      finally { submit.disabled = false; }
    });
    byId("resetCloudPasswordForm").addEventListener("submit", async (event) => {
      event.preventDefault();
      const submit = event.submitter;
      const id = Number(byId("resetCloudPasswordUserId").value);
      submit.disabled = true;
      setMessage(byId("resetCloudPasswordMessage"));
      try {
        await api("/cloud/users", { action: "update", id, password: byId("resetCloudPasswordValue").value });
        if (id === cloud.userId) { location.replace("/"); return; }
        byId("resetCloudPasswordDialog").close();
        setMessage(byId("cloudUsersMessage"), "密码已重置");
      } catch (error) { setMessage(byId("resetCloudPasswordMessage"), error.message, true); }
      finally { submit.disabled = false; }
    });
    loadUsers().catch(() => {});
  }

  setInterval(() => refreshStatus(false), 15000);
}

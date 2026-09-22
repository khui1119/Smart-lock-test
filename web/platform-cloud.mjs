const cloud = window.SMARTLOCK_CLOUD;
const byId = (id) => document.getElementById(id);

if (cloud) {
  const accountDialog = byId("cloudAccountDialog");
  const bridgeDialog = byId("deviceBridgeDialog");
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
    byId("cloudAccountValue").textContent = status.user;
    byId("cloudAccountRole").textContent = status.role === "admin" ? "管理员" : "测试人员";
    byId("deviceBridgeDot").classList.toggle("online", Boolean(status.online));
    byId("deviceBridgeLabel").textContent = status.online ? "本机设备已连接" : "连接本机设备";
    byId("deviceBridgeStatus").textContent = status.online ? "已连接" : "未连接";
    byId("deviceBridgeComputer").textContent = status.agent || "—";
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

  function openDeleteDialog(user) {
    byId("deleteCloudUserId").value = String(user.id);
    byId("deleteCloudUserAccount").textContent = `即将删除：${user.name}`;
    setMessage(byId("deleteCloudUserMessage"));
    openDialog(byId("deleteCloudUserDialog"));
  }

  function userRow(user) {
    const row = document.createElement("article");
    const identity = document.createElement("div");
    const avatar = document.createElement("span");
    const nameBox = document.createElement("div");
    const name = document.createElement("strong");
    const detail = document.createElement("small");
    const role = document.createElement("span");
    const actions = document.createElement("div");
    const edit = document.createElement("button");
    const reset = document.createElement("button");
    const remove = document.createElement("button");
    row.className = "cloud-user-row";
    row.setAttribute("role", "listitem");
    identity.className = "cloud-user-identity";
    avatar.className = "cloud-user-avatar";
    avatar.textContent = user.name.slice(0, 2).toUpperCase();
    name.textContent = user.name;
    detail.textContent = user.system ? "系统账号" : user.id === cloud.userId ? "当前账号" : "平台账号";
    role.className = `cloud-role-badge ${user.role}`;
    role.textContent = user.role === "admin" ? "管理员" : "测试人员";
    actions.className = "cloud-user-actions";
    edit.type = reset.type = remove.type = "button";
    edit.textContent = "编辑";
    reset.textContent = "重置密码";
    remove.textContent = "删除";
    remove.className = "cloud-user-delete";
    edit.addEventListener("click", () => openEditDialog(user));
    reset.addEventListener("click", () => openResetDialog(user));
    remove.addEventListener("click", () => openDeleteDialog(user));
    nameBox.append(name, detail);
    identity.append(avatar, nameBox);
    if (!user.system) actions.append(edit);
    actions.append(reset);
    if (!user.system && user.id !== cloud.userId) actions.append(remove);
    row.append(identity, role, actions);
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
  byId("deviceBridgeButton").classList.remove("hidden");
  renderStatus(cloud);
  byId("cloudAccountButton").addEventListener("click", () => {
    setMessage(byId("cloudAccountMessage"));
    openDialog(accountDialog);
    refreshStatus(true);
  });
  byId("closeCloudAccountDialog").addEventListener("click", () => accountDialog.close());
  byId("deviceBridgeButton").addEventListener("click", () => {
    setMessage(byId("deviceBridgeMessage"));
    openDialog(bridgeDialog);
    refreshStatus(true);
  });
  byId("closeDeviceBridgeDialog").addEventListener("click", () => bridgeDialog.close());
  byId("connectDeviceBridge").addEventListener("click", async (event) => {
    event.currentTarget.disabled = true;
    setMessage(byId("deviceBridgeMessage"), "正在启动设备桥…");
    try {
      const result = await api("/cloud/pair", {});
      location.href = `devicetest://connect?server=${encodeURIComponent(location.origin)}&code=${encodeURIComponent(result.code)}`;
      for (let attempt = 0; attempt < 15; attempt += 1) {
        await new Promise((resolve) => setTimeout(resolve, 2000));
        await refreshStatus(false);
        if (cloud.online) {
          setMessage(byId("deviceBridgeMessage"), "本机设备已连接");
          return;
        }
      }
      setMessage(byId("deviceBridgeMessage"), "尚未连接。请先下载并运行设备桥，再点击连接。", true);
    } catch (error) {
      setMessage(byId("deviceBridgeMessage"), error.message, true);
    } finally {
      event.currentTarget.disabled = false;
    }
  });
  byId("cloudLogoutButton").addEventListener("click", async (event) => {
    event.currentTarget.disabled = true;
    try { await api("/cloud/logout", {}); location.replace("/"); }
    catch (error) { setMessage(byId("cloudAccountMessage"), error.message, true); event.currentTarget.disabled = false; }
  });

  document.querySelectorAll("[data-close-cloud-dialog]").forEach((button) => {
    button.addEventListener("click", () => button.closest("dialog")?.close());
  });
  document.querySelectorAll("[data-password-toggle]").forEach((button) => {
    button.addEventListener("click", () => {
      const input = byId(button.dataset.passwordToggle);
      const visible = input.type === "text";
      input.type = visible ? "password" : "text";
      button.textContent = visible ? "显示" : "隐藏";
      button.setAttribute("aria-pressed", String(!visible));
      input.focus();
    });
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
      } catch (error) { setMessage(byId("resetCloudPasswordMessage"), error.message, true); }
      finally { submit.disabled = false; }
    });
    byId("deleteCloudUserForm").addEventListener("submit", async (event) => {
      event.preventDefault();
      const submit = event.submitter;
      submit.disabled = true;
      setMessage(byId("deleteCloudUserMessage"));
      try {
        await api("/cloud/users", { action: "delete", id: Number(byId("deleteCloudUserId").value) });
        byId("deleteCloudUserDialog").close();
        await loadUsers();
      } catch (error) { setMessage(byId("deleteCloudUserMessage"), error.message, true); }
      finally { submit.disabled = false; }
    });
    loadUsers().catch(() => {});
  }

  setInterval(() => refreshStatus(false), 15000);

}

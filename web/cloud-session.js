/* Loaded synchronously by the cloud hub before existing application modules. */
(() => {
  const state = window.SMARTLOCK_CLOUD;
  if (!state) return;
  const preferences = new Map(Object.entries(state.preferences || {}));
  const versions = new Map(Object.entries(state.preferenceVersions || {}));
  const pending = new Map();
  let banner, saveLabel;
  function queue(key, value) {
    const entry = pending.get(key) || { generation: 0, busy: false };
    clearTimeout(entry.timer);
    entry.value = value;
    entry.generation += 1;
    pending.set(key, entry);
    if (!entry.busy && !entry.error) entry.timer = setTimeout(() => savePreference(key), 250);
    updatePendingBanner();
  }
  const storage = {
    get length() { return preferences.size; },
    key(index) { return [...preferences.keys()][index] ?? null; },
    getItem(key) { return preferences.get(String(key)) ?? null; },
    setItem(key, value) {
      key = String(key); value = String(value);
      if (preferences.get(key) === value) return;
      preferences.set(key, value); queue(key, value);
    },
    removeItem(key) {
      key = String(key);
      if (!preferences.has(key)) return;
      preferences.delete(key); queue(key, null);
    },
    clear() { [...preferences.keys()].forEach((key) => storage.removeItem(key)); },
  };
  async function savePreference(key) {
    const entry = pending.get(key);
    if (!entry || entry.busy || entry.error) return;
    entry.busy = true;
    const generation = entry.generation;
    const version = versions.get(key) || 0;
    try {
      const response = await originalFetch("/cloud/preferences", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Smartlock-Request": "1", "X-Smartlock-Account": String(state.userId) },
        body: JSON.stringify({ key, value: entry.value, version }),
      });
      const result = await response.json();
      if (!response.ok || result.ok === false) throw new Error(result.error || "云端配置保存失败");
      versions.set(key, result.version);
      entry.busy = false;
      if (entry.generation === generation) pending.delete(key);
      else entry.timer = setTimeout(() => savePreference(key), 0);
    } catch (error) {
      entry.busy = false;
      entry.error = error;
    }
    updatePendingBanner();
  }
  function updatePendingBanner() {
    if (!saveLabel) return;
    const failed = [...pending.values()].some((item) => item.error);
    saveLabel.textContent = failed ? "配置未确认保存，请保留当前填写内容，刷新后核对云端版本。" : pending.size ? "正在保存配置到云端…" : "配置已保存到云端";
    saveLabel.style.color = failed ? "#9c2b16" : "inherit";
  }
  window.SMARTLOCK_STORAGE = storage;
  const originalFetch = window.fetch.bind(window);
  window.fetch = (input, init = {}) => {
    const url = new URL(input instanceof Request ? input.url : input, location.href);
    if (url.origin === location.origin && (url.pathname.startsWith("/api/") || url.pathname.startsWith("/cloud/"))) {
      const headers = new Headers(input instanceof Request ? input.headers : undefined);
      new Headers(init.headers).forEach((value, key) => headers.set(key, value));
      headers.set("X-Smartlock-Binding", state.binding);
      headers.set("X-Smartlock-Request", "1");
      headers.set("X-Smartlock-Account", String(state.userId));
      init = { ...init, headers };
    }
    return originalFetch(input, init);
  };
  document.addEventListener("DOMContentLoaded", () => {
    banner = document.createElement("div");
    banner.setAttribute("role", "status");
    banner.style.cssText = "padding:10px 20px;background:#eaf2ff;color:#163c73;display:flex;gap:18px;align-items:center;flex-wrap:wrap;font:14px/1.5 sans-serif";
    const label = document.createElement("span");
    label.textContent = `账号：${state.user} · 执行电脑：${state.agent || "尚未绑定"}`;
    const link = document.createElement("a"); link.href = "/"; link.textContent = "执行端管理与云端报告";
    saveLabel = document.createElement("span");
    banner.append(label, link, saveLabel); document.body.prepend(banner);
    updatePendingBanner();
    let expired = false;
    setInterval(async () => {
      if (expired) return;
      try {
        const response = await originalFetch("/cloud/status");
        const current = await response.json();
        if (!response.ok || current.binding !== state.binding || current.userId !== state.userId) {
          label.textContent = "登录或执行端状态已变更，请返回执行端管理页确认后重新进入。未自动重发设备请求。";
          banner.style.background = "#fff0d2";
          expired = true;
        }
      } catch (_) { label.textContent = "云端连接中断，请确认网络；设备请求不会自动重发。"; }
    }, 5000);
  });
  window.addEventListener("beforeunload", (event) => {
    if (pending.size) { event.preventDefault(); event.returnValue = "云端配置仍在保存"; }
  });
})();

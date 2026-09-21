/* Loaded synchronously by the cloud hub before existing application modules. */
(() => {
  const state = window.SMARTLOCK_CLOUD;
  if (!state) return;
  const originalFetch = window.fetch.bind(window);
  window.fetch = (input, init = {}) => {
    const url = new URL(input instanceof Request ? input.url : input, location.href);
    if (url.origin === location.origin && url.pathname.startsWith("/api/")) {
      const headers = new Headers(input instanceof Request ? input.headers : undefined);
      new Headers(init.headers).forEach((value, key) => headers.set(key, value));
      headers.set("X-Smartlock-Binding", state.binding);
      headers.set("X-Smartlock-Request", "1");
      init = { ...init, headers };
    }
    return originalFetch(input, init);
  };
  document.addEventListener("DOMContentLoaded", () => {
    const banner = document.createElement("div");
    banner.setAttribute("role", "status");
    banner.style.cssText = "padding:10px 20px;background:#eaf2ff;color:#163c73;display:flex;gap:18px;align-items:center;flex-wrap:wrap;font:14px/1.5 sans-serif";
    const label = document.createElement("span");
    label.textContent = `账号：${state.user} · 执行电脑：${state.agent}`;
    const link = document.createElement("a"); link.href = "/"; link.textContent = "执行端管理与云端报告";
    banner.append(label, link); document.body.prepend(banner);
    let expired = false;
    setInterval(async () => {
      if (expired) return;
      try {
        const response = await originalFetch("/cloud/status");
        const current = await response.json();
        if (!response.ok || !current.online || current.binding !== state.binding) {
          label.textContent = "登录或执行端状态已变更，请返回执行端管理页确认后重新进入。未自动重发设备请求。";
          banner.style.background = "#fff0d2";
          expired = true;
        }
      } catch (_) { label.textContent = "云端连接中断，请确认网络；设备请求不会自动重发。"; }
    }, 5000);
  });
})();

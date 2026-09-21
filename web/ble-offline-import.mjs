const MAX_BYTES = 16 * 1024 * 1024;
const $ = (id) => document.getElementById(id);

async function generate(content) {
  let response;
  try {
    response = await fetch("/api/performance/ble/offline-report", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(Array.isArray(content) ? { files: content } : { content }),
    });
  } catch {
    throw new Error("无法连接平台后台，请确认源码服务已启动、地址与网络可用后重试。");
  }
  const data = await response.json().catch(() => ({}));
  if (response.status === 404 || data.error === "接口不存在") {
    throw new Error("后台尚未加载离线报告接口。请先保存当前测试报告，再正常关闭并重启源码版平台；仅刷新网页无效。旧版 EXE 需要更新。");
  }
  if (!response.ok || data.ok !== true) throw new Error(data.error || `生成失败（HTTP ${response.status}）`);
  return data;
}

function renderLinks(result) {
  const links = $("bleOfflineReportLinks");
  links.replaceChildren();
  for (const [label, value, download] of [
    ["查看 HTML", result.viewUrl, false], ["下载 HTML", result.html, true],
    ["下载 Markdown", result.markdown, true], ["下载 JSON", result.json, true],
    ["下载总 XLSX", result.xlsx, true],
  ]) {
    if (!value) continue;
    const name = String(value).split(/[\\/]/).pop();
    const link = document.createElement("a");
    link.href = download && !value.startsWith("/reports/") ? `/reports/${encodeURIComponent(name)}` : value;
    link.textContent = label;
    if (download) link.download = name;
    else { link.target = "_blank"; link.rel = "noopener"; }
    links.append(link);
  }
  for (const device of result.devices || []) {
    if (!device.viewUrl) continue;
    const link = document.createElement("a");
    link.href = device.viewUrl;
    link.textContent = `${device.target} · HTML`;
    link.target = "_blank";
    link.rel = "noopener";
    links.append(link);
  }
  links.hidden = links.children.length === 0;
}

function init() {
  const dialog = $("bleOfflineReportDialog");
  if (!dialog) return;
  const form = $("bleOfflineReportForm"), input = $("bleOfflineReportFile");
  const button = $("bleOfflineReportGenerate"), status = $("bleOfflineReportStatus");
  const summary = $("bleOfflineReportSummary");
  let busy = false;
  let opener = null;
  const setStatus = (message, error = false) => {
    status.textContent = message;
    status.dataset.state = error ? "error" : "info";
  };
  document.querySelectorAll("[data-ble-offline-open]").forEach((button) => {
    button.addEventListener("click", () => { opener = button; if (!dialog.open) dialog.showModal(); });
  });
  dialog.addEventListener("close", () => opener?.focus());
  dialog.querySelectorAll("[data-ble-offline-close]").forEach((closer) => {
    closer.addEventListener("click", () => dialog.close());
  });
  input.addEventListener("change", () => {
    summary.textContent = "";
    renderLinks({});
    setStatus(input.files?.length ? `已选择 ${input.files.length} 个文件${input.files.length > 1 ? "，将生成总报告" : ""}` : "请选择测试数据文件");
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy) return;
    const files = Array.from(input.files || []);
    if (!files.length || files.length > 50 || files.some(file => file.size === 0) || files.reduce((total, file) => total + file.size, 0) > MAX_BYTES) {
      setStatus(!files.length ? "请选择 .bleperf.jsonl 文件" : files.length > 50 ? "最多选择 50 个文件" : files.some(file => file.size === 0) ? "存在空文件，请重新选择" : "文件合计超过 16 MiB", true);
      input.focus();
      return;
    }
    busy = true;
    input.disabled = button.disabled = true;
    form.setAttribute("aria-busy", "true");
    button.textContent = "正在生成…";
    summary.textContent = "";
    renderLinks({});
    setStatus("正在读取文件并生成报告，请稍候…");
    try {
      const contents = [];
      for (const file of files) contents.push({ content: await file.text() });
      const result = await generate(contents.length === 1 ? contents[0].content : contents);
      renderLinks(result);
      summary.textContent = `场景：${result.scenario || "ESP32 脱机测试"} · ${result.evaluation?.message || ""}`;
      setStatus("报告已生成并保存至平台 reports 文件夹");
    } catch (error) {
      setStatus(error.message || "生成失败，请检查文件或平台服务后重试", true);
    } finally {
      busy = false;
      input.disabled = button.disabled = false;
      form.setAttribute("aria-busy", "false");
      button.textContent = "生成报告";
    }
  });
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
else init();

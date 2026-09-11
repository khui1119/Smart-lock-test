const MAX_FILES = 50;
const MAX_BYTES = 100 * 1024 * 1024;
const byId = (id) => document.getElementById(id);

function reportLink(label, path, view = false) {
  if (!path) return null;
  const name = String(path).split(/[\\/]/).pop();
  const link = document.createElement("a");
  link.href = view ? path : `/reports/${encodeURIComponent(name)}`;
  link.textContent = label;
  if (view) { link.target = "_blank"; link.rel = "noopener"; }
  else link.download = name;
  return link;
}

function renderLinks(result) {
  const links = byId("reportAggregateLinks");
  links.replaceChildren();
  const items = [
    ["查看 HTML", result.viewUrl, true],
    ["下载 HTML", result.html],
    ["下载 Markdown", result.markdown],
    ["下载 JSON", result.json],
    ["下载 XLSX", result.xlsx],
  ];
  for (const item of items) {
    const link = reportLink(...item);
    if (link) links.append(link);
  }
  links.hidden = links.children.length === 0;
}

async function generate(body) {
  let response;
  try {
    response = await fetch("/api/performance/aggregate-report", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
  } catch {
    throw new Error("无法连接平台后台，请检查服务后重试。");
  }
  const result = await response.json().catch(() => ({}));
  if (response.status === 404 || result.error === "接口不存在") throw new Error("后台尚未加载报告汇总接口，下次重启服务后生效。");
  if (!response.ok || result.ok !== true) throw new Error(result.error || `生成失败（HTTP ${response.status}）`);
  return result;
}

function init() {
  const form = byId("reportAggregateForm");
  if (!form) return;
  const input = byId("reportAggregateFiles");
  const details = byId("reportAggregateDetails");
  const button = byId("reportAggregateGenerate");
  const status = byId("reportAggregateStatus");
  let busy = false;
  const setStatus = (message, error = false) => {
    status.textContent = message;
    status.dataset.state = error ? "error" : "info";
  };
  input.addEventListener("change", () => {
    renderLinks({});
    setStatus(input.files?.length ? `已选择 ${input.files.length} 个报告` : "请选择报告数据文件");
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy) return;
    const files = Array.from(input.files || []);
    const formats = [...form.querySelectorAll("[data-report-format]:checked")].map((item) => item.value);
    const bytes = files.reduce((total, file) => total + file.size, 0);
    if (files.length < 2 || files.length > MAX_FILES || files.some((file) => file.size === 0) || bytes > MAX_BYTES) {
      setStatus(files.length < 2 ? "请至少选择 2 个报告" : files.length > MAX_FILES ? "最多选择 50 个报告" : files.some((file) => file.size === 0) ? "存在空文件，请重新选择" : "文件合计超过 100 MiB", true);
      input.focus();
      return;
    }
    if (!formats.length) {
      setStatus("请至少选择一种生成格式", true);
      form.querySelector("[data-report-format]")?.focus();
      return;
    }
    busy = true;
    input.disabled = details.disabled = button.disabled = true;
    form.querySelectorAll("[data-report-format]").forEach((item) => { item.disabled = true; });
    form.setAttribute("aria-busy", "true");
    button.textContent = "正在生成…";
    renderLinks({});
    setStatus("正在读取并汇总报告…");
    try {
      const sources = [];
      for (const file of files) sources.push({ name: file.name, content: await file.text() });
      const result = await generate({ files: sources, formats, includeDetails: details.checked });
      renderLinks(result);
      setStatus(`已汇总 ${result.recordCount} 份报告${result.includeDetails ? "，包含详细数据" : ""}`);
    } catch (error) {
      setStatus(error.message || "生成失败，请检查所选报告", true);
    } finally {
      busy = false;
      input.disabled = details.disabled = button.disabled = false;
      form.querySelectorAll("[data-report-format]").forEach((item) => { item.disabled = false; });
      form.setAttribute("aria-busy", "false");
      button.textContent = "生成汇总报告";
    }
  });
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
else init();

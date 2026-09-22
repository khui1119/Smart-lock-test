const MAX_FILES = 50;
const MAX_BYTES = 100 * 1024 * 1024;
const MAX_BINARY_TOTAL_BYTES = 70 * 1024 * 1024;
const byId = (id) => document.getElementById(id);
let cloudReportsLoaded = false;

const formatFileSize = (bytes) => bytes < 1024 ? `${bytes} B` : bytes < 1024 * 1024 ? `${(bytes / 1024).toFixed(1)} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
const formatReportTime = (seconds) => new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" }).format(new Date(seconds * 1000));

async function deleteCloudReport(file, button) {
  if (!globalThis.confirm(`确定删除“${file.name}”吗？删除后无法恢复。`)) return;
  button.disabled = true;
  try {
    const response = await fetch("/cloud/reports/delete", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path: file.path }),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok || result.ok === false) throw new Error(result.error || "报告删除失败");
    await loadCloudReports();
  } catch (error) {
    byId("cloudReportsStatus").textContent = error.message || "报告删除失败，请重试";
    button.disabled = false;
  }
}

function renderCloudReport(file) {
  const item = document.createElement("li");
  const badge = document.createElement("span");
  const info = document.createElement("div");
  const name = document.createElement("strong");
  const detail = document.createElement("small");
  const actions = document.createElement("div");
  const download = document.createElement("a");
  const remove = document.createElement("button");
  const extension = file.name.includes(".") ? file.name.split(".").pop().toUpperCase() : "FILE";
  item.className = "cloud-report-row";
  badge.className = "cloud-report-type";
  badge.textContent = extension.slice(0, 5);
  info.className = "cloud-report-info";
  name.textContent = file.name;
  name.title = file.name;
  detail.textContent = `${file.path !== file.name ? `${file.path} · ` : ""}${formatReportTime(file.modified)} · ${formatFileSize(file.size)}`;
  info.append(name, detail);
  actions.className = "cloud-report-actions";
  if (file.previewable) {
    const preview = document.createElement("a");
    const ownerQuery = file.url.includes("?") ? file.url.slice(file.url.indexOf("?")) : "";
    preview.href = file.name.toLowerCase().endsWith(".md") ? `/reports/edit?path=${encodeURIComponent(file.path)}${ownerQuery.replace("?", "&")}` : file.url;
    preview.textContent = "在线预览";
    preview.target = "_blank";
    preview.rel = "noopener";
    actions.append(preview);
  }
  download.href = file.downloadUrl;
  download.textContent = "下载";
  download.download = file.name;
  remove.type = "button";
  remove.className = "cloud-report-delete";
  remove.textContent = "删除";
  remove.addEventListener("click", () => deleteCloudReport(file, remove));
  actions.append(download, remove);
  item.append(badge, info, actions);
  return item;
}

async function loadCloudReports() {
  const panel = byId("cloudReportsPanel");
  if (!panel || !globalThis.SMARTLOCK_CLOUD) return;
  const status = byId("cloudReportsStatus");
  const list = byId("cloudReportsList");
  panel.hidden = false;
  status.textContent = "正在加载云端报告…";
  try {
    const response = await fetch("/cloud/reports");
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.error || "云端报告加载失败");
    list.replaceChildren();
    for (const file of result.files || []) list.append(renderCloudReport(file));
    if (!list.children.length) {
      const empty = document.createElement("li");
      empty.className = "cloud-report-empty";
      empty.textContent = "暂无报告。完成测试并生成报告后，会显示在这里。";
      list.append(empty);
    }
    status.textContent = result.files?.length ? `共 ${result.files.length} 个报告，按生成时间倒序排列` : "当前账号暂无云端报告";
    cloudReportsLoaded = true;
  } catch (error) { status.textContent = error.message || "云端报告加载失败，请重试"; }
}

function bytesToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  const chunks = [];
  for (let offset = 0; offset < bytes.length; offset += 0x8000) {
    chunks.push(String.fromCharCode(...bytes.subarray(offset, offset + 0x8000)));
  }
  return btoa(chunks.join(""));
}

async function readSource(file) {
  if (file.name.toLowerCase().endsWith(".xlsx")) {
    return { name: file.name, encoding: "base64", content: bytesToBase64(await file.arrayBuffer()) };
  }
  return { name: file.name, content: await file.text() };
}

function reportLink(label, path, view = false, downloadName = "") {
  if (!path) return null;
  const name = String(path).split(/[\\/]/).pop();
  const link = document.createElement("a");
  link.href = view || path.startsWith("/reports/") ? path : `/reports/${encodeURIComponent(name)}`;
  link.textContent = label;
  if (view) { link.target = "_blank"; link.rel = "noopener"; }
  else link.download = downloadName || name;
  return link;
}

function renderLinks(result) {
  const links = byId("reportAggregateLinks");
  links.replaceChildren();
  const items = [
    ["查看 HTML", result.viewUrl, true],
    ["下载 HTML", result.html, false, result.downloadNames?.html],
    ["下载 Markdown", result.markdown, false, result.downloadNames?.markdown],
    ["下载 JSON", result.json, false, result.downloadNames?.json],
    ["下载 XLSX", result.xlsx, false, result.downloadNames?.xlsx],
    ["下载原报告（完整文件）", result.originals, false, result.downloadNames?.originals],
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
  const selectedList = byId("reportAggregateSelected");
  const selectedCount = byId("reportAggregateSelectedCount");
  const clearButton = byId("reportAggregateClear");
  const nameInput = byId("reportAggregateName");
  nameInput.addEventListener("input", () => {
    renderLinks({});
    setStatus("报告名称已修改，请重新生成报告");
  });
  let selectedFiles = [];
  let busy = false;
  const setStatus = (message, error = false) => {
    status.textContent = message;
    status.dataset.state = error ? "error" : "info";
  };
  const fileKey = (file) => `${file.name}\u0000${file.size}\u0000${file.lastModified || 0}`;
  const formatBytes = (bytes) => bytes < 1024 ? `${bytes} B` : bytes < 1024 * 1024 ? `${(bytes / 1024).toFixed(1)} KiB` : `${(bytes / 1024 / 1024).toFixed(1)} MiB`;
  const renderSelected = () => {
    selectedList.replaceChildren();
    selectedCount.textContent = `已选择 ${selectedFiles.length} 个报告`;
    clearButton.hidden = selectedFiles.length === 0;
    if (!selectedFiles.length) {
      const empty = document.createElement("li");
      empty.className = "report-selected-empty";
      empty.textContent = "尚未选择报告";
      selectedList.append(empty);
      return;
    }
    selectedFiles.forEach((file, index) => {
      const item = document.createElement("li");
      const info = document.createElement("span");
      const name = document.createElement("strong");
      const size = document.createElement("small");
      const remove = document.createElement("button");
      info.className = "report-selected-info";
      name.textContent = file.name;
      size.textContent = formatBytes(file.size);
      remove.type = "button";
      remove.textContent = "移除";
      remove.setAttribute("aria-label", `移除报告 ${file.name}`);
      remove.disabled = busy;
      remove.addEventListener("click", () => {
        selectedFiles.splice(index, 1);
        renderLinks({});
        renderSelected();
        setStatus(selectedFiles.length ? `已选择 ${selectedFiles.length} 个报告` : "请选择报告数据文件");
      });
      info.append(name, size);
      item.append(info, remove);
      selectedList.append(item);
    });
  };
  input.addEventListener("change", () => {
    const keys = new Set(selectedFiles.map(fileKey));
    let duplicates = 0;
    for (const file of Array.from(input.files || [])) {
      const key = fileKey(file);
      if (keys.has(key)) { duplicates += 1; continue; }
      keys.add(key);
      selectedFiles.push(file);
    }
    input.value = "";
    renderLinks({});
    renderSelected();
    setStatus(selectedFiles.length ? `已选择 ${selectedFiles.length} 个报告${duplicates ? `，已忽略 ${duplicates} 个重复文件` : ""}` : "请选择报告数据文件");
  });
  clearButton.addEventListener("click", () => {
    selectedFiles = [];
    renderLinks({});
    renderSelected();
    setStatus("请选择报告数据文件");
    input.focus();
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy) return;
    const files = selectedFiles.slice();
    const formats = [...form.querySelectorAll("[data-report-format]:checked")].map((item) => item.value);
    const bytes = files.reduce((total, file) => total + file.size, 0);
    const hasBinary = files.some((file) => file.name.toLowerCase().endsWith(".xlsx"));
    if (files.length < 2 || files.length > MAX_FILES || files.some((file) => file.size === 0) || bytes > MAX_BYTES || (hasBinary && bytes > MAX_BINARY_TOTAL_BYTES)) {
      setStatus(files.length < 2 ? "请至少选择 2 个报告" : files.length > MAX_FILES ? "最多选择 50 个报告" : files.some((file) => file.size === 0) ? "存在空文件，请重新选择" : hasBinary && bytes > MAX_BINARY_TOTAL_BYTES ? "包含 XLSX 时文件合计不能超过 70 MiB" : "文件合计超过 100 MiB", true);
      input.focus();
      return;
    }
    if (!formats.length) {
      setStatus("请至少选择一种生成格式", true);
      form.querySelector("[data-report-format]")?.focus();
      return;
    }
    const reportName = nameInput.value.trim();
    if (!reportName) { setStatus("请填写报告名称", true); nameInput.focus(); return; }
    nameInput.disabled = true;
    busy = true;
    input.disabled = details.disabled = button.disabled = clearButton.disabled = true;
    selectedList.querySelectorAll("button").forEach((item) => { item.disabled = true; });
    form.querySelectorAll("[data-report-format]").forEach((item) => { item.disabled = true; });
    form.setAttribute("aria-busy", "true");
    button.textContent = "正在生成…";
    renderLinks({});
    setStatus("正在读取并汇总报告…");
    const startedAt = Date.now();
    const progressTimer = setInterval(() => {
      const seconds = Math.floor((Date.now() - startedAt) / 1000);
      setStatus(`正在生成${details.checked ? "详细" : "汇总"}报告，已用 ${seconds} 秒${details.checked ? "；大量原始事件需要更长时间，请勿重复提交" : ""}`);
    }, 1000);
    try {
      const sources = [];
      for (const file of files) sources.push(await readSource(file));
      const result = await generate({ files: sources, formats, includeDetails: details.checked, reportName });
      renderLinks(result);
      setStatus(`已汇总 ${result.recordCount} 份报告${result.includeDetails ? "，包含详细数据" : ""}`);
    } catch (error) {
      setStatus(error.message || "生成失败，请检查所选报告", true);
    } finally {
      clearInterval(progressTimer);
      busy = false;
      nameInput.disabled = false;
      input.disabled = details.disabled = button.disabled = clearButton.disabled = false;
      form.querySelectorAll("[data-report-format]").forEach((item) => { item.disabled = false; });
      form.setAttribute("aria-busy", "false");
      button.textContent = "生成汇总报告";
      renderSelected();
    }
  });
  renderSelected();
  const refresh = byId("refreshCloudReports");
  if (globalThis.SMARTLOCK_CLOUD && refresh) {
    byId("cloudReportsPanel").hidden = false;
    refresh.addEventListener("click", async () => {
      refresh.disabled = true;
      await loadCloudReports();
      refresh.disabled = false;
    });
    globalThis.addEventListener("platform-workspace-change", (event) => {
      if (event.detail?.workspace === "report-aggregate" && !cloudReportsLoaded) loadCloudReports();
    });
  }
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
else init();

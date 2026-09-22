import { marked } from "/vendor/marked.esm.js";
import createDOMPurify from "/vendor/purify.es.mjs";

const DOMPurify = createDOMPurify(window);
marked.setOptions({ gfm: true, breaks: true });

const query = new URLSearchParams(location.search);
const path = query.get("path") || "";
const user = query.get("user");
const source = document.querySelector("#source");
const preview = document.querySelector("#preview");
const status = document.querySelector("#status");
const grid = document.querySelector(".markdown-editor-grid");
const viewButton = document.querySelector("#viewButton");
const editButton = document.querySelector("#editButton");
const saveButton = document.querySelector("#saveButton");
const reloadButton = document.querySelector("#reloadButton");
const downloadButton = document.querySelector("#downloadButton");
let revision = "";
let saved = "";

function render(value) {
  preview.innerHTML = DOMPurify.sanitize(marked.parse(value), { USE_PROFILES: { html: true } });
}

function dirty() {
  return source.value !== saved;
}

function setStatus(text) {
  status.textContent = text;
}

function setEditing(editing) {
  grid.classList.toggle("editing", editing);
  viewButton.setAttribute("aria-pressed", String(!editing));
  editButton.setAttribute("aria-pressed", String(editing));
  if (editing) source.focus();
}

function apiQuery() {
  const parameters = new URLSearchParams({ path });
  if (user) parameters.set("user", user);
  return parameters;
}

async function load() {
  if (!path.toLowerCase().endsWith(".md")) throw new Error("仅支持 Markdown 报告");
  setStatus("正在加载…");
  const response = await fetch(`/cloud/reports/markdown?${apiQuery()}`);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "加载失败");
  source.value = saved = result.content;
  revision = result.revision;
  render(source.value);
  document.querySelector("#title").textContent = path.split("/").pop();
  const downloadQuery = new URLSearchParams({ download: "1" });
  if (user) downloadQuery.set("user", user);
  downloadButton.href = `/reports/${path.split("/").map(encodeURIComponent).join("/")}?${downloadQuery}`;
  setStatus("已加载");
}

async function save() {
  saveButton.disabled = true;
  setStatus("正在保存…");
  try {
    const payload = { path, content: source.value, revision };
    if (user) payload.user = user;
    const response = await fetch("/cloud/reports/markdown", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Smartlock-Request": "1" },
      body: JSON.stringify(payload),
    });
    const result = await response.json();
    if (response.status === 409) {
      setStatus("版本冲突，请重新加载后再编辑");
      return;
    }
    if (!response.ok) throw new Error(result.error || "保存失败");
    revision = result.revision;
    saved = source.value;
    setStatus("已保存");
  } finally {
    saveButton.disabled = false;
  }
}

source.addEventListener("input", () => render(source.value));
saveButton.addEventListener("click", () => save().catch(error => setStatus(error.message)));
reloadButton.addEventListener("click", () => {
  if (dirty() && !window.confirm("重新加载将丢弃尚未保存的修改，是否继续？")) return;
  load().catch(error => setStatus(error.message));
});
viewButton.addEventListener("click", () => setEditing(false));
editButton.addEventListener("click", () => setEditing(true));
document.addEventListener("keydown", event => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
    event.preventDefault();
    save().catch(error => setStatus(error.message));
  }
});
window.addEventListener("beforeunload", event => {
  if (dirty()) {
    event.preventDefault();
    event.returnValue = "";
  }
});
load().catch(error => setStatus(error.message));

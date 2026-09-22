import { marked } from "/vendor/marked.esm.js";
import createDOMPurify from "/vendor/purify.es.mjs";

const DOMPurify = createDOMPurify(window);
marked.setOptions({ gfm: true, breaks: true });
const qs = new URLSearchParams(location.search), path = qs.get("path") || "", user = qs.get("user");
const source = document.querySelector("#source"), preview = document.querySelector("#preview"), status = document.querySelector("#status");
let revision = "", saved = "";
function render(value) { preview.innerHTML = DOMPurify.sanitize(marked.parse(value), { USE_PROFILES: { html: true } }); }
function dirty() { return source.value !== saved; }
function setStatus(text) { status.textContent = text; }
const targetQuery = user ? `&user=${encodeURIComponent(user)}` : "";
async function load() { if (!path.toLowerCase().endsWith(".md")) { setStatus("仅支持 Markdown 报告"); return; } setStatus("正在加载…"); const response = await fetch(`/cloud/reports/markdown?path=${encodeURIComponent(path)}${targetQuery}`); const result = await response.json(); if (!response.ok) throw new Error(result.error || "加载失败"); source.value = saved = result.content; revision = result.revision; render(source.value); document.querySelector("#title").textContent = path.split("/").pop(); document.querySelector("#downloadButton").href = `/reports/${path.split("/").map(encodeURIComponent).join("/")}?download=1${user ? `&user=${encodeURIComponent(user)}` : ""}`; setStatus("已加载"); }
async function save() { setStatus("正在保存…"); const payload = {path,content:source.value,revision}; if (user) payload.user = user; const response = await fetch("/cloud/reports/markdown", {method:"POST",headers:{"Content-Type":"application/json","X-Smartlock-Request":"1"},body:JSON.stringify(payload)}); const result = await response.json(); if (response.status === 409) { setStatus("版本冲突，请重新加载"); return; } if (!response.ok) throw new Error(result.error || "保存失败"); revision = result.revision; saved = source.value; setStatus("已保存"); }
source.addEventListener("input", () => render(source.value)); document.querySelector("#saveButton").addEventListener("click", () => save().catch(e => setStatus(e.message))); document.querySelector("#reloadButton").addEventListener("click", () => load().catch(e => setStatus(e.message))); document.querySelector("#viewButton").addEventListener("click", () => document.querySelector(".markdown-editor-grid").classList.remove("editing")); document.querySelector("#editButton").addEventListener("click", () => document.querySelector(".markdown-editor-grid").classList.add("editing")); document.addEventListener("keydown", e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); save().catch(err => setStatus(err.message)); } }); window.addEventListener("beforeunload", e => { if (dirty()) { e.preventDefault(); e.returnValue = ""; } }); load().catch(e => setStatus(e.message));

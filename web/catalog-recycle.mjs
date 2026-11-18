import { managementQuery } from "./management-query.mjs";
const allowed = () => globalThis.SMARTLOCK_CLOUD?.role !== "user";
let activeCatalog = {};
let recycleBusy = false;
export async function refreshRecycleState() {
  const latest = await managementQuery('recycle-state');
  if ((latest.revision ?? 0) >= (activeCatalog.revision ?? 0)) activeCatalog = latest;
  return activeCatalog;
}
export function isCaseRecycled(modelId, transport, caseId) { return isRecycled(activeCatalog, modelId, "case", transport, caseId); }
export function isRecycled(document, modelId, kind = "model", transport = "", itemId = "") {
  return (document?.catalog?.recycleBin || document?.recycleBin || []).some((row) => row.modelId === modelId
    && (row.kind === "model" || row.kind === "protocol" && kind !== "model" && row.transport === transport
      || row.kind === kind && row.transport === transport && row.itemId === itemId));
}
async function api(path, body) {
  if (!path && !body) return managementQuery('recycle');
  const response = await fetch(`/api/protocol-catalog${path}`, body ? { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...body, responseMode: 'compact' }) } : {});
  const value = await response.json();
  if (!response.ok || value.ok === false) throw new Error(value.error || `HTTP ${response.status}`);
  return value;
}
function changed() {
  window.dispatchEvent(new CustomEvent("profile-catalog-changed"));
  window.dispatchEvent(new CustomEvent("protocol-catalog-changed"));
  window.dispatchEvent(new CustomEvent("model-protocol-refresh"));
}
export async function recycleItem(target) {
  if (!allowed()) throw new Error("当前账号无权删除公共目录，请联系管理员");
  const impact = target.kind === "model" ? "该型号及其专属协议功能、用例将一起停用。共享协议和历史报告保留。" : target.kind === "draft" ? "仅移除这份协议草稿，已发布协议、型号绑定和历史报告不受影响。恢复后需重新确认发布。" : "该项目将从列表移除并停止执行。";
  if (!window.confirm(`将“${target.label}”移入回收站？\n${impact}\n可在回收站恢复。`)) return false;
  const current = await api("");
  await api("/recycle", { ...target, revision: current.revision, confirmed: true });
  changed();
  return true;
}
export function recycleButton(target, onError) {
  const button = document.createElement("button");
  button.type = "button"; button.textContent = "删除";
  button.setAttribute("aria-label", `删除 ${target.label}`);
  button.hidden = !allowed();
  button.addEventListener("click", async () => {
    button.disabled = true;
    try { await recycleItem(target); } catch (error) { onError(error.message); }
    finally { button.disabled = false; }
  });
  return button;
}
export async function openRecycleBin() {
  if (recycleBusy) return;
  let dialog = document.getElementById("catalogRecycleDialog");
  if (!dialog) {
    dialog = document.createElement("dialog"); dialog.id = "catalogRecycleDialog";
    dialog.className = "mqtt-case-dialog";
    const header = document.createElement("header"); header.className = "mqtt-case-dialog-head";
    const title = document.createElement("h2"); title.textContent = "回收站";
    const close = document.createElement("button"); close.type = "button"; close.textContent = "×";
    close.setAttribute("aria-label", "关闭回收站"); close.addEventListener("click", () => dialog.close());
    header.append(title, close);
    const body = document.createElement("div"); body.className = "mqtt-case-dialog-body";
    body.id = "catalogRecycleList";
    const footer = document.createElement("footer"); footer.className = "mqtt-case-dialog-foot";
    const status = document.createElement("p"); status.id = "catalogRecycleStatus";
    status.setAttribute("role", "status");
    const clear = document.createElement("button"); clear.id = "catalogRecycleClear";
    clear.type = "button"; clear.className = "danger"; clear.textContent = "清空回收站";
    clear.disabled = true;
    footer.append(status, clear);
    dialog.append(header, body, footer); document.body.append(dialog);
  }
  if (!dialog.open) dialog.showModal();
  const root = dialog.querySelector("#catalogRecycleList"); root.replaceChildren();
  const clear = dialog.querySelector("#catalogRecycleClear");
  const status = dialog.querySelector("#catalogRecycleStatus");
  clear.disabled = true; status.textContent = "正在加载…";
  try {
    const current = await api("");
    const rows = (current.catalog.recycleBin || []).filter(item => !item.permanent);
    clear.disabled = !allowed() || !rows.length;
    status.textContent = rows.length ? `共 ${rows.length} 项，清空后无法恢复。` : "";
    clear.onclick = async () => {
      if (!allowed() || recycleBusy || !rows.length) return;
      if (!window.confirm(`清空回收站中的 ${rows.length} 项？\n将彻底删除这些项目；型号专属协议、所有账号下关联用例、审核记录和危险标记会一并清理。\n其他型号共用的协议和历史报告保留。此操作无法恢复。`)) return;
      recycleBusy = true;
      clear.disabled = true;
      for (const button of root.querySelectorAll("button")) button.disabled = true;
      let completed = 0;
      let failure = "";
      try {
        // Snapshot the confirmed IDs; never delete items recycled while this operation is running.
        const targets = [...rows].sort((a, b) => Number(b.kind === "model") - Number(a.kind === "model"));
        for (const item of targets) {
          status.textContent = `正在清空 ${completed}/${rows.length}：${item.label}`;
          const latest = await api("");
          if ((latest.catalog.recycleBin || []).some(row => row.id === item.id && !row.permanent)) {
            await api("/purge", { revision: latest.revision, id: item.id, confirmed: true });
          }
          completed += 1;
        }
      } catch (error) {
        failure = error.message;
      } finally {
        recycleBusy = false;
        changed();
        await openRecycleBin();
        status.textContent = failure
          ? `清空未完成（已处理 ${completed}/${rows.length} 项）：${failure}。剩余项目可重试。`
          : `已处理 ${completed} 项，清空完成。`;
      }
    };
    if (!rows.length) root.textContent = "回收站为空";
    for (const item of rows) {
      const row = document.createElement("div"); row.className = "management-row";
      const name = document.createElement("span"); name.textContent = item.label;
      const type = document.createElement("span"); type.textContent = `${item.modelId || "共享"} · ${{ model: "型号", feature: "协议功能", case: "用例", draft: "协议草稿" }[item.kind]}`;
      const time = document.createElement("span"); time.textContent = new Date(item.deletedAt).toLocaleString();
      const restore = document.createElement("button"); restore.type = "button"; restore.textContent = "恢复";
      restore.disabled = !allowed() || item.kind !== "model" && isRecycled(current, item.modelId);
      const purge = document.createElement("button"); purge.type = "button";
      purge.className = "danger"; purge.textContent = "彻底删除";
      purge.setAttribute("aria-label", `彻底删除 ${item.label}`);
      purge.disabled = !allowed();
      const act = async (action) => {
        if (!allowed() || recycleBusy) return;
        const prompt = action === "purge"
          ? `彻底删除“${item.label}”？\n${item.kind === "model" ? "将清理型号记录、专属协议草稿、未被其他型号引用的已发布协议，以及所有账号下该型号的用例、审核记录和危险标记。\n" : ""}删除后无法恢复。历史报告和其他型号共用的协议保留。`
          : `恢复“${item.label}”及原关联？恢复后仍需满足原审核规则。`;
        if (!window.confirm(prompt)) return;
        recycleBusy = true;
        clear.disabled = true;
        for (const button of root.querySelectorAll("button")) button.disabled = true;
        try {
          await api(`/${action}`, { revision: current.revision, id: item.id, confirmed: true });
          recycleBusy = false;
          changed(); await openRecycleBin();
          const notice = document.createElement("p"); notice.setAttribute("role", "status");
          notice.textContent = action === "purge" ? "已彻底删除，无法恢复。" : "已恢复。";
          root.prepend(notice);
        } catch (error) {
          recycleBusy = false;
          await openRecycleBin();
          const message = document.createElement("p"); message.setAttribute("role", "alert");
          message.textContent = error.message; root.append(message);
          restore.disabled = !allowed() || item.kind !== "model" && isRecycled(current, item.modelId);
          purge.disabled = !allowed();
        }
      };
      restore.addEventListener("click", () => act("restore"));
      purge.addEventListener("click", () => act("purge"));
      row.append(name, type, time, restore, purge); root.append(row);
    }
  } catch (error) { root.textContent = `回收站加载失败：${error.message}`; status.textContent = ""; }
}
for (const id of ["modelRecycleBin", "caseRecycleBin"]) {
  if (typeof document !== "undefined") document.getElementById(id)?.addEventListener("click", openRecycleBin);
}

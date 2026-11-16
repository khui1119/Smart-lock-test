import { recycleItem } from "./catalog-recycle.mjs";
import {
  bleCaseInput,
  customBleCaseMetadata,
  loadBleCaseCatalog,
  readBleCaseCatalog,
  saveBleCaseCatalog,
} from "./ble-case-catalog.mjs";
import { saveParameterGroup } from "./parameter-groups.mjs";
import { hiddenCaseKey, isCaseHidden } from "./case-ownership.mjs";

const byId = (id) => document.getElementById(id);

function stepCard(phase, initial = {}) {
  const card = document.createElement("article");
  card.className = "workflow-step";
  card.dataset.stepId = initial.id || `step-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
  card.innerHTML = `
    <div class="workflow-step-head">
      <strong>${phase === "cleanup" ? "清理步骤" : "主流程步骤"}</strong>
      <div>
        <button type="button" data-ble-step-move="up" title="上移">↑</button>
        <button type="button" data-ble-step-move="down" title="下移">↓</button>
        <button type="button" data-ble-step-remove class="danger">删除</button>
      </div>
    </div>
    <div class="workflow-step-grid">
      <label>步骤名称<input data-ble-step-label maxlength="80" autocomplete="off" /></label>
      <label>阶段<select data-ble-step-phase><option value="main">主流程</option><option value="cleanup">清理</option></select></label>
      <label>命令字（HEX）<input data-ble-step-command maxlength="4" placeholder="例如 10" autocomplete="off" /></label>
      <label>预期 status（HEX）<input data-ble-step-status maxlength="4" value="00" autocomplete="off" /></label>
      <label class="json-field">发送 dataHex（可留空）<textarea data-ble-step-data rows="4" placeholder="例如 0104AABBCCDD"></textarea></label>
      <label class="json-field">预期回复 dataHex（可留空；填写后精确匹配）<textarea data-ble-step-expected-data rows="4"></textarea></label>
    </div>`;
  card.querySelector("[data-ble-step-label]").value = initial.label || "";
  card.querySelector("[data-ble-step-phase]").value = phase;
  card.querySelector("[data-ble-step-command]").value = initial.command == null ? "" : Number(initial.command).toString(16).padStart(2, "0").toUpperCase();
  card.querySelector("[data-ble-step-status]").value = String(initial.expectedStatus || "00").replace(/^0x/i, "");
  card.querySelector("[data-ble-step-data]").value = initial.dataHex || "";
  card.querySelector("[data-ble-step-expected-data]").value = initial.expectedDataHex || "";
  card.querySelector("[data-ble-step-remove]").addEventListener("click", () => card.remove());
  card.querySelector('[data-ble-step-move="up"]').addEventListener("click", () => {
    if (card.previousElementSibling) card.parentElement.insertBefore(card, card.previousElementSibling);
  });
  card.querySelector('[data-ble-step-move="down"]').addEventListener("click", () => {
    if (card.nextElementSibling) card.parentElement.insertBefore(card.nextElementSibling, card);
  });
  card.querySelector("[data-ble-step-phase]").addEventListener("change", (event) => {
    card.querySelector(".workflow-step-head strong").textContent = event.target.value === "cleanup" ? "清理步骤" : "主流程步骤";
  });
  return card;
}

function readStep(card, index) {
  const label = card.querySelector("[data-ble-step-label]").value.trim() || `步骤 ${index + 1}`;
  return {
    id: card.dataset.stepId,
    label,
    phase: card.querySelector("[data-ble-step-phase]").value,
    command: bleCaseInput.normalizeCommand(card.querySelector("[data-ble-step-command]").value),
    dataHex: bleCaseInput.normalizeHex(card.querySelector("[data-ble-step-data]").value, `${label}发送 dataHex`),
    expectedStatus: bleCaseInput.normalizeStatus(card.querySelector("[data-ble-step-status]").value),
    expectedDataHex: bleCaseInput.normalizeHex(card.querySelector("[data-ble-step-expected-data]").value, `${label}预期回复 dataHex`),
  };
}

export function createBleCaseManager({ isBusy, notify, onChanged, getModelId = () => "" }) {
  const button = byId("bleOpenCustomCaseDialog");
  const dialog = byId("bleCustomCaseDialog");
  const form = byId("bleCustomCaseForm");
  const type = byId("bleCustomCaseType");
  const single = byId("bleSingleCaseFields");
  const workflow = byId("bleWorkflowCaseFields");
  const steps = byId("bleWorkflowSteps");
  let sourceCases = [];

  async function editCase(caseId, providedRecord) {
    try { if (!providedRecord) await loadBleCaseCatalog(); }
    catch (error) { return notify(`BLE 用例目录加载失败：${error.message || error}`, "bad"); }
    const record = providedRecord || readBleCaseCatalog().cases.find((item) => item.id === caseId);
    if (!record) return notify(`未找到 BLE 手动用例：${caseId}`, "bad");
    reset();
    form.dataset.editingCaseId = caseId;
    byId("bleAddCustomCase").textContent = "保存修改";
    dialog.querySelector(".case-management-heading").textContent = "编辑手动用例";
    byId("bleCustomTitle").value = record.title || "";
    byId("bleCustomModelId").value = record.modelId || "";
    byId("bleCustomCategory").value = record.category || "自定义协议";
    byId("bleCustomCapabilities").value = (record.requiredCapabilities || []).join(", ");
    byId("bleCustomDangerous").checked = Boolean(record.dangerous);
    byId("bleCustomAllowInvalid").checked = Boolean(record.allowInvalid);
    type.value = record.caseType === "workflow" ? "workflow" : "single";
    if (record.caseType === "workflow") {
      steps.replaceChildren();
      (record.workflowSteps || []).forEach((step) => steps.appendChild(stepCard(step.phase || "main", step)));
    } else {
      byId("bleCustomCommand").value = record.command == null ? "" : Number(record.command).toString(16).padStart(2, "0").toUpperCase();
      byId("bleCustomDataHex").value = record.dataHex || "";
      byId("bleCustomExpectedStatus").value = String(record.expectedStatus || "00").replace(/^0x/i, "");
      byId("bleCustomExpectedDataHex").value = record.expectedDataHex || "";
      byId("bleParameterGroupJson").value = "";
    }
    setTypeUi();
    dialog.querySelector("[data-generated-case-draft-panel]").open = false;
    dialog.showModal();
    byId("bleCustomTitle").focus();
  }

  function setTypeUi() {
    const workflowMode = type.value === "workflow";
    single.classList.toggle("hidden", workflowMode);
    workflow.classList.toggle("hidden", !workflowMode);
  }

  function reset() {
    form.reset();
    delete form.dataset.editingCaseId;
    byId("bleAddCustomCase").textContent = "添加用例";
    dialog.querySelector(".case-management-heading").textContent = "手动新增用例";
    byId("bleCustomCategory").value = "自定义协议";
    byId("bleCustomExpectedStatus").value = "00";
    byId("bleCustomProtocolSuite").checked = true;
    byId("bleCustomDangerous").checked = false;
    type.value = "single";
    steps.replaceChildren(stepCard("main", { label: "主流程步骤 1" }), stepCard("main", { label: "主流程步骤 2" }));
    setTypeUi();
  }

  function fillSelect(select, cases, emptyText) {
    const previous = select.value;
    select.replaceChildren();
    if (!cases.length) select.add(new Option(emptyText, ""));
    else cases
      .sort((left, right) => `${left.category}${left.title}`.localeCompare(`${right.category}${right.title}`, "zh-CN"))
      .forEach((item) => select.add(new Option(`${item.category}｜${item.title}${item.custom ? "（自定义）" : ""}`, item.id)));
    if ([...select.options].some((option) => option.value === previous)) select.value = previous;
  }

  function renderManager() {
    const catalog = readBleCaseCatalog();
    const modelId = byId("bleCustomModelId").value || getModelId();
    const all = [...sourceCases, ...catalog.cases.filter((item) => item.modelId === modelId).map(customBleCaseMetadata)].map((item) => ({ ...item }));
    fillSelect(byId("bleDeleteCaseSelect"), all.filter((item) => !isCaseHidden(catalog.hiddenCaseIds, modelId, item.id)), "没有可删除的用例");
    fillSelect(byId("bleRestoreCaseSelect"), all.filter((item) => isCaseHidden(catalog.hiddenCaseIds, modelId, item.id)), "没有已删除的用例");
    byId("bleDeleteCase").disabled = !byId("bleDeleteCaseSelect").value;
    byId("bleRestoreCase").disabled = !byId("bleRestoreCaseSelect").value;
  }

  async function submit(event) {
    event.preventDefault();
    if (isBusy()) return notify("请先停止当前任务再新增用例", "warn");
    const submitButton = byId("bleAddCustomCase");
    submitButton.disabled = true;
    try {
      const title = byId("bleCustomTitle").value.trim();
      if (!title) throw new Error("请填写用例名称");
      const modelId = byId("bleCustomModelId").value;
      if (!modelId) throw new Error("请先选择用例所属型号");
      const suites = ["protocol"];
      if (!suites.length) throw new Error("请至少选择一套 BLE 自动化方案");
      const capabilities = byId("bleCustomCapabilities").value.split(/[,，\n]/).map((value) => value.trim()).filter(Boolean);
      const caseType = type.value === "workflow" ? "workflow" : "single";
      await loadBleCaseCatalog();
      const catalog = readBleCaseCatalog();
      const editingId = form.dataset.editingCaseId;
      const original = editingId ? catalog.cases.find((item) => item.id === editingId) : null;
      if (editingId && !original) throw new Error("正在编辑的 BLE 用例已不存在，请重新打开后再试");
      let commandFields;
      let records;
      let catalogSaved = false;
      if (caseType === "workflow") {
        commandFields = { workflowSteps: [...steps.querySelectorAll(".workflow-step")].map(readStep) };
      } else {
        const command = bleCaseInput.normalizeCommand(byId("bleCustomCommand").value);
        records = editingId ? null : await saveParameterGroup({
          text: byId("bleParameterGroupJson").value,
          transport: "ble",
          existingCases: catalog.cases,
          runOrder: 90000 + catalog.cases.length,
          baseCase: {
            title,
            modelId,
            category: byId("bleCustomCategory").value.trim() || "自定义协议",
            command,
            requiredCapabilities: capabilities,
            dangerous: byId("bleCustomDangerous").checked,
            allowInvalid: byId("bleCustomAllowInvalid").checked,
            suites,
          },
          save: (cases) => saveBleCaseCatalog({ ...catalog, cases }),
        });
        if (records) {
          catalogSaved = true;
        } else {
          commandFields = {
            command,
            dataHex: bleCaseInput.normalizeHex(byId("bleCustomDataHex").value, "发送 dataHex"),
            expectedStatus: bleCaseInput.normalizeStatus(byId("bleCustomExpectedStatus").value),
            expectedDataHex: bleCaseInput.normalizeHex(byId("bleCustomExpectedDataHex").value, "预期回复 dataHex"),
          };
        }
      }
      if (caseType === "workflow" && commandFields.workflowSteps.filter((step) => step.phase === "main").length < 2) {
        throw new Error("BLE 逻辑闭环至少需要两个主流程步骤");
      }
      records ||= [{
        ...(original || {}),
        id: original?.id || `custom.ble.${Date.now().toString(36)}.${Math.random().toString(36).slice(2, 8)}`,
        title,
        modelId,
        category: byId("bleCustomCategory").value.trim() || "自定义协议",
        caseType,
        ...commandFields,
        requiredCapabilities: capabilities,
        dangerous: byId("bleCustomDangerous").checked,
        allowInvalid: byId("bleCustomAllowInvalid").checked,
        suites,
        runOrder: original?.runOrder ?? 90000 + catalog.cases.length,
      }];
      if (!catalogSaved) {
        if (original) catalog.cases = catalog.cases.map((item) => item.id === editingId ? records[0] : item);
        else catalog.cases.push(...records);
        await saveBleCaseCatalog(catalog);
      }
      await onChanged();
      dialog.close();
      notify(editingId ? `已更新自定义 BLE 用例：${records[0].title}` : records.length > 1
        ? `已添加 BLE 参数组：${records.length} 条独立用例`
        : `已添加自定义 BLE ${caseType === "workflow" ? "逻辑闭环" : "用例"}：${records[0].title}`, "ok");
    } catch (error) {
      notify(error?.message || String(error), "bad");
    } finally {
      submitButton.disabled = false;
    }
  }

  async function removeSelected() {
    if (isBusy()) return notify("请先停止当前任务再删除用例", "warn");
    const caseId = byId("bleDeleteCaseSelect").value;
    if (!caseId) return;
    const catalog = readBleCaseCatalog();
    const custom = catalog.cases.some((item) => item.id === caseId);
    const modelId = byId("bleCustomModelId").value || getModelId();
    try {
      if (!await recycleItem({ kind: "case", modelId, transport: "ble", itemId: caseId, label: catalog.cases.find((item) => item.id === caseId)?.title || caseId })) return;
      await onChanged();
      notify("BLE 用例已移入回收站，可在用例管理中恢复", "ok");
    } catch (error) { notify(error?.message || String(error), "bad"); }
  }

  async function restoreSelected() {
    if (isBusy()) return notify("请先停止当前任务再恢复用例", "warn");
    const caseId = byId("bleRestoreCaseSelect").value;
    if (!caseId) return;
    const catalog = readBleCaseCatalog();
    const modelId = byId("bleCustomModelId").value || getModelId();
    catalog.hiddenCaseIds = catalog.hiddenCaseIds.filter((id) => id !== caseId && id !== hiddenCaseKey(modelId, caseId));
    try {
      await saveBleCaseCatalog(catalog);
      await onChanged();
      notify("BLE 用例已恢复到测试列表", "ok");
    } catch (error) { notify(error?.message || String(error), "bad"); }
  }

  button.addEventListener("click", () => {
    window.DEVICE_TEST_SET_WORKSPACE?.("case-management");
    window.dispatchEvent(new CustomEvent("platform-case-management-select-transport", { detail: { transport: "ble" } }));
  });
  window.addEventListener("platform-case-management-edit", (event) => {
    if (event.detail?.transport === "ble") void editCase(event.detail.caseId, event.detail.record);
  });
  window.addEventListener("platform-case-management-create", async (event) => {
    if (event.detail?.transport !== "ble") return;
    if (isBusy()) return notify("请先停止当前任务再新增用例", "warn");
    try { await loadBleCaseCatalog(); }
    catch (error) { return notify(`BLE 用例目录加载失败：${error.message || error}`, "bad"); }
    reset(); byId("bleCustomModelId").value = event.detail.modelId || ""; renderManager(); dialog.querySelector("[data-generated-case-draft-panel]").open = false; dialog.showModal(); byId("bleCustomTitle").focus();
    window.dispatchEvent(new CustomEvent("platform-generated-case-drafts-load", { detail: { transport: "ble" } }));
  });
  byId("bleCloseCustomCaseDialog").addEventListener("click", () => dialog.close());
  byId("bleCancelCustomCaseDialog").addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });
  type.addEventListener("change", setTypeUi);
  byId("bleAddWorkflowMainStep").addEventListener("click", () => steps.appendChild(stepCard("main")));
  byId("bleAddWorkflowCleanupStep").addEventListener("click", () => steps.appendChild(stepCard("cleanup")));
  form.addEventListener("submit", submit);
  byId("bleDeleteCase").addEventListener("click", removeSelected);
  byId("bleRestoreCase").addEventListener("click", restoreSelected);
  byId("bleDeleteCaseSelect").addEventListener("change", renderManager);
  byId("bleRestoreCaseSelect").addEventListener("change", renderManager);

  return {
    setSourceCases(cases) { sourceCases = Array.isArray(cases) ? cases.map((item) => ({ ...item })) : []; renderManager(); },
    render: renderManager,
  };
}

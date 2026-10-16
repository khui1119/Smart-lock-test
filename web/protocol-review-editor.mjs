// Form views keep the complete imported objects, including unrecognized fields.
const labels = { requestSchema: "发送报文字段规则", responseSchema: "回复报文字段规则", features: "协议功能", mqttDetails: "MQTT 通信说明", adapterId: "协议标识", displayName: "协议名称", transport: "通信方式", version: "修订版本", request: "发送内容", expectedResponse: "预期回复", title: "示例名称", featureId: "所属功能标识", id: "标识", label: "名称", source: "原文位置", command: "命令", requestTopic: "发送 Topic", responseTopic: "回复 Topic", operationVariants: "功能操作", pendingFields: "仍需补充的内容", expectedStatus: "预期状态", executable: "允许执行", workflowSteps: "执行步骤", checks: "检查规则", properties: "字段", required: "必填字段", type: "数据类型", items: "列表元素规则", enum: "允许值", description: "说明", minimum: "最小值", maximum: "最大值", additionalProperties: "允许额外字段" };
const types = [["string", "文字"], ["number", "数字"], ["integer", "整数"], ["boolean", "是 / 否"], ["object", "分组"], ["array", "列表"], ["null", "空值"]];
const el = (tag, text) => { const node = document.createElement(tag); if (text != null) node.textContent = text; return node; };
function field(parent, title, control) { const label = el("label", title); label.append(control); parent.append(label); return control; }
function button(parent, text, action) { const node = el("button", text); node.type = "button"; node.addEventListener("click", action); parent.append(node); return node; }
function input(value, action) { const node = el("input"); node.value = value ?? ""; node.addEventListener("input", () => action(node.value)); return node; }
function select(value, options, action) {
  const node = el("select");
  for (const [key, text] of options) { const option = el("option", text); option.value = key; node.append(option); }
  node.value = value; node.addEventListener("change", () => action(node.value)); return node;
}
function disclosure(parent, title, open = false) { const node = el("details"); node.open = open; node.append(el("summary", title)); parent.append(node); return node; }
function onExpand(group, render) { let rendered = false; group.addEventListener("toggle", () => { if (group.open && !rendered) { rendered = true; render(); } }); }
const typeOf = value => value === null ? "null" : Array.isArray(value) ? "array" : typeof value;
const emptyValue = type => ({ object: {}, array: [], number: 0, boolean: false, null: null, string: "" })[type];
function readableValues(value, indent = "") {
  if (value === null || typeof value !== "object") return `${value === null ? "空值" : value}`;
  return Object.entries(value).map(([key, item]) => `${indent}${Array.isArray(value) ? `第 ${Number(key) + 1} 项` : labels[key] || key}：${item !== null && typeof item === "object" ? `\n${readableValues(item, indent + "  ")}` : readableValues(item)}`).join("\n");
}

export function describeReviewIssue(issue, evidence = {}) {
  const text = typeof issue === "string" ? issue : `${issue.message || "待确认"}（${issue.source || "来源未明"}）`;
  const key = text.match(/^字段(?:尚未确认|存在冲突):\s*(.+)$/)?.[1];
  if (!key) return { text: text.replaceAll("requestSchema", labels.requestSchema).replaceAll("responseSchema", labels.responseSchema), key: "" };
  const item = evidence[key] || {};
  return { key, text: `${labels[key] || (key.startsWith("documentIssue.") ? "文档待核对项" : key)}：${item.conflictDetails || "请核对原文后确认"}${item.source ? `（${item.source}）` : ""}` };
}

export function resolveEvidence(item, status, resolution, source) {
  if (status === "confirmed" && (!resolution.trim() || !source.trim())) throw new Error("请填写原文位置和处理说明，再标记已核对解决。");
  return { ...item, status, source: source.trim(), resolution: resolution.trim() };
}

// JSON values are edited as typed controls; numbers and booleans never become strings.
export function renderValueEditor(root, value, changed, title = "内容", fixedType = false) {
  root.replaceChildren();
  const kind = typeOf(value);
  const type = select(kind, types.filter(([key]) => key !== "integer"), next => { const replacement = emptyValue(next); changed(replacement); renderValueEditor(root, replacement, changed, title); });
  if (!fixedType) field(root, `${title} · 格式`, type);
  if (kind === "object" || kind === "array") {
    const rows = el("div"); root.append(rows);
    for (const [key, child] of Object.entries(value)) {
      const name = kind === "array" ? `${Number(key) + 1}. ${child?.title || child?.label || child?.id || "内容"}` : labels[key] || key;
      const group = disclosure(rows, name, false); const body = el("div"); group.append(body);
      onExpand(group, () => renderValueEditor(body, child, next => { value[key] = next; changed(value); }, name));
      button(group, `移除${name}`, () => { if (kind === "array") value.splice(Number(key), 1); else delete value[key]; changed(value); renderValueEditor(root, value, changed, title, fixedType); });
    }
    const name = input("", () => {});
    if (kind === "object") field(root, "新增字段名（与协议文档一致）", name);
    const error = el("p"); error.className = "protocol-form-error"; error.setAttribute("role", "alert");
    button(root, kind === "array" ? "添加一项" : "添加字段", () => {
      const key = name.value.trim();
      if (kind === "object" && (!key || Object.hasOwn(value, key) || ["__proto__", "constructor", "prototype"].includes(key))) { error.textContent = "请填写不重复的有效字段名。"; return; }
      if (kind === "array") value.push(title === "请求与回复示例" ? { title: "新示例", featureId: "", request: {}, expectedResponse: {}, expectedStatus: "unknown", source: "" } : title === "协议功能" ? { id: "", label: "", source: "", operationVariants: [] } : ""); else value[key] = "";
      changed(value); renderValueEditor(root, value, changed, title, fixedType);
    }); root.append(error);
  } else if (kind === "boolean") {
    field(root, title, select(String(value), [["true", "是"], ["false", "否"]], next => changed(next === "true")));
  } else if (kind !== "null") {
    const control = input(value, next => {
      if (kind === "number") {
        const valid = next.trim() !== "" && Number.isFinite(Number(next));
        control.setCustomValidity(valid ? "" : "请输入有效数字");
        if (valid) changed(Number(next));
      } else changed(next);
    });
    if (kind === "number") { control.type = "number"; control.step = "any"; }
    field(root, title, control);
  } else root.append(el("p", "此处没有值。可通过上方格式选择填写文字、分组或列表。"));
}

export function renderSchemaEditor(root, schema, changed) {
  root.replaceChildren();
  root.append(el("p", "逐项核对字段名称、数据类型和是否必填；特殊限制保留在每项的“更多规则”中。"));
  field(root, "整个报文的格式", select(schema.type || "", [["", "文档未限定"], ...types], next => { if (next) schema.type = next; else delete schema.type; changed(schema); }));
  for (const [name, rule] of Object.entries(schema.properties || {})) {
    const row = el("fieldset"); row.append(el("legend", name)); root.append(row);
    field(row, "数据类型", select(rule.type || "", [["", "文档未限定"], ...types], next => { if (next) rule.type = next; else delete rule.type; changed(schema); }));
    const required = el("input"); required.type = "checkbox"; required.checked = (schema.required || []).includes(name);
    required.addEventListener("change", () => { schema.required = [...new Set([...(schema.required || []).filter(key => key !== name), ...(required.checked ? [name] : [])])]; changed(schema); });
    field(row, "必填", required);
    const extra = disclosure(row, "更多规则（取值范围、嵌套字段等）"); const body = el("div"); extra.append(body);
    const remainder = Object.fromEntries(Object.entries(rule).filter(([key]) => key !== "type"));
    onExpand(extra, () => renderValueEditor(body, remainder, next => {
      if (!next || typeof next !== "object" || Array.isArray(next)) return;
      for (const key of Object.keys(rule)) if (key !== "type") delete rule[key];
      Object.assign(rule, next); changed(schema);
    }, "字段限制", true));
    button(row, "移除此字段", () => { delete schema.properties[name]; schema.required = (schema.required || []).filter(key => key !== name); changed(schema); renderSchemaEditor(root, schema, changed); });
  }
  const name = field(root, "新增字段名", input("", () => {})); const error = el("p"); error.setAttribute("role", "alert");
  button(root, "添加报文字段", () => {
    const key = name.value.trim();
    if (!key || Object.hasOwn(schema.properties || {}, key) || ["__proto__", "constructor", "prototype"].includes(key)) { error.textContent = "请填写不重复的有效字段名。"; return; }
    schema.properties ||= {}; schema.properties[key] = {}; changed(schema); renderSchemaEditor(root, schema, changed);
  }); root.append(error);
  const extra = disclosure(root, "整份报文的其他规则"); const body = el("div"); extra.append(body);
  onExpand(extra, () => renderValueEditor(body, Object.fromEntries(Object.entries(schema).filter(([key]) => !["type", "properties", "required"].includes(key))), next => {
    if (!next || typeof next !== "object" || Array.isArray(next)) return;
    for (const key of Object.keys(schema)) if (!["type", "properties", "required"].includes(key)) delete schema[key];
    Object.assign(schema, next); changed(schema);
  }, "其他限制", true));
}

export function renderProtocolReviewForms({ byId, onChange }) {
  const write = (id, value) => { byId(id).value = JSON.stringify(value, null, 2); onChange(); };
  for (const side of ["Request", "Response"]) {
    const id = `protocol${side}Schema`;
    renderSchemaEditor(byId(`${id}Form`), JSON.parse(byId(id).value || "{}"), value => write(id, value));
  }
  for (const [id, title] of [["protocolFeatures", "协议功能"], ["protocolExamples", "请求与回复示例"]]) {
    renderValueEditor(byId(`${id}Form`), JSON.parse(byId(id).value || "[]"), value => write(id, value), title, true);
  }
  const pairing = byId("protocolExamplePairing"); pairing.replaceChildren();
  const features = JSON.parse(byId("protocolFeatures").value || "[]");
  for (const feature of features.filter(item => item.interfaceType !== "主动上报" && item.documentExamples)) {
    const requests = feature.documentExamples.request || [], responses = feature.documentExamples.response || [];
    const group = disclosure(pairing, `${feature.label || feature.id}：选择对应的发送与回复`);
    group.id = `protocol-pair-${feature.id}`;
    group.append(el("p", "按原文选择一组对应报文，预览核对后添加。这里不会自动配对，也不会自动确认文档问题。"));
    const preview = (items, name) => {
      const view = el("pre"); view.className = "protocol-pair-preview";
      const control = select("", [["", "请选择"], ...items.map((item, index) => [String(index), `${name} ${index + 1} · ${item.source || "来源未明"}`])], index => { view.textContent = index === "" ? "" : readableValues(items[Number(index)].value); });
      field(group, name, control); group.append(view); return control;
    };
    const req = preview(requests, "发送示例"), res = preview(responses, "回复示例");
    const message = el("p"); message.setAttribute("role", "status");
    button(group, "添加这组请求与回复", () => {
      if (req.value === "" || res.value === "") { message.textContent = "请分别选择发送和回复示例；原文没有完整报文时，请在下方手工补充。"; return; }
      const examples = JSON.parse(byId("protocolExamples").value || "[]");
      const request = requests[Number(req.value)], response = responses[Number(res.value)];
      if (examples.some(item => item.featureId === feature.id && JSON.stringify(item.request) === JSON.stringify(request.value) && JSON.stringify(item.expectedResponse) === JSON.stringify(response.value))) { message.textContent = "这组示例已经存在，请在下方编辑。"; return; }
      const entry = { featureId: feature.id, title: feature.label || feature.id, request: request.value, expectedResponse: response.value, source: `${request.source || ""} / ${response.source || ""}`, expectedStatus: "unknown", executable: false };
      examples.push(entry); write("protocolExamples", examples);
      renderValueEditor(byId("protocolExamplesForm"), examples, value => write("protocolExamples", value), "请求与回复示例", true);
      message.textContent = "已添加到下方示例，请核对预期状态和功能操作后保存。";
    }); group.append(message);
  }
  const evidence = JSON.parse(byId("protocolAdditionalEvidence").value || "{}");
  const root = byId("protocolDocumentReview"); root.replaceChildren();
  const entries = Object.entries(evidence).sort(([a], [b]) => a.localeCompare(b, undefined, { numeric: true }));
  const count = el("p"); root.append(count);
  const updateCount = () => { count.textContent = entries.length ? `共 ${entries.length} 项，${Object.values(evidence).filter(item => item.status !== "confirmed").length} 项待处理。先补充对应数据，再填写处理说明并确认；确认不会自动补齐报文。` : "没有额外文档问题，请继续核对报文字段规则。"; };
  updateCount();
  for (const [key, item] of entries) {
    const card = disclosure(root, `${item.status === "confirmed" ? "已核对" : "待处理"} · ${item.conflictDetails || labels[key] || key}`); card.id = `protocol-review-${key.replaceAll(".", "-")}`;
    card.append(el("p", item.conflictDetails || "请对照原文核对该项内容。"));
    const feature = features.find(candidate => item.conflictDetails?.startsWith(`${candidate.id} `) && candidate.documentExamples && candidate.interfaceType !== "主动上报");
    if (feature) button(card, "查看并配对原文示例", () => reveal(byId(`protocol-pair-${feature.id}`)));
    const source = field(card, "原文位置", input(item.source || "", () => {}));
    const note = el("textarea"); note.rows = 2; note.value = item.resolution || "";
    field(card, "处理说明（例如：已补齐回复字段，并核对请求与回复对应关系）", note);
    const state = el("p", item.status === "confirmed" ? "已核对解决" : item.status === "conflict" ? "存在冲突，待处理" : "待核对"); state.setAttribute("role", "status");
    const update = () => { card.children[0].textContent = `${evidence[key].status === "confirmed" ? "已核对" : "待处理"} · ${item.conflictDetails || labels[key] || key}`; updateCount(); };
    const save = status => {
      try { evidence[key] = resolveEvidence(item, status, note.value, source.value); write("protocolAdditionalEvidence", evidence); update(); state.textContent = status === "confirmed" ? "已核对解决，请保存草稿" : "已设为待核对，请保存草稿"; }
      catch (error) { state.textContent = error.message; note.focus(); }
    };
    for (const control of [source, note]) control.addEventListener("input", () => { evidence[key] = { ...evidence[key], source: source.value, resolution: note.value, status: "unknown" }; write("protocolAdditionalEvidence", evidence); update(); state.textContent = "说明已修改，请重新核对确认"; });
    button(card, "已核对并解决", () => save("confirmed")); button(card, "保留待确认", () => save("unknown"));
    card.append(state);
  }
}

export function focusReviewField(byId, key) {
  let target = key.startsWith("documentIssue.") ? byId(`protocol-review-${key.replaceAll(".", "-")}`) : null;
  if (!target) target = byId("protocolEvidenceFields").querySelector(`[data-evidence-status="${key}"]`);
  if (!target) target = byId("protocolDocumentReview");
  reveal(target);
}
function reveal(target) {
  for (let parent = target; parent; parent = parent.parentElement) if (parent.tagName === "DETAILS") parent.open = true;
  target.tabIndex = -1; target.focus(); target.scrollIntoView({ block: "center" });
}

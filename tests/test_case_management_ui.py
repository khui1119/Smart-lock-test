"""Static contract checks for the case-management tree and preset editor."""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_protocol_link_domain_and_dialog_regressions():
    import subprocess

    for path in ("web/case-protocol-links.test.mjs", "web/case-protocol-links-ui.test.mjs"):
        result = subprocess.run(["node", path], cwd=ROOT, text=True, encoding="utf-8", capture_output=True)
        assert result.returncode == 0, result.stdout + result.stderr


def test_case_management_tree_is_model_scoped_and_keeps_legacy_entry():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    script = (ROOT / "web" / "case-management.mjs").read_text(encoding="utf-8")
    section = html.split('id="caseManagementWorkspace"', 1)[1].split('id="protocolManagementWorkspace"', 1)[0]

    assert "<h2>用例</h2>" in section
    assert 'id="caseManagementProtocolTree"' in section
    assert 'id="caseManagementUnassigned"' in section
    assert 'id="caseManagementModel"' not in section
    assert "data-case-kind" not in section
    assert 'lifecycleStatus === "published"' in script
    assert 'button.textContent = profile.displayName || profile.modelId' in script
    assert 'localeCompare(b.displayName || b.modelId, "zh-CN", { numeric: true })' in script
    assert '...(catalogPayload.catalog?.drafts || []).map((item) => [item.fields?.transport, item.fields?.transport])' in script
    assert '...(catalogPayload.catalog?.published || []).map((item) => [item.transport, item.metadata?.displayName])' in script
    assert 'add.disabled = !editableProtocol' in script
    assert "managementQuery('cases', caseQuery())" in script


def test_builtin_editor_uses_protocol_step_editor_and_keeps_review_only_overrides():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    script = (ROOT / "web" / "case-management.mjs").read_text(encoding="utf-8")

    dialog = html.split('id="builtinCaseDialog"', 1)[1].split("</dialog>", 1)[0]
    for obsolete in ('原始 case', '原始 preset', 'id="builtinCaseRaw"', 'id="builtinCasePreset"', 'id="builtinCaseRequest"', 'id="builtinCaseExpected"'):
        assert obsolete not in dialog
    assert 'id="builtinCaseSave"' in html
    assert 'id="builtinCaseSave" type="submit" class="primary" disabled>保存关联草稿' in html
    assert 'data-case-protocol-link-editor' in script
    assert 'operationForBuiltinCase(editor.state.features, state.builtinCase.id, state.builtinCase.requiredCapabilities || [])' in script
    assert 'await saveProtocolLinkDraft(editor)' in script
    assert 'addTextNode(editor, "h3", "关联协议")' in script
    assert 'addTextNode(addOperation, "summary", "添加协议操作")' in script
    assert '当前用例没有显式 protocolLink；不按名称推测协议操作。' in script
    assert '接收关联' in script
    assert "managementQuery('case', { modelId, transport, caseId: item.id, kind: item.kind })" in script
    assert 'fetch("/api/builtin-case-overrides/save"' not in script
    assert 'editor.querySelector("[data-link-save]").hidden = Boolean(editor.state.builtinCase)' in script
    assert 'await saveProtocolLinkDraft(editor)' in script


def test_generation_uses_only_the_current_models_bound_published_protocol():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    script = (ROOT / "web" / "case-management.mjs").read_text(encoding="utf-8")

    assert 'id="caseManagementGenerateProtocol"' in html
    assert 'id="caseManagementGenerate"' in html
    assert 'catalogPayload.catalog?.protocolTypes' in script
    assert 'binding.modelId === modelId && binding.reference?.kind === "published"' in script
    assert 'left.kind === right.kind && left.transport === right.transport' in script
    assert 'item.modelId === targetModelId && sameProtocolReference(item.reference, reference)' in script
    assert 'fetch("/api/generated-case-drafts/generate"' in script
    assert 'modelId: targetModelId, revision: draftsPayload.revision' in script
    assert '草稿不可执行' in script


def test_custom_protocol_generated_draft_editor_saves_offline_without_changing_identity():
    import subprocess

    result = subprocess.run(["node", "--input-type=module"], cwd=ROOT, text=True, encoding="utf-8", capture_output=True, input=r'''
import vm from "node:vm";
import fs from "node:fs";
import assert from "node:assert/strict";
const fullSource = fs.readFileSync("web/case-management.mjs", "utf8");
const {renderCaseExecutionPreview} = await import('./web/case-execution-preview.mjs');
let source = fullSource.slice(fullSource.indexOf("function stableJson("), fullSource.indexOf("function render()"));
const saveStart = fullSource.indexOf('byId("generatedCaseEditorForm").addEventListener');
source += fullSource.slice(saveStart, fullSource.indexOf("\n});", saveStart) + 4);
const elements = new Map();
function element(id) {
  if (!elements.has(id)) elements.set(id, { value:"", textContent:"", dataset:{}, listeners:{}, disabled:false, parentElement:{hidden:false},
    querySelector(){return null;}, replaceChildren(){}, showModal(){this.open=true;}, addEventListener(name, fn){this.listeners[name]=fn;},
  });
  return elements.get(id);
}
const original = {caseId:"draft-1", transport:"custom", adapterId:"demo", protocolVersion:"1.0", protocolRevisionId:"rev-1",
  sourceReference:{kind:"published", path:"rules.json"}, caseType:"single", modelId:"M1", title:"Original", request:{command:"read"},
  expectedResponse:{ok:true}, status:"draft", executable:false, passOnReceipt:false,
  review:{status:"confirmed", reviewer:"reviewer", reviewedAt:"2026-01-01T00:00:00Z"}};
const calls=[];
const context={console, JSON, Object, GENERATED_DRAFT_IDENTITY:["caseId","transport","adapterId","protocolVersion","protocolRevisionId","sourceReference","caseType","modelId"], fetch:async (url, options={})=>{calls.push({url,options});return {ok:true,status:200,async json(){if(url==="/api/generated-case-drafts")return {revision:7,drafts:[original]};return {ok:true,revision:8,drafts:[JSON.parse(options.body).draft]};}};}};
context.editorRequest=0; context.generatedDrafts=[]; context.generatedRevision=0;
context.renderCaseExecutionPreview=renderCaseExecutionPreview;
context.managementQuery=async()=>({revision:7,drafts:[original],item:{kind:'generated',id:original.caseId,raw:original}});
context.catalogFetch=context.fetch; context.document={getElementById:element}; context.window=context;
context.CustomEvent=class {constructor(type,init){this.type=type;this.detail=init?.detail;}};
context.selectedGeneratedDraft=null; context.transport="custom"; context.modelId="M1"; context.load=async()=>{};
context.byId=element; context.jsonResponse=async response=>{const body=await response.json();if(!response.ok||body?.ok===false)throw Error(body?.error||`HTTP ${response.status}`);return body;};
vm.createContext(context);
vm.runInContext(source,context);
await context.openEditor({kind:"generated",id:original.caseId,title:original.title,raw:original});
assert.equal(element("generatedCaseEditorDialog").open,true);
assert.match(element("generatedCaseEditorIdentity").textContent,/CUSTOM/);
const changed={...original,review:undefined,request:{command:"read",arg:2},expectedResponse:{ok:true,version:2}};
delete changed.review;
element("generatedCaseEditableJson").value=JSON.stringify(changed);
context.fillGeneratedSimpleFields(changed);
const form=element("generatedCaseEditorForm"), submit=form.listeners.submit;
assert.equal(typeof submit,"function");
await submit({preventDefault(){}});
assert.deepEqual(calls.map(call=>call.url),["/api/generated-case-drafts/save"]);
const payload=JSON.parse(calls[0].options.body), saved=payload.draft;
assert.equal(payload.revision,7);
for(const key of ["caseId","transport","adapterId","protocolVersion","protocolRevisionId","sourceReference","caseType","modelId"])
  assert.deepEqual(saved[key],original[key],`identity changed: ${key}`);
assert.equal(saved.request.arg,2);assert.equal(saved.expectedResponse.version,2);
assert.equal(saved.review,undefined);assert.equal(saved.executable,false);assert.equal(saved.passOnReceipt,false);assert.equal(saved.status,"draft");
assert.doesNotMatch(calls.map(call=>call.url).join(" "),/simulate/);
''')
    assert result.returncode == 0, result.stdout + result.stderr

    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    script = (ROOT / "web" / "case-management.mjs").read_text(encoding="utf-8")
    assert 'id="generatedCaseEditorDialog"' in html
    assert 'fetch("/api/generated-case-drafts/save"' in script


def test_case_page_size_choices_reset_page_and_keep_search_filter():
    import subprocess

    result = subprocess.run(["node", "--input-type=module"], cwd=ROOT, text=True, encoding="utf-8", capture_output=True, input=r'''
import vm from "node:vm";
import fs from "node:fs";
import assert from "node:assert/strict";
const source=fs.readFileSync("web/case-management.mjs","utf8");
let code=source.slice(source.indexOf("function render()"),source.indexOf("function renderModelTree("));
const start=source.indexOf('byId("caseManagementPageSize").addEventListener');
code+=source.slice(start,source.indexOf("\n});",start)+4);
const ids=["caseManagementPendingReasons","caseManagementPendingReasonList","caseManagementList","caseManagementSearch","caseManagementPageSummary","caseManagementPageNumber","caseManagementPrevious","caseManagementNext","caseManagementPageSize","caseManagementReviewFilter","caseManagementBatchReview","caseManagementReviewSummary"];
const elements=new Map(ids.map(id=>[id,{value:id==="caseManagementSearch"?"item 2":"",textContent:"",disabled:false,listeners:{},replaceChildren(){this.children=[];},append(node){(this.children ||= []).push(node);},addEventListener(name,fn){this.listeners[name]=fn;}}]));
elements.get('caseManagementReviewFilter').value='all';
const {caseFeatureCategory,caseOutcome,compareCases,caseDangerous}=await import("./web/management-categories.mjs");
const context={pagePayload:{total:11,pages:3,reviewSummary:{},pendingReasons:{}},load(){context.rows=Array.from({length:5},(_,i)=>({id:String(i),title:`item ${i}`,displayCategory:'custom',status:'draft',detail:'',raw:{}}));context.render();},caseFeatureCategory,caseOutcome,compareCases,caseDangerous,dangerousCases:{},dangerQueue:{keyOf:()=>"test",pending:()=>false},groupManagementRows(){},protocolCaseCategory(){return "";},PAGE_SIZE:20,pageSize:20,page:3,isRecycled:()=>false,protocolCatalog:null,modelId:"",transport:"mqtt",rows:Array.from({length:30},(_,i)=>({id:String(i),title:`item ${i}`,detail:"",category:"custom",status:"draft",kind:"generated"})),byId:id=>elements.get(id),document:{createTextNode:value=>value,createElement:()=>({setAttribute(){},append(){},addEventListener(){}})}};
vm.createContext(context);vm.runInContext(code,context);
elements.get("caseManagementPageSize").listeners.change({target:{value:"5"}});
assert.equal(context.pageSize,5);assert.equal(context.page,1);
assert.equal(elements.get("caseManagementSearch").value,"item 2");
assert.match(elements.get("caseManagementPageSummary").textContent,/11/);
assert.match(elements.get("caseManagementPageNumber").textContent,/1 \/ 3/);
assert.equal(elements.get("caseManagementList").children.length,5);
context.rows=[{id:"read",title:"读取设备信息",detail:"getConfig",displayCategory:"配置查询",status:"已收录",raw:{}}];
context.pagePayload={total:1,pages:1};
elements.get("caseManagementSearch").value="配置查询";
vm.runInContext("render()",context);
assert.match(elements.get("caseManagementPageSummary").textContent,/共 1 条/);
elements.get("caseManagementSearch").value="配置修改";
vm.runInContext("render()",context);
assert.match(elements.get("caseManagementPageSummary").textContent,/共 1 条/);
''')
    assert result.returncode == 0, result.stdout + result.stderr


def test_protocol_parent_keeps_published_model_without_catalog_probing():
    import json
    import subprocess

    from automation.case_definitions import list_ble_cases

    root = Path(__file__).resolve().parents[1]
    for model in ("001", "002", "004", "004_FP"):
        assert list_ble_cases(model)
    profiles = [{"modelId": model} for model in ("001", "002", "004", "004_FP")]
    script = r'''
import fs from "node:fs";import vm from "node:vm";import assert from "node:assert/strict";
const source=fs.readFileSync("web/case-management.mjs","utf8");
const selectStart=source.indexOf("function selectModel("),selectEnd=source.indexOf("\n}",selectStart)+2;
const transportStart=source.indexOf("function setTransport("),transportEnd=source.indexOf("\n}",transportStart)+2;
const context={profiles:JSON.parse(fs.readFileSync(0,"utf8")),transport:"mqtt",modelId:"__unassigned__",page:1,collapsedProtocolBranches:new Set(["mqtt","ble"]),calls:[],updateModelTreeState(){},load(){context.calls.push([context.transport,context.modelId]);}};
vm.createContext(context);vm.runInContext(source.slice(selectStart,selectEnd)+source.slice(transportStart,transportEnd),context);
context.setTransport("ble");assert.equal(context.modelId,"001");
context.selectModel("ble","004");assert.equal(context.collapsedProtocolBranches.has("ble"),false);assert.equal(context.collapsedProtocolBranches.has("mqtt"),true);context.setTransport("mqtt");assert.equal(context.modelId,"004");
context.modelId="retired";context.setTransport("ble");assert.equal(context.modelId,"001");
assert.deepEqual(context.calls.map(([transport,model])=>[transport,model]),[["ble","001"],["ble","004"],["mqtt","004"],["ble","001"]]);
    '''
    result = subprocess.run(["node", "--input-type=module", "--eval", script], cwd=root, text=True, encoding="utf-8", capture_output=True,
        input=json.dumps(profiles))
    assert result.returncode == 0, result.stdout + result.stderr

    management = (root / "web" / "case-management.mjs").read_text(encoding="utf-8")
    styles = (root / "web" / "styles.css").read_text(encoding="utf-8")
    assert 'modelId === "__unassigned__" ? "没有待分配的旧用例或协议草稿。' in management
    assert "return { modelId, transport, page, pageSize" in management
    assert "#caseManagementList .management-empty { display: grid; min-height: 220px; place-items: center;" in styles


def test_protocol_transport_remains_a_select_and_keeps_unknown_legacy_draft_values():
    import subprocess

    result = subprocess.run(["node", "--input-type=module"], cwd=ROOT, text=True, encoding="utf-8", capture_output=True, input=r'''
import vm from "node:vm";import fs from "node:fs";import assert from "node:assert/strict";
const source=fs.readFileSync("web/protocol-manager.mjs","utf8");
const code=source.slice(source.indexOf("function protocolTypes()"),source.indexOf("function entryTransport("));
class Select {constructor(value=""){this.value=value;this.options=[];}replaceChildren(...items){this.options=[...items];}add(item){this.options.push(item);}}
const selects={protocolSourceTransport:new Select(),protocolTransport:new Select("legacybus")};
const context={state:{catalog:{protocolTypes:[],drafts:[{fields:{transport:"legacybus"}}]}},byId:id=>selects[id],Option:class{constructor(text,value){this.text=text;this.value=value;}}};
vm.createContext(context);vm.runInContext(code,context);context.renderTypeOptions();
assert.equal(selects.protocolTransport.value,"legacybus");
assert.ok(selects.protocolTransport.options.some(option=>option.value==="legacybus"&&option.text.includes("\u65e7\u8349\u7a3f\u503c")));
assert.equal(selects.protocolSourceTransport.options.some(option=>option.value==="legacybus"),false);
''')
    assert result.returncode == 0, result.stdout + result.stderr

    html=(ROOT/"web"/"index.html").read_text(encoding="utf-8")
    assert 'id="protocolTransport" aria-label="传输类型（下拉选择）"' in html
    assert '<option value="5">5条/页</option><option value="10">10条/页</option><option value="20" selected>20条/页</option><option value="100">100条/页</option>' in html


def test_workspace_description_copy_is_removed_and_management_columns_share_tracks():
    html=(ROOT/"web"/"index.html").read_text(encoding="utf-8")
    app=(ROOT/"web"/"app.js").read_text(encoding="utf-8")
    styles=(ROOT/"web"/"styles.css").read_text(encoding="utf-8")
    for text in ["查看型号、识别规则和协议版本", "按协议和型号查看用例", "查看内置兼容协议、草稿和已发布版本", "创建测试账号、分配角色并维护登录密码"]:
        assert text not in html
    assert 'fields.subtitle.textContent = "";' in app
    assert 'fields.subtitle.textContent = description;' not in app
    assert 'status.textContent = "";' in (ROOT/"web"/"case-management.mjs").read_text(encoding="utf-8")
    assert ".management-list-head, .management-row { display: grid; grid-template-columns:" in styles
    assert "#protocolManagementWorkspace .protocol-list-head, #protocolManagementWorkspace .protocol-row { grid-template-columns:" in styles
    assert ".case-management-list-head, .case-management-row { grid-template-columns:" not in styles


def test_generated_case_completion_confirmation():
    import subprocess
    result = subprocess.run(['node', 'web/generated-case-confirm.test.mjs'], cwd=ROOT,
                            capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stdout + result.stderr


def test_generated_editor_has_header_fields_first_and_one_complete_data_entry():
    html = (ROOT / 'web/index.html').read_text(encoding='utf-8')
    dialog = html.split('id="generatedCaseEditorDialog"', 1)[1].split('</dialog>', 1)[0]
    assert dialog.index('id="generatedCaseName"') < dialog.index('id="generatedCaseExecutionPreview"')
    assert dialog.index('id="generatedCaseExpectedStatus"') < dialog.index('id="generatedCaseExecutionPreview"')
    assert 'generatedCaseRawJson' not in dialog
    assert dialog.count('id="generatedCaseEditableJson"') == 1
    assert dialog.count('完整用例数据与生成依据') == 1

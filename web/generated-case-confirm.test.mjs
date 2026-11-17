import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
const source=fs.readFileSync('web/case-management.mjs','utf8');
const nodes=new Map();
const byId=id=>{
  if(!nodes.has(id)) nodes.set(id,{value:'',dataset:{},listeners:{},textContent:'',
    querySelector(){return null;},addEventListener(type,fn){this.listeners[type]=fn;}});
  return nodes.get(id);
};
let stored={caseId:'one',modelId:'VF',title:'边界候选',transport:'mqtt',caseType:'single',
  request:{data:{size:1}},expectedResponse:null,expectedStatus:'unknown',
  reviewRequirements:['确认合法范围及预期回复'],requiresSpecification:true};
const calls=[];
let failReview=false;
const context=vm.createContext({byId,JSON,Object,selectedGeneratedDraft:stored,GENERATED_DRAFT_IDENTITY:['caseId','modelId'],
  window:{dispatchEvent(){}},CustomEvent:class{constructor(type){this.type=type;}},
  load:async()=>{},jsonResponse:async response=>{if(response.error)throw new Error(response.error);return response;},
  managementQuery:async()=>({revision:1,drafts:[stored]}),
  fetch:async(url,options)=>{
    calls.push(url);
    if(url.endsWith('/save')){stored=JSON.parse(options.body).draft;return {revision:2,drafts:[stored]};}
    if(failReview)return {error:'协议版本已变更'};
    stored={...stored,review:{status:'confirmed'}};
    return {revision:3,drafts:[stored]};
  }});
vm.runInContext(source.slice(source.indexOf('function stableJson('),source.indexOf('function render()')),context);
context.jsonResponse=async response=>{if(response.error)throw new Error(response.error);return response;};
const start=source.indexOf('byId("generatedCaseEditorForm").addEventListener');
vm.runInContext(source.slice(start,source.indexOf('\n});',start)+4),context);
function open(){
  context.selectedGeneratedDraft=stored;
  byId('generatedCaseEditableJson').value=JSON.stringify(stored);
  context.fillGeneratedSimpleFields(stored);
}
open();
assert.equal(byId('generatedCaseResponse').dataset.pending,'true');
assert.equal(byId('generatedCaseExpectedStatus').dataset.pending,'true');
assert.equal(byId('generatedCaseCompletionNotes').dataset.pending,'true');
const submit=byId('generatedCaseEditorForm').listeners.submit;
const confirm={preventDefault(){},submitter:{id:'generatedCaseEditorConfirm'}};
await submit(confirm);
assert.equal(calls.length,0,'null response must not save or confirm');
byId('generatedCaseResponse').value='{"code":"000000"}';
byId('generatedCaseExpectedStatus').value='success';
await submit(confirm);
assert.equal(calls.length,0,'conditions need a recorded explanation');
byId('generatedCaseCompletionNotes').value='规格确认范围为 1–10，当前测试值为 1。';
await submit(confirm);
assert.deepEqual(calls,['/api/generated-case-drafts/save','/api/generated-case-drafts/review'],byId('generatedCaseEditorStatus').textContent);
assert.equal(stored.review.status,'confirmed');
assert.equal(stored.requiresSpecification,false);
assert.deepEqual(stored.reviewRequirements,[]);
assert.match(stored.completionNotes,/1–10/);
assert.equal(stored.executable,false);
assert.match(byId('generatedCaseEditorStatus').textContent,/已保存并确认/);
assert.equal(byId('generatedCaseEditorConfirm').disabled,false);
open();calls.length=0;failReview=true;
await submit(confirm);
assert.equal(stored.review,undefined);
assert.match(byId('generatedCaseEditorStatus').textContent,/已保存，但确认未通过/);
assert.equal(context.selectedGeneratedDraft,stored);
assert.equal(byId('generatedCaseEditorConfirm').disabled,false);
console.log('Completion highlighting, validation, save/review and partial failure passed');

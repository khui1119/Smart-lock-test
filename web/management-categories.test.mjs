import assert from 'node:assert/strict';
import { automationCaseOrder, featureCategory, protocolCaseCategory, groupManagementRows, caseFeatureCategory, caseOutcome, compareCases, caseDangerous } from './management-categories.mjs';
const feature = {id:'person', categoryPath:['三、人员管理类接口', '1. 新增人员']};
const protocol = {transport:'mqtt', adapterId:'p', version:'1', metadata:{features:[feature]}};
const draft = {transport:'mqtt', adapterId:'p', protocolVersion:'1', featureId:'person'};
assert.equal(featureCategory(feature), '人员管理类接口 / 新增人员');
assert.equal(protocolCaseCategory(draft, {published:[protocol]}), '人员管理类接口 / 新增人员');
assert.equal(protocolCaseCategory({...draft, protocolVersion:'2'}, {published:[protocol]}), '');
assert.equal(protocolCaseCategory({...draft,featureId:undefined,request:{cmd:'person'}}, {published:[protocol]}), featureCategory(feature));
assert.equal(protocolCaseCategory({...draft,featureId:undefined,request:{cmd:'person'}}, {published:[{...protocol,metadata:{features:[feature,{id:'other',command:'person'}]}}]}), '');
class Element {
  children=[]; listeners={};
  append(...items){this.children.push(...items);}
  replaceChildren(...items){this.children=items;}
  setAttribute(){}
  addEventListener(name, listener){this.listeners[name]=listener;}
}
globalThis.document={createElement:()=>new Element()};
const root=new Element(); root.id='cases';
const rows=[new Element(),new Element(),new Element()];
root.append(...rows);
groupManagementRows(root,['人员','配置','人员'],'mqtt:M1');
assert.equal(root.children.length,2);
const first=root.children[0].children[0];
assert.equal(first.children[0].textContent,'人员（本页 2 条）');
assert.deepEqual(first.children[1].children,[rows[0],rows[2]]);
first.open=false; first.listeners.toggle();
root.replaceChildren(...rows);
groupManagementRows(root,['人员','配置','人员'],'mqtt:M1');
assert.equal(root.children[0].children[0].open,false);
root.replaceChildren(...rows);
groupManagementRows(root,['人员','配置','人员'],'mqtt:M2');
assert.equal(root.children[0].children[0].open,true);
console.log('Protocol category matching and grouped list checks passed');

assert.equal(caseFeatureCategory({request:{cmd:'control'}}), '远程控制');
assert.equal(caseFeatureCategory({title:'设备升级 · 正常成功'}), '设备升级');
assert.equal(caseFeatureCategory({featureId:'getConfig'}), '配置查询');
const commands = [13,1,8,0,4].map(command => ({category:'远程控制',request:{data:{command}},expectedStatus:'success'}));
assert.deepEqual(commands.sort(compareCases).map(c=>c.request.data.command),[0,1,4,8,13]);
assert.equal(caseOutcome({expectedStatus:'failure'}),'异常测试');
assert.equal(caseDangerous({caseId:'a',featureId:'control'}),true);
assert.equal(caseDangerous({caseId:'a',featureId:'control'},{'["M","mqtt","a"]':false},'M','mqtt'),false);
root.replaceChildren(...rows);
groupManagementRows(root,['配置查询','配置查询','配置查询'],'nested',['正常测试','异常测试','正常测试']);
const groups=root.children[0].children[0].children[1].children;
assert.equal(groups.length,2);
assert.equal(groups[0].children[0].children[0].textContent,'正常测试（2 条）');

const crudCases = ['clearUser', 'delUser', 'modifyUser', 'getUser', 'insertUser'].map(featureId => ({id: featureId, featureId, category: '人员管理类接口'}));
assert.deepEqual(automationCaseOrder(crudCases).map(row => row.id), ['insertUser', 'getUser', 'modifyUser', 'delUser', 'clearUser']);

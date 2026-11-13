import assert from 'node:assert/strict';
import { featureCategory, protocolCaseCategory, groupManagementRows } from './management-categories.mjs';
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

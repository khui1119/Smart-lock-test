import assert from 'node:assert/strict';
import { renderPublishedProtocol } from './protocol-detail-view.mjs';
class Element {
  constructor(tag){this.tag=tag;this.children=[];}
  append(...items){this.children.push(...items);}
}
globalThis.document={createElement:tag=>new Element(tag)};
const root=new Element('div');
renderPublishedProtocol(root,{adapterId:'p',version:'1',fieldEvidence:{private:'internal'},metadata:{features:[
  {id:'read',label:'查询',categoryPath:['二、人员管理'],operationVariants:[{requestTopic:'send',responseTopic:'reply',request:{cmd:'read'},expectedResponse:{code:'000000'}}],resultCodes:[{code:'000000',meaning:'成功'}]},
  {id:'write',label:'修改',categoryPath:['二、人员管理'],operationVariants:[]}
]}});
assert.equal(root.children.length,2);
const group=root.children[1];
assert.equal(group.children[0].textContent,'人员管理（2 项）');
assert.equal(group.open,true);
assert.equal(group.children[1].open,undefined);
const all=[];
function visit(node){all.push(node.textContent || '');node.children.forEach(visit);}
visit(root);
assert.ok(all.includes('发送 Topic：send'));
assert.ok(all.includes('回复 Topic：reply'));
assert.ok(all.some(text=>text.includes('"cmd": "read"')));
assert.ok(!all.join(' ').includes('internal'));
console.log('Published protocol simple view passed');

import { featureCategory } from './management-categories.mjs';

const node = (tag, text, className='') => {
  const result=document.createElement(tag); result.className=className;
  if(text != null) result.textContent=text;
  return result;
};
export function renderPublishedProtocol(root, protocol) {
  root.append(node('p', `协议标识：${protocol.adapterId} · 版本：${protocol.version}`));
  const groups=new Map();
  const features=protocol.metadata?.features || [];
  const entries=features.length ? features : [{label:'协议示例',operationVariants:protocol.examples || []}];
  for(const feature of entries) {
    const category=featureCategory(feature) || '协议功能';
    if(!groups.has(category)) groups.set(category,[]);
    groups.get(category).push(feature);
  }
  for(const [category, features] of groups) {
    const group=node('details',null,'protocol-view-category'); group.open=true;
    group.append(node('summary',`${category}（${features.length} 项）`));
    for(const feature of features) {
      const section=node('details',null,'protocol-view-function');
      section.append(node('summary',feature.label || feature.id));
      for(const [index,op] of (feature.operationVariants || []).entries()) {
        const operation=node('section',null,'protocol-view-operation');
        if(feature.operationVariants.length>1) operation.append(node('h4',`示例 ${index+1}`));
        for(const [label,value] of [['发送 Topic',op.requestTopic],['回复 Topic',op.responseTopic]]) {
          if(value) operation.append(node('p',`${label}：${value}`,'protocol-view-topic'));
        }
        const pair=node('div',null,'protocol-view-pair');
        for(const [label,value] of [['发送 JSON',op.request],['回复 JSON',op.expectedResponse]]) {
          const block=node('section'); block.append(node('h4',label),node('pre',value == null ? '文档未提供' : JSON.stringify(value,null,2))); pair.append(block);
        }
        operation.append(pair); section.append(operation);
      }
      const codes=feature.resultCodes || [];
      if(codes.length) {
        const list=node('dl',null,'protocol-view-codes');
        for(const code of codes) list.append(node('dt',code.code),node('dd',code.meaning));
        section.append(node('h4','结果码'),list);
      }
      group.append(section);
    }
    root.append(group);
  }
}

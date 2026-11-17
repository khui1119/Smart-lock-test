from copy import deepcopy
from pathlib import Path
import subprocess

import pytest

from automation.imported_case_closure import closure_preview
from automation.management_queries import ManagementIndex
from automation.device_profiles import load_device_profile_catalog
from test_imported_case_closure import fixture


@pytest.mark.parametrize('negative', [False, True])
def test_detail_uses_real_config_plan_and_reads_queries_only_on_open(negative):
    request, protocol, drafts, _ = fixture(negative=negative)
    main = drafts['drafts'][0]
    drafts['revision'] = 1
    for row in drafts['drafts']:
        row['review'].update(reviewer='test', reviewedAt='2026-11-17T00:00:00Z')
    main['configurationTest'] = {'path': ['base', 'volume'], 'values': [2, 7], 'restore': True}
    original = deepcopy(drafts)
    index = ManagementIndex({'profiles': load_device_profile_catalog().to_dict(),
        'protocol-catalog': protocol, 'generated-case-drafts': drafts})
    q = {'modelId': '001', 'transport': 'mqtt', 'caseId': main['caseId'], 'kind': 'generated'}
    assert all('executionPreview' not in item for item in index.dispatch('cases', q)['items'])
    preview = index.dispatch('case', q)['executionPreview']
    assert preview['kind'] == 'config'
    assert preview['steps'][0]['request']['cmd'] == 'getConfig'
    assert preview['steps'][0]['request']['data'] == 'base'
    assert preview['steps'][0]['expectedResponse']['data']['base']['volume'].startswith('运行时读取的原值')
    titles = [step['title'] for step in preview['steps']]
    assert ('恢复原配置' in titles) is not negative
    assert ('准备不同的配置值' in titles) is not negative
    assert [s['request']['cmd'] for s in preview['steps']] == (
        ['getConfig', 'setConfig', 'getConfig'] if negative else
        ['getConfig', 'setConfig', 'getConfig', 'setConfig', 'getConfig', 'setConfig', 'getConfig'])
    assert [s['request']['cmd'] for s in preview['steps'] if s['isMain']] == ['setConfig']
    check = next(s for s in preview['steps'] if s['title'] == '回查配置')
    if negative:
        assert check['expectedResponse']['data'] == preview['steps'][0]['expectedResponse']['data']
    else:
        assert preview['steps'][1]['request']['data'] == {'base': {'volume': 2}}
        assert preview['steps'][2]['expectedResponse']['data'] == {'base': {'volume': 2}}
        assert check['expectedResponse']['data'] == {'base': {'volume': 7}}
        assert preview['steps'][-2]['request']['data'] == preview['steps'][-1]['expectedResponse']['data']
        assert preview['steps'][1]['condition'] == preview['steps'][2]['condition']
    assert drafts == original


def test_missing_query_is_visible_and_does_not_claim_a_config_loop():
    _, protocol, drafts, _ = fixture()
    drafts['drafts'][0]['configurationTest'] = {'restore': True}
    drafts['drafts'][1]['review']['status'] = 'pending'
    preview = closure_preview(drafts['drafts'][0], protocol, drafts)
    assert preview['kind'] == 'manual'
    assert preview['steps'] == []
    assert '阻止发送修改请求' in preview['notes'][-1]


def test_preview_dom_handles_conditional_steps_and_escaped_protocol_text():
    script = r'''
import assert from 'node:assert/strict';
import {renderCaseExecutionPreview} from './web/case-execution-preview.mjs';
class Element {
  children=[]; textContent=''; dataset={};
  append(...items){this.children.push(...items);}
  replaceChildren(){this.children=[];}
}
globalThis.document={createElement:()=>new Element()};
const root=new Element();
renderCaseExecutionPreview(root,{summary:'查询原值 → 修改 → 回查',notes:['恢复失败时停止'],steps:[
  {title:'回查配置',description:'逐字段比较',requestTopic:'test/query',responseTopic:'test/reply',
   condition:'按需执行',request:{data:'<img onerror=alert(1)>'},expectedResponse:{code:'000000',data:1}},
]});
assert.equal(root.hidden,false);
assert.equal(root.children[0].textContent,'执行流程与逻辑闭环');
const step=root.children[3].children[0];
assert.equal(step.children[0].textContent,'步骤 1 · 回查配置');
const messages=step.children.at(-1);
assert.equal(messages.children[0].children[0].textContent,'发送');
assert.equal(messages.children[1].children[0].textContent,'预期返回');
assert.match(messages.children[0].children.at(-1).textContent,/<img onerror/);
assert.deepEqual(JSON.parse(messages.children[1].children.at(-1).textContent),{code:'000000',data:1});
const requestEditor=new Element(), responseEditor=new Element();
renderCaseExecutionPreview(root,{summary:'修改',notes:[],steps:[
  {title:'主请求',isMain:true,request:{data:1},expectedResponse:{code:'000000'}},
]},[requestEditor,responseEditor]);
const main=root.children[3].children[0];
assert.equal(main.dataset.mainStep,'');
assert.equal(main.children.at(-1).children[0].children[0],requestEditor);
assert.equal(main.children.at(-1).children[1].children[0],responseEditor);
renderCaseExecutionPreview(root,undefined);
assert.equal(root.hidden,true);
assert.equal(root.children.length,0);
'''
    result = subprocess.run(['node', '--input-type=module', '--eval', script],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stdout + result.stderr

import json
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).parents[1]


def test_report_aggregate_is_a_left_navigation_workspace():
    html = (ROOT / "web/index.html").read_text(encoding="utf-8")
    source = (ROOT / "web/performance.mjs").read_text(encoding="utf-8")
    assert 'data-workspace="report-aggregate"' in html
    assert 'id="reportAggregateWorkspace"' in html
    assert 'value="xlsx" data-report-format checked' in html
    assert 'id="reportAggregateDetails"' in html
    assert 'accept=".json,.jsonl,.bleperf.jsonl,.xlsx,.csv"' in html
    assert "自己编写的 XLSX/UTF-8 CSV" in html
    assert "任意非空表格均可加入汇总" in html
    assert "第一行至少包含" not in html
    assert 'id="reportAggregateSelected"' in html
    assert 'id="reportAggregateClear"' in html
    assert 'reportAggregateWorkspace.classList.toggle("hidden", workspace !== "report-aggregate")' in source
    report_module = (ROOT / "web/report-aggregate.mjs").read_text(encoding="utf-8")
    assert 'fetch("/cloud/reports")' in report_module
    assert 'workspace === "report-aggregate" && !cloudReportsLoaded' in report_module


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is required")
def test_report_aggregate_ui_sends_formats_and_detail_choice():
    module = (ROOT / "web/report-aggregate.mjs").as_uri()
    script = r"""
import assert from 'node:assert/strict';
const elements = new Map();
class E {
  constructor(id='') { this.id=id; this.listeners={}; this.children=[]; this.files=[]; this.disabled=false; this.checked=false; this.value=''; this.textContent=''; this.dataset={}; this.hidden=false; }
  addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); }
  dispatch(name) { return Promise.all((this.listeners[name] || []).map(fn => fn({preventDefault(){}}))); }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children=items; }
  setAttribute(name, value) { this[name]=value; }
  focus() { this.focused=true; }
  querySelector(selector) { return selector === '[data-report-format]' ? formats[0] : null; }
  querySelectorAll(selector) { return selector === '[data-report-format]:checked' ? formats.filter(x=>x.checked) : selector === '[data-report-format]' ? formats : []; }
}
for (const id of ['reportAggregateName','reportAggregateForm','reportAggregateFiles','reportAggregateDetails','reportAggregateGenerate','reportAggregateStatus','reportAggregateLinks','reportAggregateSelected','reportAggregateSelectedCount','reportAggregateClear']) elements.set(id,new E(id));
const formats=['xlsx','html','md','json'].map(value=>{const e=new E();e.value=value;return e});
formats[0].checked=true;formats[2].checked=true;
elements.get('reportAggregateDetails').checked=true;
elements.get('reportAggregateName').value='我的汇总';
globalThis.document={readyState:'complete',getElementById:id=>elements.get(id),createElement:()=>new E()};
let call;
globalThis.fetch=async(url, options)=>{call={url,body:JSON.parse(options.body)};return {ok:true,status:200,json:async()=>({ok:true,recordCount:2,includeDetails:true,xlsx:'C:\\reports\\all.xlsx',markdown:'C:\\reports\\all.md',downloadNames:{markdown:'我的汇总.md',xlsx:'我的汇总.xlsx'}})}};
await import(%MODULE%);
const input=elements.get('reportAggregateFiles'),form=elements.get('reportAggregateForm');
input.files=[{name:'ble.json',size:10,lastModified:1,text:async()=>'ble'},{name:'wifi.json',size:20,lastModified:2,text:async()=>'wifi'}];
await input.dispatch('change');
input.files=[{name:'mqtt.json',size:30,lastModified:3,text:async()=>'mqtt'},{name:'ble.json',size:10,lastModified:1,text:async()=>'duplicate'}];
await input.dispatch('change');
assert.equal(elements.get('reportAggregateSelected').children.length,3);
assert.ok(elements.get('reportAggregateStatus').textContent.includes('忽略 1 个重复文件'));
await elements.get('reportAggregateSelected').children[2].children[1].dispatch('click');
assert.equal(elements.get('reportAggregateSelected').children.length,2);
input.files=[{name:'manual.xlsx',size:2,lastModified:3,arrayBuffer:async()=>Uint8Array.from([80,75]).buffer}];
await input.dispatch('change');
await form.dispatch('submit');
assert.equal(call.url,'/api/performance/aggregate-report');
assert.deepEqual(call.body.formats,['xlsx','md']);
assert.equal(call.body.includeDetails,true);
assert.equal(call.body.reportName,'我的汇总');
assert.deepEqual(call.body.files,[{name:'ble.json',content:'ble'},{name:'wifi.json',content:'wifi'},{name:'manual.xlsx',encoding:'base64',content:'UEs='}]);
assert.equal(elements.get('reportAggregateLinks').children.length,2);
assert.equal(elements.get('reportAggregateLinks').children[0].download,'我的汇总.md');
elements.get('reportAggregateName').value='修改后的名称';
await elements.get('reportAggregateName').dispatch('input');
assert.equal(elements.get('reportAggregateLinks').children.length,0);
assert.ok(elements.get('reportAggregateStatus').textContent.includes('重新生成'));
""".replace("%MODULE%", json.dumps(module))
    result = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr

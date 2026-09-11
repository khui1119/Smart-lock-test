import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]


def test_offline_dialog_replaces_panel_and_buttons_precede_all_ble_exports():
    from html.parser import HTMLParser

    class Parser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.buttons = []
            self.dialogs = []
        def handle_starttag(self, tag, attrs):
            if tag == "button":
                self.buttons.append(dict(attrs))
            if tag == "dialog":
                self.dialogs.append(dict(attrs))
    html = (ROOT / "web/index.html").read_text(encoding="utf-8")
    parser = Parser()
    parser.feed(html)
    exports = [i for i, b in enumerate(parser.buttons) if "data-ble-export" in b or "data-ble-concurrency-export" in b]
    assert len(exports) == 6
    assert all("data-ble-offline-open" in parser.buttons[i - 1] for i in exports)
    assert any(d.get("id") == "bleOfflineReportDialog" and d.get("aria-labelledby") for d in parser.dialogs)
    assert "bleOfflineImportForm" not in html and ">导入结果<" not in html


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is required")
def test_ble_offline_dialog_single_request_and_recovery():
    module = (ROOT / "web/ble-offline-import.mjs").as_uri()
    script = r"""
import assert from 'node:assert/strict';
const els = new Map();
class E { constructor(id) { this.id=id; this.listeners={}; this.disabled=false; this.textContent=''; this.dataset={}; this.files=[]; this.children=[]; this.open=false; }
  addEventListener(n, f) { (this.listeners[n] ||= []).push(f); }
  dispatch(n) { return Promise.all((this.listeners[n] || []).map(f => f({preventDefault(){}}))); }
  replaceChildren(...x) { this.children=x; }
  append(...x) { this.children.push(...x); }
  focus() { this.focused=true; }
  setAttribute(k,v) { this[k]=v; }
  showModal() { this.open=true; }
  close() { this.open=false; }
  querySelectorAll() { return closers; }
}
for (const id of ['bleOfflineReportDialog','bleOfflineReportForm','bleOfflineReportFile','bleOfflineReportGenerate','bleOfflineReportStatus','bleOfflineReportSummary','bleOfflineReportLinks']) els.set(id,new E(id));
const openers=[new E('opener1'),new E('opener2')],closers=[new E('close1'),new E('close2')];
globalThis.document={readyState:'complete', getElementById:id=>els.get(id), createElement:()=>new E('link'), querySelectorAll:()=>openers};
let calls=[], response, release;
globalThis.fetch=async(url,options)=>{calls.push({url,body:JSON.parse(options.body)});return response};
await import(%MODULE%);
const file=els.get('bleOfflineReportFile'), form=els.get('bleOfflineReportForm'), button=els.get('bleOfflineReportGenerate'), dialog=els.get('bleOfflineReportDialog'),status=els.get('bleOfflineReportStatus'),links=els.get('bleOfflineReportLinks');
await openers[0].dispatch('click');assert.equal(dialog.open,true);
await form.dispatch('submit');assert.equal(calls.length,0);assert.ok(status.textContent.includes('请选择'));assert.ok(file.focused);
for (const size of [0,17*1024*1024]) {file.files=[{size}];await form.dispatch('submit');assert.equal(calls.length,0);}
file.files=[{size:10,text:()=>new Promise(r=>{release=r})}];
response={ok:true,json:async()=>({ok:true,scenario:'隔墙5米',evaluation:{message:'测试已停止，不能判通过'},viewUrl:'/reports/%E9%9A%94%E5%A2%995%E7%B1%B3.html',html:'C:\\reports\\隔墙5米.html',markdown:'C:\\reports\\隔墙5米.md',json:'C:\\reports\\隔墙5米.json',xlsx:'C:\\reports\\隔墙5米.xlsx'})};
const pending=form.dispatch('submit');await form.dispatch('submit');
assert.equal(button.disabled,true);assert.equal(file.disabled,true);
await closers[0].dispatch('click');assert.equal(dialog.open,false);
await openers[1].dispatch('click');assert.equal(file.files.length,1);assert.equal(button.disabled,true);
release('selected content');await pending;
assert.equal(calls.length,1);assert.equal(calls[0].url,'/api/performance/ble/offline-report');assert.deepEqual(calls[0].body,{content:'selected content'});
assert.ok(els.get('bleOfflineReportSummary').textContent.includes('不能判通过'));assert.equal(links.children.length,5);
assert.ok(links.children.some(x=>x.textContent==='下载 Markdown' && x.href==='/reports/'+encodeURIComponent('隔墙5米.md') && x.download==='隔墙5米.md'));
assert.ok(links.children.some(x=>x.textContent==='下载总 XLSX' && x.href==='/reports/'+encodeURIComponent('隔墙5米.xlsx') && x.download==='隔墙5米.xlsx'));
assert.equal(button.disabled,false);
await closers[1].dispatch('click');await dialog.dispatch('close');assert.ok(openers[1].focused);
await openers[0].dispatch('click');assert.equal(links.children.length,5);
file.files=[{size:10,text:async()=>'{bad}'}];await file.dispatch('change');assert.equal(links.hidden,true);
for(const error of ['格式错误','接口不存在']) {
 response={ok:false,status:error==='接口不存在'?404:400,json:async()=>({ok:false,error})};
 await form.dispatch('submit');
 assert.equal(links.children.length,0);assert.equal(button.disabled,false);assert.equal(file.disabled,false);
 assert.ok(status.textContent.includes(error==='接口不存在'?'重启源码版平台':'格式错误'));
}
response={ok:true,json:async()=>({ok:true,scenario:'重试成功',viewUrl:'/reports/test.html'})};
const connectedFetch=globalThis.fetch;
globalThis.fetch=async()=>{throw new TypeError('Failed to fetch')};
await form.dispatch('submit');
assert.ok(status.textContent.includes('无法连接平台后台'));
assert.equal(button.disabled,false);assert.equal(file.disabled,false);assert.equal(file.files.length,1);
assert.equal(links.children.length,0);
globalThis.fetch=connectedFetch;
await form.dispatch('submit');assert.ok(status.textContent.includes('报告已生成'));
response={ok:true,json:async()=>({ok:true,scenario:'并行',viewUrl:'/reports/all.html',devices:[{target:'SN-A',viewUrl:'/reports/a.html'},{target:'SN-B',viewUrl:'/reports/b.html'}]})};
await form.dispatch('submit');assert.equal(links.children.length,3);assert.equal(links.children[1].textContent,'SN-A · HTML');assert.equal(links.children[2].href,'/reports/b.html');
file.files=[{size:10,text:async()=>'scene-a'},{size:10,text:async()=>'scene-b'}];
await file.dispatch('change');assert.ok(status.textContent.includes('2 个文件'));
await form.dispatch('submit');assert.deepEqual(calls.at(-1).body,{files:[{content:'scene-a'},{content:'scene-b'}]});
const callCount=calls.length;
file.files=[{size:9*1024*1024},{size:9*1024*1024}];
await form.dispatch('submit');assert.equal(calls.length,callCount);assert.ok(status.textContent.includes('合计'));
file.files=Array.from({length:51},()=>({size:1}));
await form.dispatch('submit');assert.equal(calls.length,callCount);assert.ok(status.textContent.includes('50'));
""".replace('%MODULE%', json.dumps(module))
    result = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr

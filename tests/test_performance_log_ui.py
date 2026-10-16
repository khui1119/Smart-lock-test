import json
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).parents[1]


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is required")
def test_ble_diagnostic_download_without_completed_record():
    source = (ROOT / "web/performance.mjs").read_text(encoding="utf-8")
    function = source.split("function exportBleTaskLog(task)", 1)[1].split("function renderBleTasks", 1)[0]
    module = (ROOT / "web/ble-parallel-state.mjs").as_uri()
    script = r'''
import assert from 'node:assert/strict';
const {projectBleTask} = await import(%MODULE%);
let blob, clicked = false, removed = false, revoked = false;
const URL = {createObjectURL: (value) => {blob = value; return 'blob:test';}, revokeObjectURL: () => {revoked = true;}};
const link = {click: () => {clicked = true;}, remove: () => {removed = true;}};
const document = {createElement: () => link, body:{append: () => {}}};
const setTimeout = (fn) => fn();
%FUNCTION%
exportBleTaskLog({key:'k',id:'2RH7S5',state:'failed',log:'错误：连接超时',authKey:'secret',record:null});
const result = JSON.parse(await blob.text());
assert.equal(result.kind, 'ble-performance-diagnostic');
assert.equal(result.state, 'failed');
assert.equal(result.log, '错误：连接超时');
assert.equal('authKey' in result, false);
assert.equal(link.download, 'BLE诊断日志_2RH7S5.json');
assert.ok(clicked && removed && revoked);
exportBleTaskLog({id:'done',state:'completed',record:{status:'completed',summary:{manufacturerId:21,queryFailed:0},evaluation:{passed:true},config:{authKey:'secret'}}});
const completed = JSON.parse(await blob.text());
assert.equal(completed.result.summary.manufacturerId, 21);
assert.equal(completed.result.evaluation.passed, true);
assert.equal(JSON.stringify(completed).includes('secret'), false);
'''.replace("%MODULE%", json.dumps(module)).replace("%FUNCTION%", "function exportBleTaskLog(task)" + function)
    subprocess.run([shutil.which("node"), "--input-type=module", "-e", script], check=True, capture_output=True, text=True)
    assert 'logButton.textContent = "导出日志"' in source


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is required")
def test_ble_task_poll_displays_backend_failure_without_error_event():
    source = (ROOT / "web/performance.mjs").read_text(encoding="utf-8")
    function = source.split("async function pollBleTask(key)", 1)[1].split("function saveBleTasks", 1)[0]
    script = r'''
import assert from 'node:assert/strict';
const task = {id:'test', mode:'single', panel:{}, active:true, log:'[样本 1] 总时长 2972 ms'};
const bleTasks = new Map([['test', task]]);
const postJson = async () => ({state:'failed', error:'ESP32 未确认连接发射功率', events:[], transmitted:[], record:{error:'ESP32 未确认连接发射功率'}});
const saveBleTasks = () => {}, renderBleTasks = () => {}, setBleRunning = () => {};
const stateLabel = (state) => state, control = {state:{}}, bleControls = () => control;
const bleEventLines = () => [], formatBleLine = () => '';
const appendBoundedText = (text, lines) => [text, ...lines].join('\n');
let output;
const bleOutput = {}, updateOutput = (_, text) => {output = text;};
%FUNCTION%
await pollBleTask('test');
assert.equal(task.state, 'failed');
assert.ok(output.includes('错误：ESP32 未确认连接发射功率'));
assert.ok(output.includes('[样本 1]'));
assert.equal(task.record.error, 'ESP32 未确认连接发射功率');
'''.replace("%FUNCTION%", "async function pollBleTask(key)" + function)
    subprocess.run([shutil.which("node"), "--input-type=module", "-e", script], check=True, capture_output=True, text=True)


def test_performance_header_keeps_all_ble_actions_on_one_row():
    script = (ROOT / "web/performance.mjs").read_text(encoding="utf-8")
    styles = (ROOT / "web/styles.css").read_text(encoding="utf-8")
    assert "[data-ble-concurrency-state]" in script.split("function moveStatesToActions", 1)[1].split("function initBleMultiDevicePlacement", 1)[0]
    desktop_rule = styles.split("#blePerformanceWorkspace .performance-panel-head .performance-actions {", 1)[1].split("}", 1)[0]
    assert "flex-wrap: nowrap" in desktop_rule
    assert "padding-inline-end: 0" in desktop_rule


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is required")
def test_ble_live_output_is_bounded_and_filters_success_noise():
    module = (ROOT / "web/performance-log.mjs").as_uri()
    script = r"""
import assert from 'node:assert/strict';
const {appendBoundedText, bindOutputAutoScroll, bleConcurrencyEventLines, bleEventLines, MAX_OUTPUT_LINES, uniqueSerialPorts, updateOutput} = await import(%MODULE%);
let frame, onScroll, onSelectionChange;
globalThis.requestAnimationFrame = (callback) => { frame = callback; };
const selectedNode = {}, selection = {isCollapsed: true, anchorNode: null, focusNode: null};
const documentMock = {getSelection: () => selection,
  addEventListener: (type, callback) => { if (type === 'selectionchange') onSelectionChange = callback; }};
const log = {textContent: '', scrollTop: 900, scrollHeight: 1200, clientHeight: 300,
  ownerDocument: documentMock, contains: (node) => node === selectedNode,
  addEventListener: (type, callback) => { if (type === 'scroll') onScroll = callback; }};
bindOutputAutoScroll(log);
updateOutput(log, 'latest');
assert.equal(log.scrollTop, 1200);
log.scrollHeight = 1500;
frame();
assert.equal(log.scrollTop, 1500);
assert.equal(log.textContent, 'latest');
log.scrollTop = 800;
onScroll();
log.scrollHeight = 1800;
updateOutput(log, 'new while reading');
assert.equal(log.scrollTop, 800);
log.scrollTop = 1500;
onScroll();
updateOutput(log, 'following again');
assert.equal(log.scrollTop, 1800);
selection.isCollapsed = false; selection.anchorNode = selectedNode; selection.focusNode = selectedNode;
updateOutput(log, 'deferred while selecting');
assert.equal(log.textContent, 'following again');
selection.isCollapsed = true; selection.anchorNode = null; selection.focusNode = null;
onSelectionChange();
assert.equal(log.textContent, 'deferred while selecting');
assert.ok(bleEventLines({type:'error',message:'连接失败',code:2})[0].includes('连接失败（code=2）'));
assert.ok(bleEventLines({type:'query-result',operation:'whitelist-add',sequence:3,success:false,errorCode:14})[0].includes('code=14'));
assert.deepEqual(uniqueSerialPorts([{device:'COM3',serialNumber:'first'},{device:'com3',serialNumber:'duplicate'},{device:'COM6'}]).map((port) => port.serialNumber || port.device), ['first','COM6']);

let lines = [];
for (let i = 0; i < 10000; i += 1) {
  lines.push(...bleEventLines({type:'query-result', sequence:i, operation:'all-config', success:true, rttMs:100}));
  lines.push(...bleEventLines({type:'actuator-result', sequence:i, action:'unlock', success:true, rttMs:80}));
}
assert.equal(lines.length, 108);
assert.deepEqual(bleEventLines({type:'rssi', value:-70}), []);
assert.ok(bleEventLines({type:'query-result', sequence:3, operation:'all-config', success:false, error:'timeout'})[0].includes('timeout'));
assert.ok(bleEventLines({type:'query-result',sequence:1,operation:'all-config',success:true,rttMs:123.4})[0].includes('all-config'));
assert.ok(bleEventLines({type:'query-result',sequence:100,success:true,rttMs:10})[0].includes('#100'));
assert.deepEqual(bleEventLines({type:'query-result',sequence:99,success:true,rttMs:10}), []);
assert.ok(bleEventLines({type:'sample',sample:1,manufacturerId:3,metrics:{totalMs:400,scanMs:123}})[0].includes('扫描 123 ms，型号 0x0003'));
assert.ok(bleEventLines({type:'progress', stage:'scan', message:'开始扫描目标锁'})[0].includes('开始扫描目标锁'));
assert.ok(bleEventLines({type:'result', status:'completed', summary:{querySucceeded:99, queryFailed:1, averageRttMs:123.4}})[0].includes('成功 99'));
assert.deepEqual(bleConcurrencyEventLines({type:'client-receive',port:'COM3',event:{type:'rssi',value:-66}}), []);
assert.deepEqual(bleConcurrencyEventLines({type:'client-receive',port:'COM3',event:{type:'progress',stage:'stability',message:'长连接稳定性测试运行中'}}), []);
assert.ok(bleConcurrencyEventLines({type:'client-ready',port:'COM3'})[0].includes('ESP32 已就绪'));
assert.ok(bleConcurrencyEventLines({type:'client-ready',port:'COM3',firmwareVersion:'ESP32_BLE_1.1.12'})[0].includes('1.1.12'));
assert.ok(bleConcurrencyEventLines({type:'client-ready',port:'COM3',firmwareVersion:'ESP32_BLE_1.1.10',businessWorkloadSupported:false})[0].includes('不支持并发业务流量'));
assert.ok(bleConcurrencyEventLines({type:'client-data-ready',port:'COM3'})[0].includes('等待其他客户端'));
assert.ok(bleConcurrencyEventLines({type:'client-data-start',port:'COM3'})[0].includes('统一开始数据测试'));
assert.deepEqual(bleConcurrencyEventLines({type:'client-receive',port:'COM3',event:{type:'progress',stage:'data-ready'}}), []);
assert.ok(bleConcurrencyEventLines({type:'concurrency-abort',port:'COM3',error:'认证失败'})[0].includes('整轮等待超时'));
assert.ok(bleConcurrencyEventLines({type:'concurrency-retry',attempt:2})[0].includes('第 2 轮同步重试'));
assert.ok(bleConcurrencyEventLines({type:'client-serial-retry',port:'COM5',attempt:2,error:'端口占用'})[0].includes('串口打开失败'));
assert.ok(bleConcurrencyEventLines({type:'client-ready-retry',port:'COM5',attempt:2})[0].includes('保持串口连接'));
assert.ok(bleConcurrencyEventLines({type:'client-close-timeout',port:'COM5'})[0].includes('驱动关闭超时'));
assert.ok(bleConcurrencyEventLines({type:'client-serial-text',port:'COM7',text:'bad-json'})[0].includes('不计为锁指令失败'));
assert.ok(bleConcurrencyEventLines({type:'client-connect-delay',port:'COM22',delaySeconds:1})[0].includes('保持并行扫描'));
assert.ok(bleConcurrencyEventLines({type:'client-send',port:'COM3',command:{durationSeconds:300,requestedDurationSeconds:300,queryIntervalMs:1000}})[0].includes('数据持续 300 秒'));
const failedClient = bleConcurrencyEventLines({type:'client-receive',port:'COM5',event:{type:'error',message:'初始连接失败',code:2}})[0];
assert.equal(failedClient, '[COM5] [失败] 初始连接失败（code=2）');
assert.ok(bleConcurrencyEventLines({type:'client-receive',port:'COM5',event:{type:'initial-connect-retry',attempt:2,delayMs:500}})[0].includes('第 2 次尝试'));
const completed = bleConcurrencyEventLines({type:'concurrency-stage',status:'completed',clientsSucceeded:2,clientsFailed:0,querySucceeded:118,queryFailed:0,lossPercent:0})[0];
assert.ok(completed.includes('客户端成功 2'));
assert.ok(!completed.includes('clients'));
const failed = bleConcurrencyEventLines({type:'concurrency-stage',status:'failed',clientsSucceeded:0,clientsFailed:1,clientsStopped:2,querySucceeded:0,queryFailed:0,lossPercent:100})[0];
assert.ok(failed.includes('失败 1，自动停止 2'));

let text = '等待开始测试';
for (let i = 0; i < 1000; i += 1) text = appendBoundedText(text, [`line-${i}`]);
const output = text.split('\n');
assert.equal(output.length, MAX_OUTPUT_LINES);
assert.match(output[0], /^\[\d{2}:\d{2}:\d{2}\.\d{3}\] line-600$/);
assert.match(output.at(-1), /^\[\d{2}:\d{2}:\d{2}\.\d{3}\] line-999$/);
assert.ok(appendBoundedText('', ['x'.repeat(1000)]).length < 700);
""".replace("%MODULE%", json.dumps(module))
    result = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_ble_page_persists_parallel_sessions_for_refresh_recovery():
    source = (ROOT / "web/performance.mjs").read_text(encoding="utf-8")
    assert 'sessionStorage.setItem(scopedStorageKey("mqtt-protocol-automation.ble-tasks.v1")' in source
    assert "restoreBleTasks();" in source
    assert "projectBleTask" in source
    assert "pollBleTask(item.key);" in source
    assert 'task.mode === "concurrency"' in source
    assert 'saved[select.id]' in source


def test_performance_export_status_is_outside_every_panel_toolbar():
    source = (ROOT / "web/performance.mjs").read_text(encoding="utf-8")
    styles = (ROOT / "web/styles.css").read_text(encoding="utf-8")
    index = (ROOT / "web/index.html").read_text(encoding="utf-8")
    assert index.count("data-performance-page") == 13
    assert 'header.after(message)' in source
    assert 'message.classList.add("performance-panel-message")' in source
    assert '.performance-panel-message {' in styles


def test_ble_concurrency_page_shows_single_run_countdown_and_uses_one_second_polling():
    source = (ROOT / "web/performance.mjs").read_text(encoding="utf-8")
    assert "并发连接准备中" in source and "并发数据测试" in source
    assert "payload.progress.stageIndex" not in source
    assert "payload.progress.remainingSeconds" in source
    assert "payload.progress.activeClients" in source
    assert "payload.progress.failedClients" in source
    assert "正在运行" in source and "已失败" in source
    assert "setTimeout(pollBleConcurrency, 1000, key)" in source
    assert "状态同步中断，正在自动重试" in source
    assert "ESP32 残留任务已停止" in source


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is required")
def test_ble_parallel_task_state_module():
    result = subprocess.run(
        ["node", str(ROOT / "web/ble-parallel-state.test.mjs")],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is required")
def test_delete_terminal_tasks_preserves_running_tasks_and_saved_reports():
    script = r'''
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { isBleTerminal, selectBleTask } from './web/ble-parallel-state.mjs';
const source = fs.readFileSync('./web/performance.mjs', 'utf8');
const body = source.slice(source.indexOf('function deleteBleTask('), source.indexOf('function renderBleTasks('));
const state = { textContent: '' }, panel = { querySelector: () => state };
const running = { key: 'run', panel, mode: 'concurrency', state: 'running', log: 'live' };
const record = { id: 'saved-report' };
const done = { key: 'done', panel, mode: 'concurrency', state: 'completed', active: true, record };
const bleTasks = new Map([['run', running], ['done', done]]), bleOutput = {}, session = {};
let saved = [], renders = 0;
const remove = new Function('isBleTerminal', 'selectBleTask', 'bleTasks', 'bleOutput',
  'bleConcurrencySession', 'setBleConcurrencyRunning', 'setBleRunning', 'bleControls',
  'saveBleTasks', 'renderBleTasks', 'updateOutput', body + ';return deleteBleTask;')(
  isBleTerminal, selectBleTask, bleTasks, bleOutput, session, () => {}, () => {},
  () => ({state}), () => { saved = [...bleTasks.keys()]; }, () => { renders++; }, (output, text) => { output.textContent = text; });
remove(running);
assert.equal(bleTasks.size, 2);
remove(done);
assert.deepEqual(saved, ['run']);
assert.equal(bleOutput.textContent, 'live');
assert.equal(running.active, true);
assert.equal(done.record, record);
assert.equal(session.key, 'run');
running.state = 'stopped'; running.mode = 'single';
remove(running);
assert.deepEqual(saved, []);
assert.equal(bleOutput.textContent, '等待开始测试');
assert.equal(state.textContent, '未运行');
assert.equal(renders, 2);
'''
    result = subprocess.run(["node", "--input-type=module", "-e", script], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr

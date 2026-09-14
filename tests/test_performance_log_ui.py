import json
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).parents[1]


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is required")
def test_ble_live_output_is_bounded_and_filters_success_noise():
    module = (ROOT / "web/performance-log.mjs").as_uri()
    script = r"""
import assert from 'node:assert/strict';
const {appendBoundedText, bleEventLines, MAX_OUTPUT_LINES, updateOutput} = await import(%MODULE%);
let frame;
globalThis.requestAnimationFrame = (callback) => { frame = callback; };
const log = {textContent: '', scrollTop: 0, scrollHeight: 1200};
updateOutput(log, 'latest');
assert.equal(log.scrollTop, 1200);
log.scrollHeight = 1500;
frame();
assert.equal(log.scrollTop, 1500);
assert.equal(log.textContent, 'latest');
assert.ok(bleEventLines({type:'error',message:'连接失败',code:2})[0].includes('连接失败（code=2）'));

let lines = [];
for (let i = 0; i < 10000; i += 1) {
  lines.push(...bleEventLines({type:'query-result', sequence:i, operation:'all-config', success:true, rttMs:100}));
  lines.push(...bleEventLines({type:'actuator-result', sequence:i, action:'unlock', success:true, rttMs:80}));
}
assert.deepEqual(lines, []);
assert.deepEqual(bleEventLines({type:'rssi', value:-70}), []);
assert.ok(bleEventLines({type:'query-result', sequence:3, operation:'all-config', success:false, error:'timeout'})[0].includes('timeout'));
assert.ok(bleEventLines({type:'progress', stage:'scan', message:'开始扫描目标锁'})[0].includes('开始扫描目标锁'));
assert.ok(bleEventLines({type:'result', status:'completed', summary:{querySucceeded:99, queryFailed:1, averageRttMs:123.4}})[0].includes('成功 99'));

let text = '等待开始测试';
for (let i = 0; i < 1000; i += 1) text = appendBoundedText(text, [`line-${i}`]);
const output = text.split('\n');
assert.equal(output.length, MAX_OUTPUT_LINES);
assert.equal(output[0], 'line-600');
assert.equal(output.at(-1), 'line-999');
assert.ok(appendBoundedText('', ['x'.repeat(1000)]).length < 700);
""".replace("%MODULE%", json.dumps(module))
    result = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_ble_page_persists_parallel_sessions_for_refresh_recovery():
    source = (ROOT / "web/performance.mjs").read_text(encoding="utf-8")
    assert 'sessionStorage.setItem("mqtt-protocol-automation.ble-tasks.v1"' in source
    assert "restoreBleTasks();" in source
    assert "projectBleTask" in source
    assert "pollBleTask(item.key);" in source
    assert 'task.mode === "concurrency"' in source
    assert 'saved[select.id]' in source


def test_ble_concurrency_page_shows_single_run_countdown_and_uses_one_second_polling():
    source = (ROOT / "web/performance.mjs").read_text(encoding="utf-8")
    assert "并发执行" in source
    assert "payload.progress.stageIndex" not in source
    assert "payload.progress.remainingSeconds" in source
    assert "setTimeout(pollBleConcurrency, 1000, key)" in source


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

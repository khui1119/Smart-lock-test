from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from automation.embedded_mqtt_broker import EmbeddedBrokerConfig, EmbeddedBrokerManager, correlate_trace
from automation import performance_reporting


def _message(event: str, client: str, utc_us: int, payload: str) -> dict:
    return {
        "event": event,
        "clientId": client,
        "utcUs": utc_us,
        "topic": "smart/lock/topic",
        "payload": payload,
        "payloadBytes": len(payload),
        "truncated": False,
    }


def test_native_trace_correlates_t1_to_t4_and_accepts_truncated_serial():
    request = '{"cmd":"getConfig","uuid":"lock-1","serialNo":"abcdef123456"}'
    reply = '{"cmd":"getConfig","uuid":"lock-1","serialNo":"abcdef12","code":"000000"}'
    trace = correlate_trace([
        _message("message_in", "load-client", 1_000_000, request),
        _message("message_out", "lock-client", 1_000_300, request),
        _message("message_in", "lock-client", 1_050_300, reply),
        _message("message_out", "load-client", 1_050_600, reply),
    ], ["abcdef123456"], {"abcdef123456": 999_800})
    assert trace["available"] is True
    assert trace["completeLinks"] == 1
    assert trace["missingStages"] == 0
    assert trace["links"][0] | {
        "brokerDownstreamMs": 0.3,
        "lockAndNetworkMs": 50.0,
        "brokerUpstreamMs": 0.3,
        "brokerObservedRttMs": 50.6,
        "platformToBrokerMs": 0.2,
        "endToEndMs": 50.8,
        "complete": True,
    } == trace["links"][0]


def test_live_trace_correlates_truncated_reply_without_requested_serial_filter():
    request = '{"cmd":"getConfig","uuid":"lock-1","serialNo":"abcdef123456"}'
    reply = '{"cmd":"getConfig","uuid":"lock-1","serialNo":"abcdef12","code":"000000"}'
    trace = correlate_trace([
        _message("message_in", "load-client", 1_000_000, request),
        _message("message_out", "lock-client", 1_000_300, request),
        _message("message_in", "lock-client", 1_050_300, reply),
        _message("message_out", "load-client", 1_050_600, reply),
    ])

    assert trace["completeLinks"] == 1
    assert trace["links"][0]["serialNo"] == "abcdef123456"
    assert trace["links"][0]["lockAndNetworkMs"] == 50.0
    assert trace["links"][0]["brokerUpstreamMs"] == 0.3


def test_embedded_broker_config_rejects_partial_credentials():
    try:
        EmbeddedBrokerConfig.from_body({"port": 1883, "username": "tester"})
    except ValueError as exc:
        assert "同时填写" in str(exc)
    else:
        raise AssertionError("partial credentials must be rejected")


def test_manager_detects_another_broker_intercepting_loopback(monkeypatch, tmp_path: Path):
    manager = EmbeddedBrokerManager(tmp_path, tmp_path / "work")
    manager.config = EmbeddedBrokerConfig(port=1883)
    manager.process = SimpleNamespace(pid=222, poll=lambda: None)
    netstat = "\n".join([
        "TCP  127.0.0.1:1883  0.0.0.0:0  LISTENING  111",
        "TCP  0.0.0.0:1883    0.0.0.0:0  LISTENING  222",
    ])
    monkeypatch.setattr(
        "automation.embedded_mqtt_broker.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(stdout=netstat),
    )

    assert manager.loopback_conflict_pids() == [111]


def test_manager_generates_anonymous_config_with_native_plugin(tmp_path: Path):
    runtime = tmp_path / "mosquitto"
    (runtime / "plugins").mkdir(parents=True)
    (runtime / "mosquitto.exe").write_bytes(b"")
    (runtime / "plugins" / "smartlock_trace.dll").write_bytes(b"")
    manager = EmbeddedBrokerManager(runtime, tmp_path / "work")
    path = manager._write_config(EmbeddedBrokerConfig(port=18884))
    text = path.read_text(encoding="utf-8")
    assert "listener 18884 0.0.0.0" in text
    assert "allow_anonymous true" in text
    assert "smartlock_trace.dll" in text
    assert "plugin_opt_trace_file" in text


def test_manager_reattaches_running_bundled_broker_after_platform_restart(monkeypatch, tmp_path: Path):
    runtime = tmp_path / "mosquitto"
    runtime.mkdir()
    (runtime / "mosquitto.exe").write_bytes(b"")
    work = tmp_path / "work"
    work.mkdir()
    (work / "mosquitto.generated.conf").write_text(
        "listener 1883 0.0.0.0\nallow_anonymous true\n",
        encoding="utf-8",
    )
    trace = work / "trace.jsonl"
    trace.write_text('{"event":"connect","clientId":"lock-1","utcUs":100}\n', encoding="utf-8")
    manager = EmbeddedBrokerManager(runtime, work)
    alive = {"value": True}
    taskkill_calls: list[list[str]] = []

    monkeypatch.setattr(manager, "_listener_pids", lambda port: [4321] if alive["value"] else [])
    monkeypatch.setattr(manager, "_is_owned_process", lambda pid: pid == 4321)
    monkeypatch.setattr(manager, "_version", lambda: "mosquitto version test")
    monkeypatch.setattr(manager, "lan_addresses", lambda: ["192.168.1.20"])
    monkeypatch.setattr(manager, "loopback_conflict_pids", lambda: [])

    def run(command, **kwargs):
        taskkill_calls.append(command)
        alive["value"] = False
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("automation.embedded_mqtt_broker.subprocess.run", run)

    status = manager.status()
    assert status["running"] is True
    assert status["pid"] == 4321
    assert manager.start({"port": 1883})["running"] is True
    assert trace.exists()
    assert manager.state_path.is_file()

    stopped = manager.stop()
    assert stopped["running"] is False
    assert stopped["onlineClients"] == 0
    assert stopped["clients"][0]["online"] is False
    assert taskkill_calls == [["taskkill", "/PID", "4321", "/T", "/F"]]
    assert not manager.state_path.exists()


def test_clear_trace_preserves_connected_client_state(tmp_path: Path):
    manager = EmbeddedBrokerManager(tmp_path, tmp_path / "work")
    manager.events.append({"id": 1, "event": "message_in"})
    manager.clients["lock-client"] = {"clientId": "lock-client", "online": True}

    assert manager.clear_trace() == {"ok": True}
    assert list(manager.events) == []
    assert manager.clients["lock-client"]["online"] is True


def test_device_reconnect_supersedes_old_random_client_id(monkeypatch, tmp_path: Path):
    manager = EmbeddedBrokerManager(tmp_path, tmp_path / "work")
    manager.work_root.mkdir(parents=True)
    manager.trace_path.write_text("\n".join([
        '{"event":"connect","clientId":"EA8BD8_old001","utcUs":100}',
        '{"event":"connect","clientId":"EA8BD8_new002","utcUs":200}',
        '{"event":"disconnect","clientId":"EA8BD8_old001","utcUs":300,"reason":7}',
    ]) + "\n", encoding="utf-8")
    monkeypatch.setattr(manager, "lan_addresses", lambda: [])
    monkeypatch.setattr(manager, "loopback_conflict_pids", lambda: [])

    monkeypatch.setattr(manager, "_managed_pid", lambda: 1234)
    status = manager.status()

    assert manager.clients["EA8BD8_old001"]["online"] is False
    assert manager.clients["EA8BD8_new002"]["online"] is True
    assert [item["clientId"] for item in status["clients"]] == ["EA8BD8_new002"]
    assert status["onlineClients"] == 1


def test_live_event_poll_limits_trace_correlation_window(monkeypatch, tmp_path: Path):
    manager = EmbeddedBrokerManager(tmp_path, tmp_path / "work")
    for event_id in range(1, 2_001):
        manager.events.append({"id": event_id, "event": "message_in", "serialNo": f"{event_id:010x}", "messageType": "request"})
    seen = []
    monkeypatch.setattr(
        "automation.embedded_mqtt_broker.correlate_trace",
        lambda events: seen.extend(events) or {"available": False, "links": []},
    )

    manager.events_after(cursor=2_000)

    assert len(seen) == 1_200
    assert seen[0]["id"] == 801


def test_broker_api_routes_ui_module_and_portable_build_are_wired():
    root = Path(__file__).resolve().parents[1]
    runner = (root / "mqtt_visual_runner.py").read_text(encoding="utf-8")
    index = (root / "web" / "index.html").read_text(encoding="utf-8")
    module = (root / "web" / "embedded-broker.mjs").read_text(encoding="utf-8")
    shared_parameters = (root / "web" / "shared-connection-parameters.mjs").read_text(encoding="utf-8")
    styles = (root / "web" / "styles.css").read_text(encoding="utf-8")
    build = (root / "scripts" / "build_portable_exe.ps1").read_text(encoding="utf-8")
    for route in ("/api/embedded-broker/start", "/api/embedded-broker/stop", "/api/embedded-broker/status", "/api/embedded-broker/events", "/api/embedded-broker/trace/clear"):
        assert route in runner
    assert 'data-workspace="embedded-broker"' in index
    assert 'id="embeddedBrokerWorkspace"' in index
    assert 'src="/embedded-broker.mjs"' in index
    assert index.count("data-clear-broker-trace") == 2
    assert 'querySelectorAll("[data-clear-broker-trace]")' in module
    assert "applyAll" in module
    for field_id in (
        "host", "bleMqttHost", "consistencyBroker", "wifiBlockingBroker",
        "wifiMqttBroker", "wifiStabilityBroker",
    ):
        assert field_id in shared_parameters
    assert "applyMqttBrokerConnection" in module
    assert "MQTT_CONNECTION_GROUPS" in shared_parameters
    assert "APPLIED_BROKER_STORAGE_KEY" in module
    assert "restoreAppliedBrokerFields(payload)" in module
    assert "(window.SMARTLOCK_STORAGE || window.localStorage).setItem(APPLIED_BROKER_STORAGE_KEY" in module
    assert "loopbackConflict" in module
    assert 'payload.running ? "Broker 已启动" : "Broker 已停止"' in module
    assert 'id="wifiBlockingPingCount"' in index and 'value="60" readonly' in index
    assert "await refreshStatus({ announce: true })" in module
    assert "payload.running" in module and "可一键应用到全部 MQTT 页面" in module
    assert "目标 IP 属于 Ping/iperf 测试对象，不会修改" in module
    assert "统一连接地址" in index
    assert '监听范围<input value="本机全部 IPv4 地址" disabled />' in index
    assert '监听地址<input value="0.0.0.0"' not in index
    assert "align-items: start" in styles
    assert ".embedded-broker-status-list dd" in styles
    assert "#embeddedBrokerMessage" in styles
    assert "@media (max-width: 1400px)" in styles
    assert "runtime\\mosquitto;runtime\\mosquitto" in build


def test_mqtt_concurrency_report_contains_broker_stage_breakdown():
    trace = {
        "available": True, "requests": 1, "completeLinks": 1, "missingStages": 0,
        "brokerDownstream": {"count": 1, "averageMs": 0.2, "p95Ms": 0.2, "maxMs": 0.2},
        "lockAndNetwork": {"count": 1, "averageMs": 25.0, "p95Ms": 25.0, "maxMs": 25.0},
        "brokerUpstream": {"count": 1, "averageMs": 0.3, "p95Ms": 0.3, "maxMs": 0.3},
        "brokerObservedRtt": {"count": 1, "averageMs": 25.5, "p95Ms": 25.5, "maxMs": 25.5},
        "platformToBroker": {"count": 1, "averageMs": 0.1, "p95Ms": 0.1, "maxMs": 0.1},
        "endToEnd": {"count": 1, "averageMs": 25.6, "p95Ms": 25.6, "maxMs": 25.6},
    }
    record = {
        "kind": "wifi-performance", "testType": "mqtt-concurrency", "config": {}, "evaluation": {"message": "通过"},
        "summary": {"mqtt": {"brokerTrace": trace, "stages": [{"concurrency": 1, "roundsCompleted": 1, "totalRequests": 1, "succeeded": 1, "timedOut": 0, "tps": 1, "averageRttMs": 25.5, "p95RttMs": 25.5, "maxRttMs": 25.5, "lossPercent": 0, "brokerTrace": trace}]}},
    }
    markdown = performance_reporting._markdown({"generatedAt": "now", "record": record})
    html = performance_reporting._html({"generatedAt": "now", "record": record})
    for value in ("平台→Broker T1-T0", "Broker 下行转发 T2-T1", "Broker→锁→锁端处理→Broker T3-T2", "Broker 上行转发 T4-T3", "全链路 T4-T0"):
        assert value in markdown
        assert value in html
    assert "阶梯结果对比" in markdown
    assert "阶梯链路耗时" in markdown
    assert "Broker 下行转发 T2-T1（ms）" in markdown


def test_stopped_broker_invalidates_historical_connections(monkeypatch, tmp_path):
    manager = EmbeddedBrokerManager(tmp_path, tmp_path / "work")
    manager.work_root.mkdir(parents=True)
    manager.trace_path.write_text('{"event":"connect","clientId":"lock-1","utcUs":100}\n', encoding="utf-8")
    monkeypatch.setattr(manager, "_managed_pid", lambda: None)
    monkeypatch.setattr(manager, "_version", lambda: "test")
    monkeypatch.setattr(manager, "lan_addresses", lambda: [])
    monkeypatch.setattr(manager, "loopback_conflict_pids", lambda: [])
    status = manager.status()
    assert status["onlineClients"] == 0
    assert status["clients"][0]["online"] is False
    assert status["clients"][0]["disconnectReason"] == "Broker 已停止"
    assert list(manager.events)[0]["event"] == "connect"
    assert manager.status()["onlineClients"] == 0
    monkeypatch.setattr(manager, "_managed_pid", lambda: 1234)
    with manager.trace_path.open("a", encoding="utf-8") as file:
        file.write('{"event":"connect","clientId":"lock-1","utcUs":200}\n')
    assert manager.status()["onlineClients"] == 1
    monkeypatch.setattr(manager, "_managed_pid", lambda: None)
    assert manager.status()["onlineClients"] == 0


def test_client_table_never_shows_online_when_broker_is_stopped():
    import shutil
    import subprocess
    import pytest
    if not shutil.which("node"):
        pytest.skip("Node.js is required")
    source = (Path(__file__).parents[1] / "web/embedded-broker.mjs").read_text(encoding="utf-8")
    render = source[source.index("function renderClients("):source.index("function renderEvents(")]
    script = """
const assert = require('node:assert/strict');
const state = {running:false};
const body = {rows:[], replaceChildren(){this.rows=[]}, insertRow(){
 const row={cells:[],classList:{toggle(name,on){row.online=on}},insertCell(){const c={};this.cells.push(c);return c}};
 this.rows.push(row);return row;
}};
const byId = () => body;
""" + render + """
const client={clientId:'lock-1',online:true,lastEvent:'connect'};
renderClients([client]);
assert.equal(body.rows[0].cells[1].textContent,'离线');
assert.equal(body.rows[0].cells[2].textContent,'Broker 已停止');
assert.equal(body.rows[0].online,false);
state.running=true;
renderClients([client]);
assert.equal(body.rows[0].cells[1].textContent,'在线');
assert.equal(body.rows[0].online,true);
"""
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

import pytest

import mqtt_protocol as protocol
from automation import ble_concurrency_runtime
from automation import ble_multi_device_runtime
from automation import ble_performance_runtime
from automation import ble_serial_resources


@pytest.fixture(autouse=True)
def _clean_parallel_state():
    ble_serial_resources.clear()
    ble_performance_runtime._BLE_CONNECTIONS.clear()
    ble_performance_runtime._BLE_PERFORMANCE_SESSIONS.clear()
    ble_multi_device_runtime.SESSIONS.clear()
    ble_concurrency_runtime.SESSIONS.clear()
    yield
    ble_serial_resources.clear()
    ble_performance_runtime._BLE_CONNECTIONS.clear()
    ble_performance_runtime._BLE_PERFORMANCE_SESSIONS.clear()
    ble_multi_device_runtime.SESSIONS.clear()
    ble_concurrency_runtime.SESSIONS.clear()


def test_resource_leases_allow_distinct_ports_and_targets_but_reject_conflicts():
    ble_serial_resources.reserve("stability", ["COM3"], ["LOCK-A"])
    ble_serial_resources.reserve("stress", ["com4"], ["lock-b"])

    with pytest.raises(RuntimeError, match="COM3 正由另一项测试占用"):
        ble_serial_resources.reserve("same-port", ["com3"], ["LOCK-C"])
    with pytest.raises(RuntimeError, match="目标锁 lock-a 正由另一项测试占用"):
        ble_serial_resources.reserve("same-lock", ["COM5"], ["lock-a"])

    assert set(ble_serial_resources.snapshot()) == {"stability", "stress"}


def test_group_reservation_is_atomic_when_one_resource_conflicts():
    ble_serial_resources.reserve("existing", ["COM4"], ["LOCK-B"])

    with pytest.raises(RuntimeError, match="COM4 正由另一项测试占用"):
        ble_serial_resources.reserve(
            "multi",
            ["COM3", "COM4"],
            ["LOCK-A", "LOCK-C"],
        )

    assert set(ble_serial_resources.snapshot()) == {"existing"}
    ble_serial_resources.reserve("after-failure", ["COM3"], ["LOCK-A"])


class _FakeConnection:
    def __init__(self, port: str):
        self.port = port
        self.is_open = True
        self.dtr = None
        self.rts = None
        self.lines: list[bytes] = []
        self.written: list[dict] = []

    def reset_input_buffer(self):
        return None

    def write(self, value: bytes):
        command = json.loads(value.decode("utf-8"))
        self.written.append(command)
        if command.get("command") == "led":
            self.lines.append(b'{"type":"led","color":"off","status":"ok"}\n')

    def flush(self):
        return None

    def readline(self):
        return self.lines.pop(0) if self.lines else b""

    def close(self):
        self.is_open = False


def test_connections_are_isolated_by_port_and_disconnect_is_targeted(monkeypatch):
    connections: dict[str, _FakeConnection] = {}

    class SerialModule:
        @staticmethod
        def Serial(**kwargs):
            connection = _FakeConnection(kwargs["port"])
            connections[kwargs["port"]] = connection
            return connection

    monkeypatch.setattr(
        ble_performance_runtime,
        "serial_modules",
        lambda: (SerialModule, None),
    )
    monkeypatch.setattr(
        ble_performance_runtime,
        "_wait_for_hello",
        lambda connection, _timeout: {
            "type": "hello",
            "port": connection.port,
            "capabilities": {"connectionTxPower": True},
        },
    )

    ble_performance_runtime.connect_ble_performance(
        {"port": "COM3", "baudrate": 115200}
    )
    ble_performance_runtime.connect_ble_performance(
        {"port": "COM4", "baudrate": 115200}
    )

    assert ble_performance_runtime.ble_performance_connection_status(
        {"port": "COM3"}
    )["connected"] is True
    assert ble_performance_runtime.ble_performance_connection_status(
        {"port": "COM4"}
    )["connected"] is True

    ble_performance_runtime.disconnect_ble_performance({"port": "COM3"})

    assert connections["COM3"].is_open is False
    assert connections["COM4"].is_open is True
    assert ble_performance_runtime.ble_performance_connection_status(
        {"port": "COM4"}
    )["connected"] is True


def test_active_port_lease_does_not_block_connecting_another_port(monkeypatch):
    class SerialModule:
        @staticmethod
        def Serial(**kwargs):
            return _FakeConnection(kwargs["port"])

    monkeypatch.setattr(
        ble_performance_runtime,
        "serial_modules",
        lambda: (SerialModule, None),
    )
    monkeypatch.setattr(
        ble_performance_runtime,
        "_wait_for_hello",
        lambda _connection, _timeout: {
            "type": "hello",
            "capabilities": {"connectionTxPower": True},
        },
    )
    ble_serial_resources.reserve("running", ["COM3"], ["LOCK-A"])

    ble_performance_runtime.connect_ble_performance(
        {"port": "COM4", "baudrate": 115200}
    )
    with pytest.raises(protocol.ProtocolError, match="COM3 正由另一项测试占用"):
        ble_performance_runtime.connect_ble_performance(
            {"port": "COM3", "baudrate": 115200}
        )


def test_terminal_session_releases_its_lease(monkeypatch):
    connection = _FakeConnection("COM3")
    original_write = connection.write

    def write(value: bytes):
        command = json.loads(value.decode("utf-8"))
        if command.get("command") == "run":
            connection.lines.append(
                json.dumps(
                    {
                        "id": command["id"],
                        "type": "result",
                        "status": "completed",
                        "summary": {
                            "querySent": 1,
                            "querySucceeded": 1,
                            "queryFailed": 0,
                            "maxRttMs": 10,
                        },
                    }
                ).encode("utf-8")
            )
            return
        original_write(value)

    connection.write = write  # type: ignore[method-assign]
    monkeypatch.setattr(
        ble_performance_runtime.BlePerformanceSession,
        "_quiesce_firmware",
        lambda _self: None,
    )
    session = ble_performance_runtime.BlePerformanceSession(
        "SESSION1",
        {"command": "run", "testType": "stress"},
        {
            "testType": "stress",
            "port": "COM3",
            "target": "LOCK-A",
            "durationSeconds": 1,
            "scanTimeoutMs": 1000,
            "stageTimeoutMs": 1000,
            "txPowerDbm": 9,
            "thresholds": {"maxFailureRate": 1, "maxQueryRttMs": 1000},
        },
        connection=connection,
        firmware_ready=True,
    )
    ble_serial_resources.reserve(session.session_id, ["COM3"], ["LOCK-A"])

    session.start()
    session.thread.join(timeout=2)

    assert session.state == "completed"
    assert session.session_id not in ble_serial_resources.snapshot()


def test_concurrency_board_finishes_immediately_when_firmware_reports_error(monkeypatch):
    connection = _FakeConnection("COM3")
    connection.lines.append(
        json.dumps(
            {"type": "error", "message": "连接失败"}
        ).encode("utf-8")
    )
    monkeypatch.setattr(
        ble_concurrency_runtime,
        "serial_modules",
        lambda: (SimpleNamespace(Serial=lambda **_kwargs: connection), None),
    )
    monkeypatch.setattr(
        ble_concurrency_runtime,
        "_wait_for_hello",
        lambda *_args: {"capabilities": {"connectionTxPower": True}},
    )
    config = ble_concurrency_runtime.build_config(
        {
            "ports": ["COM3"],
            "target": "LOCK-A",
            "authKey": "01234567890123456789012345678901",
            "stageDurationSeconds": 60,
        }
    )
    session = ble_concurrency_runtime.BleConcurrencySession("SESSION2", config)
    output = []

    session._run_board("COM3", 1, output)

    assert output[0]["status"] == "failed"
    assert output[0]["error"] == "连接失败"
    assert connection.written[0]["id"] == "SESSION2"


def test_concurrency_poll_reports_single_run_and_remaining_time():
    config = ble_concurrency_runtime.build_config(
        {
            "ports": ["COM3", "COM4"],
            "target": "LOCK-A",
            "authKey": "01234567890123456789012345678901",
        }
    )
    session = ble_concurrency_runtime.BleConcurrencySession("SESSION3", config)
    now = time.monotonic()
    session.state = "running"
    session.active_stage = 2
    session.active_stage_index = 1
    session.active_stage_started_at = now - 5
    session.active_stage_deadline = now + 15

    progress = session.payload(0)["progress"]

    assert progress["stageIndex"] == 1
    assert progress["stageCount"] == 1
    assert progress["concurrency"] == 2
    assert 14 <= progress["remainingSeconds"] <= 15


def test_concurrency_run_starts_all_selected_ports_in_one_stage(monkeypatch):
    config = ble_concurrency_runtime.build_config(
        {
            "ports": ["COM3", "COM4", "COM5"],
            "target": "LOCK-A",
            "authKey": "01234567890123456789012345678901",
        }
    )
    session = ble_concurrency_runtime.BleConcurrencySession("SESSION5", config)
    started = threading.Barrier(3, timeout=1)
    ports: list[str] = []

    def run_board(port, concurrency, output):
        ports.append(port)
        started.wait()
        output.append(
            {
                "port": port,
                "status": "completed",
                "querySucceeded": 1,
                "queryFailed": 0,
                "rssi": [],
            }
        )

    monkeypatch.setattr(session, "_run_board", run_board)

    session._run()

    assert session.state == "completed"
    assert set(ports) == {"COM3", "COM4", "COM5"}
    assert [stage["concurrency"] for stage in session.summary["stages"]] == [3]


@pytest.mark.parametrize(
    ("sessions", "stop"),
    [
        (ble_performance_runtime._BLE_PERFORMANCE_SESSIONS, ble_performance_runtime.stop_ble_performance),
        (ble_multi_device_runtime.SESSIONS, ble_multi_device_runtime.stop_ble_multi_device),
        (ble_concurrency_runtime.SESSIONS, ble_concurrency_runtime.stop_ble_concurrency),
    ],
)
def test_stop_keeps_resource_lease_until_worker_cleanup(sessions, stop):
    class Session:
        session_id = "SESSION4"
        stopped = False

        def stop(self):
            self.stopped = True

    session = Session()
    sessions[session.session_id] = session
    ble_serial_resources.reserve(session.session_id, ["COM3"], ["LOCK-A"])

    stop({"sessionId": session.session_id})

    assert session.stopped is True
    assert session.session_id in ble_serial_resources.snapshot()


@pytest.mark.parametrize("console_ready_at,expected", [(2.0, True), (99.0, False)])
def test_handshake_does_not_accept_startup_hello_before_uart_ready(monkeypatch, console_ready_at, expected):
    clock = [0.0]
    monkeypatch.setattr(ble_performance_runtime.time, "monotonic", lambda: clock[0])

    class BootingConnection:
        def __init__(self):
            self.lines = [b'{"type":"hello","source":"startup"}']
            self.probes = []

        def write(self, raw):
            assert json.loads(raw)["command"] == "hello"
            self.probes.append(clock[0])
            if clock[0] >= console_ready_at:
                self.lines.append(b'{"type":"hello","source":"console","capabilities":{"connectionTxPower":true}}')

        def flush(self): pass

        def reset_input_buffer(self): self.lines.clear()

        def readline(self):
            clock[0] += 0.1
            return self.lines.pop(0) if self.lines else b""

    connection = BootingConnection()
    hello = ble_performance_runtime._wait_for_hello(connection, 4)
    assert (hello is not None) is expected
    assert len(connection.probes) > 2
    if expected:
        assert hello["source"] == "console"
        assert clock[0] >= console_ready_at


@pytest.mark.parametrize("failed_port", [None, "COM5"])
def test_concurrency_waits_for_all_handshakes_before_any_run(monkeypatch, failed_port):
    ports = ["COM3", "COM4", "COM5"]
    ready, runs = set(), []
    all_handshaking = threading.Barrier(3, timeout=2)

    class Connection(_FakeConnection):
        def write(self, raw):
            command = json.loads(raw)
            if command["command"] == "run":
                assert ready == set(ports)
                runs.append(self.port)
                self.lines.append(json.dumps({"id": command["id"], "type": "tx-power", "scope": "connection", "requestedTxPowerDbm": 9, "actualTxPowerDbm": 9, "success": True}).encode())
                self.lines.append(json.dumps({"id": command["id"], "type": "result", "status": "completed", "summary": {"querySucceeded": 1}}).encode())

    def handshake(connection, timeout):
        all_handshaking.wait()
        if connection.port == failed_port:
            return None
        ready.add(connection.port)
        return {"capabilities": {"connectionTxPower": True}}

    monkeypatch.setattr(ble_concurrency_runtime, "_wait_for_hello", handshake)
    monkeypatch.setattr(ble_concurrency_runtime, "serial_modules", lambda: (SimpleNamespace(Serial=lambda **kw: Connection(kw["port"])), None))
    config = ble_concurrency_runtime.build_config({"ports": ports, "target": "LOCK-A", "authKey": "01234567890123456789012345678901"})
    session = ble_concurrency_runtime.BleConcurrencySession("READY1", config)
    session._run()
    assert set(runs) == (set() if failed_port else set(ports))
    assert session.summary["clientsSucceeded"] == (0 if failed_port else 3)
    assert not session.connections
    if failed_port:
        clients = session.summary["stages"][0]["clients"]
        assert all(client.get("error") for client in clients)
        assert any("未发送测试命令" in client["error"] for client in clients)


@pytest.mark.parametrize("mode,expected_runs,expected_status", [
    ("recover", 3, "completed"), ("exhaust", 3, "failed"),
    ("auth", 1, "failed"), ("missing-result", 1, "failed"),
])
def test_initial_connection_retry_is_bounded_and_keeps_failure_evidence(monkeypatch, mode, expected_runs, expected_status):
    clock = [0.0]
    monkeypatch.setattr(ble_concurrency_runtime.time, "monotonic", lambda: clock[0])

    class Connection(_FakeConnection):
        def write(self, raw):
            cmd = json.loads(raw)
            self.written.append(cmd)
            if cmd["command"] != "run": return
            n = len(self.written)
            if mode == "recover" and n == 2:
                events = [{"type": "error", "code": -3, "message": "busy"}]
            elif mode == "recover" and n == 3:
                events = [{"type": "tx-power", "scope": "connection", "success": True, "requestedTxPowerDbm": 9, "actualTxPowerDbm": 9},
                          {"type": "result", "status": "completed", "summary": {"querySucceeded": 3}}]
                # A late terminal result from the prior attempt must be ignored.
                self.lines.append(b'{"type":"result","id":"RETRY1","status":"failed"}')
            else:
                events = [{"type": "progress", "stage": "auth" if mode == "auth" else "connect"},
                          {"type": "error", "message": "稳定性测试初始连接失败", "code": 2}]
                if mode == "recover":
                    events.insert(1, {"type": "tx-power", "scope": "connection", "success": True,
                                      "requestedTxPowerDbm": 9, "actualTxPowerDbm": 9})
                if mode != "missing-result": events.append({"type": "result", "status": "failed", "summary": {"connectError": 2}})
            self.lines.extend(json.dumps({**event, "id": cmd["id"]}).encode() for event in events)

        def readline(self):
            clock[0] += .25
            return self.lines.pop(0) if self.lines else b""

    connection = Connection("COM3")
    monkeypatch.setattr(ble_concurrency_runtime, "serial_modules", lambda: (SimpleNamespace(Serial=lambda **kw: connection), None))
    monkeypatch.setattr(ble_concurrency_runtime, "_wait_for_hello", lambda *args: {"capabilities": {"connectionTxPower": True}})
    config = ble_concurrency_runtime.build_config({"ports": ["COM3"], "target": "LOCK-A", "authKey": "01234567890123456789012345678901"})
    session = ble_concurrency_runtime.BleConcurrencySession("RETRY1", config)
    results = []
    session._run_board("COM3", 1, results)
    assert len(connection.written) == expected_runs
    assert results[0]["status"] == expected_status
    assert len(results[0]["startupErrors"]) == (0 if mode == "auth" else 3 if mode == "exhaust" else 1)
    if mode == "recover":
        assert connection.written[0]["id"] != connection.written[1]["id"]
        assert connection.written[1]["id"] == connection.written[2]["id"]
        assert results[0]["querySucceeded"] == 3
        from automation.performance_reporting import evaluate_ble_result
        assert not evaluate_ble_result("ble-concurrency", {"clientsFailed": 0, "initialConnectionFailures": 1, "lossPercent": 0})["passed"]

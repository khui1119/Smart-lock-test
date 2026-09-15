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
def _clean_parallel_state(monkeypatch):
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
        if command.get("command") == "stop":
            self.lines.append(b'{"type":"ack","command":"stop"}\n')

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
    original_write = connection.write
    def write(raw):
        original_write(raw)
        if connection.written[-1]["command"] == "run":
            connection.lines.append(json.dumps({"type": "error", "message": "连接失败"}).encode("utf-8"))
    connection.write = write  # type: ignore[method-assign]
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
    session.test_started_at = now - 45
    session.test_deadline = now + 15

    progress = session.payload(0)["progress"]

    assert progress["stageIndex"] == 1
    assert progress["stageCount"] == 1
    assert progress["concurrency"] == 2
    assert 14 <= progress["remainingSeconds"] <= 15


def test_concurrency_countdown_covers_one_data_window(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(ble_concurrency_runtime.time, "monotonic", lambda: clock[0])
    config = ble_concurrency_runtime.build_config({"ports": ["COM3"], "target": "LOCK-A", "authKey": "01234567890123456789012345678901", "stageDurationSeconds": 300})
    session = ble_concurrency_runtime.BleConcurrencySession("BUDGET", config)
    session.active_stage = 1
    session.test_started_at = session.active_stage_started_at = 100
    session.test_deadline = 400
    session.active_stage_deadline = 475
    assert session.payload(0)["progress"]["remainingSeconds"] == 300
    clock[0] = 220
    assert session.payload(0)["progress"]["remainingSeconds"] == 180
    clock[0] = 401
    progress = session.payload(0)["progress"]
    assert progress["remainingSeconds"] == 0
    assert progress["finishing"] is True


def test_concurrency_progress_distinguishes_running_and_failed_clients():
    config = ble_concurrency_runtime.build_config({
        "ports": ["COM3", "COM6", "COM22"], "target": "LOCK-A",
        "authKey": "01234567890123456789012345678901", "stageDurationSeconds": 300,
    })
    session = ble_concurrency_runtime.BleConcurrencySession("VISIBLE", config)
    session.state = "running"
    session.active_stage = 3
    session.active_stage_started_at = time.monotonic()
    session.active_stage_deadline = time.monotonic() + 400
    session.test_started_at = time.monotonic()
    session.test_deadline = time.monotonic() + 300
    session.client_states = {"COM3": "failed", "COM6": "running", "COM22": "running"}

    progress = session.payload(0)["progress"]

    assert progress["activeClients"] == 2
    assert progress["failedClients"] == 1
    assert progress["finishedClients"] == 1


def test_one_connection_collects_healthy_peer_performance_without_group_retry(monkeypatch):
    monkeypatch.setattr(ble_concurrency_runtime, "CONNECTION_START_STAGGER_MS", 0)
    connections = {}

    class Connection(_FakeConnection):
        def write(self, raw):
            super().write(raw)
            command = self.written[-1]
            if command["command"] == "run":
                if self.port == "COM3":
                    events = [{"type": "progress", "stage": "scan"},
                              {"type": "error", "message": "稳定性测试初始连接失败", "code": 13},
                              {"type": "result", "status": "failed"}]
                else:
                    events = [
                        {"type": "tx-power", "scope": "connection", "success": True,
                         "requestedTxPowerDbm": 9, "actualTxPowerDbm": 9},
                        {"type": "sample", "metrics": {"totalMs": 120}},
                        {"type": "query-result", "operation": "heartbeat", "success": True, "rttMs": 18,
                         "elapsedMs": 1000, "requestBytes": 13, "responseBytes": 13},
                        {"type": "query-result", "operation": "all-config", "success": True, "rttMs": 25,
                         "elapsedMs": 1000, "requestBytes": 33, "responseBytes": 80},
                        {"type": "result", "status": "completed", "summary": {"querySucceeded": 1,
                         "queryFailed": 0, "dataDurationMs": 1000}},
                    ]
                self.lines.extend(json.dumps(event).encode() for event in events)

        def readline(self):
            time.sleep(.005)
            return super().readline()

    def open_serial(**kwargs):
        connection = Connection(kwargs["port"])
        connections[kwargs["port"]] = connection
        return connection

    monkeypatch.setattr(ble_concurrency_runtime, "GROUP_RETRY_SECONDS", 0)
    monkeypatch.setattr(ble_concurrency_runtime, "CLIENT_RUN_RETRY_SECONDS", 0)
    monkeypatch.setattr(ble_concurrency_runtime, "serial_modules", lambda: (SimpleNamespace(Serial=open_serial), None))
    monkeypatch.setattr(ble_concurrency_runtime, "_wait_for_hello", lambda *args: {
        "capabilities": {"connectionTxPower": True, "stabilityBusinessWorkload": True}
    })
    config = ble_concurrency_runtime.build_config({"ports": ["COM3", "COM5"], "target": "LOCK-A", "authKey": "01234567890123456789012345678901", "stageDurationSeconds": 300})
    session = ble_concurrency_runtime.BleConcurrencySession("TOTAL1", config)
    started = time.monotonic()
    session._run()
    assert time.monotonic() - started < 1
    assert len(session.summary["stages"][0]["rounds"]) == 1
    assert session.summary["clientsSucceeded"] == 1
    assert session.summary["clientsFailed"] == 1
    assert session.summary["clientsStopped"] == 0
    assert session.summary["querySucceeded"] == 1
    assert session.summary["businessSent"] == 1
    assert session.summary["businessSucceeded"] == 1
    assert session.summary["businessAverageRttMs"] == 25
    assert session.summary["averageRttMs"] == 18
    assert session.summary["maxConnectionTotalMs"] == 120
    assert session.summary["verifiedConcurrentClients"] == 1
    assert not session.stop_event.is_set()
    assert [command["command"] for command in connections["COM5"].written] == ["stop", "run"]
    healthy_run = next(item for item in connections["COM5"].written if item["command"] == "run")
    assert healthy_run["durationSeconds"] == 300
    assert healthy_run["businessTrafficEnabled"] is True
    assert healthy_run["businessMinIntervalMs"] == 1000
    assert healthy_run["businessMaxIntervalMs"] == 1000


def test_only_failed_client_retries_while_healthy_client_keeps_its_run(monkeypatch):
    connections = {}

    class Connection(_FakeConnection):
        def write(self, raw):
            super().write(raw)
            command = self.written[-1]
            if command["command"] != "run":
                return
            run_count = sum(item["command"] == "run" for item in self.written)
            if self.port == "COM3" and run_count == 1:
                events = [
                    {"type": "progress", "stage": "connect"},
                    {"type": "error", "message": "稳定性测试初始连接失败", "code": 13},
                    {"type": "result", "status": "failed", "summary": {"connectError": 13}},
                ]
            else:
                events = [
                    {"type": "tx-power", "scope": "connection", "success": True,
                     "requestedTxPowerDbm": 9, "actualTxPowerDbm": 9},
                    {"type": "sample", "metrics": {"totalMs": 120}},
                    {"type": "query-result", "operation": "heartbeat", "success": True,
                     "rttMs": 18, "elapsedMs": 1000},
                    {"type": "result", "status": "completed",
                     "summary": {"querySucceeded": 1, "queryFailed": 0, "dataDurationMs": 1000}},
                ]
            self.lines.extend(json.dumps(event).encode() for event in events)

        def readline(self):
            time.sleep(.002)
            return super().readline()

    def open_serial(**kwargs):
        connection = Connection(kwargs["port"])
        connections[kwargs["port"]] = connection
        return connection

    monkeypatch.setattr(ble_concurrency_runtime, "CLIENT_RUN_RETRY_SECONDS", 0)
    monkeypatch.setattr(ble_concurrency_runtime, "serial_modules", lambda: (SimpleNamespace(Serial=open_serial), None))
    monkeypatch.setattr(ble_concurrency_runtime, "_wait_for_hello", lambda *args: {
        "version": "ESP32_BLE_1.1.10", "capabilities": {"connectionTxPower": True}
    })
    config = ble_concurrency_runtime.build_config({
        "ports": ["COM3", "COM5"], "target": "LOCK-A",
        "authKey": "01234567890123456789012345678901", "stageDurationSeconds": 300,
    })
    session = ble_concurrency_runtime.BleConcurrencySession("RETRY1", config)

    session._run()

    assert session.summary["clientsSucceeded"] == 2
    assert session.summary["clientsFailed"] == 0
    assert session.summary["initialConnectionFailures"] == 1
    assert sum(item["command"] == "run" for item in connections["COM3"].written) == 2
    assert sum(item["command"] == "run" for item in connections["COM5"].written) == 1
    first_run = next(item for item in connections["COM3"].written if item["command"] == "run")
    assert first_run["businessTrafficEnabled"] is False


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


def test_missing_concurrency_session_stops_orphaned_firmware(monkeypatch):
    connections: dict[str, _FakeConnection] = {}

    class Connection(_FakeConnection):
        pass

    def open_serial(**kwargs):
        connection = Connection(kwargs["port"])
        connections[kwargs["port"]] = connection
        return connection

    monkeypatch.setattr(ble_concurrency_runtime, "serial_modules", lambda: (SimpleNamespace(Serial=open_serial), None))
    monkeypatch.setattr(ble_concurrency_runtime, "_wait_for_hello", lambda *args: {"type": "hello"})

    result = ble_concurrency_runtime.stop_ble_concurrency({
        "sessionId": "LOST1", "ports": ["COM3", "COM7"], "baudrate": 115200,
    })

    assert result["state"] == "stopped"
    assert result["orphanCleanup"] is True
    assert {port: connection.written[0]["command"] for port, connection in connections.items()} == {
        "COM3": "stop", "COM7": "stop",
    }
    assert not ble_serial_resources.snapshot()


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
                assert ready == set(ports) - {failed_port}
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
    assert set(runs) == (set(ports) - {failed_port} if failed_port else set(ports))
    assert session.summary["clientsSucceeded"] == (2 if failed_port else 3)
    assert not session.connections
    if failed_port:
        clients = session.summary["stages"][0]["clients"]
        assert sum(bool(client.get("error")) for client in clients) == 1
        assert any("未就绪" in client.get("error", "") for client in clients)


@pytest.mark.parametrize("mode", [
    "recover", "exhaust", "auth", "missing-result",
])
def test_initial_connection_failure_retries_only_when_firmware_returns_terminal_result(monkeypatch, mode):
    clock = [0.0]
    monkeypatch.setattr(ble_concurrency_runtime.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(ble_concurrency_runtime, "GROUP_RETRY_SECONDS", 0)
    monkeypatch.setattr(ble_concurrency_runtime, "CLIENT_RUN_RETRY_SECONDS", 0)

    class Connection(_FakeConnection):
        def write(self, raw):
            cmd = json.loads(raw)
            self.written.append(cmd)
            if cmd["command"] != "run": return
            n = sum(item["command"] == "run" for item in self.written)
            if mode == "recover" and n == 2:
                events = [{"type": "tx-power", "scope": "connection", "success": True, "requestedTxPowerDbm": 9, "actualTxPowerDbm": 9},
                          {"type": "result", "status": "completed", "summary": {"querySucceeded": 3}}]
            else:
                events = [{"type": "progress", "stage": "auth" if mode == "auth" else "connect"},
                          {"type": "error", "message": "稳定性测试初始连接失败", "code": 2}]
                if mode == "recover":
                    events.insert(1, {"type": "tx-power", "scope": "connection", "success": True,
                                      "requestedTxPowerDbm": 9, "actualTxPowerDbm": 9})
                if mode not in {"auth", "missing-result"}:
                    events.append({"type": "result", "status": "failed", "summary": {"connectError": 2}})
            self.lines.extend(json.dumps({**event, "id": cmd["id"]}).encode() for event in events)

        def readline(self):
            clock[0] += .25
            return self.lines.pop(0) if self.lines else b""

    connection = Connection("COM3")
    monkeypatch.setattr(ble_concurrency_runtime, "serial_modules", lambda: (SimpleNamespace(Serial=lambda **kw: connection), None))
    monkeypatch.setattr(ble_concurrency_runtime, "_wait_for_hello", lambda *args: {"capabilities": {"connectionTxPower": True}})
    config = ble_concurrency_runtime.build_config({"ports": ["COM3"], "target": "LOCK-A", "authKey": "01234567890123456789012345678901"})
    session = ble_concurrency_runtime.BleConcurrencySession("RETRY1", config)
    session._run()
    runs = [item for item in connection.written if item["command"] == "run"]
    result = session.summary["stages"][0]["clients"][0]
    expected_runs = {"recover": 2, "exhaust": 3, "auth": 1, "missing-result": 1}[mode]
    assert len(runs) == expected_runs
    assert result["status"] == ("completed" if mode == "recover" else "failed")
    assert session.state == ("completed" if mode == "recover" else "failed")
    assert len(result["startupErrors"]) == ({"recover": 1, "exhaust": 3, "auth": 0, "missing-result": 1}[mode])


def test_concurrency_client_failure_does_not_stop_peer(monkeypatch):
    monkeypatch.setattr(ble_concurrency_runtime, "CONNECTION_START_STAGGER_MS", 0)
    connections: dict[str, _FakeConnection] = {}

    class Connection(_FakeConnection):
        def write(self, raw):
            super().write(raw)
            command = self.written[-1]
            if command["command"] == "run" and self.port == "COM3":
                self.lines.extend([
                    json.dumps({"id": command["id"], "type": "progress", "stage": "auth"}).encode(),
                    json.dumps({"id": command["id"], "type": "error", "message": "认证失败"}).encode(),
                ])

        def readline(self):
            if self.port == "COM5" and not self.lines and any(e.get("type") == "client-error" for e in session.events):
                self.lines.extend([b'{"type":"tx-power","scope":"connection","success":true,"requestedTxPowerDbm":9,"actualTxPowerDbm":9}', b'{"type":"result","status":"completed","summary":{"querySucceeded":300}}'])
            return super().readline()

    def open_serial(**kwargs):
        connection = Connection(kwargs["port"])
        connections[kwargs["port"]] = connection
        return connection

    monkeypatch.setattr(ble_concurrency_runtime, "serial_modules", lambda: (SimpleNamespace(Serial=open_serial), None))
    monkeypatch.setattr(ble_concurrency_runtime, "_wait_for_hello", lambda *args: {"capabilities": {"connectionTxPower": True}})
    config = ble_concurrency_runtime.build_config({"ports": ["COM3", "COM5"], "target": "LOCK-A", "authKey": "01234567890123456789012345678901", "stageDurationSeconds": 60})
    session = ble_concurrency_runtime.BleConcurrencySession("AUTOSTOP", config)
    started = time.monotonic()

    session._run()

    assert time.monotonic() - started < 1
    assert session.state == "failed"
    assert session.error == "认证失败"
    assert session.summary["clientsFailed"] == 1
    assert session.summary["clientsStopped"] == 0
    assert session.summary["clientsSucceeded"] == 1
    assert session.summary["querySucceeded"] == 300
    assert session.stop_event.is_set() is False
    peer_commands = [item["command"] for item in connections["COM5"].written]
    assert peer_commands == ["stop", "run"]
    assert not session.connections


def test_concurrency_retries_serial_open_before_failing_stage(monkeypatch):
    attempts = 0
    connection = _FakeConnection("COM3")
    original_write = connection.write

    def write(raw):
        original_write(raw)
        command = connection.written[-1]
        if command["command"] == "run":
            connection.lines.extend([
                json.dumps({"id": command["id"], "type": "tx-power", "scope": "connection", "success": True,
                            "requestedTxPowerDbm": 9, "actualTxPowerDbm": 9}).encode(),
                json.dumps({"id": command["id"], "type": "result", "status": "completed", "summary": {"querySucceeded": 1}}).encode(),
            ])

    connection.write = write  # type: ignore[method-assign]

    def open_serial(**_kwargs):
        nonlocal attempts
        attempts += 1
        if attempts < 3: raise OSError("端口暂时占用")
        return connection

    monkeypatch.setattr(ble_concurrency_runtime, "SERIAL_OPEN_RETRY_SECONDS", 0)
    monkeypatch.setattr(ble_concurrency_runtime, "serial_modules", lambda: (SimpleNamespace(Serial=open_serial), None))
    monkeypatch.setattr(ble_concurrency_runtime, "_wait_for_hello", lambda *args: {"capabilities": {"connectionTxPower": True}})
    config = ble_concurrency_runtime.build_config({"ports": ["COM3"], "target": "LOCK-A", "authKey": "01234567890123456789012345678901"})
    session = ble_concurrency_runtime.BleConcurrencySession("SERIAL1", config)

    session._run()

    assert attempts == 3
    assert session.state == "completed"
    assert len([event for event in session.events if event["type"] == "client-serial-retry"]) == 2


def test_concurrency_keeps_serial_open_while_board_finishes_starting(monkeypatch):
    connections: list[_FakeConnection] = []
    handshakes = 0

    class Connection(_FakeConnection):
        def write(self, raw):
            super().write(raw)
            command = self.written[-1]
            if command["command"] == "run":
                self.lines.extend([
                    json.dumps({"id": command["id"], "type": "tx-power", "scope": "connection", "success": True,
                                "requestedTxPowerDbm": 9, "actualTxPowerDbm": 9}).encode(),
                    json.dumps({"id": command["id"], "type": "result", "status": "completed", "summary": {"querySucceeded": 1}}).encode(),
                ])

    def open_serial(**kwargs):
        connection = Connection(kwargs["port"])
        connections.append(connection)
        return connection

    def handshake(*_args):
        nonlocal handshakes
        handshakes += 1
        return None if handshakes < 3 else {"capabilities": {"connectionTxPower": True}}

    monkeypatch.setattr(ble_concurrency_runtime, "SERIAL_OPEN_RETRY_SECONDS", 0)
    monkeypatch.setattr(ble_concurrency_runtime, "serial_modules", lambda: (SimpleNamespace(Serial=open_serial), None))
    monkeypatch.setattr(ble_concurrency_runtime, "_wait_for_hello", handshake)
    config = ble_concurrency_runtime.build_config({"ports": ["COM3"], "target": "LOCK-A", "authKey": "01234567890123456789012345678901"})
    session = ble_concurrency_runtime.BleConcurrencySession("READY2", config)

    session._run()

    assert handshakes == 3
    assert len(connections) == 1
    assert all(not connection.is_open for connection in connections)
    assert session.state == "completed"
    assert len([event for event in session.events if event["type"] == "client-ready-retry"]) == 2


def test_serial_close_timeout_does_not_block_test_worker():
    release = threading.Event()

    class HangingConnection:
        is_open = True

        def close(self):
            release.wait(2)

    started = time.monotonic()
    try:
        assert ble_concurrency_runtime.close_serial_connection(HangingConnection(), timeout=0.02) is False
        assert time.monotonic() - started < 0.5
    finally:
        release.set()


def test_concurrency_sends_run_together_and_staggers_capable_firmware_connections(monkeypatch):
    sent_at: dict[str, float] = {}
    durations: dict[str, int] = {}
    connection_delays: dict[str, int] = {}
    all_sent = threading.Barrier(3, timeout=2)

    class Connection(_FakeConnection):
        def write(self, raw):
            super().write(raw)
            command = self.written[-1]
            if command["command"] == "run":
                sent_at[self.port] = time.monotonic()
                durations[self.port] = command["durationSeconds"]
                connection_delays[self.port] = command["connectionStartDelayMs"]
                all_sent.wait()
                self.lines.extend([
                    json.dumps({"id": command["id"], "type": "tx-power", "scope": "connection", "success": True,
                                "requestedTxPowerDbm": 9, "actualTxPowerDbm": 9}).encode(),
                    json.dumps({"id": command["id"], "type": "result", "status": "completed", "summary": {"querySucceeded": 1}}).encode(),
                ])

    monkeypatch.setattr(ble_concurrency_runtime, "serial_modules", lambda: (SimpleNamespace(Serial=lambda **kwargs: Connection(kwargs["port"])), None))
    monkeypatch.setattr(ble_concurrency_runtime, "_wait_for_hello", lambda *args: {
        "capabilities": {"connectionTxPower": True, "stabilityConnectionStartDelay": True}
    })
    config = ble_concurrency_runtime.build_config({"ports": ["COM3", "COM5", "COM22"], "target": "LOCK-A", "authKey": "01234567890123456789012345678901"})
    session = ble_concurrency_runtime.BleConcurrencySession("STAGGER", config)

    session._run()

    starts = [sent_at[port] for port in config["ports"]]
    assert max(starts) - min(starts) < 0.2
    assert set(durations.values()) == {60}
    assert session.state == "completed"
    delays = {event["port"]: event["delaySeconds"] for event in session.events
              if event["type"] == "client-connect-delay"}
    assert delays == {"COM5": 1.0, "COM22": 2.0}
    assert connection_delays == {"COM3": 0, "COM5": 1000, "COM22": 2000}
    for summary in (session.summary, session.summary["stages"][0]):
        assert "lockResourceTelemetryAvailable" not in summary
        assert "resourceLimitMethod" not in summary


def test_concurrency_waits_for_every_connected_client_before_starting_data(monkeypatch):
    monkeypatch.setattr(ble_concurrency_runtime, "CONNECTION_START_STAGGER_MS", 20)
    monkeypatch.setattr(ble_concurrency_runtime, "DATA_START_STAGGER_MS", 30)
    ports = ["COM3", "COM6", "COM22"]
    data_ready: set[str] = set()
    data_started: dict[str, float] = {}

    class Connection(_FakeConnection):
        def write(self, raw):
            super().write(raw)
            command = self.written[-1]
            if command["command"] == "run":
                assert command["waitForDataStart"] is True
                self.lines.extend([
                    json.dumps({"id": command["id"], "type": "tx-power", "scope": "connection", "success": True,
                                "requestedTxPowerDbm": 9, "actualTxPowerDbm": 9}).encode(),
                    json.dumps({"id": command["id"], "type": "progress", "stage": "data-ready"}).encode(),
                ])
                data_ready.add(self.port)
            elif command["command"] == "start-data":
                assert data_ready == set(ports)
                data_started[self.port] = time.monotonic()
                self.lines.extend([
                    json.dumps({"id": command["id"], "type": "sample", "metrics": {"totalMs": 100}}).encode(),
                    json.dumps({"id": command["id"], "type": "result", "status": "completed",
                                "summary": {"querySucceeded": 1, "dataDurationMs": 60000}}).encode(),
                ])

    monkeypatch.setattr(ble_concurrency_runtime, "serial_modules",
                        lambda: (SimpleNamespace(Serial=lambda **kwargs: Connection(kwargs["port"])), None))
    monkeypatch.setattr(ble_concurrency_runtime, "_wait_for_hello", lambda *args: {
        "version": "ESP32_BLE_1.1.15",
        "capabilities": {"connectionTxPower": True, "stabilityDataStartBarrier": True},
    })
    config = ble_concurrency_runtime.build_config({
        "ports": ports, "target": "LOCK-A", "authKey": "01234567890123456789012345678901",
        "stageDurationSeconds": 60,
    })
    session = ble_concurrency_runtime.BleConcurrencySession("BARR15", config)

    session._run()

    assert set(data_started) == set(ports)
    assert .05 <= max(data_started.values()) - min(data_started.values()) < .2
    run_started = {
        port: next(command for command in connection.written if command["command"] == "run")
        for port, connection in ((item.port, item) for item in session.connections)
    }
    assert all(command["connectionStartDelayMs"] == 0 for command in run_started.values())
    assert session.summary["clientsSucceeded"] == 3


def test_concurrency_merges_each_business_instruction_with_weighted_rtt():
    merged = ble_concurrency_runtime._merge_instruction_stats([
        {"instructionStats": [
            {"operation": "all-config", "name": "查询全部配置", "sent": 3, "succeeded": 2,
             "failed": 1, "averageRttMs": 20, "maxRttMs": 45,
             "failureReasons": [{"code": "13", "count": 1}]},
            {"operation": "lock", "name": "关锁", "sent": 2, "succeeded": 2,
             "failed": 0, "averageRttMs": 30, "maxRttMs": 35, "failureReasons": []},
        ]},
        {"instructionStats": [
            {"operation": "all-config", "name": "查询全部配置", "sent": 4, "succeeded": 4,
             "failed": 0, "averageRttMs": 50, "maxRttMs": 70, "failureReasons": []},
            {"operation": "device-info", "name": "查询设备信息", "sent": 1, "succeeded": 0,
             "failed": 1, "averageRttMs": None, "maxRttMs": None,
             "failureReasons": [{"code": "7", "count": 1}]},
        ]},
    ])

    by_operation = {item["operation"]: item for item in merged}
    all_config = by_operation["all-config"]
    assert (all_config["sent"], all_config["succeeded"], all_config["failed"]) == (7, 6, 1)
    assert all_config["failureRate"] == pytest.approx(14.286)
    assert all_config["averageRttMs"] == 40
    assert all_config["maxRttMs"] == 70
    assert all_config["failureReasons"] == [{"code": "13", "count": 1}]
    assert by_operation["lock"]["averageRttMs"] == 30
    assert by_operation["device-info"]["averageRttMs"] is None


def test_initial_failure_keeps_successful_peer_without_group_retry(monkeypatch):
    monkeypatch.setattr(ble_concurrency_runtime, "CONNECTION_START_STAGGER_MS", 0)
    timeline: list[str] = []
    opened = {"COM3": 0, "COM5": 0}
    connections: list[_FakeConnection] = []
    com5_started = threading.Event()

    class Connection(_FakeConnection):
        def __init__(self, port, attempt):
            super().__init__(port)
            self.attempt = attempt

        def write(self, raw):
            super().write(raw)
            command = self.written[-1]
            timeline.append(f"{command['command']}-{self.port}-{self.attempt}")
            if command["command"] != "run": return
            if self.port == "COM5" and self.attempt == 1: com5_started.set()
            run_count = sum(item["command"] == "run" for item in self.written)
            if self.port == "COM3" and run_count == 1:
                self.lines.extend([
                    json.dumps({"id": command["id"], "type": "progress", "stage": "connect"}).encode(),
                    json.dumps({"id": command["id"], "type": "error", "message": "稳定性测试初始连接失败", "code": 7}).encode(),
                    json.dumps({"id": command["id"], "type": "result", "status": "failed"}).encode(),
                ])
            else:
                self.lines.extend([
                    json.dumps({"id": command["id"], "type": "tx-power", "scope": "connection", "success": True,
                                "requestedTxPowerDbm": 9, "actualTxPowerDbm": 9}).encode(),
                    json.dumps({"id": command["id"], "type": "result", "status": "completed", "summary": {"querySucceeded": 1}}).encode(),
                ])

            def readline(self):
                next_event = json.loads(self.lines[0]) if self.lines else {}
                if self.port == "COM3" and self.attempt == 1 and self.lines and next_event.get("type") != "ack":
                    assert com5_started.wait(1)
                return super().readline()

    def open_serial(**kwargs):
        port = kwargs["port"]
        opened[port] += 1
        timeline.append(f"open-{port}-{opened[port]}")
        connection = Connection(port, opened[port])
        connections.append(connection)
        return connection

    monkeypatch.setattr(ble_concurrency_runtime, "GROUP_RETRY_SECONDS", 0)
    monkeypatch.setattr(ble_concurrency_runtime, "CLIENT_RUN_RETRY_SECONDS", 0)
    monkeypatch.setattr(ble_concurrency_runtime, "serial_modules", lambda: (SimpleNamespace(Serial=open_serial), None))
    monkeypatch.setattr(ble_concurrency_runtime, "_wait_for_hello", lambda *args: {"capabilities": {"connectionTxPower": True}})
    config = ble_concurrency_runtime.build_config({"ports": ["COM3", "COM5"], "target": "LOCK-A", "authKey": "01234567890123456789012345678901"})
    session = ble_concurrency_runtime.BleConcurrencySession("GROUP1", config)

    session._run()

    assert timeline.count("stop-COM5-1") == 1
    assert timeline.index("stop-COM5-1") < timeline.index("run-COM5-1")
    assert session.summary["stages"][0]["rounds"][0]["clients"]
    assert any(c["status"] == "completed" for c in session.summary["stages"][0]["rounds"][0]["clients"])
    assert opened == {"COM3": 1, "COM5": 1}
    assert session.state == "completed"
    assert session.summary["clientsSucceeded"] == 2
    assert session.summary["initialConnectionFailures"] == 1


def test_connect_timeout_preserves_successful_peers_without_retesting(monkeypatch):
    opened = {"COM3": 0, "COM5": 0, "COM22": 0}

    class Connection(_FakeConnection):
        def write(self, raw):
            super().write(raw)
            command = self.written[-1]
            if command["command"] == "run":
                if self.port == "COM5":
                    self.lines.extend([
                        json.dumps({"id": command["id"], "type": "progress", "stage": "connect"}).encode(),
                        json.dumps({"id": command["id"], "type": "error", "message": "稳定性测试初始连接失败", "code": 13}).encode(),
                        json.dumps({"id": command["id"], "type": "result", "status": "failed"}).encode(),
                    ])
                else:
                    self.lines.extend([
                        json.dumps({"id": command["id"], "type": "progress", "stage": "stability"}).encode(),
                        json.dumps({"id": command["id"], "type": "tx-power", "scope":"connection", "success":True,"requestedTxPowerDbm":9,"actualTxPowerDbm":9}).encode(),
                        json.dumps({"id": command["id"], "type": "result", "status":"completed", "summary":{"querySucceeded":300}}).encode(),
                    ])
            elif command["command"] == "stop":
                self.lines.append(json.dumps({"id": command["id"], "type": "result", "status": "stopped"}).encode())

    def open_serial(**kwargs):
        port = kwargs["port"]
        opened[port] += 1
        return Connection(port)

    monkeypatch.setattr(ble_concurrency_runtime, "GROUP_RETRY_SECONDS", 0)
    monkeypatch.setattr(ble_concurrency_runtime, "serial_modules", lambda: (SimpleNamespace(Serial=open_serial), None))
    monkeypatch.setattr(ble_concurrency_runtime, "_wait_for_hello", lambda *args: {"capabilities": {"connectionTxPower": True}})
    config = ble_concurrency_runtime.build_config({"ports": list(opened), "target": "LOCK-A", "authKey": "01234567890123456789012345678901"})
    session = ble_concurrency_runtime.BleConcurrencySession("LIMIT1", config)

    session._run()

    assert opened == {"COM3": 1, "COM5": 1, "COM22": 1}
    assert session.state == "failed"
    assert session.summary["clientsFailed"] == 1
    assert session.summary["clientsStopped"] == 0
    assert session.summary["clientsSucceeded"] == 2
    assert "code=13" in session.error
    assert len(session.summary["stages"][0]["rounds"]) == 1

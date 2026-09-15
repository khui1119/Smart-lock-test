from __future__ import annotations

import json
import math
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import mqtt_protocol as protocol
from automation.ble_performance_runtime import _wait_for_hello, requested_tx_power_dbm, require_connection_tx_power
from automation.ble_runtime import parse_auth_key
from automation.serial_support import close_serial_connection, serial_modules
from automation.ble_serial_resources import reserve as reserve_ble_resources, release as release_ble_resources


TERMINAL = {"completed", "failed", "stopped"}
CONNECTION_START_STAGGER_MS = 1000
DATA_START_STAGGER_MS = 250
GROUP_ATTEMPTS = 1
GROUP_RETRY_SECONDS = 2.0
SERIAL_OPEN_ATTEMPTS = 3
SERIAL_OPEN_RETRY_SECONDS = 0.5
SERIAL_READY_ATTEMPTS = 3
CLIENT_RUN_ATTEMPTS = 3
CLIENT_RUN_RETRY_SECONDS = 1.0
INITIAL_RESULT_GRACE_SECONDS = 3.0
STOP_RESULT_MAX_READS = 44
SESSIONS: dict[str, "BleConcurrencySession"] = {}
LOCK = threading.Lock()


def _integer(body: dict[str, Any], key: str, minimum: int, maximum: int, default: int) -> int:
    try: value = int(body.get(key, default))
    except (TypeError, ValueError) as exc: raise protocol.ProtocolError(f"{key} 必须是整数") from exc
    if not minimum <= value <= maximum: raise protocol.ProtocolError(f"{key} 必须在 {minimum}~{maximum} 之间")
    return value


def build_config(body: dict[str, Any]) -> dict[str, Any]:
    ports = [str(item).strip().upper() for item in body.get("ports") or [] if str(item).strip()]
    device_model = str(body.get("deviceModel") or "other").strip().lower()
    if device_model not in {"004", "other"}: raise protocol.ProtocolError("设备类型必须是 004 或其他设备")
    max_clients = 2 if device_model == "004" else 3
    if not 1 <= len(ports) <= max_clients or len(set(ports)) != len(ports):
        raise protocol.ProtocolError(f"{('004' if device_model == '004' else '其他设备')}请选择 1~{max_clients} 个不重复 ESP32 串口")
    target = str(body.get("target") or "").strip()
    if not target: raise protocol.ProtocolError("请填写目标 SN/名称")
    key = parse_auth_key(str(body.get("authKey") or ""))
    tx_power_dbm = requested_tx_power_dbm(body)
    return {
        "testType": "ble-concurrency", "deviceModel": device_model, "durationScope": "per-connection-data", "ports": ports,
        "stages": [len(ports)], "baudrate": _integer(body, "baudrate", 1200, 4_000_000, 115200),
        "target": target, "authKeyHex": key.hex().upper(),
        "stageDurationSeconds": _integer(body, "stageDurationSeconds", 1, 86_400, 60),
        "queryIntervalMs": _integer(body, "queryIntervalMs", 100, 3_600_000, 1000),
        "rssiIntervalMs": _integer(body, "rssiIntervalMs", 100, 3_600_000, 5000),
        "scanTimeoutMs": _integer(body, "scanTimeoutMs", 1000, 120_000, 10_000),
        "stageTimeoutMs": _integer(body, "stageTimeoutMs", 1000, 120_000, 10_000),
        "txPowerDbm": tx_power_dbm, "scenario": str(body.get("scenario") or ""),
        "thresholds": body.get("thresholds") if isinstance(body.get("thresholds"), dict) else {},
    }


def _quiesce_connection(connection: Any, command_id: str, timeout: float = 4.0) -> bool:
    """Stop and drain a firmware run left behind by an interrupted host session."""
    connection.write((json.dumps({"command": "stop", "id": command_id}) + "\n").encode()); connection.flush()
    deadline = time.monotonic() + timeout
    acknowledged = False
    quiet_reads = 0
    while time.monotonic() < deadline:
        try: raw = connection.readline()
        except Exception:
            if acknowledged: return True
            raise
        if not raw:
            if acknowledged:
                quiet_reads += 1
                if quiet_reads >= 2: return True
            continue
        quiet_reads = 0
        try: event = json.loads(raw.decode("utf-8", errors="replace").strip())
        except json.JSONDecodeError: continue
        if not isinstance(event, dict): continue
        if event.get("type") == "ack" and event.get("command") == "stop": acknowledged = True
        if event.get("type") == "result": return True
    return acknowledged


def _merge_instruction_stats(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for result in results:
        for item in result.get("instructionStats") or []:
            operation = str(item.get("operation") or "unknown")
            target = merged.setdefault(operation, {
                "operation": operation, "name": item.get("name") or operation,
                "sent": 0, "succeeded": 0, "failed": 0, "weightedRttMs": 0.0,
                "maxRttMs": None, "failureReasons": {},
            })
            sent, succeeded, failed = (int(item.get(key) or 0) for key in ("sent", "succeeded", "failed"))
            target["sent"] += sent
            target["succeeded"] += succeeded
            target["failed"] += failed
            target["weightedRttMs"] += float(item.get("averageRttMs") or 0) * succeeded
            if isinstance(item.get("maxRttMs"), (int, float)):
                target["maxRttMs"] = max(float(item["maxRttMs"]), float(target["maxRttMs"] or 0))
            for reason in item.get("failureReasons") or []:
                code = str(reason.get("code", "-"))
                target["failureReasons"][code] = target["failureReasons"].get(code, 0) + int(reason.get("count") or 0)
    rows = []
    for item in merged.values():
        succeeded = item.pop("succeeded")
        weighted = item.pop("weightedRttMs")
        reasons = item.pop("failureReasons")
        item["succeeded"] = succeeded
        item["failureRate"] = round(item["failed"] * 100 / item["sent"], 3) if item["sent"] else 0.0
        item["averageRttMs"] = round(weighted / succeeded, 3) if succeeded else None
        item["maxRttMs"] = round(item["maxRttMs"], 3) if item["maxRttMs"] is not None else None
        item["failureReasons"] = [{"code": code, "count": count} for code, count in reasons.items()]
        rows.append(item)
    return rows


@dataclass
class BleConcurrencySession:
    session_id: str
    config: dict[str, Any]
    created_at: float = field(default_factory=time.time)
    state: str = "starting"
    events: list[dict[str, Any]] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    stop_event: threading.Event = field(default_factory=threading.Event)
    connections: list[Any] = field(default_factory=list)
    connections_lock: threading.Lock = field(default_factory=threading.Lock)
    active_stage: int | None = None
    active_stage_index: int = 0
    active_stage_started_at: float | None = None
    active_stage_deadline: float | None = None
    finished_at: float | None = None
    ready_barrier: threading.Barrier | None = None
    data_ready_barrier: threading.Barrier | None = None
    data_barrier_capabilities: dict[str, bool] = field(default_factory=dict)
    stage_abort_event: threading.Event = field(default_factory=threading.Event)
    stage_abort_reason: str | None = None
    stage_abort_lock: threading.Lock = field(default_factory=threading.Lock)
    active_attempt: int = 1
    test_started_at: float | None = None
    test_deadline: float | None = None
    test_window_lock: threading.Lock = field(default_factory=threading.Lock)
    client_data_deadlines: dict[str, float] = field(default_factory=dict)
    client_states: dict[str, str] = field(default_factory=dict)
    client_states_lock: threading.Lock = field(default_factory=threading.Lock)

    def start(self) -> None: threading.Thread(target=self._run, daemon=True).start()
    def emit(self, event: dict[str, Any]) -> None:
        event.setdefault("elapsedMs", round((time.time() - self.created_at) * 1000))
        with LOCK: self.events.append(event)

    def _mark_client_data_started(self, port: str) -> None:
        with self.test_window_lock:
            now = time.monotonic()
            self.client_data_deadlines.setdefault(port, now + self.config["stageDurationSeconds"])
            self.test_started_at = min(deadline - self.config["stageDurationSeconds"] for deadline in self.client_data_deadlines.values())
            self.test_deadline = max(self.client_data_deadlines.values())

    def _set_client_state(self, port: str, state: str) -> None:
        with self.client_states_lock:
            self.client_states[port] = state

    def _abort_stage(self, port: str, reason: str) -> None:
        with self.stage_abort_lock:
            first = not self.stage_abort_event.is_set()
            if first:
                self.stage_abort_reason = reason
                self.stage_abort_event.set()
        if self.ready_barrier is not None:
            try: self.ready_barrier.abort()
            except Exception: pass
        if first:
            self.emit({"type": "concurrency-abort", "port": port, "concurrency": self.active_stage,
                       "attempt": self.active_attempt, "error": reason})

    def _run(self) -> None:
        stage_results = []
        try:
            self.state = "running"
            stages = self.config["stages"]
            for stage_index, stage in enumerate(stages, start=1):
                if self.stop_event.is_set(): break
                self.active_stage = stage
                self.active_stage_index = stage_index
                self.emit({"type": "concurrency-stage", "concurrency": stage, "status": "starting"})
                started = time.monotonic()
                startup_errors: dict[str, list[dict[str, Any]]] = {port: [] for port in self.config["ports"][:stage]}
                results: list[dict[str, Any]] = []
                rounds = []
                for attempt in range(1, GROUP_ATTEMPTS + 1):
                    if self.stop_event.is_set(): break
                    self.active_attempt = attempt
                    self.stage_abort_event = threading.Event()
                    self.stage_abort_reason = None
                    self.active_stage_started_at = time.monotonic()
                    # Firmware retries only the client whose initial BLE connect
                    # times out.  Allow all three attempts without shortening the
                    # successful clients' data windows.
                    stage_timeout = (self.config["stageDurationSeconds"]
                                     + 3 * (self.config["scanTimeoutMs"] / 1000
                                            + 4 * self.config["stageTimeoutMs"] / 1000)
                                     + 25)
                    stage_deadline = self.active_stage_started_at + stage_timeout
                    self.active_stage_deadline = stage_deadline
                    attempt_results: list[dict[str, Any]] = []
                    self.ready_barrier = threading.Barrier(stage, timeout=30)
                    self.data_ready_barrier = threading.Barrier(stage, timeout=120)
                    self.data_barrier_capabilities = {}
                    with self.client_states_lock:
                        self.client_states = {port: "preparing" for port in self.config["ports"][:stage]}
                    threads = [threading.Thread(target=self._run_board, args=(port, stage, attempt_results), daemon=True) for port in self.config["ports"][:stage]]
                    for thread in threads: thread.start()
                    for thread in threads:
                        while thread.is_alive() and not self.stop_event.is_set():
                            remaining = stage_deadline - time.monotonic()
                            if remaining <= 0: break
                            thread.join(timeout=min(.25, remaining))
                    alive = [thread for thread in threads if thread.is_alive()]
                    if alive and self.stop_event.is_set():
                        for thread in alive: thread.join(timeout=2)
                    elif alive:
                        self._abort_stage("", f"{stage} 客户端档位超时")
                        for thread in alive: thread.join(timeout=2)
                    if any(thread.is_alive() for thread in alive):
                        self._close_connections()
                        raise RuntimeError(f"{stage} 客户端档位超时，串口工作线程未退出")
                    for result in attempt_results:
                        startup_errors.setdefault(result["port"], []).extend(result.get("startupErrors", []))
                    rounds.append({"attempt": attempt, "clients": attempt_results})
                    results = attempt_results
                    retryable = any(result.get("retryableStartupFailure") for result in results)
                    if (not self.stop_event.is_set() and retryable and attempt < GROUP_ATTEMPTS
                            and self.test_deadline is not None
                            and time.monotonic() + GROUP_RETRY_SECONDS < self.test_deadline):
                        failed_ports = [result["port"] for result in results if result.get("retryableStartupFailure")]
                        self.emit({"type": "concurrency-retry", "concurrency": stage, "attempt": attempt + 1,
                                   "ports": failed_ports, "message": "本轮全部客户端均已结束；保留各自结果，等待后进入下一轮"})
                        if self.stop_event.wait(GROUP_RETRY_SECONDS): break
                        continue
                    break
                results = [dict(result) for result in results]
                for result in results:
                    result["startupErrors"] = startup_errors.get(result["port"], [])
                    result.pop("retryableStartupFailure", None)
                finished = time.monotonic()
                rssi = [float(value) for result in results for value in result.get("rssi", [])]
                query_ok = sum(int(result.get("querySucceeded") or 0) for result in results)
                query_failed = sum(int(result.get("queryFailed") or 0) for result in results)
                clients_succeeded = sum(result.get("status") == "completed" for result in results)
                clients_failed = sum(result.get("status") == "failed" for result in results)
                clients_stopped = sum(result.get("status") in {"cancelled", "stopped"} for result in results)
                completed = [result for result in results if result.get("status") == "completed"]
                connection_totals = [float(value) for result in completed
                                     for value in [(result.get("connectionMetrics") or {}).get("totalMs")]
                                     if isinstance(value, (int, float))]
                heartbeat_rtts = [float(value) for result in completed for key in ("minRttMs", "maxRttMs")
                                  for value in [result.get(key)] if isinstance(value, (int, float))]
                weighted_rtt_count = sum(int(result.get("querySucceeded") or 0) for result in completed if result.get("averageRttMs") is not None)
                weighted_rtt_sum = sum(float(result.get("averageRttMs") or 0) * int(result.get("querySucceeded") or 0) for result in completed)
                business_rtts = [float(value) for result in completed for key in ("businessMinRttMs", "businessMaxRttMs")
                                 for value in [result.get(key)] if isinstance(value, (int, float))]
                business_sent = sum(int(result.get("businessSent") or 0) for result in completed)
                business_succeeded = sum(int(result.get("businessSucceeded") or 0) for result in completed)
                business_failed = sum(int(result.get("businessFailed") or 0) for result in completed)
                weighted_business_rtt_sum = sum(float(result.get("businessAverageRttMs") or 0)
                                                * int(result.get("businessSucceeded") or 0) for result in completed)
                ready_times = [float(result["connectionReadyAtMs"]) for result in completed if result.get("connectionReadyAtMs") is not None]
                finish_times = [float(result["finishedAtMs"]) for result in completed if result.get("finishedAtMs") is not None]
                overlap_ms = (max(0.0, min(finish_times) - max(ready_times))
                              if len(ready_times) == len(finish_times) == len(completed) and completed else 0.0)
                stage_result = {
                    "concurrency": stage, "durationSeconds": round(finished - started, 3), "clients": results, "rounds": rounds,
                    "requestedConcurrentClients": stage,
                    "clientsSucceeded": clients_succeeded, "clientsFailed": clients_failed, "clientsStopped": clients_stopped,
                    "querySent": query_ok + query_failed, "querySucceeded": query_ok, "queryFailed": query_failed,
                    "initialConnectionFailures": sum(
                        int(result.get("initialConnectionFailures") or len(result.get("startupErrors") or []))
                        for result in results
                    ),
                    "lossPercent": round(query_failed * 100 / (query_ok + query_failed), 3) if query_ok + query_failed else 100.0,
                    "rssiMin": min(rssi) if rssi else None, "rssiAverage": round(sum(rssi) / len(rssi), 3) if rssi else None,
                    "rssiMax": max(rssi) if rssi else None,
                    "verifiedConcurrentClients": len(completed) if overlap_ms > 0 else 0,
                    "concurrentOverlapMs": round(overlap_ms, 3),
                    "minConnectionTotalMs": round(min(connection_totals), 3) if connection_totals else None,
                    "averageConnectionTotalMs": round(sum(connection_totals) / len(connection_totals), 3) if connection_totals else None,
                    "maxConnectionTotalMs": round(max(connection_totals), 3) if connection_totals else None,
                    "minRttMs": round(min(heartbeat_rtts), 3) if heartbeat_rtts else None,
                    "averageRttMs": round(weighted_rtt_sum / weighted_rtt_count, 3) if weighted_rtt_count else None,
                    "p95RttMs": max((float(value) for result in completed for value in [result.get("p95RttMs")]
                                     if isinstance(value, (int, float))), default=None),
                    "maxRttMs": round(max(heartbeat_rtts), 3) if heartbeat_rtts else None,
                    "businessSent": business_sent,
                    "businessSucceeded": business_succeeded,
                    "businessFailed": business_failed,
                    "businessFailureRate": round(business_failed * 100 / business_sent, 3) if business_sent else 100.0,
                    "businessMinRttMs": round(min(business_rtts), 3) if business_rtts else None,
                    "businessAverageRttMs": round(weighted_business_rtt_sum / business_succeeded, 3) if business_succeeded else None,
                    "businessP95RttMs": max((float(value) for result in completed for value in [result.get("businessP95RttMs")]
                                             if isinstance(value, (int, float))), default=None),
                    "businessMaxRttMs": round(max(business_rtts), 3) if business_rtts else None,
                    "instructionStats": _merge_instruction_stats(completed),
                    "disconnects": sum(int(result.get("disconnects") or 0) for result in results),
                    "reconnects": sum(int(result.get("reconnects") or 0) for result in results),
                }
                data_durations = [float(result.get("dataDurationMs") or 0) for result in completed if result.get("dataDurationMs")]
                duration_ms = max(data_durations) if data_durations else self.config["stageDurationSeconds"] * 1000
                stage_result["heartbeatTransactionsPerSecond"] = round((query_ok + query_failed) * 1000 / duration_ms, 3)
                stage_result["businessTransactionsPerSecond"] = round(business_sent * 1000 / duration_ms, 3)
                stage_results.append(stage_result)
                stage_status = "stopped" if self.stop_event.is_set() else "failed" if stage_result["clientsFailed"] else "completed"
                self.emit({"type": "concurrency-stage", "status": stage_status, **stage_result})
                self.active_stage = None
                self.active_stage_started_at = None
                self.active_stage_deadline = None
                if stage_result["clientsFailed"] and not self.stop_event.is_set():
                    failed = [result for result in results if result.get("status") == "failed"]
                    preferred = next((result for result in failed if result.get("startupErrors")), failed[0] if failed else {})
                    self.error = preferred.get("error") or "并发测试中存在失败客户端，其他客户端结果独立保留"
                    break
            all_rssi = [value for stage in stage_results for client in stage["clients"] for value in client.get("rssi", [])]
            self.summary = {
                "stages": stage_results, "stagesCompleted": len(stage_results),
                "requestedConcurrentClients": self.config["stages"][-1],
                "clientsSucceeded": sum(stage["clientsSucceeded"] for stage in stage_results),
                "clientsFailed": sum(stage["clientsFailed"] for stage in stage_results),
                "clientsStopped": sum(stage["clientsStopped"] for stage in stage_results),
                "querySent": sum(stage["querySent"] for stage in stage_results),
                "querySucceeded": sum(stage["querySucceeded"] for stage in stage_results),
                "queryFailed": sum(stage["queryFailed"] for stage in stage_results),
                "initialConnectionFailures": sum(stage["initialConnectionFailures"] for stage in stage_results),
                "rssiMin": min(all_rssi) if all_rssi else None,
                "rssiAverage": round(sum(all_rssi) / len(all_rssi), 3) if all_rssi else None,
                "rssiMax": max(all_rssi) if all_rssi else None,
            }
            if stage_results:
                self.summary.update({key: stage_results[-1].get(key) for key in (
                    "verifiedConcurrentClients", "concurrentOverlapMs", "minConnectionTotalMs", "averageConnectionTotalMs",
                    "maxConnectionTotalMs", "minRttMs", "averageRttMs", "p95RttMs", "maxRttMs",
                    "businessSent", "businessSucceeded", "businessFailed", "businessFailureRate", "businessMinRttMs",
                    "businessAverageRttMs", "businessP95RttMs", "businessMaxRttMs", "businessTransactionsPerSecond",
                    "instructionStats", "disconnects", "reconnects", "heartbeatTransactionsPerSecond")})
            total = self.summary["querySucceeded"] + self.summary["queryFailed"]
            self.summary["lossPercent"] = round(self.summary["queryFailed"] * 100 / total, 3) if total else 100.0
            self.state = "stopped" if self.stop_event.is_set() else "failed" if self.error else "completed"
        except Exception as exc:
            self.error = str(exc); self.state = "failed"
        finally:
            self.active_stage = None
            self.active_stage_started_at = None
            self.active_stage_deadline = None
            self.finished_at = time.time(); self._close_connections(); release_ble_resources(self.session_id)

    def _run_board(self, port: str, stage: int, output: list[dict[str, Any]]) -> None:
        serial = None; connection = None; rssi: list[float] = []
        result: dict[str, Any] = {"port": port, "status": "failed", "querySucceeded": 0, "queryFailed": 0, "rssi": rssi,
                                  "requestedTxPowerDbm": self.config["txPowerDbm"], "connectionTxPowerRequired": True}
        client_events: list[dict[str, Any]] = []
        result["startupErrors"] = []
        attempt = self.active_attempt
        client_attempt = 1
        phase = ""
        initial_error = None
        initial_result_deadline = None
        attempt_power_failed = False
        terminal_received = False
        launch_ready = False
        use_data_start_barrier = False
        data_start_sent = False
        # The ESP32 firmware uses the same short run id contract as the
        # single-client runtime.  Each board has its own serial connection, so
        # the six-character session id is already unambiguous here.
        board_id = self.session_id if attempt == 1 else f"{self.session_id[:4]}{attempt:02d}"
        try:
            serial, _ = serial_modules()
            ready_error = None
            hello = None
            for open_attempt in range(1, SERIAL_OPEN_ATTEMPTS + 1):
                if self.stop_event.is_set() or self.stage_abort_event.is_set(): break
                try:
                    connection = serial.Serial(port=port, baudrate=self.config["baudrate"], timeout=.25, write_timeout=2, dsrdtr=False, rtscts=False)
                except Exception as exc:
                    ready_error = str(exc)
                    if open_attempt < SERIAL_OPEN_ATTEMPTS:
                        self.emit({"type": "client-serial-retry", "port": port, "concurrency": stage,
                                   "attempt": open_attempt + 1, "error": ready_error})
                        if self.stop_event.wait(SERIAL_OPEN_RETRY_SECONDS): break
                    continue
                with self.connections_lock: self.connections.append(connection)
                connection.dtr = False; connection.rts = False; connection.reset_input_buffer()
                break
            if connection is None:
                raise RuntimeError(f"{port} 串口打开失败（已尝试 {SERIAL_OPEN_ATTEMPTS} 次）：{ready_error or '未知错误'}")
            for ready_attempt in range(1, SERIAL_READY_ATTEMPTS + 1):
                hello = _wait_for_hello(connection, 8)
                if hello is not None: break
                ready_error = "8秒内未确认ESP32串口命令接收就绪"
                if ready_attempt < SERIAL_READY_ATTEMPTS:
                    self.emit({"type": "client-ready-retry", "port": port, "concurrency": stage,
                               "attempt": ready_attempt + 1, "error": ready_error})
                    if self.stop_event.wait(SERIAL_OPEN_RETRY_SECONDS): break
            if hello is None:
                if self.stage_abort_event.is_set():
                    result["status"] = "cancelled"
                    result["error"] = "本轮超过整体等待期限，已停止"
                    return
                raise RuntimeError(f"{port} 未就绪（串口已打开，握手 {SERIAL_READY_ATTEMPTS} 次）：{ready_error or '未知错误'}")
            require_connection_tx_power(hello)
            capabilities = hello.get("capabilities") if isinstance(hello.get("capabilities"), dict) else {}
            supports_business_workload = capabilities.get("stabilityBusinessWorkload") is True
            supports_connection_start_delay = capabilities.get("stabilityConnectionStartDelay") is True
            self.data_barrier_capabilities[port] = capabilities.get("stabilityDataStartBarrier") is True
            result["firmwareVersion"] = hello.get("version")
            result["businessWorkloadSupported"] = supports_business_workload
            _quiesce_connection(connection, board_id, timeout=1.0)
            self.emit({"type": "client-ready", "port": port, "concurrency": stage,
                       "firmwareVersion": hello.get("version"),
                       "businessWorkloadSupported": supports_business_workload})
            if self.ready_barrier is not None:
                try:
                    self.ready_barrier.wait()
                except threading.BrokenBarrierError:
                    pass  # A failed handshake must not cancel ready clients.
            use_data_start_barrier = (len(self.data_barrier_capabilities) == stage
                                      and all(self.data_barrier_capabilities.values()))
            launch_ready = True
            if self.stop_event.is_set() or self.stage_abort_event.is_set():
                result["status"] = "stopped"
                return
            client_index = self.config["ports"][:stage].index(port)
            connection_delay_ms = client_index * CONNECTION_START_STAGGER_MS
            command = {"command": "run", "id": board_id, "testType": "stability", "target": self.config["target"],
                       "authKeyHex": self.config["authKeyHex"],
                       "durationSeconds": self.config["stageDurationSeconds"],
                       "requestedDurationSeconds": self.config["stageDurationSeconds"],
                       "queryIntervalMs": self.config["queryIntervalMs"], "rssiIntervalMs": self.config["rssiIntervalMs"],
                       "autoReconnect": True, "scanTimeoutMs": self.config["scanTimeoutMs"], "stageTimeoutMs": self.config["stageTimeoutMs"],
                       "waitForDataStart": use_data_start_barrier,
                       "dataStartTimeoutMs": 120000,
                       "connectionStartDelayMs": connection_delay_ms if supports_connection_start_delay else 0,
                       "businessTrafficEnabled": supports_business_workload,
                       "txPowerDbm": self.config["txPowerDbm"], "requireConnectionTxPower": True}
            if supports_business_workload:
                command["businessMinIntervalMs"] = self.config["queryIntervalMs"]
                command["businessMaxIntervalMs"] = self.config["queryIntervalMs"]
            if connection_delay_ms:
                self.emit({"type": "client-connect-delay", "port": port, "concurrency": stage,
                           "delaySeconds": connection_delay_ms / 1000})

            # Firmware before 1.1.16 cannot delay only the HCI connection request.
            # Delay its first run command instead; start-data still synchronizes the
            # measured traffic after every client is authenticated.
            if connection_delay_ms and not supports_connection_start_delay:
                if self.stop_event.wait(connection_delay_ms / 1000):
                    result["status"] = "stopped"
                    return

            def send_run() -> float:
                command["id"] = board_id
                connection.write((json.dumps(command, separators=(",", ":")) + "\n").encode()); connection.flush()
                result["runSentAtMs"] = round((time.time() - self.created_at) * 1000)
                self.emit({"type": "client-send", "port": port, "concurrency": stage,
                           "attempt": client_attempt,
                           "command": {key: value for key, value in command.items() if key != "authKeyHex"}})
                return (time.monotonic() + self.config["stageDurationSeconds"]
                        + self.config["scanTimeoutMs"] / 1000 + 4 * self.config["stageTimeoutMs"] / 1000 + 10)

            deadline = send_run()
            received = False
            while time.monotonic() < deadline and not self.stop_event.is_set() and not self.stage_abort_event.is_set():
                raw = connection.readline()
                if not raw:
                    if initial_error is not None and initial_result_deadline is not None and time.monotonic() >= initial_result_deadline:
                        result["error"] = initial_error
                        result["retryableStartupFailure"] = True
                        self.emit({"type": "client-error", "port": port, "error": initial_error})
                        break
                    continue
                line = raw.decode("utf-8", errors="replace").strip()
                try: event = json.loads(line)
                except json.JSONDecodeError:
                    result["serialDecodeErrors"] = int(result.get("serialDecodeErrors") or 0) + 1
                    safe_line = line.replace(self.config["authKeyHex"], "[REDACTED]")
                    self.emit({"type": "client-serial-text", "port": port, "concurrency": stage, "text": safe_line[:500]})
                    continue
                if not isinstance(event, dict) or event.get("id") not in {None, board_id}: continue
                if event.get("type") not in {"hello", "led"}: received = True
                client_events.append(event)
                if event.get("type") != "result":
                    self.emit({"type": "client-receive", "port": port, "concurrency": stage, "event": event})
                if event.get("type") == "progress": phase = str(event.get("stage") or "")
                if phase: result["lastStage"] = phase
                if phase == "data-ready" and use_data_start_barrier and not data_start_sent:
                    self._set_client_state(port, "ready")
                    result["dataReadyAtMs"] = round((time.time() - self.created_at) * 1000)
                    self.emit({"type": "client-data-ready", "port": port, "concurrency": stage})
                    if self.data_ready_barrier is not None:
                        try: self.data_ready_barrier.wait()
                        except threading.BrokenBarrierError: pass
                    if self.stop_event.is_set() or self.stage_abort_event.is_set(): break
                    data_delay_ms = client_index * DATA_START_STAGGER_MS
                    if data_delay_ms and self.stop_event.wait(data_delay_ms / 1000): break
                    start_command = {"command": "start-data", "id": board_id}
                    connection.write((json.dumps(start_command, separators=(",", ":")) + "\n").encode()); connection.flush()
                    data_start_sent = True
                    self._set_client_state(port, "running")
                    result["dataStartedAtMs"] = round((time.time() - self.created_at) * 1000)
                    self.emit({"type": "client-data-start", "port": port, "concurrency": stage})
                if event.get("type") == "rssi": rssi.append(float(event["value"]))
                if event.get("type") == "sample" and result.get("connectionReadyAtMs") is None:
                    result["connectionReadyAtMs"] = round((time.time() - self.created_at) * 1000)
                    self._set_client_state(port, "running")
                    self._mark_client_data_started(port)
                if event.get("type") == "tx-power":
                    from automation.performance_reporting import summarize_ble_performance_events
                    if event.get("success") is not True:
                        attempt_power_failed = True
                    result.update(summarize_ble_performance_events("stability", result, client_events))
                if event.get("type") == "result":
                    terminal_received = True
                    if (initial_error is not None and client_attempt < CLIENT_RUN_ATTEMPTS
                            and not self.stop_event.is_set() and not self.stage_abort_event.is_set()):
                        result["initialConnectionFailures"] = int(result.get("initialConnectionFailures") or 0) + 1
                        self.emit({"type": "client-retry", "port": port, "concurrency": stage,
                                   "attempt": client_attempt + 1, "error": initial_error})
                        if self.stop_event.wait(CLIENT_RUN_RETRY_SECONDS): break
                        retry_hello = _wait_for_hello(connection, 5)
                        if retry_hello is None:
                            result["error"] = f"{initial_error}；ESP32 失败后未恢复命令就绪"
                            break
                        client_attempt += 1
                        board_id = f"{self.session_id[:4]}{client_attempt:02d}"
                        phase = ""
                        initial_error = None
                        initial_result_deadline = None
                        attempt_power_failed = False
                        terminal_received = False
                        result.pop("error", None)
                        result.pop("connectError", None)
                        result.pop("retryableStartupFailure", None)
                        result.pop("finishedAtMs", None)
                        deadline = send_run()
                        continue
                    from automation.performance_reporting import summarize_ble_performance_events
                    result.update(summarize_ble_performance_events("stability", {**result, **(event.get("summary") or {})}, client_events))
                    result["status"] = str(event.get("status") or "completed")
                    result["finishedAtMs"] = round((time.time() - self.created_at) * 1000)
                    if initial_error is not None:
                        result["initialConnectionFailures"] = max(
                            int(result.get("initialConnectionFailures") or 0) + 1,
                            len(result.get("startupErrors") or []),
                        )
                        result["error"] = initial_error
                        result["retryableStartupFailure"] = True
                    if result["status"] == "completed" and result.get("txPowerVerified") is not True:
                        result["status"] = "failed"
                        result["error"] = "ESP32 未确认连接发射功率"
                    if result["status"] != "completed":
                        result["error"] = result.get("error") or "ESP32 返回测试失败"
                        self.emit({"type": "client-error", "port": port, "error": result["error"]})
                    self.emit({"type": "client-receive", "port": port, "concurrency": stage,
                               "event": {**event, "status": result["status"]}})
                    break
                if event.get("type") == "error":
                    if (event.get("message") == "稳定性测试初始连接失败" and phase in {"scan", "connect"}
                            and not attempt_power_failed):
                        failure_phase = "mtu" if phase == "connect" and result.get("txPowerVerified") else phase
                        initial_error = f"{event['message']}（阶段 {failure_phase}，code={event.get('code')}）"
                        result["startupErrors"].append({"attempt": client_attempt, "stage": failure_phase, "code": event.get("code"), "message": event["message"]})
                        initial_result_deadline = time.monotonic() + INITIAL_RESULT_GRACE_SECONDS
                        continue
                    result["error"] = event.get("message") or "ESP32 返回错误"
                    self.emit({"type": "client-error", "port": port, "error": result["error"]})
                    break
            if self.stop_event.is_set(): result["status"] = "stopped"
            elif self.stage_abort_event.is_set() and not result.get("error"):
                result["status"] = "cancelled"
                result["error"] = "本轮超过整体等待期限，已停止"
            elif result["status"] == "failed" and not result.get("error"):
                result["error"] = "等待 ESP32 测试结果超时" if received else "ESP32 串口已就绪，但 run 后未返回测试事件；请检查板卡启动日志"
                self.emit({"type": "client-timeout", "port": port, "concurrency": stage, "error": result["error"]})
                if not launch_ready and self.ready_barrier is not None:
                    self.ready_barrier.abort()
        except Exception as exc:
            if self.stage_abort_event.is_set():
                result["status"] = "cancelled"
                result["error"] = "本轮超过整体等待期限，已停止"
            else:
                result["error"] = "其他客户端未就绪，并发启动已取消" if isinstance(exc, threading.BrokenBarrierError) else str(exc)
                self.emit({"type": "client-error", "port": port, "concurrency": stage, "error": result["error"]})
                if not launch_ready and self.ready_barrier is not None:
                    self.ready_barrier.abort()
        finally:
            if not data_start_sent and self.data_ready_barrier is not None:
                try: self.data_ready_barrier.abort()
                except Exception: pass
            if connection:
                try:
                    if ((self.stop_event.is_set() or self.stage_abort_event.is_set() or result["status"] == "failed")
                            and result.get("runSentAtMs") is not None):
                        connection.write((json.dumps({"command": "stop", "id": board_id}) + "\n").encode()); connection.flush()
                        # Drain a pending result before closing the serial port.
                        # An initial-failure result can precede BLE disconnect;
                        # the group retry delay also allows firmware cleanup.
                        if not terminal_received:
                            for _ in range(STOP_RESULT_MAX_READS):
                                raw = connection.readline()
                                if not raw: continue
                                try: cleanup_event = json.loads(raw.decode("utf-8", errors="replace").strip())
                                except json.JSONDecodeError: continue
                                if (isinstance(cleanup_event, dict) and cleanup_event.get("type") == "result"
                                        and cleanup_event.get("id") in {None, board_id}):
                                    result["cleanupConfirmed"] = True
                                    break
                except Exception: pass
                with self.connections_lock:
                    self.connections = [item for item in self.connections if item is not connection]
                if not close_serial_connection(connection):
                    self.emit({"type": "client-close-timeout", "port": port, "concurrency": stage})
            output.append(result)
            self._set_client_state(port, result["status"])

    def _close_connections(self) -> None:
        with self.connections_lock:
            connections = self.connections
            self.connections = []
        for connection in connections:
            close_serial_connection(connection)

    def stop(self) -> None:
        self.stop_event.set()
        if self.ready_barrier is not None: self.ready_barrier.abort()
    def payload(self, cursor: int) -> dict[str, Any]:
        cursor = max(0, min(cursor, len(self.events)))
        payload = {"ok": True, "sessionId": self.session_id, "state": self.state, "cursor": len(self.events), "events": self.events[cursor:], "error": self.error, "config": {**self.config, "authKeyHex": "[REDACTED]"}}
        if self.active_stage is not None and self.active_stage_started_at is not None and self.active_stage_deadline is not None:
            with self.client_states_lock:
                client_states = dict(self.client_states)
            now = time.monotonic()
            payload["progress"] = {
                "stageIndex": self.active_stage_index,
                "stageCount": len(self.config["stages"]),
                "concurrency": self.active_stage,
                "attempt": self.active_attempt,
                "dataClientsStarted": len(self.client_data_deadlines),
                "activeClients": sum(state == "running" for state in client_states.values()),
                "readyClients": sum(state == "ready" for state in client_states.values()),
                "failedClients": sum(state == "failed" for state in client_states.values()),
                "finishedClients": sum(state in TERMINAL for state in client_states.values()),
                "elapsedSeconds": max(0, round(now - (self.test_started_at if self.test_started_at is not None else now))),
                "remainingSeconds": (self.config["stageDurationSeconds"] if self.test_deadline is None else
                                     max(0, min(self.config["stageDurationSeconds"], math.ceil(self.test_deadline - now)))),
                "preparing": self.test_started_at is None,
                "finishing": self.test_deadline is not None and now >= self.test_deadline,
            }
        if self.state in TERMINAL: payload["record"] = self.record()
        return payload
    def record(self) -> dict[str, Any]:
        from automation.performance_reporting import evaluate_ble_result
        config = {**self.config}; config.pop("authKeyHex", None)
        return {"id": self.session_id, "kind": "ble-performance", "testType": "ble-concurrency", "status": self.state,
                "config": config, "elapsedSeconds": round((self.finished_at or time.time()) - self.created_at, 3),
                "summary": self.summary, "evaluation": evaluate_ble_result("ble-concurrency", self.summary, config.get("thresholds")),
                "events": self.events, "error": self.error}


def start_ble_concurrency(body: dict[str, Any]) -> dict[str, Any]:
    config = build_config(body); session_id = secrets.token_hex(3).upper()
    try:
        reserve_ble_resources(session_id, config["ports"], [config["target"]])
    except RuntimeError as exc:
        raise protocol.ProtocolError(str(exc)) from exc
    with LOCK:
        if any(session.state not in TERMINAL for session in SESSIONS.values()): pass
        session = BleConcurrencySession(session_id, config); SESSIONS[session_id] = session
    try:
        session.start()
    except Exception:
        release_ble_resources(session_id)
        with LOCK: SESSIONS.pop(session_id, None)
        raise
    return {"ok": True, "sessionId": session_id, "config": {**config, "authKeyHex": "[REDACTED]"}}


def _session(body: dict[str, Any]) -> BleConcurrencySession:
    session = SESSIONS.get(str(body.get("sessionId") or ""))
    if not session: raise protocol.ProtocolError("BLE 多客户端并发测试会话不存在")
    return session


def poll_ble_concurrency(body: dict[str, Any]) -> dict[str, Any]: return _session(body).payload(int(body.get("cursor", 0)))
def stop_ble_concurrency(body: dict[str, Any]) -> dict[str, Any]:
    session = SESSIONS.get(str(body.get("sessionId") or ""))
    if session:
        session.stop(); return {"ok": True, "sessionId": session.session_id, "state": "stopping"}
    ports = [str(item).strip().upper() for item in body.get("ports") or [] if str(item).strip()]
    if not ports: raise protocol.ProtocolError("BLE 多客户端并发测试会话不存在")
    if not 1 <= len(ports) <= 3 or len(set(ports)) != len(ports):
        raise protocol.ProtocolError("残留任务清理需要 1~3 个不重复 ESP32 串口")
    baudrate = _integer(body, "baudrate", 1200, 4_000_000, 115200)
    cleanup_id = f"cleanup-{secrets.token_hex(3)}"
    try: reserve_ble_resources(cleanup_id, ports, ["__orphan_concurrency_cleanup__"])
    except RuntimeError as exc: raise protocol.ProtocolError(str(exc)) from exc
    results: dict[str, bool] = {}
    def stop_port(port: str) -> None:
        connection = None
        try:
            serial, _ = serial_modules()
            connection = serial.Serial(port=port, baudrate=baudrate, timeout=.25, write_timeout=2, dsrdtr=False, rtscts=False)
            connection.dtr = False; connection.rts = False
            hello = _wait_for_hello(connection, 8)
            results[port] = hello is not None and _quiesce_connection(connection, cleanup_id)
        except Exception: results[port] = False
        finally: close_serial_connection(connection)
    try:
        threads = [threading.Thread(target=stop_port, args=(port,)) for port in ports]
        for thread in threads: thread.start()
        for thread in threads: thread.join(timeout=15)
    finally: release_ble_resources(cleanup_id)
    if not all(results.get(port) for port in ports):
        failed = [port for port in ports if not results.get(port)]
        raise protocol.ProtocolError(f"以下 ESP32 残留任务停止失败：{'、'.join(failed)}")
    return {"ok": True, "sessionId": str(body.get("sessionId") or ""), "state": "stopped", "orphanCleanup": True}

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
from automation.serial_support import serial_modules
from automation.ble_serial_resources import reserve as reserve_ble_resources, release as release_ble_resources


TERMINAL = {"completed", "failed", "stopped"}
GROUP_ATTEMPTS = 3
GROUP_RETRY_SECONDS = 2.0
SERIAL_OPEN_ATTEMPTS = 3
SERIAL_OPEN_RETRY_SECONDS = 0.5
INITIAL_RESULT_GRACE_SECONDS = 3.0
STOP_RESULT_MAX_READS = 44
CLIENT_CONNECT_STAGGER_SECONDS = 0.0
SESSIONS: dict[str, "BleConcurrencySession"] = {}
LOCK = threading.Lock()


def _integer(body: dict[str, Any], key: str, minimum: int, maximum: int, default: int) -> int:
    try: value = int(body.get(key, default))
    except (TypeError, ValueError) as exc: raise protocol.ProtocolError(f"{key} 必须是整数") from exc
    if not minimum <= value <= maximum: raise protocol.ProtocolError(f"{key} 必须在 {minimum}~{maximum} 之间")
    return value


def build_config(body: dict[str, Any]) -> dict[str, Any]:
    ports = [str(item).strip().upper() for item in body.get("ports") or [] if str(item).strip()]
    if not 1 <= len(ports) <= 3 or len(set(ports)) != len(ports):
        raise protocol.ProtocolError("请选择 1~3 个不重复 ESP32 串口")
    target = str(body.get("target") or "").strip()
    if not target: raise protocol.ProtocolError("请填写目标 SN/名称")
    key = parse_auth_key(str(body.get("authKey") or ""))
    tx_power_dbm = requested_tx_power_dbm(body)
    return {
        "testType": "ble-concurrency", "durationScope": "total", "ports": ports,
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
    stage_abort_event: threading.Event = field(default_factory=threading.Event)
    stage_abort_reason: str | None = None
    stage_abort_lock: threading.Lock = field(default_factory=threading.Lock)
    active_attempt: int = 1
    test_started_at: float | None = None
    test_deadline: float | None = None

    def start(self) -> None: threading.Thread(target=self._run, daemon=True).start()
    def emit(self, event: dict[str, Any]) -> None:
        event.setdefault("elapsedMs", round((time.time() - self.created_at) * 1000))
        with LOCK: self.events.append(event)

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
            self.test_started_at = time.monotonic()
            self.test_deadline = self.test_started_at + self.config["stageDurationSeconds"]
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
                    if self.stop_event.is_set() or time.monotonic() >= self.test_deadline: break
                    self.active_attempt = attempt
                    self.stage_abort_event = threading.Event()
                    self.stage_abort_reason = None
                    self.active_stage_started_at = time.monotonic()
                    stage_timeout = (self.config["stageDurationSeconds"] + self.config["scanTimeoutMs"] / 1000
                                     + 4 * self.config["stageTimeoutMs"] / 1000 + 25
                                     + (stage - 1) * CLIENT_CONNECT_STAGGER_SECONDS)
                    stage_deadline = min(self.active_stage_started_at + stage_timeout, self.test_deadline + 15)
                    self.active_stage_deadline = stage_deadline
                    attempt_results: list[dict[str, Any]] = []
                    self.ready_barrier = threading.Barrier(stage, timeout=30)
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
                stage_result = {
                    "concurrency": stage, "durationSeconds": round(finished - started, 3), "clients": results, "rounds": rounds,
                    "clientsSucceeded": clients_succeeded, "clientsFailed": clients_failed, "clientsStopped": clients_stopped,
                    "querySucceeded": query_ok, "queryFailed": query_failed,
                    "initialConnectionFailures": sum(len(errors) for errors in startup_errors.values()),
                    "lossPercent": round(query_failed * 100 / (query_ok + query_failed), 3) if query_ok + query_failed else 100.0,
                    "rssiMin": min(rssi) if rssi else None, "rssiAverage": round(sum(rssi) / len(rssi), 3) if rssi else None,
                    "rssiMax": max(rssi) if rssi else None,
                }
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
                "clientsSucceeded": sum(stage["clientsSucceeded"] for stage in stage_results),
                "clientsFailed": sum(stage["clientsFailed"] for stage in stage_results),
                "clientsStopped": sum(stage["clientsStopped"] for stage in stage_results),
                "querySucceeded": sum(stage["querySucceeded"] for stage in stage_results),
                "queryFailed": sum(stage["queryFailed"] for stage in stage_results),
                "initialConnectionFailures": sum(stage["initialConnectionFailures"] for stage in stage_results),
                "rssiMin": min(all_rssi) if all_rssi else None,
                "rssiAverage": round(sum(all_rssi) / len(all_rssi), 3) if all_rssi else None,
                "rssiMax": max(all_rssi) if all_rssi else None,
            }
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
        power_events: list[dict[str, Any]] = []
        result["startupErrors"] = []
        attempt = self.active_attempt
        phase = ""
        initial_error = None
        initial_result_deadline = None
        attempt_power_failed = False
        terminal_received = False
        launch_ready = False
        duration_stop_sent = False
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
                hello = _wait_for_hello(connection, 8)
                if hello is not None: break
                ready_error = "8秒内未确认ESP32串口命令接收就绪"
                try: connection.close()
                except Exception: pass
                with self.connections_lock: self.connections = [item for item in self.connections if item is not connection]
                connection = None
                if open_attempt < SERIAL_OPEN_ATTEMPTS:
                    self.emit({"type": "client-ready-retry", "port": port, "concurrency": stage,
                               "attempt": open_attempt + 1, "error": ready_error})
                    if self.stop_event.wait(SERIAL_OPEN_RETRY_SECONDS): break
            if connection is None or hello is None:
                if self.stage_abort_event.is_set():
                    result["status"] = "cancelled"
                    result["error"] = "本轮超过整体等待期限，已停止"
                    return
                raise RuntimeError(f"{port} 未就绪（已重新打开并握手 {SERIAL_OPEN_ATTEMPTS} 次）：{ready_error or '未知错误'}")
            require_connection_tx_power(hello)
            self.emit({"type": "client-ready", "port": port, "concurrency": stage})
            if self.ready_barrier is not None:
                try:
                    self.ready_barrier.wait()
                except threading.BrokenBarrierError:
                    pass  # A failed handshake must not cancel ready clients.
            launch_ready = True
            if self.stop_event.is_set() or self.stage_abort_event.is_set():
                result["status"] = "stopped"
                return
            ports = self.config["ports"][:stage]
            rotation = (attempt - 1) % len(ports)
            launch_order = ports[rotation:] + ports[:rotation]
            launch_delay = launch_order.index(port) * CLIENT_CONNECT_STAGGER_SECONDS
            if launch_delay:
                self.emit({"type": "client-connect-delay", "port": port, "concurrency": stage,
                           "delaySeconds": launch_delay, "attempt": attempt})
                if self.stage_abort_event.wait(launch_delay) or self.stop_event.is_set():
                    result["status"] = "stopped"
                    return
            available_seconds = (self.test_deadline - time.monotonic() if self.test_deadline is not None
                                 else self.config["stageDurationSeconds"])
            if available_seconds <= 0:
                result["error"] = "总时限已到，客户端未开始测试"
                return
            command = {"command": "run", "id": board_id, "testType": "stability", "target": self.config["target"],
                       "authKeyHex": self.config["authKeyHex"],
                       "durationSeconds": max(1, math.ceil(available_seconds)),
                       "requestedDurationSeconds": self.config["stageDurationSeconds"],
                       "queryIntervalMs": self.config["queryIntervalMs"], "rssiIntervalMs": self.config["rssiIntervalMs"],
                       "autoReconnect": True, "scanTimeoutMs": self.config["scanTimeoutMs"], "stageTimeoutMs": self.config["stageTimeoutMs"],
                       "businessTrafficEnabled": False,
                       "txPowerDbm": self.config["txPowerDbm"], "requireConnectionTxPower": True}
            connection.write((json.dumps(command, separators=(",", ":")) + "\n").encode()); connection.flush()
            self.emit({"type": "client-send", "port": port, "concurrency": stage, "command": {key: value for key, value in command.items() if key != "authKeyHex"}})
            deadline = time.monotonic() + self.config["stageDurationSeconds"] + self.config["scanTimeoutMs"] / 1000 + 4 * self.config["stageTimeoutMs"] / 1000 + 10
            received = False
            while time.monotonic() < deadline and not self.stop_event.is_set() and not self.stage_abort_event.is_set():
                if self.test_deadline is not None and time.monotonic() >= self.test_deadline and not duration_stop_sent:
                    connection.write((json.dumps({"command": "stop", "id": board_id}) + "\n").encode()); connection.flush()
                    duration_stop_sent = True
                    result["completionReason"] = "duration-elapsed"
                    self.emit({"type": "client-duration-complete", "port": port})
                    deadline = time.monotonic() + 12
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
                    safe_line = line.replace(self.config["authKeyHex"], "[REDACTED]")
                    self.emit({"type": "client-serial-text", "port": port, "concurrency": stage, "text": safe_line[:500]})
                    continue
                if not isinstance(event, dict) or event.get("id") not in {None, board_id}: continue
                if event.get("type") not in {"hello", "led"}: received = True
                if event.get("type") != "result":
                    self.emit({"type": "client-receive", "port": port, "concurrency": stage, "event": event})
                if event.get("type") == "progress": phase = str(event.get("stage") or "")
                if phase: result["lastStage"] = phase
                if event.get("type") == "rssi": rssi.append(float(event["value"]))
                if event.get("type") == "tx-power":
                    from automation.performance_reporting import summarize_ble_performance_events
                    power_events.append(event)
                    if event.get("success") is not True:
                        attempt_power_failed = True
                    result.update(summarize_ble_performance_events("stability", result, power_events))
                if event.get("type") == "result":
                    terminal_received = True
                    from automation.performance_reporting import summarize_ble_performance_events
                    result.update(summarize_ble_performance_events("stability", {**result, **(event.get("summary") or {})}, power_events))
                    result["status"] = str(event.get("status") or "completed")
                    if duration_stop_sent and result["status"] == "stopped":
                        result["status"] = "completed" if result.get("querySucceeded", 0) > 0 else "failed"
                        if result["status"] == "failed": result["error"] = "总时限内未取得成功心跳响应"
                    if initial_error is not None:
                        result["error"] = initial_error
                        result["retryableStartupFailure"] = True
                    if result["status"] == "completed" and result.get("txPowerVerified") is not True:
                        result["status"] = "failed"
                        result["error"] = "ESP32 未确认连接发射功率"
                    if result["status"] != "completed":
                        result["error"] = result.get("error") or "ESP32 返回测试失败"
                        self.emit({"type": "client-error", "port": port, "error": result["error"]})
                    self.emit({"type": "client-receive", "port": port, "concurrency": stage,
                               "event": {**event, "firmwareStatus": event.get("status"), "status": result["status"],
                                         "completionReason": result.get("completionReason")}})
                    break
                if event.get("type") == "error":
                    if (event.get("message") == "稳定性测试初始连接失败" and phase in {"scan", "connect"}
                            and not attempt_power_failed):
                        failure_phase = "mtu" if phase == "connect" and result.get("txPowerVerified") else phase
                        initial_error = f"{event['message']}（阶段 {failure_phase}，code={event.get('code')}）"
                        result["startupErrors"].append({"attempt": attempt, "stage": failure_phase, "code": event.get("code"), "message": event["message"]})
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
            if connection:
                try:
                    if self.stop_event.is_set() or self.stage_abort_event.is_set() or result["status"] == "failed":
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
                finally:
                    try: connection.close()
                    except Exception: pass
                with self.connections_lock:
                    self.connections = [item for item in self.connections if item is not connection]
            output.append(result)

    def _close_connections(self) -> None:
        with self.connections_lock:
            connections = self.connections
            self.connections = []
        for connection in connections:
            try: connection.close()
            except Exception: pass

    def stop(self) -> None:
        self.stop_event.set()
        if self.ready_barrier is not None: self.ready_barrier.abort()
    def payload(self, cursor: int) -> dict[str, Any]:
        cursor = max(0, min(cursor, len(self.events)))
        payload = {"ok": True, "sessionId": self.session_id, "state": self.state, "cursor": len(self.events), "events": self.events[cursor:], "error": self.error, "config": {**self.config, "authKeyHex": "[REDACTED]"}}
        if self.active_stage is not None and self.active_stage_started_at is not None and self.active_stage_deadline is not None:
            now = time.monotonic()
            payload["progress"] = {
                "stageIndex": self.active_stage_index,
                "stageCount": len(self.config["stages"]),
                "concurrency": self.active_stage,
                "attempt": self.active_attempt,
                "elapsedSeconds": max(0, round(now - (self.test_started_at if self.test_started_at is not None else self.active_stage_started_at))),
                "remainingSeconds": max(0, min(self.config["stageDurationSeconds"], math.ceil((self.test_deadline if self.test_deadline is not None else self.active_stage_deadline) - now))),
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
    session = _session(body); session.stop(); return {"ok": True, "sessionId": session.session_id, "state": "stopping"}

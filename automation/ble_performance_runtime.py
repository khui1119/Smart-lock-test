from __future__ import annotations

import atexit
import json
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import mqtt_protocol as protocol
from automation.ble_runtime import parse_auth_key
from automation.serial_support import serial_modules
from automation.ble_serial_resources import reserve as reserve_ble_resources, release as release_ble_resources, snapshot as ble_resource_snapshot


_COM_PATTERN = re.compile(r"^COM\d+$", re.IGNORECASE)
_TERMINAL_STATES = {"completed", "failed", "stopped"}
_PARAMETER_SWEEP_GROUP_COUNT = 20
_BLE_SESSION_ID_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def requested_tx_power_dbm(body: dict[str, Any]) -> int:
    raw = body.get("txPowerDbm", 9)
    if isinstance(raw, bool) or not re.fullmatch(r"[+-]?\d+", str(raw).strip()):
        raise protocol.ProtocolError("连接发射功率 txPowerDbm 必须是 -24~20 的整数")
    return _integer(body, "txPowerDbm", -24, 20, 9)


def require_connection_tx_power(hello: dict[str, Any] | None) -> None:
    capabilities = (hello or {}).get("capabilities") or {}
    if not isinstance(capabilities, dict) or capabilities.get("connectionTxPower") is not True:
        raise protocol.ProtocolError("当前 ESP32 固件不支持连接功率设置与回读，请先烧录 ESP32_BLE_1.0.10 或支持该功能的更新固件")


_PROGRESS_EVENT_TYPES = {
    "progress", "sample", "rssi", "query-result",
    "reconnect", "sweep-result", "stability-business", "actuator-result", "error", "tx-power",
}


def _integer(body: dict[str, Any], key: str, minimum: int, maximum: int, default: int | None = None) -> int:
    raw = body.get(key, default)
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise protocol.ProtocolError(f"{key} 必须是整数") from exc
    if not minimum <= value <= maximum:
        raise protocol.ProtocolError(f"{key} 必须在 {minimum}~{maximum} 之间")
    return value


def _command_watchdog_seconds(config: dict[str, Any], initial_watchdog_seconds: float) -> float:
    test_type = config["testType"]
    if test_type == "parametersweep":
        # Every combination reconnects before its own duration begins.  Reserve
        # one complete connection/stage watchdog for each of the 20 groups.
        return _PARAMETER_SWEEP_GROUP_COUNT * (
            initial_watchdog_seconds + float(config.get("durationSeconds", 0))
        )
    if test_type in {"stability", "stress"}:
        return initial_watchdog_seconds + float(config.get("durationSeconds", 0))
    if test_type == "cycle":
        cycles = max(1, int(config.get("cycles", 1)))
        attempts = max(1, int(config.get("retries", 0)) + 1)
        cooldown_seconds = float(config.get("cooldownMs", 0)) / 1000.0
        return cycles * (attempts * initial_watchdog_seconds + cooldown_seconds) + 5.0
    if test_type == "timing":
        # One warm-up connection plus every measured sample.  The firmware
        # also waits 500 ms between samples.
        samples = max(1, int(config.get("samples", 1)))
        return (samples + 1) * initial_watchdog_seconds + samples * 0.5 + 5.0
    return initial_watchdog_seconds


def _activity_watchdog_seconds(config: dict[str, Any], initial_watchdog_seconds: float) -> float:
    """Return the longest acceptable gap between firmware progress events.

    Firmware 1.0.3 emits progress during long waits.  The cycle allowance is
    retained for older firmware, whose configured cooldown was completely
    silent and could otherwise be mistaken for a dead UART reader.
    """
    if config.get("testType") == "cycle":
        return max(
            initial_watchdog_seconds,
            float(config.get("cooldownMs", 0)) / 1000.0 + 5.0,
        )
    return initial_watchdog_seconds


def _watchdog_error_message(
    config: dict[str, Any], *, last_event_type: str, last_stage: str,
    silent_seconds: float, limit_seconds: float, command_expired: bool,
) -> str:
    mode = str(config.get("testType") or "unknown")
    if command_expired:
        return (
            f"ESP32 BLE测试总执行时长超限：模式={mode}，"
            f"最后事件={last_event_type}，最后阶段={last_stage}"
        )
    return (
        f"ESP32在{limit_seconds:.0f}秒内没有返回BLE测试进度：模式={mode}，"
        f"最后事件={last_event_type}，最后阶段={last_stage}，"
        f"已静默{silent_seconds:.1f}秒"
    )


def _new_ble_session_id() -> str:
    """Generate a short, case-insensitive UART session id without collisions."""
    while True:
        session_id = "".join(secrets.choice(_BLE_SESSION_ID_ALPHABET) for _ in range(6))
        if session_id not in _BLE_PERFORMANCE_SESSIONS:
            return session_id


def build_ble_performance_command(body: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    test_type = str(body.get("testType") or "").strip().lower()
    if test_type not in {"timing", "stability", "cycle", "stress", "parametersweep"}:
        raise protocol.ProtocolError("蓝牙性能测试类型仅支持 timing、stability、cycle、stress、parameterSweep")
    port = str(body.get("port") or "").strip().upper()
    if not _COM_PATTERN.fullmatch(port):
        raise protocol.ProtocolError("请选择有效的 ESP32 USB 串口")
    target = str(body.get("target") or "").strip()
    if not 1 <= len(target.encode("utf-8")) <= 32:
        raise protocol.ProtocolError("目标 SN/名称长度必须为 1~32 字节")
    auth_key = parse_auth_key(str(body.get("authKey") or ""))
    baudrate = _integer(body, "baudrate", 1_200, 4_000_000, 115_200)
    scan_timeout_ms = _integer(body, "scanTimeoutMs", 1_000, 120_000, 10_000)
    stage_timeout_ms = _integer(body, "stageTimeoutMs", 1_000, 120_000, 10_000)
    scenario = str(body.get("scenario") or "").strip()
    tx_power_dbm = requested_tx_power_dbm(body)

    command: dict[str, Any] = {
        "command": "run",
        "testType": "parameterSweep" if test_type == "parametersweep" else test_type,
        "target": target,
        "authKeyHex": auth_key.hex().upper(),
        "scanTimeoutMs": scan_timeout_ms,
        "stageTimeoutMs": stage_timeout_ms,
        "txPowerDbm": tx_power_dbm,
        "requireConnectionTxPower": True,
        "rssiIntervalMs": _integer(body, "rssiIntervalMs", 100, 3_600_000, 5_000),
    }
    public_config: dict[str, Any] = {
        "testType": test_type,
        "port": port,
        "baudrate": baudrate,
        "target": target,
        "scanTimeoutMs": scan_timeout_ms,
        "stageTimeoutMs": stage_timeout_ms,
        "scenario": scenario,
        "txPowerDbm": tx_power_dbm,
        "requireConnectionTxPower": True,
        "rssiIntervalMs": command["rssiIntervalMs"],
        "thresholds": body.get("thresholds") if isinstance(body.get("thresholds"), dict) else {},
    }
    if test_type == "timing":
        command["samples"] = _integer(body, "samples", 1, 10_000, 1)
        public_config["samples"] = command["samples"]
    elif test_type == "stability":
        command["durationSeconds"] = _integer(body, "durationSeconds", 1, 604_800, 3_600)
        command["queryIntervalMs"] = _integer(body, "queryIntervalMs", 100, 3_600_000, 5_000)
        business_min_minutes = _integer(body, "businessMinIntervalMinutes", 1, 10_080, 30)
        business_max_minutes = _integer(body, "businessMaxIntervalMinutes", 1, 10_080, 90)
        if business_max_minutes < business_min_minutes:
            raise protocol.ProtocolError("随机业务最大间隔不能小于最小间隔")
        command["businessMinIntervalMs"] = business_min_minutes * 60_000
        command["businessMaxIntervalMs"] = business_max_minutes * 60_000
        command["autoReconnect"] = bool(body.get("autoReconnect", True))
        command["businessTrafficEnabled"] = bool(body.get("businessTrafficEnabled", True))
        public_config.update({key: command[key] for key in ("durationSeconds", "queryIntervalMs", "rssiIntervalMs", "businessTrafficEnabled", "autoReconnect")})
        public_config["businessMinIntervalMinutes"] = business_min_minutes
        public_config["businessMaxIntervalMinutes"] = business_max_minutes
    elif test_type == "cycle":
        command["cycles"] = _integer(body, "cycles", 1, 100_000, 100)
        command["cooldownMs"] = _integer(body, "cooldownMs", 0, 3_600_000, 1_000)
        command["retries"] = _integer(body, "retries", 0, 100, 0)
        public_config.update({key: command[key] for key in ("cycles", "cooldownMs", "retries")})
    elif test_type == "stress":
        command["durationSeconds"] = _integer(body, "durationSeconds", 1, 604_800, 1_800)
        command["autoReconnect"] = bool(body.get("autoReconnect", True))
        public_config.update({key: command[key] for key in ("durationSeconds", "autoReconnect")})
    else:
        command["durationSeconds"] = _integer(body, "durationSeconds", 1, 604_800, 300)
        command["autoReconnect"] = bool(body.get("autoReconnect", True))
        public_config.update({key: command[key] for key in ("durationSeconds", "autoReconnect")})
    return command, public_config


@dataclass
class BlePerformanceSession:
    session_id: str
    command: dict[str, Any]
    config: dict[str, Any]
    created_at: float = field(default_factory=time.time)
    state: str = "starting"
    events: list[dict[str, Any]] = field(default_factory=list)
    transmitted: list[dict[str, Any]] = field(default_factory=list)
    raw_lines: list[str] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    finished_at: float | None = None
    stop_requested: bool = False
    stop_requested_at: float | None = None
    connection: Any = None
    firmware_ready: bool | None = None
    firmware_info: dict[str, Any] = field(default_factory=dict)
    start_barrier: threading.Barrier | None = None
    close_connection_on_finish: bool = False
    run_started_at: float | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)
    thread: threading.Thread | None = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self._run, name=f"ble-performance-{self.session_id}", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        progress_seen = False
        run_resent = False
        try:
            if self.connection is None:
                with _BLE_CONNECTION_LOCK:
                    info = _BLE_CONNECTIONS.get(str(self.config.get("port") or "").upper())
                    self.connection = info["connection"] if info else None
                    firmware_ready = bool(info and info.get("hello"))
                    self.firmware_info = (info or {}).get("hello") or {}
            else:
                firmware_ready = bool(self.firmware_ready)
            if self.connection is None or not getattr(self.connection, "is_open", False):
                raise protocol.ProtocolError("请先在串口区域点击连接ESP32")
            # The connect endpoint already performs and validates the firmware
            # hello handshake. Requiring a second hello here can deadlock on
            # firmware that only emits its startup hello once.
            if not firmware_ready:
                self._wait_for_firmware()
            if self.command.get("requireConnectionTxPower"):
                require_connection_tx_power(self.firmware_info)
            wire_command = {"id": self.session_id, **self.command}
            self._quiesce_firmware()
            if self.start_barrier is not None:
                try:
                    self.start_barrier.wait(timeout=15.0)
                except threading.BrokenBarrierError as exc:
                    raise protocol.ProtocolError("多设备同步启动集合点失败") from exc
            self._write_json(wire_command)
            self.run_started_at = time.time()
            with self.lock:
                self.state = "running"
            # A dead UART reader must not leave the page in “正在启动/运行中”
            # forever.  Timing/cycle emit stages continuously, whereas
            # stability/stress can legitimately stay quiet until the configured
            # duration completes, so their watchdog must cover that duration.
            # The worst silent stretch inside one stage chain is the auth
            # stage: two write+notify round trips ≈ 4 × stageTimeoutMs.
            initial_watchdog_seconds = max(
                8.0,
                float(self.config.get("scanTimeoutMs", 10_000)) / 1000.0
                + 4.0 * float(self.config.get("stageTimeoutMs", 10_000)) / 1000.0
                + 5.0,
            )
            command_watchdog_seconds = _command_watchdog_seconds(self.config, initial_watchdog_seconds)
            activity_watchdog_seconds = _activity_watchdog_seconds(self.config, initial_watchdog_seconds)
            now = time.monotonic()
            command_deadline = now + command_watchdog_seconds
            last_activity_at = now
            activity_deadline = now + activity_watchdog_seconds
            last_event_type = "none"
            last_stage = "等待ESP32启动测试"
            while True:
                raw = self.connection.readline()
                if not raw:
                    if self.stop_requested and self.stop_requested_at and time.monotonic() - self.stop_requested_at > 5:
                        with self.lock:
                            self.state = "stopped"
                        break
                    now = time.monotonic()
                    command_expired = now >= command_deadline
                    if command_expired or now >= activity_deadline:
                        raise protocol.ProtocolError(_watchdog_error_message(
                            self.config,
                            last_event_type=last_event_type,
                            last_stage=last_stage,
                            silent_seconds=now - last_activity_at,
                            limit_seconds=activity_watchdog_seconds,
                            command_expired=command_expired,
                        ))
                    continue
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                with self.lock:
                    self.raw_lines.append(line)
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get("id") not in {None, self.session_id}:
                    continue
                last_event_type = str(event.get("type") or "unknown")
                if event.get("stage"):
                    last_stage = str(event["stage"])
                safe_event = dict(event)
                safe_event.pop("authKeyHex", None)
                with self.lock:
                    self.events.append(safe_event)
                if event.get("type") in _PROGRESS_EVENT_TYPES:
                    last_activity_at = time.monotonic()
                    activity_deadline = last_activity_at + activity_watchdog_seconds
                if event.get("type") == "progress":
                    progress_seen = True
                if event.get("type") == "result":
                    status = str(event.get("status") or "completed")
                    summary = event.get("summary")
                    with self.lock:
                        from automation.performance_reporting import summarize_ble_performance_events
                        self.summary = summarize_ble_performance_events(
                            self.config["testType"], summary if isinstance(summary, dict) else {}, self.events
                        )
                        self.summary.setdefault("requestedTxPowerDbm", self.config.get("txPowerDbm"))
                        self.summary["connectionTxPowerRequired"] = bool(self.command.get("requireConnectionTxPower"))
                        if self.summary["connectionTxPowerRequired"] and not self.summary.get("txPowerVerified") and status == "completed":
                            status = "failed"
                            self.error = "ESP32 未确认连接发射功率，不能将本次测试视为已按指定功率执行"
                        self.state = status if status in _TERMINAL_STATES else "completed"
                    from automation.performance_reporting import evaluate_ble_result
                    evaluation = evaluate_ble_result(self.config["testType"], self.summary, self.config.get("thresholds"))
                    try:
                        self._write_json({"command": "led", "color": "green" if evaluation["passed"] and self.state == "completed" else "red"})
                    except Exception:
                        pass
                    break
                if event.get("type") == "error":
                    if event.get("code") == -3 and not progress_seen and not run_resent:
                        # The previous firmware test was still unwinding when
                        # this run arrived.  Stop it, drain its final events
                        # and resend the run once instead of failing the new
                        # session outright.
                        run_resent = True
                        self._quiesce_firmware()
                        self._write_json(wire_command)
                        command_deadline = time.monotonic() + command_watchdog_seconds
                        last_activity_at = time.monotonic()
                        activity_deadline = last_activity_at + activity_watchdog_seconds
                        continue
                    with self.lock:
                        self.error = str(event.get("message") or "ESP32 固件返回错误")
                    # A run rejection occurs before the firmware has entered a
                    # test stage (for example, its previous task is still
                    # cleaning up).  Finish this browser session immediately
                    # instead of leaving it in “正在启动” until a second timeout.
                    if not progress_seen:
                        raise protocol.ProtocolError(self.error)
        except Exception as exc:
            if self.run_started_at is not None:
                self._signal_failure_to_firmware()
            with self.lock:
                self.error = str(exc)
                self.state = "stopped" if self.stop_requested else "failed"
        finally:
            from automation.performance_reporting import summarize_ble_performance_events
            with self.lock:
                self.summary = summarize_ble_performance_events(self.config["testType"], self.summary, self.events)
                self.summary.setdefault("requestedTxPowerDbm", self.config.get("txPowerDbm"))
                self.summary["connectionTxPowerRequired"] = bool(self.command.get("requireConnectionTxPower"))
            self.finished_at = time.time()
            if self.close_connection_on_finish and self.connection is not None:
                try:
                    self.connection.close()
                except Exception:
                    pass
            release_ble_resources(self.session_id)

    def _write_json(self, payload: dict[str, Any]) -> None:
        safe_payload = {key: value for key, value in payload.items() if key != "authKeyHex"}
        with self.lock:
            self.transmitted.append(safe_payload)
        self.connection.write((json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8"))
        self.connection.flush()

    def _signal_failure_to_firmware(self) -> None:
        """Make a host-side timeout visible on the actual ESP32 board too."""
        connection = self.connection
        if connection is None or not getattr(connection, "is_open", False):
            return
        try:
            self._write_json({"command": "stop", "id": self.session_id})
            self._write_json({"command": "led", "color": "red"})
        except Exception:
            pass

    def _quiesce_firmware(self, timeout: float = 4.0) -> None:
        """Stop any leftover firmware test and drain its trailing events.

        A previous session that ended on a host-side timeout leaves the
        firmware test running; without this cleanup the new run is rejected
        as busy and, on older firmware where the rejection carried the old
        session id, the page stayed in “正在启动” until the watchdog fired.
        Drained lines go to raw_lines only — they belong to the old session.
        """
        connection = self.connection
        if connection is None or not getattr(connection, "is_open", False):
            return
        try:
            self._write_json({"command": "stop"})
        except Exception:
            return
        deadline = time.monotonic() + timeout
        quiet_after: float | None = None
        while time.monotonic() < deadline:
            raw = connection.readline()
            if not raw:
                if quiet_after is not None and time.monotonic() >= quiet_after:
                    return
                continue
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            with self.lock:
                self.raw_lines.append(line)
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            event_type = event.get("type")
            if event_type in {"result", "error"}:
                # Final event of the leftover test; a short quiet period lets
                # trailing ack/led frames drain before the new run starts.
                quiet_after = time.monotonic() + 0.3
            elif event_type == "ack" and event.get("command") == "stop" and quiet_after is None:
                quiet_after = time.monotonic() + 0.6

    def _wait_for_firmware(self) -> None:
        event = _wait_for_hello(self.connection, 8)
        if event is None:
            raise protocol.ProtocolError("8秒内未确认ESP32串口命令接收就绪，请检查固件启动日志和USB串口")
        with self.lock:
            self.events.append(event)
            self.firmware_info = event

    def stop(self) -> None:
        self.stop_requested = True
        self.stop_requested_at = time.monotonic()
        connection = self.connection
        if connection and getattr(connection, "is_open", False):
            try:
                self._write_json({"command": "stop", "id": self.session_id})
            except Exception:
                return

    def payload(self, cursor: int, transmitted_cursor: int = 0) -> dict[str, Any]:
        with self.lock:
            cursor = max(0, min(cursor, len(self.events)))
            transmitted_cursor = max(0, min(transmitted_cursor, len(self.transmitted)))
            payload: dict[str, Any] = {
                "ok": True,
                "sessionId": self.session_id,
                "state": self.state,
                "cursor": len(self.events),
                "events": self.events[cursor:],
                "transmittedCursor": len(self.transmitted),
                "transmitted": self.transmitted[transmitted_cursor:],
                "error": self.error,
                "config": self.config,
            }
            if self.state in _TERMINAL_STATES:
                payload["record"] = self.record()
            return payload

    def record(self) -> dict[str, Any]:
        from automation.performance_reporting import evaluate_ble_result
        return {
            "id": self.session_id,
            "kind": "ble-performance",
            "testType": self.config["testType"],
            "status": self.state,
            "config": self.config,
            "elapsedSeconds": round((self.finished_at or time.time()) - self.created_at, 3),
            "summary": self.summary,
            "evaluation": evaluate_ble_result(self.config["testType"], self.summary, self.config.get("thresholds")),
            "events": list(self.events),
            "transmitted": list(self.transmitted),
            "error": self.error,
        }


_BLE_PERFORMANCE_SESSIONS: dict[str, BlePerformanceSession] = {}
_BLE_PERFORMANCE_LOCK = threading.Lock()
_BLE_CONNECTIONS: dict[str, dict[str, Any]] = {}
_BLE_CONNECTION_LOCK = threading.Lock()


def _wait_for_hello(connection: Any, timeout: float) -> dict[str, Any] | None:
    """Handshake across boards that reset when the USB-UART handle opens.

    Opening the FTDI port can toggle reset, so a single hello written
    immediately after ``Serial(...)`` is often consumed while the bootloader
    is still printing.  Retry at a low rate while draining boot text; this
    keeps the API deterministic without treating boot logs as protocol data.
    """
    deadline = time.monotonic() + timeout
    next_probe = 0.0
    hello_seen = False
    confirmation_sent = False
    while time.monotonic() < deadline:
        now = time.monotonic()
        if now >= next_probe:
            try:
                connection.write(b'{"command":"hello"}\n')
                connection.flush()
            except Exception:
                return None
            next_probe = now + 0.75
            confirmation_sent = hello_seen
        raw = connection.readline()
        if not raw:
            continue
        try:
            event = json.loads(raw.decode("utf-8", errors="replace").strip())
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(event, dict) and event.get("type") == "hello":
            # Startup hello precedes offline_init() and UART RX installation.
            # Only a reply to a subsequent probe confirms console readiness.
            try:
                connection.reset_input_buffer()
            except Exception:
                pass
            if confirmation_sent:
                return {k: v for k, v in event.items() if k != "authKeyHex"}
            hello_seen = True
            next_probe = time.monotonic() + 0.75
    return None


def _connect_ble_performance(body: dict[str, Any], *, allowed_owner: str | None = None) -> dict[str, Any]:
    port = str(body.get("port") or "").strip().upper()
    if not _COM_PATTERN.fullmatch(port):
        raise protocol.ProtocolError("请选择有效的ESP32 USB串口")
    baudrate = _integer(body, "baudrate", 1_200, 4_000_000, 115_200)
    serial, _list_ports = serial_modules()
    lease = next((item for item in ble_resource_snapshot().values() if port in item.ports), None)
    if lease and lease.owner != allowed_owner:
        raise protocol.ProtocolError(f"{port} 正由另一项测试占用")
    with _BLE_PERFORMANCE_LOCK:
        if any(session.state not in _TERMINAL_STATES and str(session.config.get("port") or "").upper() == port
               for session in _BLE_PERFORMANCE_SESSIONS.values()):
            raise protocol.ProtocolError(f"{port} 正由另一项测试占用")
    with _BLE_CONNECTION_LOCK:
        existing = _BLE_CONNECTIONS.get(port)
        if existing and getattr(existing.get("connection"), "is_open", False):
            if existing.get("baudrate") == baudrate:
                # The page can lose its state while the process still owns a
                # live handle.  Validate the handle with a real firmware hello
                # before reporting connected; a stale handle is closed and
                # replaced below instead of forcing a USB replug.
                try:
                    existing["connection"].reset_input_buffer()
                    hello = _wait_for_hello(existing["connection"], 4.0)
                    if hello is not None:
                        existing["hello"] = hello
                        return {"ok": True, "connected": True, "port": port, "baudrate": baudrate}
                except Exception:
                    pass
            try:
                existing["connection"].close()
            except Exception:
                pass
            _BLE_CONNECTIONS.pop(port, None)
        try:
            connection = serial.Serial(port=port, baudrate=baudrate, timeout=0.25, write_timeout=2, dsrdtr=False, rtscts=False)
            connection.dtr = False
            connection.rts = False
            connection.reset_input_buffer()
            hello = _wait_for_hello(connection, 8.0)
            if hello is None:
                connection.close()
                raise protocol.ProtocolError("8秒内未确认ESP32串口命令接收就绪，请检查固件启动日志和USB串口")
            info = {"port": port, "baudrate": baudrate, "hello": hello, "connectedAt": time.time(), "connection": connection}
            _BLE_CONNECTIONS[port] = info
            return {"ok": True, "connected": True, **{k: v for k, v in info.items() if k != "connection"}}
        except Exception:
            raise


def disconnect_ble_performance(_body: dict[str, Any]) -> dict[str, Any]:
    requested_port = str((_body or {}).get("port") or "").strip().upper()
    with _BLE_PERFORMANCE_LOCK:
        sessions = [session for session in _BLE_PERFORMANCE_SESSIONS.values()
                    if not requested_port or str(session.config.get("port") or "").upper() == requested_port]
        if requested_port and any(session.state not in _TERMINAL_STATES for session in sessions):
            raise protocol.ProtocolError(f"{requested_port} 正由正在运行的测试占用，不能断开")
    for session in sessions:
        if session.state not in _TERMINAL_STATES:
            session.stop_requested = True
            session.stop_requested_at = time.monotonic()
    with _BLE_CONNECTION_LOCK:
        selected = [(requested_port, _BLE_CONNECTIONS.pop(requested_port))] if requested_port in _BLE_CONNECTIONS else list(_BLE_CONNECTIONS.items()) if not requested_port else []
        if not requested_port:
            _BLE_CONNECTIONS.clear()
    for port, info in selected:
        connection = info.get("connection")
        if connection is None:
            continue
        try:
            connection.write(b'{"command":"stop"}\n')
            connection.flush()
        except Exception:
            pass
        try:
            # Explicitly clear the board LED before releasing the serial handle.
            # This also works when the browser disconnects after a completed test.
            connection.reset_input_buffer()
            connection.write(b'{"command":"led","color":"off"}\n')
            connection.flush()
            # Give the firmware a short, bounded window to consume the command
            # and acknowledge it before closing the OS handle.  Closing
            # immediately after write can drop the final UART bytes on some
            # USB-UART bridges, leaving the status LED in its previous color.
            deadline = time.monotonic() + 0.8
            while time.monotonic() < deadline:
                raw = connection.readline()
                if not raw:
                    continue
                try:
                    event = json.loads(raw.decode("utf-8", errors="replace").strip())
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if isinstance(event, dict) and event.get("type") == "led" and event.get("color") == "off" and event.get("status") == "ok":
                    break
        except Exception:
            pass
        try:
            connection.close()
        except Exception:
            pass
    return {"ok": True, "connected": False, **({"port": requested_port} if requested_port else {})}


def connect_ble_performance(body: dict[str, Any]) -> dict[str, Any]:
    return _connect_ble_performance(body)


def ble_performance_connection_status(_body: dict[str, Any]) -> dict[str, Any]:
    with _BLE_CONNECTION_LOCK:
        port = str((_body or {}).get("port") or "").strip().upper()
        info = _BLE_CONNECTIONS.get(port) if port else next(iter(_BLE_CONNECTIONS.values()), None)
        return {"ok": True, "connected": bool(info and getattr(info.get("connection"), "is_open", False)), **({k:v for k,v in (info or {}).items() if k != "connection"})}


def prepare_ble_performance_for_multi_device() -> None:
    """Release the single-device UART before multi-device sessions take ownership."""
    with _BLE_PERFORMANCE_LOCK:
        if any(session.state not in _TERMINAL_STATES for session in _BLE_PERFORMANCE_SESSIONS.values()):
            raise protocol.ProtocolError("单设备 BLE 性能测试正在运行，请先停止后再启动多设备测试")
    disconnect_ble_performance({})


# Ensure a normal service restart releases the OS serial handle even when the
# browser never clicked “断开ESP32”.
atexit.register(disconnect_ble_performance, {})


def start_ble_performance(body: dict[str, Any]) -> dict[str, Any]:
    command, config = build_ble_performance_command(body)
    session_id = _new_ble_session_id()
    owner = session_id
    try:
        reserve_ble_resources(owner, [config["port"]], [config["target"]])
    except RuntimeError as exc:
        raise protocol.ProtocolError(str(exc)) from exc
    # A browser refresh or service restart can leave a cached "connected"
    # flag while the Python process owns a stale serial handle.  Validate the
    # handle with a real hello immediately before starting the test; if it is
    # stale, close and transparently reopen the selected port once.
    with _BLE_CONNECTION_LOCK:
        info = _BLE_CONNECTIONS.get(config["port"])
        current = info.get("connection") if info else None
        same_port = bool(
            current is not None
            and getattr(current, "is_open", False)
            and info.get("baudrate") == config["baudrate"]
        )
        healthy = False
        if same_port:
            try:
                current.reset_input_buffer()
                hello = _wait_for_hello(current, 2.5)
                if hello is not None:
                    info["hello"] = hello
                    healthy = True
            except Exception:
                healthy = False
        if not healthy:
            if current is not None:
                try:
                    current.close()
                except Exception:
                    pass
            _BLE_CONNECTIONS.pop(config["port"], None)
    if not healthy:
        try:
            _connect_ble_performance({"port": config["port"], "baudrate": config["baudrate"]}, allowed_owner=session_id)
        except Exception as exc:
            release_ble_resources(owner)
            raise protocol.ProtocolError("ESP32串口连接已失效，请重新连接ESP32后再开始测试") from exc
    # Drain any previous session threads so they do not race with the new one
    # for UART RX or hold the firmware busy while we send the next run command.
    with _BLE_PERFORMANCE_LOCK:
        for old_session in list(_BLE_PERFORMANCE_SESSIONS.values()):
            if old_session.state in _TERMINAL_STATES:
                continue
            if old_session.config.get("port") == config.get("port"):
                old_session.stop()
    with _BLE_PERFORMANCE_LOCK:
        session = BlePerformanceSession(session_id, command, config)
        _BLE_PERFORMANCE_SESSIONS[session_id] = session
    try:
        session.start()
    except Exception:
        release_ble_resources(session_id)
        with _BLE_PERFORMANCE_LOCK:
            _BLE_PERFORMANCE_SESSIONS.pop(session_id, None)
        raise
    return {"ok": True, "sessionId": session_id, "config": config}


def _session(body: dict[str, Any]) -> BlePerformanceSession:
    session_id = str(body.get("sessionId") or "").strip()
    with _BLE_PERFORMANCE_LOCK:
        session = _BLE_PERFORMANCE_SESSIONS.get(session_id)
    if not session:
        raise protocol.ProtocolError("蓝牙性能测试会话不存在")
    return session


def poll_ble_performance(body: dict[str, Any]) -> dict[str, Any]:
    try:
        cursor = int(body.get("cursor", 0))
    except (TypeError, ValueError) as exc:
        raise protocol.ProtocolError("cursor 必须是整数") from exc
    try:
        transmitted_cursor = int(body.get("transmittedCursor", 0))
    except (TypeError, ValueError) as exc:
        raise protocol.ProtocolError("transmittedCursor 必须是整数") from exc
    return _session(body).payload(cursor, transmitted_cursor)


def stop_ble_performance(body: dict[str, Any]) -> dict[str, Any]:
    session = _session(body)
    session.stop()
    return {"ok": True, "sessionId": session.session_id, "state": "stopping"}

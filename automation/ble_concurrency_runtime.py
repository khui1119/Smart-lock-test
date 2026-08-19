from __future__ import annotations

import json
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import mqtt_protocol as protocol
from automation.ble_performance_runtime import BLE_TX_POWER_DBM, _wait_for_hello
from automation.ble_runtime import parse_auth_key
from automation.serial_support import serial_modules


TERMINAL = {"completed", "failed", "stopped"}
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
    tx_power_dbm = _integer(body, "txPowerDbm", -24, 20, 9)
    if tx_power_dbm not in BLE_TX_POWER_DBM:
        raise protocol.ProtocolError(
            "txPowerDbm 仅支持 -24/-21/-18/-15/-12/-9/-6/-3/0/"
            "+3/+6/+9/+12/+15/+18/+20 dBm"
        )
    return {
        "testType": "ble-concurrency", "ports": ports,
        "stages": list(range(1, len(ports) + 1)), "baudrate": _integer(body, "baudrate", 1200, 4_000_000, 115200),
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
    finished_at: float | None = None

    def start(self) -> None: threading.Thread(target=self._run, daemon=True).start()
    def emit(self, event: dict[str, Any]) -> None:
        with LOCK: self.events.append(event)

    def _run(self) -> None:
        stage_results = []
        try:
            self.state = "running"
            for stage in self.config["stages"]:
                if self.stop_event.is_set(): break
                self.emit({"type": "concurrency-stage", "concurrency": stage, "status": "starting"})
                results: list[dict[str, Any]] = []
                threads = [threading.Thread(target=self._run_board, args=(port, stage, results), daemon=True) for port in self.config["ports"][:stage]]
                started = time.monotonic()
                for thread in threads: thread.start()
                for thread in threads: thread.join(timeout=self.config["stageDurationSeconds"] + self.config["scanTimeoutMs"] / 1000 + self.config["stageTimeoutMs"] / 1000 + 15)
                finished = time.monotonic()
                rssi = [float(value) for result in results for value in result.get("rssi", [])]
                query_ok = sum(int(result.get("querySucceeded") or 0) for result in results)
                query_failed = sum(int(result.get("queryFailed") or 0) for result in results)
                stage_result = {
                    "concurrency": stage, "durationSeconds": round(finished - started, 3), "clients": results,
                    "clientsSucceeded": sum(result.get("status") == "completed" for result in results),
                    "clientsFailed": stage - sum(result.get("status") == "completed" for result in results),
                    "querySucceeded": query_ok, "queryFailed": query_failed,
                    "lossPercent": round(query_failed * 100 / (query_ok + query_failed), 3) if query_ok + query_failed else 100.0,
                    "rssiMin": min(rssi) if rssi else None, "rssiAverage": round(sum(rssi) / len(rssi), 3) if rssi else None,
                    "rssiMax": max(rssi) if rssi else None,
                }
                stage_results.append(stage_result); self.emit({"type": "concurrency-stage", "status": "completed", **stage_result})
            all_rssi = [value for stage in stage_results for client in stage["clients"] for value in client.get("rssi", [])]
            self.summary = {
                "stages": stage_results, "stagesCompleted": len(stage_results),
                "clientsSucceeded": sum(stage["clientsSucceeded"] for stage in stage_results),
                "clientsFailed": sum(stage["clientsFailed"] for stage in stage_results),
                "querySucceeded": sum(stage["querySucceeded"] for stage in stage_results),
                "queryFailed": sum(stage["queryFailed"] for stage in stage_results),
                "rssiMin": min(all_rssi) if all_rssi else None,
                "rssiAverage": round(sum(all_rssi) / len(all_rssi), 3) if all_rssi else None,
                "rssiMax": max(all_rssi) if all_rssi else None,
            }
            total = self.summary["querySucceeded"] + self.summary["queryFailed"]
            self.summary["lossPercent"] = round(self.summary["queryFailed"] * 100 / total, 3) if total else 100.0
            self.state = "stopped" if self.stop_event.is_set() else "completed"
        except Exception as exc:
            self.error = str(exc); self.state = "failed"
        finally:
            self.finished_at = time.time(); self._close_connections()

    def _run_board(self, port: str, stage: int, output: list[dict[str, Any]]) -> None:
        serial, _ = serial_modules(); connection = None; rssi: list[float] = []
        result: dict[str, Any] = {"port": port, "status": "failed", "querySucceeded": 0, "queryFailed": 0, "rssi": rssi}
        board_id = f"{self.session_id}-{stage}-{port}"
        try:
            connection = serial.Serial(port=port, baudrate=self.config["baudrate"], timeout=.25, write_timeout=2, dsrdtr=False, rtscts=False)
            self.connections.append(connection); connection.dtr = False; connection.rts = False; connection.reset_input_buffer()
            if _wait_for_hello(connection, 8) is None: raise protocol.ProtocolError("未收到 ESP32 hello")
            command = {"command": "run", "id": board_id, "testType": "stability", "target": self.config["target"],
                       "authKeyHex": self.config["authKeyHex"], "durationSeconds": self.config["stageDurationSeconds"],
                       "queryIntervalMs": self.config["queryIntervalMs"], "rssiIntervalMs": self.config["rssiIntervalMs"],
                       "autoReconnect": True, "scanTimeoutMs": self.config["scanTimeoutMs"], "stageTimeoutMs": self.config["stageTimeoutMs"],
                       "businessTrafficEnabled": False,
                       "txPowerDbm": self.config["txPowerDbm"]}
            connection.write((json.dumps(command, separators=(",", ":")) + "\n").encode()); connection.flush()
            self.emit({"type": "client-send", "port": port, "concurrency": stage, "command": {key: value for key, value in command.items() if key != "authKeyHex"}})
            deadline = time.monotonic() + self.config["stageDurationSeconds"] + self.config["scanTimeoutMs"] / 1000 + self.config["stageTimeoutMs"] / 1000 + 10
            while time.monotonic() < deadline and not self.stop_event.is_set():
                raw = connection.readline()
                if not raw: continue
                try: event = json.loads(raw.decode("utf-8", errors="replace"))
                except json.JSONDecodeError: continue
                if not isinstance(event, dict) or event.get("id") != board_id: continue
                self.emit({"type": "client-receive", "port": port, "concurrency": stage, "event": event})
                if event.get("type") == "rssi": rssi.append(float(event["value"]))
                if event.get("type") == "result":
                    result.update(event.get("summary") or {}); result["status"] = str(event.get("status") or "completed"); break
                if event.get("type") == "error": result["error"] = event.get("message")
            if self.stop_event.is_set(): result["status"] = "stopped"
        except Exception as exc: result["error"] = str(exc)
        finally:
            if connection:
                try:
                    if self.stop_event.is_set(): connection.write((json.dumps({"command": "stop", "id": board_id}) + "\n").encode())
                    connection.close()
                except Exception: pass
            output.append(result)

    def _close_connections(self) -> None:
        for connection in self.connections:
            try: connection.close()
            except Exception: pass
        self.connections.clear()

    def stop(self) -> None: self.stop_event.set()
    def payload(self, cursor: int) -> dict[str, Any]:
        cursor = max(0, min(cursor, len(self.events)))
        payload = {"ok": True, "sessionId": self.session_id, "state": self.state, "cursor": len(self.events), "events": self.events[cursor:], "error": self.error, "config": {**self.config, "authKeyHex": "[REDACTED]"}}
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
    with LOCK:
        if any(session.state not in TERMINAL for session in SESSIONS.values()): raise protocol.ProtocolError("已有 BLE 三客户端并发测试正在运行")
        session = BleConcurrencySession(session_id, config); SESSIONS[session_id] = session
    session.start(); return {"ok": True, "sessionId": session_id, "config": {**config, "authKeyHex": "[REDACTED]"}}


def _session(body: dict[str, Any]) -> BleConcurrencySession:
    session = SESSIONS.get(str(body.get("sessionId") or ""))
    if not session: raise protocol.ProtocolError("BLE 三客户端并发测试会话不存在")
    return session


def poll_ble_concurrency(body: dict[str, Any]) -> dict[str, Any]: return _session(body).payload(int(body.get("cursor", 0)))
def stop_ble_concurrency(body: dict[str, Any]) -> dict[str, Any]:
    session = _session(body); session.stop(); return {"ok": True, "sessionId": session.session_id, "state": "stopping"}

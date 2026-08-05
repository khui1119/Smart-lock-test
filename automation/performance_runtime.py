from __future__ import annotations

import ipaddress
import locale
import math
import re
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import mqtt_protocol as protocol
from automation.serial_support import prepare_da16200_iperf, stop_da16200_iperf


_BANDWIDTH_PATTERN = re.compile(r"^[1-9]\d*(?:\.\d+)?[KMG]?$", re.IGNORECASE)
_PING_RTT_PATTERN = re.compile(r"(?:time|时间)([=<])\s*(\d+(?:\.\d+)?)\s*ms", re.IGNORECASE)
_IPERF_RATE_PATTERN = re.compile(r"([0-9.]+)\s+([KMG]?bits/sec)", re.IGNORECASE)
_IPERF_UDP_PATTERN = re.compile(
    r"([0-9.]+)\s*ms\s+(\d+)\s*/\s*(\d+)\s*\(([0-9.]+)%\)",
    re.IGNORECASE,
)


def _integer(body: dict[str, Any], key: str, minimum: int, maximum: int) -> int:
    try:
        value = int(str(body.get(key)))
    except (TypeError, ValueError) as exc:
        raise protocol.ProtocolError(f"{key} 必须是整数") from exc
    if not minimum <= value <= maximum:
        raise protocol.ProtocolError(f"{key} 必须在 {minimum}~{maximum} 之间")
    return value


def _ipv4(body: dict[str, Any]) -> str:
    value = str(body.get("host") or "").strip()
    try:
        address = ipaddress.ip_address(value)
    except ValueError as exc:
        raise protocol.ProtocolError("目标IP格式错误") from exc
    if address.version != 4:
        raise protocol.ProtocolError("首版仅支持IPv4目标")
    return str(address)


def _iperf_executable(body: dict[str, Any]) -> str:
    configured = str(body.get("iperfPath") or "").strip()
    executable = configured or shutil.which("iperf")
    if not executable:
        raise protocol.ProtocolError("未找到iperf2，请安装iperf2或配置iperfPath")
    if configured and not shutil.which(configured):
        from pathlib import Path

        if not Path(configured).is_file():
            raise protocol.ProtocolError("iperfPath文件不存在")
    return executable


def build_wifi_command(body: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    test_type = str(body.get("testType") or "").strip().lower()
    host = _ipv4(body)
    scenario = str(body.get("scenario") or "").strip()
    if test_type == "ping":
        size = _integer(body, "size", 0, 65500)
        count = _integer(body, "count", 1, 100000)
        timeout = _integer(body, "timeoutMs", 100, 60000)
        command = ["ping", host, "-l", str(size), "-n", str(count), "-w", str(timeout)]
        config = {"host": host, "size": size, "count": count, "timeoutMs": timeout}
    elif test_type in {"tcp", "udp", "stress"}:
        port = _integer(body, "port", 1, 65535)
        duration = _integer(body, "duration", 1, 86400)
        interval = _integer(body, "interval", 1, 60)
        command = [_iperf_executable(body), "-c", host]
        if test_type == "udp":
            bandwidth = str(body.get("bandwidth") or "").strip().upper()
            if not _BANDWIDTH_PATTERN.fullmatch(bandwidth):
                raise protocol.ProtocolError("bandwidth格式错误，例如5M或500K")
            length = _integer(body, "length", 1, 65507)
            command.extend(["-u", "-p", str(port), "-b", bandwidth, "-l", str(length)])
            config = {
                "host": host,
                "port": port,
                "bandwidth": bandwidth,
                "length": length,
                "duration": duration,
                "interval": interval,
            }
        else:
            parallel = _integer(body, "parallel", 1, 32)
            command.extend(["-p", str(port), "-P", str(parallel)])
            config = {
                "host": host,
                "port": port,
                "parallel": parallel,
                "duration": duration,
                "interval": interval,
            }
        command.extend(["-t", str(duration), "-i", str(interval)])
        if test_type == "stress":
            ping_size = _integer(body, "pingSize", 0, 65500)
            ping_timeout = _integer(body, "pingTimeoutMs", 100, 60000)
            ping_count = _integer(body, "pingCount", 1, 100000)
            config.update(
                {
                    "pingSize": ping_size,
                    "pingTimeoutMs": ping_timeout,
                    "pingCount": ping_count,
                    "pingCommand": [
                        "ping",
                        host,
                        "-l",
                        str(ping_size),
                        "-n",
                        str(ping_count),
                        "-w",
                        str(ping_timeout),
                    ],
                }
            )
    else:
        raise protocol.ProtocolError("首版仅支持ping、tcp、udp、stress")
    ttl = body.get("ttl") or {}
    config["ttl"] = {
        "enabled": bool(ttl.get("enabled")),
        "port": str(ttl.get("port") or "").strip(),
        "baudrate": ttl.get("baudrate"),
    }
    config["scenario"] = scenario
    return command, {"testType": test_type, **config}


def _decode_line(raw: bytes) -> str:
    preferred = locale.getpreferredencoding(False) or "utf-8"
    for encoding in (preferred, "utf-8", "gb18030"):
        try:
            return raw.decode(encoding).rstrip("\r\n")
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace").rstrip("\r\n")


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(percentile * len(ordered)) - 1)
    return round(ordered[index], 3)


def summarize_wifi_result(test_type: str, config: dict[str, Any], lines: list[str], exit_code: int) -> dict[str, Any]:
    if test_type == "ping":
        samples = [
            float(match.group(2)) / 2 if match.group(1) == "<" else float(match.group(2))
            for line in lines
            for match in [_PING_RTT_PATTERN.search(line)]
            if match
        ]
        requested = int(config["count"])
        received = len(samples)
        return {
            "exitCode": exit_code,
            "sent": requested,
            "received": received,
            "lost": max(0, requested - received),
            "lossPercent": round(max(0, requested - received) * 100 / requested, 3),
            "minMs": min(samples) if samples else None,
            "averageMs": round(sum(samples) / received, 3) if samples else None,
            "maxMs": max(samples) if samples else None,
            "p50Ms": _percentile(samples, 0.50),
            "p95Ms": _percentile(samples, 0.95),
            "p99Ms": _percentile(samples, 0.99),
        }
    if test_type == "stress":
        ping_lines = [line.removeprefix("[ping] ") for line in lines if line.startswith("[ping] ")]
        iperf_lines = [line.removeprefix("[iperf] ") for line in lines if line.startswith("[iperf] ")]
        return {
            "exitCode": exit_code,
            "ping": summarize_wifi_result("ping", {"count": config["pingCount"]}, ping_lines, exit_code),
            "tcp": summarize_wifi_result("tcp", config, iperf_lines, exit_code),
        }
    rate_matches = [
        {"value": float(match.group(1)), "unit": match.group(2)}
        for line in lines
        for match in [_IPERF_RATE_PATTERN.search(line)]
        if match
    ]
    summary: dict[str, Any] = {"exitCode": exit_code, "lastRate": rate_matches[-1] if rate_matches else None}
    if test_type == "udp":
        udp_matches = [match for line in lines for match in [_IPERF_UDP_PATTERN.search(line)] if match]
        if udp_matches:
            last = udp_matches[-1]
            summary.update(
                {
                    "jitterMs": float(last.group(1)),
                    "lostDatagrams": int(last.group(2)),
                    "totalDatagrams": int(last.group(3)),
                    "lossPercent": float(last.group(4)),
                }
            )
    return summary


@dataclass
class WifiPerformanceSession:
    session_id: str
    command: list[str]
    config: dict[str, Any]
    created_at: float = field(default_factory=time.time)
    lines: list[str] = field(default_factory=list)
    state: str = "starting"
    error: str | None = None
    exit_code: int | None = None
    process: subprocess.Popen[bytes] | None = None
    secondary_process: subprocess.Popen[bytes] | None = None
    finished_at: float | None = None
    stop_requested: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)

    def start(self) -> None:
        threading.Thread(target=self._run, name=f"wifi-performance-{self.session_id}", daemon=True).start()

    def _run(self) -> None:
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            if self.config["testType"] in {"tcp", "stress"}:
                setup_lines = prepare_da16200_iperf(self.config, udp=False)
                with self.lock:
                    self.lines.extend(setup_lines)
            elif self.config["testType"] == "udp":
                setup_lines = prepare_da16200_iperf(self.config, udp=True)
                with self.lock:
                    self.lines.extend(setup_lines)
            self.process = subprocess.Popen(
                self.command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                creationflags=creation_flags,
            )
            with self.lock:
                self.state = "running"
            if self.config["testType"] == "stress":
                self.secondary_process = subprocess.Popen(
                    self.config["pingCommand"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    creationflags=creation_flags,
                )
                readers = [
                    threading.Thread(target=self._capture, args=(self.process, "iperf"), daemon=True),
                    threading.Thread(target=self._capture, args=(self.secondary_process, "ping"), daemon=True),
                ]
                for reader in readers:
                    reader.start()
                for reader in readers:
                    reader.join()
                codes = [self.process.wait(), self.secondary_process.wait()]
                self.exit_code = next((code for code in codes if code != 0), 0)
            else:
                self._capture(self.process, "")
                self.exit_code = self.process.wait()
            with self.lock:
                self.state = "stopped" if self.stop_requested else ("completed" if self.exit_code == 0 else "failed")
        except Exception as exc:
            with self.lock:
                self.error = str(exc)
                self.state = "failed"
        finally:
            self.finished_at = time.time()

    def _capture(self, process: subprocess.Popen[bytes], label: str) -> None:
        assert process.stdout is not None
        for raw_line in iter(process.stdout.readline, b""):
            line = _decode_line(raw_line)
            if line:
                with self.lock:
                    self.lines.append(f"[{label}] {line}" if label else line)

    def stop(self) -> None:
        with self.lock:
            self.stop_requested = True
            process = self.process
            secondary_process = self.secondary_process
        for candidate in (process, secondary_process):
            if candidate and candidate.poll() is None:
                candidate.terminate()
        stop_da16200_iperf(self.config)

    def payload(self, cursor: int = 0) -> dict[str, Any]:
        with self.lock:
            cursor = max(0, min(cursor, len(self.lines)))
            new_lines = self.lines[cursor:]
            payload = {
                "ok": True,
                "sessionId": self.session_id,
                "state": self.state,
                "cursor": len(self.lines),
                "lines": new_lines,
                "error": self.error,
                "command": subprocess.list2cmdline(self.command),
                "secondaryCommand": subprocess.list2cmdline(self.config["pingCommand"])
                if self.config["testType"] == "stress"
                else "",
                "config": self.config,
            }
            if self.state in {"completed", "failed", "stopped"}:
                payload["record"] = self.record()
            return payload

    def record(self) -> dict[str, Any]:
        elapsed = (self.finished_at or time.time()) - self.created_at
        return {
            "id": self.session_id,
            "kind": "wifi-performance",
            "testType": self.config["testType"],
            "status": self.state,
            "command": subprocess.list2cmdline(self.command),
            "secondaryCommand": subprocess.list2cmdline(self.config["pingCommand"])
            if self.config["testType"] == "stress"
            else "",
            "config": self.config,
            "elapsedSeconds": round(elapsed, 3),
            "summary": summarize_wifi_result(self.config["testType"], self.config, list(self.lines), self.exit_code or 0),
            "rawOutput": list(self.lines),
            "error": self.error,
        }


_WIFI_SESSIONS: dict[str, WifiPerformanceSession] = {}
_WIFI_SESSIONS_LOCK = threading.Lock()


def start_wifi_performance(body: dict[str, Any]) -> dict[str, Any]:
    command, config = build_wifi_command(body)
    session_id = uuid.uuid4().hex
    session = WifiPerformanceSession(session_id, command, config)
    with _WIFI_SESSIONS_LOCK:
        _WIFI_SESSIONS[session_id] = session
    session.start()
    return {"ok": True, "sessionId": session_id, "command": subprocess.list2cmdline(command), "config": config}


def poll_wifi_performance(body: dict[str, Any]) -> dict[str, Any]:
    session_id = str(body.get("sessionId") or "").strip()
    cursor = _integer({"cursor": body.get("cursor", 0)}, "cursor", 0, 10_000_000)
    with _WIFI_SESSIONS_LOCK:
        session = _WIFI_SESSIONS.get(session_id)
    if not session:
        raise protocol.ProtocolError("WiFi性能测试会话不存在")
    return session.payload(cursor)


def stop_wifi_performance(body: dict[str, Any]) -> dict[str, Any]:
    session_id = str(body.get("sessionId") or "").strip()
    with _WIFI_SESSIONS_LOCK:
        session = _WIFI_SESSIONS.get(session_id)
    if not session:
        raise protocol.ProtocolError("WiFi性能测试会话不存在")
    session.stop()
    return {"ok": True, "sessionId": session_id, "state": "stopping"}

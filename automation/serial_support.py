from __future__ import annotations

import threading
import time
from typing import Any

import mqtt_protocol as protocol


def serial_modules():
    try:
        import serial
        from serial.tools import list_ports
    except ImportError as exc:
        raise protocol.ProtocolError("缺少 pyserial，请执行 pip install pyserial") from exc
    return serial, list_ports


def close_serial_connection(connection: Any, timeout: float = 2.0) -> bool:
    """Close a Windows USB serial handle without blocking a test worker forever."""
    if connection is None or not getattr(connection, "is_open", True):
        return True
    finished = threading.Event()

    def close() -> None:
        try:
            connection.close()
        except Exception:
            pass
        finally:
            finished.set()

    threading.Thread(target=close, daemon=True).start()
    return finished.wait(max(0.0, timeout))


def list_serial_ports() -> dict[str, Any]:
    _serial, list_ports = serial_modules()
    ports = []
    seen: set[str] = set()
    for item in list_ports.comports():
        device = str(item.device or "").strip()
        key = device.upper()
        if not key or key in seen:
            continue
        seen.add(key)
        ports.append({
            "device": device,
            "description": item.description or "",
            "hwid": item.hwid or "",
            "vid": item.vid,
            "pid": item.pid,
            "serialNumber": item.serial_number or "",
        })
    return {"ok": True, "ports": ports}


def _read_available(connection: Any, seconds: float) -> list[str]:
    deadline = time.monotonic() + seconds
    data = bytearray()
    while time.monotonic() < deadline:
        waiting = int(getattr(connection, "in_waiting", 0) or 0)
        if waiting:
            data.extend(connection.read(waiting))
            deadline = time.monotonic() + 0.15
        else:
            time.sleep(0.03)
    text = data.decode("utf-8", errors="replace").replace("\r", "")
    return [line for line in text.split("\n") if line.strip()]


def prepare_da16200_iperf(config: dict[str, Any], *, udp: bool) -> list[str]:
    ttl = config.get("ttl") or {}
    if not ttl.get("enabled"):
        return []
    port = str(ttl.get("port") or "").strip()
    if not port:
        raise protocol.ProtocolError("已启用 DA16200 自动启动，但未选择 TTL 串口")
    try:
        baudrate = int(str(ttl.get("baudrate")))
    except (TypeError, ValueError) as exc:
        raise protocol.ProtocolError("DA16200 TTL 波特率必须是整数") from exc
    if not 1_200 <= baudrate <= 4_000_000:
        raise protocol.ProtocolError("DA16200 TTL 波特率必须在 1200~4000000 之间")

    serial, _list_ports = serial_modules()
    server_command = "iperf -s -u -I wlan0" if udp else "iperf -s -I wlan0"
    commands = ["dpm off", "NET", server_command]
    logs = [f"[DA16200] 打开 {port} @ {baudrate}"]
    try:
        with serial.Serial(port=port, baudrate=baudrate, timeout=0.1, write_timeout=2) as connection:
            connection.reset_input_buffer()
            for command in commands:
                logs.append(f"[DA16200] > {command}")
                connection.write((command + "\r\n").encode("ascii"))
                connection.flush()
                logs.extend(f"[DA16200] {line}" for line in _read_available(connection, 0.65))
    except Exception as exc:
        raise protocol.ProtocolError(f"DA16200 TTL 启动 iperf 失败：{exc}") from exc
    return logs


def stop_da16200_iperf(config: dict[str, Any]) -> None:
    ttl = config.get("ttl") or {}
    port = str(ttl.get("port") or "").strip()
    if not ttl.get("enabled") or not port:
        return
    try:
        baudrate = int(str(ttl.get("baudrate")))
        serial, _list_ports = serial_modules()
        with serial.Serial(port=port, baudrate=baudrate, timeout=0.1, write_timeout=1) as connection:
            connection.write(b"\x03")
            connection.flush()
    except Exception:
        # PC 侧进程停止优先；TTL 端可能已拔线或仍被日志工具占用。
        return

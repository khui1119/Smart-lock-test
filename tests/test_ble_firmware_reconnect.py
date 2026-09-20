"""Offline ordering regressions for BLE firmware reboot recovery."""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import pytest

from automation import ble_runtime


def _session(monkeypatch, reconnect):
    session = ble_runtime.BleConnectionSession.__new__(ble_runtime.BleConnectionSession)
    session.device_type = "002"
    session.write_uuid = "write"
    session.notify_uuid = "notify"
    session.events = []
    session.command_lock = threading.Lock()
    session.timeout = 1
    session._drain_messages = lambda: None
    session.reconnect_after_device_restart = reconnect
    session.wait_for_device_restart_disconnect = lambda *_: None
    return session


def _flow_stubs(monkeypatch):
    frame = SimpleNamespace(command=0xA6, raw=b"upgrade")
    monkeypatch.setattr(
        ble_runtime,
        "build_ble_resource_flow_frames",
        lambda *args: [("upgrade", frame, True)],
    )
    monkeypatch.setattr(
        ble_runtime,
        "ble_resource_version_query_preset",
        lambda *args: {
            "versionName": "后锁固件版本",
            "versionTag": "0x08",
            "command": 0x01,
            "dataHex": "0800",
        },
    )
    monkeypatch.setattr(
        ble_runtime,
        "ble_protocol",
        SimpleNamespace(
            build_case_request=lambda *args: SimpleNamespace(command=0x01),
            ProtocolError=RuntimeError,
        ),
    )
    monkeypatch.setattr(ble_runtime, "time", SimpleNamespace(time=lambda: 0.0, sleep=lambda *_: None))


def test_rear_upgrade_queries_version_only_after_reconnect(monkeypatch):
    _flow_stubs(monkeypatch)
    order = []
    session = _session(monkeypatch, lambda *_: order.append("reconnect"))
    session.wait_for_device_restart_disconnect = lambda *_: order.append("wait")
    session._write_and_collect_unlocked = lambda *args, **kwargs: {
        "published": {"payload": {}}, "received": [], "elapsedMs": 0,
    }

    def query(*_args):
        order.append("query")
        version = "old" if order.count("query") == 1 else "new"
        return {"version": version, "result": {"published": {"payload": {}}, "received": [], "elapsedMs": 0}}

    session._query_resource_version = query
    result = session.run_resource_flow(
        {"fileType": 2},
        {"fileType": 2, "expectedVersion": "new", "size": 0, "md5": ""},
        {},
        1,
    )

    assert result["ok"]
    assert order == ["query", "wait", "reconnect", "query"]


def test_rear_upgrade_does_not_query_after_failed_reconnect(monkeypatch):
    _flow_stubs(monkeypatch)
    order = []

    def reconnect(*_args):
        order.append("reconnect")
        raise RuntimeError("device did not recover")

    session = _session(monkeypatch, reconnect)
    session._write_and_collect_unlocked = lambda *args, **kwargs: {
        "published": {"payload": {}}, "received": [], "elapsedMs": 0,
    }
    session._query_resource_version = lambda *_args: (
        order.append("query")
        or {"version": "old", "result": {"published": {"payload": {}}, "received": [], "elapsedMs": 0}}
    )

    result = session.run_resource_flow(
        {"fileType": 2},
        {"fileType": 2, "expectedVersion": "new", "size": 0, "md5": ""},
        {},
        1,
    )

    assert not result["ok"]
    assert result["stopBatch"] is True
    assert result["errorCode"] == "FIRMWARE_REBOOT_NOT_RECOVERED"
    assert "device did not recover" in result["error"]
    assert order == ["query", "reconnect"]



@pytest.mark.parametrize("disconnect", [True, False])
def test_wait_cancels_heartbeat_and_requires_actual_disconnect(monkeypatch, disconnect):
    session = ble_runtime.BleConnectionSession.__new__(ble_runtime.BleConnectionSession)
    session.timeout = 1
    session.client = SimpleNamespace(is_connected=True)
    cancelled = []
    session.keepalive_task = SimpleNamespace(cancel=lambda: cancelled.append(True))
    now = [0.0]
    monkeypatch.setattr(ble_runtime, "time", SimpleNamespace(monotonic=lambda: now[0]))

    async def advance(_delay):
        now[0] += 0.5
        if disconnect:
            session.client.is_connected = False

    monkeypatch.setattr(asyncio, "sleep", advance)
    if disconnect:
        asyncio.run(session._wait_for_device_restart_disconnect(1))
    else:
        with pytest.raises(ble_runtime.ble_protocol.ProtocolError, match="重启断开超时"):
            asyncio.run(session._wait_for_device_restart_disconnect(1))
    assert cancelled == [True]
    assert session.keepalive_task is None


def test_wait_timeout_stops_batch_before_reconnect(monkeypatch):
    _flow_stubs(monkeypatch)
    order = []
    session = _session(monkeypatch, lambda *_: order.append("reconnect"))
    session._query_resource_version = lambda *_: {"version": "old", "result": {"published": {"payload": {}}, "received": [], "elapsedMs": 0}}
    session._write_and_collect_unlocked = lambda *args, **kwargs: {"published": {"payload": {}}, "received": [], "elapsedMs": 0}
    def fail_wait(*_):
        assert session.command_lock.locked()
        raise RuntimeError("reboot wait timeout")
    session.wait_for_device_restart_disconnect = fail_wait
    result = session.run_resource_flow({"fileType": 2}, {"expectedVersion": "new"}, {}, 1)
    assert result["stopBatch"] is True
    assert result["errorCode"] == "FIRMWARE_REBOOT_NOT_RECOVERED"
    assert order == []

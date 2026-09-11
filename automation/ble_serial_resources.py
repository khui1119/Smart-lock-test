"""Process-wide leases for BLE performance UARTs and target locks.

The lease table is deliberately transport agnostic so all BLE performance
entry points enforce the same conflict rules (including multi-device groups).
"""
from __future__ import annotations

import threading
from dataclasses import dataclass


@dataclass(frozen=True)
class BleResourceLease:
    owner: str
    ports: frozenset[str]
    targets: frozenset[str]


_LOCK = threading.RLock()
_LEASES: dict[str, BleResourceLease] = {}


def _keys(ports, targets):
    port_values = [str(p).strip() for p in ports if str(p).strip()]
    target_values = [str(t).strip() for t in targets if str(t).strip()]
    ps = frozenset(p.upper() for p in port_values)
    ts = frozenset(t.casefold() for t in target_values)
    if not ps or not ts or len(ps) != len(port_values) or len(ts) != len(target_values):
        raise ValueError("BLE 资源端口和目标不能为空且不得重复")
    return ps, ts


def reserve(owner: str, ports, targets) -> BleResourceLease:
    ps, ts = _keys(ports, targets)
    with _LOCK:
        for lease in _LEASES.values():
            if lease.owner == owner:
                continue
            if ps & lease.ports:
                port = next(iter(ps & lease.ports))
                raise RuntimeError(f"{port} 正由另一项测试占用")
            if ts & lease.targets:
                target = next(iter(ts & lease.targets))
                raise RuntimeError(f"目标锁 {target} 正由另一项测试占用")
        lease = BleResourceLease(str(owner), ps, ts)
        _LEASES[lease.owner] = lease
        return lease


def release(owner: str) -> None:
    with _LOCK:
        _LEASES.pop(str(owner), None)


def snapshot() -> dict[str, BleResourceLease]:
    with _LOCK:
        return dict(_LEASES)


def clear() -> None:
    with _LOCK:
        _LEASES.clear()

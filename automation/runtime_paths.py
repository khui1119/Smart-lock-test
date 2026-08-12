"""Read-only bundled resources and persistent local application data paths."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_root() -> Path:
    """Directory holding bundled read-only assets or the source checkout."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS")).resolve()
    return Path(__file__).resolve().parents[1]


def data_root() -> Path:
    """Persistent per-user directory; may be overridden for lab deployments."""
    configured = os.getenv("SMARTLOCK_AUTOMATION_DATA_DIR", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    if is_frozen():
        local_app_data = os.getenv("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local_app_data) / "智能锁测试平台"
    return resource_root()


def resource_path(*parts: str) -> Path:
    return resource_root().joinpath(*parts)


def data_path(*parts: str) -> Path:
    return data_root().joinpath(*parts)


def seed_data_file(*parts: str) -> Path:
    """Copy bundled default once, preserving later user edits."""
    target = data_path(*parts)
    if target.is_file() or not is_frozen():
        return target
    source = resource_path(*parts)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    return target

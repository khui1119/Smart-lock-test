"""Read-only bundled resources and persistent local application data paths."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from zipfile import ZipFile


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def zipapp_archive() -> Path | None:
    archive = getattr(__loader__, "archive", None)
    return Path(archive).resolve() if archive else None


def resource_root() -> Path:
    """Directory holding bundled read-only assets or the source checkout."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS")).resolve()
    return Path(__file__).resolve().parents[1]


def data_root() -> Path:
    """Writable data outside bundled programs; overridable for lab deployments."""
    configured = os.getenv("SMARTLOCK_AUTOMATION_DATA_DIR", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    if is_frozen():
        return Path(sys.executable).resolve().parent
    archive = zipapp_archive()
    if archive:
        return archive.parent / "data"
    return resource_root()


def resource_path(*parts: str) -> Path:
    return resource_root().joinpath(*parts)


def read_resource_bytes(*parts: str) -> bytes:
    """Read immutable assets from a zipapp, frozen bundle or source checkout."""
    archive = zipapp_archive()
    if archive:
        with ZipFile(archive) as bundle:
            return bundle.read(Path(*parts).as_posix())
    return resource_path(*parts).read_bytes()


def data_path(*parts: str) -> Path:
    return data_root().joinpath(*parts)


def seed_data_file(*parts: str) -> Path:
    """Copy bundled default once, preserving later user edits."""
    target = data_path(*parts)
    if target.is_file() or (not is_frozen() and not zipapp_archive()):
        return target
    content = read_resource_bytes(*parts)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("xb") as stream:
            stream.write(content)
    except FileExistsError:
        pass
    return target

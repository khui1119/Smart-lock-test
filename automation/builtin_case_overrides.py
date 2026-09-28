"""Review-only edits for built-in presets; never used by execution."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from automation.runtime_paths import data_path

PATH = data_path("config", "builtin_case_overrides.json")
_LOCK = threading.RLock()
MAX_DRAFTS = 1000
MAX_BYTES = 2 * 1024 * 1024


def _empty() -> dict[str, Any]:
    return {"version": 1, "drafts": []}


def _identity(body: dict[str, Any], allowed_model_ids: set[str] | None = None) -> tuple[str, str, str]:
    transport = str(body.get("transport") or "").strip().lower()
    model_id = str(body.get("modelId") or "").strip()
    case_id = str(body.get("caseId") or "").strip()
    if transport not in {"mqtt", "ble"} or not model_id or not case_id:
        raise ValueError("覆盖草稿必须指定 transport、modelId 和 caseId")
    if allowed_model_ids is None:
        from automation.device_profiles import load_device_profile_catalog
        allowed_model_ids = {item.model_id for item in load_device_profile_catalog(strict=True).list_published()}
    if model_id not in allowed_model_ids:
        raise ValueError("覆盖草稿型号必须是已发布型号")
    from automation.cases import BLE_EVENT_PRESETS, BLE_PRESETS, COMMAND_PRESETS
    presets = COMMAND_PRESETS if transport == "mqtt" else {**BLE_PRESETS, **BLE_EVENT_PRESETS}
    if case_id not in presets:
        raise ValueError("只能为内置用例保存覆盖草稿")
    if transport == "mqtt" and model_id not in {"001", "002"}:
        raise ValueError("MQTT 内置用例仅支持型号 001、002")
    if transport == "ble":
        from automation.cases import ble_case_ids_for_model
        if case_id not in ble_case_ids_for_model(model_id):
            raise ValueError("BLE 内置用例不属于指定型号")
    return transport, model_id, case_id


def _read(path: Path) -> dict[str, Any]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _empty()
    if not isinstance(doc, dict) or doc.get("version") != 1 or not isinstance(doc.get("drafts"), list):
        raise ValueError("内置用例覆盖草稿存储格式无效")
    return doc


def list_drafts(*, path: Path = PATH, store: dict[str, Any] | None = None) -> dict[str, Any]:
    with _LOCK:
        document = _read(path) if store is None else store
        return {"ok": True, "drafts": document["drafts"]}


def save_draft(body: dict[str, Any], *, path: Path = PATH, store=None,
               allowed_model_ids: set[str] | None = None) -> dict[str, Any]:
    transport, model_id, case_id = _identity(body, allowed_model_ids)
    request, expected = body.get("request"), body.get("expected")
    if not isinstance(request, dict) or not isinstance(expected, dict):
        raise ValueError("覆盖草稿的 request 和 expected 必须是对象")
    # Copy through JSON to reject non-JSON data and NaN before persistence.
    draft = json.loads(json.dumps({"transport": transport, "modelId": model_id, "caseId": case_id,
                                   "request": request, "expected": expected,
                                   "status": "pending-review", "executable": False}, ensure_ascii=False, allow_nan=False))
    if len(json.dumps(draft, ensure_ascii=False, allow_nan=False).encode("utf-8")) > 256 * 1024:
        raise ValueError("单条内置用例覆盖草稿超过 256 KiB")
    with _LOCK:
        doc = _read(path) if store is None else store
        drafts = list(doc["drafts"])
        index = next((i for i, item in enumerate(drafts)
                      if (item.get("transport"), item.get("modelId"), item.get("caseId")) == (transport, model_id, case_id)), None)
        if index is None:
            drafts.append(draft)
        else:
            drafts[index] = draft
        updated = {"version": 1, "drafts": drafts}
        raw = json.dumps(updated, ensure_ascii=False, allow_nan=False)
        if len(drafts) > MAX_DRAFTS or len(raw.encode("utf-8")) > MAX_BYTES:
            raise ValueError("内置用例覆盖草稿目录超过容量限制")
        if store is None:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(raw, encoding="utf-8")
            temporary.replace(path)
        else:
            store.clear()
            store.update(updated)
        return {"ok": True, "draft": draft, "drafts": drafts}

"""Local and cloud-neutral operations for protocol draft review."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from automation.protocol_catalog import (
    CatalogError,
    ProtocolCatalog,
    confirm_for_publication,
    edit_draft,
    import_draft,
    publish_draft,
    validate_draft,
)
from automation.runtime_paths import data_path


CATALOG_PATH = data_path("profiles", "protocol_catalog.json")
_LOCK = threading.RLock()
_MAX_CATALOG_BYTES = 2 * 1024 * 1024
_MAX_DRAFTS = 100


def empty_document() -> dict[str, Any]:
    return {"schemaVersion": 1, "revision": 0, "catalog": ProtocolCatalog().to_dict()}


def normalize_document(document: Any) -> dict[str, Any]:
    if not isinstance(document, dict) or document.get("schemaVersion") != 1:
        raise CatalogError("协议目录版本无效")
    revision = document.get("revision")
    if type(revision) is not int or revision < 0:
        raise CatalogError("协议目录修订号无效")
    catalog = ProtocolCatalog.from_dict(document.get("catalog"))
    return {"schemaVersion": 1, "revision": revision, "catalog": catalog.to_dict()}


def operate(document: dict[str, Any], action: str, body: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return updated document and API result; caller controls durable storage."""
    document = normalize_document(document)
    catalog = ProtocolCatalog.from_dict(document["catalog"])
    if action == "list":
        return document, {"ok": True, **document}
    if action == "validate":
        return document, {"ok": True, "issues": list(validate_draft(catalog, str(body.get("draftId") or "")))}
    if action not in {"import", "edit", "confirm", "publish"}:
        raise CatalogError("协议目录操作无效")
    if type(body.get("revision")) is not int or body["revision"] != document["revision"]:
        raise CatalogError("协议目录已被其他页面修改，请重新加载")
    result: dict[str, Any] = {}
    if action == "import":
        if len(catalog.drafts) >= _MAX_DRAFTS:
            raise CatalogError("协议草稿数量已达上限")
        catalog, draft_id = import_draft(
            catalog,
            source_reference=body.get("sourceReference"),
            fields=body.get("fields"),
            field_evidence=body.get("fieldEvidence"),
            examples=body.get("examples") or (),
        )
        result["draftId"] = draft_id
    elif action == "edit":
        catalog = edit_draft(
            catalog,
            str(body.get("draftId") or ""),
            fields=body.get("fields"),
            field_evidence=body.get("fieldEvidence"),
            examples=body.get("examples"),
        )
    elif action == "confirm":
        catalog, token = confirm_for_publication(catalog, str(body.get("draftId") or ""), confirmed=body.get("confirmed"))
        result["confirmationId"] = token
    else:
        catalog, reference = publish_draft(catalog, str(body.get("draftId") or ""), confirmation_id=str(body.get("confirmationId") or ""))
        result["reference"] = reference.to_dict()
    updated = {"schemaVersion": 1, "revision": document["revision"] + 1, "catalog": catalog.to_dict()}
    if len(json.dumps(updated, ensure_ascii=False, allow_nan=False).encode("utf-8")) > _MAX_CATALOG_BYTES:
        raise CatalogError("协议目录超过 2 MiB 上限")
    return updated, {"ok": True, **result, **updated}


def local_api(action: str, body: dict[str, Any] | None = None, *, path: Path = CATALOG_PATH) -> dict[str, Any]:
    with _LOCK:
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            document = empty_document()
        except (OSError, ValueError) as exc:
            raise CatalogError(f"协议目录读取失败：{exc}") from exc
        updated, response = operate(document, action, body or {})
        if updated["revision"] != document["revision"]:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(updated, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(path)
        return response

"""Model-scoped soft deletion; original definitions and historical reports stay intact."""
from datetime import datetime, timezone
from uuid import uuid4

from automation.protocol_catalog import CatalogError


def normalize_entries(entries):
    if not isinstance(entries, (list, tuple)):
        raise CatalogError("回收站必须是数组")
    result = []
    for row in entries:
        if (not isinstance(row, dict) or row.get("kind") not in {"model", "feature", "case"}
                or any(not isinstance(row.get(key), str) or not row[key].strip()
                       for key in ("id", "modelId", "label", "deletedAt"))
                or row["kind"] != "model" and any(not isinstance(row.get(key), str) or not row[key].strip()
                                                  for key in ("transport", "itemId"))):
            raise CatalogError("回收站记录无效")
        result.append(dict(row))
    if len({row["id"] for row in result}) != len(result):
        raise CatalogError("回收站记录重复")
    return tuple(result)


def entries(document):
    return document.get("catalog", document).get("recycleBin", [])


def is_deleted(document, model_id, kind="model", transport="", item_id=""):
    return any(row["modelId"] == model_id and (row["kind"] == "model" or
               row["kind"] == kind and row.get("transport") == transport and row.get("itemId") == item_id)
               for row in entries(document))


def require_active(document, model_id, kind="model", transport="", item_id=""):
    if is_deleted(document, model_id, kind, transport, item_id):
        raise CatalogError("型号或所选项目已移入回收站，请先恢复；未执行")


def mutate(catalog, action, body, profiles):
    from dataclasses import replace
    if body.get("confirmed") is not True:
        raise CatalogError("请明确确认移入回收站或恢复操作")
    if action == "restore":
        selected = next((row for row in catalog.recycle_bin if row["id"] == body.get("id")), None)
        if selected is None:
            raise CatalogError("回收站项目不存在或已恢复")
        if selected["kind"] != "model":
            require_active(catalog.to_dict(), selected["modelId"])
        return replace(catalog, recycle_bin=tuple(row for row in catalog.recycle_bin if row["id"] != selected["id"]))
    kind, model_id = body.get("kind"), str(body.get("modelId") or "")
    if kind not in {"model", "feature", "case"} or profiles is None or model_id not in profiles:
        raise CatalogError("请选择现有型号及有效项目")
    transport, item_id = str(body.get("transport") or ""), str(body.get("itemId") or "")
    if kind != "model" and (transport not in {item["id"] for item in catalog.protocol_types} or not item_id or len(item_id) > 200):
        raise CatalogError("删除目标的协议类型或标识无效")
    require_active(catalog.to_dict(), model_id, kind, transport, item_id)
    label = str(body.get("label") or item_id or model_id)[:200]
    row = {"id": uuid4().hex, "kind": kind, "modelId": model_id, "transport": transport,
           "itemId": item_id, "label": label, "deletedAt": datetime.now(timezone.utc).isoformat()}
    return replace(catalog, recycle_bin=catalog.recycle_bin + (row,))

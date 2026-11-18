"""Model-scoped deletion; permanent tombstones keep shared definitions from reappearing."""
from datetime import datetime, timezone
from uuid import uuid4

from automation.protocol_catalog import CatalogError, ProtocolDraft


def normalize_entries(entries):
    if not isinstance(entries, (list, tuple)):
        raise CatalogError("回收站必须是数组")
    result = []
    for row in entries:
        if (not isinstance(row, dict) or row.get("kind") not in {"model", "feature", "case", "draft", "protocol"}
                or any(not isinstance(row.get(key), str) or not row[key].strip()
                       for key in ("id", "label", "deletedAt"))
                or not isinstance(row.get("modelId"), str)
                or row["kind"] != "draft" and not row["modelId"].strip()
                or row["kind"] not in {"model", "draft"} and any(not isinstance(row.get(key), str) or not row[key].strip()
                                                  for key in ("transport", "itemId"))):
            raise CatalogError("回收站记录无效")
        if "permanent" in row and type(row["permanent"]) is not bool:
            raise CatalogError("永久删除标记无效")
        if row["kind"] == "draft":
            if not isinstance(row.get("draft"), dict):
                raise CatalogError("回收站草稿无效")
            draft = ProtocolDraft.from_dict(row.get("draft") or {})
            if draft.draft_id != row.get("itemId") or draft.target_model_id != row["modelId"]:
                raise CatalogError("回收站草稿与目标不一致")
        result.append(dict(row))
    if len({row["id"] for row in result}) != len(result):
        raise CatalogError("回收站记录重复")
    return tuple(result)


def entries(document):
    return document.get("catalog", document).get("recycleBin", [])


def is_deleted(document, model_id, kind="model", transport="", item_id=""):
    return any(row["modelId"] == model_id and (row["kind"] == "model" or
               row["kind"] == "protocol" and kind != "model" and row.get("transport") == transport or
               row["kind"] == kind and row.get("transport") == transport and row.get("itemId") == item_id)
               for row in entries(document))


def require_active(document, model_id, kind="model", transport="", item_id=""):
    if is_deleted(document, model_id, kind, transport, item_id):
        if kind != 'model' and any(row['kind'] == 'protocol' and row['modelId'] == model_id
                                  and row.get('transport') == transport for row in entries(document)):
            raise CatalogError('该型号的协议已删除，请重新导入并发布；未执行')
        if any(row.get("permanent") and row["modelId"] == model_id and (row["kind"] == "model" or
               row["kind"] == kind and row.get("transport") == transport and row.get("itemId") == item_id)
               for row in entries(document)):
            raise CatalogError("型号或所选项目已彻底删除，无法恢复；未执行")
        raise CatalogError("型号或所选项目已移入回收站，请先恢复；未执行")


def mutate(catalog, action, body, profiles):
    from dataclasses import replace
    if body.get("confirmed") is not True:
        raise CatalogError("请明确确认回收站操作")
    if action == 'reset-model':
        model_id = str(body.get('modelId') or '')
        if not model_id or not any(row['modelId'] == model_id and row['kind'] == 'model' for row in catalog.recycle_bin):
            raise CatalogError('只能重新创建已删除的型号，请刷新型号列表')
        return replace(catalog, recycle_bin=tuple(row for row in catalog.recycle_bin if row['modelId'] != model_id))
    if action == "purge":
        selected = next((row for row in catalog.recycle_bin if row["id"] == body.get("id")), None)
        if selected is None or selected.get("permanent"):
            raise CatalogError("回收站项目不存在或已彻底删除")
        affected = lambda row: row["id"] == selected["id"] or (
            selected["kind"] == "model" and row["modelId"] == selected["modelId"])
        # Shared definitions must remain masked after their recovery entries are discarded.
        rows = tuple({**row, "permanent": True} if affected(row) else row
                     for row in catalog.recycle_bin if not (affected(row) and row["kind"] == "draft"))
        drafts = tuple(draft for draft in catalog.drafts if not (
            selected["kind"] == "model" and draft.target_model_id == selected["modelId"]))
        return replace(catalog, recycle_bin=rows, drafts=drafts)
    if action == "restore":
        selected = next((row for row in catalog.recycle_bin if row["id"] == body.get("id")), None)
        if selected is None:
            raise CatalogError("回收站项目不存在或已恢复")
        if selected.get("permanent"):
            raise CatalogError("项目已彻底删除，无法恢复")
        if selected["kind"] != "model" and selected["modelId"]:
            require_active(catalog.to_dict(), selected["modelId"])
        if selected["kind"] == "draft":
            draft = replace(ProtocolDraft.from_dict(selected["draft"]), confirmation_id="")
            if any(item.draft_id == draft.draft_id or
                   item.source_reference == draft.source_reference and
                   all(item.fields.get(key) == draft.fields.get(key) for key in ("adapterId", "transport", "version"))
                   for item in catalog.drafts):
                raise CatalogError("同标识或同来源版本的草稿已存在，不能覆盖恢复")
            catalog = replace(catalog, drafts=catalog.drafts + (draft,))
        return replace(catalog, recycle_bin=tuple(row for row in catalog.recycle_bin if row["id"] != selected["id"]))
    if body.get("kind") == "draft":
        draft = next((item for item in catalog.drafts if item.draft_id == body.get("itemId")), None)
        if draft is None:
            raise CatalogError("协议草稿不存在或已移入回收站")
        if draft.target_model_id:
            require_active(catalog.to_dict(), draft.target_model_id)
        row = {"id": uuid4().hex, "kind": "draft", "modelId": draft.target_model_id,
               "transport": str(draft.fields.get("transport") or ""), "itemId": draft.draft_id,
               "label": str(draft.fields.get("displayName") or draft.source_reference)[:200],
               "deletedAt": datetime.now(timezone.utc).isoformat(),
               "draft": replace(draft, confirmation_id="").to_dict()}
        return replace(catalog, drafts=tuple(item for item in catalog.drafts if item.draft_id != draft.draft_id),
                       recycle_bin=catalog.recycle_bin + (row,))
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

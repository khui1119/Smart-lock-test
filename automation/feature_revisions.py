"""Model-scoped immutable feature revisions; drafts never enter execution."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
import re
import uuid


def _error(message):
    from automation.protocol_catalog import CatalogError
    raise CatalogError(message)


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def operation_content(row, definition):
    return {key: (row.get(key) or definition.get(key) or "") if key in {"requestTopic", "responseTopic"}
            else row.get(key) for key in ("request", "expectedResponse", "requestTopic", "responseTopic", "checks")}


def _check_shared(catalog, base, feature_id, definition):
    own = {row["id"]: {**operation_content(row, definition), "label": row["label"]} for row in definition.get("operationVariants", [])}
    for selected in catalog.feature_selections:
        if selected["base"] != base or selected["featureId"] == feature_id:
            continue
        other = active_release(catalog, base, selected["featureId"])["definition"]
        if any(row["id"] in own and {**operation_content(row, other), "label": row["label"]} != own[row["id"]] for row in other.get("operationVariants", [])):
            _error("该操作已被另一功能修订引用且内容不同，请先回退冲突版本")


def normalize_releases(releases, selections):
    if not isinstance(releases, list) or not isinstance(selections, list) or len(releases) > 500:
        _error("协议功能版本目录无效或超过 500 个版本")
    ids = set()
    for item in releases:
        if not isinstance(item, dict) or not isinstance(item.get("base"), dict) or not isinstance(item.get("definition"), dict):
            _error("协议功能版本记录无效")
        if any(not isinstance(item.get(key), str) or not item[key] for key in ("revisionId", "featureId", "version")):
            _error("协议功能版本标识无效")
        if item["revisionId"] in ids or item.get("digest") != _digest(item["definition"]):
            _error("协议功能版本重复或内容指纹不一致")
        if any(not isinstance(item["base"].get(key), str) or not item["base"][key] for key in ("modelId", "transport", "adapterId", "version", "kind")):
            _error("协议功能版本来源无效")
        if item["base"]["transport"] not in {"mqtt", "ble"} or item["base"]["kind"] not in {"builtin", "published"}:
            _error("协议功能版本类型无效")
        from automation.protocol_catalog import _clean_operation_variants
        _clean_operation_variants(item["definition"].get("operationVariants"), item["base"]["transport"])
        if item["definition"].get("supportStatus") not in {"supported", "unsupported", "unknown"}:
            _error("协议功能支持状态无效")
        if not isinstance(item.get("contentChangedIds"), list) or any(value not in {row["id"] for row in item["definition"]["operationVariants"]} for value in item["contentChangedIds"]):
            _error("协议功能变更记录无效")
        ids.add(item["revisionId"])
    keys = []
    for selection in selections:
        if not isinstance(selection, dict) or not isinstance(selection.get("base"), dict) or not selection.get("featureId"):
            _error("协议功能生效版本无效")
        key = _digest([selection["base"], selection["featureId"]])
        if key in keys or not any(item["revisionId"] == selection.get("revisionId") and item["base"] == selection["base"]
                                  and item["featureId"] == selection["featureId"] for item in releases):
            _error("协议功能绑定指向不存在或不匹配的版本")
        keys.append(key)
    return tuple(deepcopy(releases)), tuple(deepcopy(selections))


def active_release(catalog, base, feature_id):
    selected = next((item for item in catalog.feature_selections if item["base"] == base and item["featureId"] == feature_id), None)
    return next((deepcopy(item) for item in catalog.feature_releases if selected and item["revisionId"] == selected["revisionId"]), None)


def _draft_feature(catalog, draft_id, feature_id, base):
    draft = next((item for item in catalog.drafts if item.draft_id == draft_id and item.fields.get("featureEditBase") == base), None)
    if not draft or feature_id not in draft.fields.get("featureEditIds", []):
        _error("当前型号和协议来源没有此功能草稿，请刷新")
    return draft, draft.fields["featureDefinitions"][feature_id]


def validate_feature(catalog, draft_id, feature_id, base, original):
    draft, definition = _draft_feature(catalog, draft_id, feature_id, base)
    errors = []
    variants = definition.get("operationVariants", [])
    originals = {row["id"]: row for row in original.get("operationVariants", [])}
    if not variants:
        return ["功能没有明确操作；先填写发送数据和可判定的预期回复"]
    if {row["id"] for row in variants} != set(originals):
        errors.append("功能操作增删需要对应适配器，请保留原有操作")
    if definition.get("supportStatus") == "unknown":
        errors.append("型号支持状态尚未确认")
    for row in variants:
        prior = originals.get(row["id"])
        request, expected = row.get("request"), row.get("expectedResponse")
        if prior is None:
            errors.append(f"{row['label']}：操作来源无法确认")
            continue
        if (request == prior.get("request") and expected == prior.get("expectedResponse")
                and all((row.get(key) or definition.get(key)) == (prior.get(key) or original.get(key)) for key in ("requestTopic", "responseTopic"))):
            # A naming revision keeps the original specialized encoder/assertions.
            continue
        if base["kind"] != "builtin":
            errors.append(f"{row['label']}：该新协议尚无可执行适配器")
            continue
        if not isinstance(request, dict) or not isinstance(expected, dict) or not isinstance(prior.get("request"), dict):
            errors.append(f"{row['label']}：发送数据或预期回复尚未确认")
            continue
        if row.get("checks") != prior.get("checks"):
            errors.append(f"{row['label']}：专用校验规则不能通过原始参数编辑修改")
        if base["transport"] == "mqtt":
            if request.get("cmd") != prior["request"].get("cmd"):
                errors.append(f"{row['label']}：改变命令需要对应适配器，不能复用原操作")
            if not re.fullmatch(r"[0-9]{6}", str(expected.get("code", ""))):
                errors.append(f"{row['label']}：必须明确六位结果码")
            for key in ("requestTopic", "responseTopic"):
                topic = row.get(key) or definition.get(key)
                if not isinstance(topic, str) or not topic.strip() or any(char in topic for char in ("+", "#", "\x00")):
                    errors.append(f"{row['label']}：{key} 必须是明确的单一 Topic")
            for key in ("serialNo", "uuid", "time", "sign"):
                if request.get(key) != prior["request"].get(key):
                    errors.append(f"{row['label']}：{key} 由执行会话生成，不能固定或删除")
            if set(request) - set(prior["request"]) - {"data"}:
                errors.append(f"{row['label']}：发送报文含适配器不支持的顶层字段")
        else:
            if prior["request"].get("dataHex") is None:
                errors.append(f"{row['label']}：原操作依赖专用动态流程，发送内容修改需要适配器支持")
            if str(request.get("commandHex", "")).lower() != str(prior["request"].get("commandHex", "")).lower():
                errors.append(f"{row['label']}：改变命令需要对应适配器")
            if not re.fullmatch(r"0x[0-9a-fA-F]{2}", str(expected.get("statusHex", ""))):
                errors.append(f"{row['label']}：必须明确回复状态码")
            if expected.get("commandHex") != prior.get("expectedResponse", {}).get("commandHex"):
                errors.append(f"{row['label']}：回复命令与原操作不一致")
            for value, name in ((request.get("dataHex"), "发送数据"), (expected.get("dataHex", ""), "回复数据")):
                if not isinstance(value, str):
                    errors.append(f"{row['label']}：{name} 尚未确认")
                    continue
                static = re.sub(r"\$\{testPassword\.[a-zA-Z0-9]+\.hex\}", "000000000000", value)
                from automation.ble_case_data import BLE_TEST_PASSWORD_TOKENS
                if any(role not in BLE_TEST_PASSWORD_TOKENS for role in re.findall(r"\$\{testPassword\.([a-zA-Z0-9]+)\.hex\}", value)):
                    errors.append(f"{row['label']}：{name} 包含未知密码变量")
                compact = re.sub(r"\s", "", static)
                if len(compact) % 2 or not re.fullmatch(r"[0-9a-fA-F]*", compact):
                    errors.append(f"{row['label']}：{name} 不是有效 HEX 或已知密码变量")
    return errors


def confirm_feature(catalog, draft_id, feature_id, base, original, confirmed):
    if confirmed is not True:
        _error("必须人工核对并确认本条协议修改")
    errors = validate_feature(catalog, draft_id, feature_id, base, original)
    if errors:
        _error("；".join(errors))
    draft, definition = _draft_feature(catalog, draft_id, feature_id, base)
    fields = draft.fields
    fields["featureReview"] = {"featureId": feature_id, "digest": _digest(definition)}
    token = uuid.uuid4().hex
    updated = replace(draft, fields_json=json.dumps(fields, ensure_ascii=False), confirmation_id=token)
    return replace(catalog, drafts=tuple(updated if item.draft_id == draft_id else item for item in catalog.drafts)), token


def publish_feature(catalog, draft_id, feature_id, base, original, confirmation_id):
    draft, definition = _draft_feature(catalog, draft_id, feature_id, base)
    if not confirmation_id or draft.confirmation_id != confirmation_id or draft.fields.get("featureReview") != {"featureId": feature_id, "digest": _digest(definition)}:
        _error("审核已失效，请重新核对和确认此功能")
    errors = validate_feature(catalog, draft_id, feature_id, base, original)
    if errors:
        _error("；".join(errors))
    if len(catalog.feature_releases) >= 500:
        _error("协议功能版本已达上限")
    _check_shared(catalog, base, feature_id, definition)
    version = str(1 + sum(item["base"] == base and item["featureId"] == feature_id for item in catalog.feature_releases))
    release = {"base": deepcopy(base), "featureId": feature_id, "revisionId": uuid.uuid4().hex, "version": version,
               "definition": deepcopy(definition), "digest": _digest(definition), "publishedAt": datetime.now(timezone.utc).isoformat()}
    originals = {row["id"]: row for row in original.get("operationVariants", [])}
    release["contentChangedIds"] = [row["id"] for row in definition.get("operationVariants", [])
                                    if operation_content(row, definition) != operation_content(originals[row["id"]], original)]
    selection = {"base": deepcopy(base), "featureId": feature_id, "revisionId": release["revisionId"]}
    fields = draft.fields
    fields["featureEditIds"] = [value for value in fields["featureEditIds"] if value != feature_id]
    fields["featureDefinitions"].pop(feature_id)
    fields.pop("featureReview", None)
    drafts = tuple(replace(item, fields_json=json.dumps(fields, ensure_ascii=False), confirmation_id="") if item.draft_id == draft_id else item
                   for item in catalog.drafts if item.draft_id != draft_id or fields["featureEditIds"])
    return replace(catalog, feature_releases=catalog.feature_releases + (release,),
                   feature_selections=tuple(item for item in catalog.feature_selections if not (item["base"] == base and item["featureId"] == feature_id)) + (selection,),
                   drafts=drafts), release


def rollback_feature(catalog, base, feature_id, revision_id, original):
    selections = tuple(item for item in catalog.feature_selections if not (item["base"] == base and item["featureId"] == feature_id))
    if revision_id:
        if not any(item["revisionId"] == revision_id and item["base"] == base and item["featureId"] == feature_id for item in catalog.feature_releases):
            _error("回退目标不属于当前型号和功能")
        definition = next(item["definition"] for item in catalog.feature_releases if item["revisionId"] == revision_id)
        selections += ({"base": deepcopy(base), "featureId": feature_id, "revisionId": revision_id},)
    else:
        definition = original
    _check_shared(catalog, base, feature_id, definition)
    return replace(catalog, feature_selections=selections)

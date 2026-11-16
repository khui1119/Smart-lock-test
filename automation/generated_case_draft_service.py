"""Review-only generated case drafts, separate from executable custom cases."""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from automation.protocol_catalog import CatalogError
from automation.protocol_catalog import ProtocolCatalog
from automation.protocol_catalog_service import operate as protocol_operation
from automation.runtime_paths import data_path


DRAFT_PATH = data_path("config", "generated_case_drafts.json")
_LOCK = threading.RLock()
_MAX_DRAFTS = 500
_MAX_BYTES = 2 * 1024 * 1024
_IDENTITY = ("caseId", "transport", "adapterId", "protocolVersion", "protocolRevisionId", "sourceReference", "caseType", "modelId")
_REQUIRED_IDENTITY = _IDENTITY[:-1]
_REVIEW_FIELD = "review"
_REVIEW_FIELDS = {_REVIEW_FIELD, "reviewer", "reviewedAt", "reviewedBy", "reviewStatus"}


def empty_document() -> dict[str, Any]:
    return {"schemaVersion": 1, "revision": 0, "drafts": []}


def _copy(value: Any) -> Any:
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise CatalogError("用例草稿必须是有限且 JSON 可序列化的数据") from exc


def _draft(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CatalogError("用例草稿必须是对象")
    from automation.case_runtime_fields import runtime_template
    draft = runtime_template(_copy(value))
    if draft.get('direction') == 'event':
        from automation.protocol_catalog import _schema_errors
        contract = draft.get('eventContract')
        if not isinstance(contract, dict) or _schema_errors(contract.get('schema'), 'eventContract.schema'):
            raise CatalogError('上报用例需要有效的字段校验规则')
    if 'responseContract' in draft:
        from automation.protocol_catalog import _schema_errors
        contract = draft['responseContract']
        if not isinstance(contract, dict) or _schema_errors(contract.get('schema'), 'responseContract.schema'):
            raise CatalogError('回复校验规则必须包含有效的 Schema')
    if 'reviewRequirements' in draft and (not isinstance(draft['reviewRequirements'], list)
            or any(not isinstance(item, str) or not item.strip() for item in draft['reviewRequirements'])):
        raise CatalogError('待补充项必须是文字列表')
    if 'requiresSpecification' in draft and type(draft['requiresSpecification']) is not bool:
        raise CatalogError('待补充状态必须是布尔值')
    if 'generation' in draft and not isinstance(draft['generation'], dict):
        raise CatalogError('生成依据必须是对象')
    if any(not isinstance(draft.get(key), str) or not draft[key].strip() for key in _REQUIRED_IDENTITY):
        raise CatalogError("用例草稿缺少协议版本或用例标识")
    if not draft["transport"].strip() or draft["caseType"] not in {"single", "workflow"}:
        raise CatalogError("用例草稿传输或类型无效")
    draft["modelId"] = str(draft.get("modelId") or "").strip()
    if draft.get("status") != "draft" or draft.get("executable") is not False:
        raise CatalogError("生成用例只能保持不可执行草稿状态")
    review = draft.get(_REVIEW_FIELD)
    if review is not None and (
        not isinstance(review, dict)
        or review.get("status") != "confirmed"
        or not isinstance(review.get("reviewer"), str)
        or not review["reviewer"].strip()
        or not isinstance(review.get("reviewedAt"), str)
        or not review["reviewedAt"].strip()
    ):
        raise CatalogError("用例审核元数据无效")
    if not isinstance(draft.get("title"), str) or not draft["title"].strip():
        raise CatalogError("用例草稿名称不能为空")
    if draft["caseType"] == "single":
        if "request" not in draft:
            raise CatalogError("单条用例缺少 request")
        if draft.get("expectedResponse") is None:
            draft["expectedStatus"] = "unknown"
    else:
        steps = draft.get("workflowSteps")
        if not isinstance(steps, list) or not steps:
            raise CatalogError("工作流至少需要一个步骤")
        if draft.get("failurePolicy") in (None, "", {}) or draft.get("timeoutPolicy") in (None, "", {}):
            raise CatalogError("工作流必须声明失败和超时策略")
        seen_cleanup = False
        main_count = 0
        for index, step in enumerate(steps, 1):
            if not isinstance(step, dict) or step.get("phase") not in {"main", "cleanup"} or "request" not in step:
                raise CatalogError(f"工作流步骤 {index} 缺少阶段或请求")
            if step["phase"] == "cleanup":
                seen_cleanup = True
            else:
                main_count += 1
                if seen_cleanup:
                    raise CatalogError("工作流主步骤必须在清理步骤之前")
            if step.get("expectedResponse") is None:
                step["expectedStatus"] = "unknown"
            step["passOnReceipt"] = False
        if not main_count:
            raise CatalogError("工作流至少需要一个主步骤")
    draft["status"] = "draft"
    draft["executable"] = False
    draft["passOnReceipt"] = False
    return draft


def _configuration_supplement(value):
    if not isinstance(value, dict) or not isinstance(value.get('sourceReference'), str):
        raise CatalogError('配置清单缺少原协议来源')
    rows = value.get('fields')
    if not isinstance(rows, list) or not rows or len(rows) > 500:
        raise CatalogError('配置清单需要1至500个字段')
    paths = set()
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get('path'), str)
                or not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+', row['path'])
                or type(row.get('writable')) is not bool or not isinstance(row.get('source'), str)
                or not isinstance(row.get('scope', ''), str) or not isinstance(row.get('description', ''), str)
                or not isinstance(row.get('notes', []), list) or any(not isinstance(v, str) for v in row.get('notes', []))):
            raise CatalogError('配置字段需要完整路径、可写状态和来源')
        key = (row.get('scope'), row['path'])
        if key in paths:
            raise CatalogError('配置清单字段重复，请核对来源文档')
        paths.add(key)
    return _copy(value)


def normalize_document(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or value.get("schemaVersion") != 1:
        raise CatalogError("用例草稿目录版本无效")
    revision = value.get("revision")
    if type(revision) is not int or revision < 0:
        raise CatalogError("用例草稿修订号无效")
    raw = value.get("drafts")
    if not isinstance(raw, list) or len(raw) > _MAX_DRAFTS:
        raise CatalogError("用例草稿数量无效")
    drafts = [_draft(item) for item in raw]
    ids = [(item.get("modelId", ""), item["caseId"]) for item in drafts]
    if len(ids) != len(set(ids)):
        raise CatalogError("用例草稿 ID 重复")
    result = {"schemaVersion": 1, "revision": revision, "drafts": drafts}
    if 'dangerousCases' in value:
        flags = value['dangerousCases']
        if not isinstance(flags, dict) or len(flags) > 3000 or any(not isinstance(k, str) or type(v) is not bool for k, v in flags.items()):
            raise CatalogError('危险标记格式无效')
        result['dangerousCases'] = dict(flags)
    if value.get('configurationSupplements'):
        supplements = value['configurationSupplements']
        if not isinstance(supplements, dict):
            raise CatalogError('配置清单存储格式错误')
        result['configurationSupplements'] = {key: _configuration_supplement(item) for key, item in supplements.items()}
    if len(json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")) > _MAX_BYTES:
        raise CatalogError("用例草稿目录超过 2 MiB 上限")
    return result


def _has_decidable_expectation(step: dict[str, Any]) -> bool:
    if step.get('direction') == 'event':
        from automation.imported_mqtt_events import event_issue
        return not event_issue(step) and not step.get('requiresSpecification') and not step.get('reviewRequirements')
    status = step.get("expectedStatus")
    return (
        step.get("request") is not None
        and step.get("expectedResponse") is not None
        and status is not None
        and not (isinstance(status, str) and status.strip().casefold() in {"", "unknown", "null"})
    )


def _has_policy(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip()) and value.strip().casefold() != "unknown"
    return isinstance(value, (dict, list)) and bool(value)


def _model_has_protocol_binding(draft: dict[str, Any], protocol_document: dict[str, Any]) -> bool:
    catalog = protocol_document.get("catalog") if isinstance(protocol_document, dict) else None
    bindings = catalog.get("bindings") if isinstance(catalog, dict) else None
    if not isinstance(bindings, list) or not draft.get("modelId"):
        return False
    for binding in bindings:
        reference = binding.get("reference") if isinstance(binding, dict) else None
        if (binding.get("modelId") == draft["modelId"] and isinstance(reference, dict)
                and reference.get("transport") == draft["transport"]
                and reference.get("adapterId") == draft["adapterId"]
                and reference.get("version") == draft["protocolVersion"]
                and reference.get("revisionId") in (None, draft["protocolRevisionId"])):
            return True
    return False


def _validate_local_model(model_id: str) -> None:
    from automation.device_profiles import load_device_profile_catalog
    resolution = load_device_profile_catalog(strict=True).resolve_model(model_id)
    if resolution.blocked or resolution.profile is None:
        raise CatalogError("型号必须是已发布型号")


def _validate_review(draft: dict[str, Any], protocol_document: dict[str, Any] | None, profiles=None, *, catalog=None) -> None:
    if protocol_document is None:
        raise CatalogError("审核时必须校验已发布协议版本")
    if draft.get('requiresSpecification') or draft.get('reviewRequirements'):
        raise CatalogError('待补充：' + '；'.join(draft.get('reviewRequirements') or ['确认用例输入、预期及前置条件']))
    if draft.get('direction') != 'event' and draft.get('generation') and draft.get('caseType') == 'single' and not draft.get('expectedResponse'):
        raise CatalogError('待补充：候选用例需要实际可判定的预期回复，不能留空')
    from automation.linked_case_review import is_linked, validate_links
    if is_linked(draft):
        validate_links(draft, protocol_document, profiles)
        return
    try:
        protocol = catalog or ProtocolCatalog.from_dict(protocol_document.get("catalog"))
    except (AttributeError, TypeError) as exc:
        raise CatalogError("协议目录无效，不能审核") from exc
    if not any(
        (item.transport, item.adapter_id, item.version, item.revision_id, item.source_reference)
        == (draft["transport"], draft["adapterId"], draft["protocolVersion"], draft["protocolRevisionId"], draft["sourceReference"])
        for item in protocol.published
    ):
        raise CatalogError("草稿关联的已发布协议修订不存在或已变更")
    if not _model_has_protocol_binding(draft, protocol_document):
        raise CatalogError("草稿型号未绑定其协议版本")

    steps = draft.get("workflowSteps", []) if draft["caseType"] == "workflow" else [draft]
    main_steps = steps if draft["caseType"] == "single" else [step for step in steps if step.get("phase") == "main"]
    if not main_steps or any(not _has_decidable_expectation(step) for step in main_steps):
        raise CatalogError("单条用例及流程主步骤都必须填写可判定的预期回复和预期状态")
    if draft["caseType"] == "workflow" and not all(
        _has_policy(draft.get(key)) for key in ("failurePolicy", "timeoutPolicy")
    ):
        raise CatalogError("流程审核需要明确的失败策略和超时策略")


def operate(document: dict[str, Any], action: str, body: dict[str, Any], *, protocol_document: dict[str, Any] | None = None, reviewer: str | None = None, profiles=None) -> tuple[dict[str, Any], dict[str, Any]]:
    document = normalize_document(document)
    from automation.catalog_recycle import require_active, is_deleted
    if action != "list" and protocol_document:
        target = body.get("draft") if isinstance(body.get("draft"), dict) else body
        stored = next((row for row in document["drafts"] if row["caseId"] == target.get("caseId") and row["modelId"] == target.get("modelId")), {})
        require_active(protocol_document, target.get("modelId"), "case", target.get("transport", stored.get("transport")), target.get("caseId"))
        if stored.get("sourceCaseId"):
            require_active(protocol_document, stored["modelId"], "case", stored["transport"], stored["sourceCaseId"])
    if action == "list":
        if 'modelId' in body:
            document = {**document, 'drafts': [d for d in document['drafts'] if d.get('modelId') == body['modelId']
                         and (not body.get('transport') or d['transport'] == body['transport'])]}
        from automation.linked_case_review import review_state
        from automation.imported_mqtt_execution import execution_issue
        from automation.imported_case_closure import closure_plan
        visible = [review_state(draft, protocol_document, profiles) for draft in document["drafts"]
            if not is_deleted(protocol_document or {}, draft["modelId"], "case", draft["transport"], draft["caseId"])
            and not is_deleted(protocol_document or {}, draft["modelId"], "case", draft["transport"], draft.get("sourceCaseId"))]
        from automation.imported_crud import crud_links
        links = crud_links(protocol_document or {}, document)
        checks = []
        parsed_catalog = ProtocolCatalog.from_dict(protocol_document['catalog']) if protocol_document else None
        for draft in visible:
            reason = ''
            try:
                _validate_review(draft, protocol_document, profiles, catalog=parsed_catalog)
            except CatalogError as exc:
                reason = str(exc)
            closure = closure_plan(draft, protocol_document or {}, document) if draft.get('transport') == 'mqtt' else None
            closure_issue = '请先审核同版本的配置查询用例，才能进行配置闭环' if draft.get('configurationTest') and (closure or {}).get('kind') != 'config' else ''
            checks.append({'caseId': draft['caseId'], 'modelId': draft['modelId'], 'ready': not reason, 'reason': reason,
                           'executionReason': reason or execution_issue(draft) or closure_issue,
                           'crud': links.get((draft['modelId'], draft['caseId'])),
                           'closure': closure})
        return document, {"ok": True, **document, "drafts": visible, 'reviewChecks': checks}
    if action == "simulate":
        if protocol_document is None:
            raise CatalogError("缺少协议目录，无法模拟")
        from automation.linked_case_review import is_linked, simulate_linked_case
        selected = next((draft for draft in document["drafts"] if draft["caseId"] == body.get("caseId") and draft["modelId"] == body.get("modelId")), None)
        if selected and is_linked(selected):
            return document, simulate_linked_case(selected, protocol_document, profiles, body.get("mockReply"), body.get("mockVariables"))
        from automation.generated_case_execution import simulate_generated_case
        return document, simulate_generated_case(
            protocol_document, document,
            model_id=str(body.get("modelId") or ""), case_id=str(body.get("caseId") or ""),
            mock_reply=body.get("mockReply"),
            runtime_context=body.get('runtimeContext'),
        )
    if action == "delete":
        raise CatalogError("请通过回收站删除用例，原永久删除接口已停用")
    if action not in {"generate", "save", "review", "review-batch", "mark-dangerous"}:
        raise CatalogError("用例草稿操作无效")
    if type(body.get("revision")) is not int or body["revision"] != document["revision"]:
        raise CatalogError("用例草稿已被其他页面修改，请重新加载")
    drafts = list(document["drafts"])
    supplements = _copy(document.get('configurationSupplements', {}))
    extra = {}
    flags = dict(document.get('dangerousCases', {}))
    if action == 'mark-dangerous':
        identity = [body.get(key) for key in ('modelId', 'transport', 'caseId')]
        if any(not isinstance(value, str) or not value.strip() or len(value) > 256 for value in identity) or type(body.get('dangerous')) is not bool:
            raise CatalogError('危险标记需要型号、协议、用例和布尔值')
        if profiles is not None and identity[0] not in profiles:
            raise CatalogError('危险标记需要已发布型号')
        flags[json.dumps(identity, ensure_ascii=False, separators=(',', ':'))] = body['dangerous']
        count = 0
    elif action == "generate":
        if protocol_document is None:
            raise CatalogError("缺少已发布协议目录")
        model_id = str(body.get("modelId") or "").strip()
        if not model_id:
            raise CatalogError("生成用例草稿必须指定已发布型号")
        _, generated = protocol_operation(protocol_document, "generate-cases", {"reference": body.get("reference")})
        from automation.case_generation_patterns import expand_case_drafts
        reference = body['reference']
        published = next(item for item in protocol_document['catalog']['published'] if all(
            item.get(key) == reference.get(key) for key in ('adapterId', 'transport', 'version')))
        eligible_history = [item for item in drafts if item.get('modelId') == model_id
                            and not is_deleted(protocol_document, model_id, 'case', item['transport'], item['caseId'])]
        supplement_key = json.dumps([model_id, published['revisionId']])
        if body.get('configurationSupplement') is not None:
            supplement = _configuration_supplement(body['configurationSupplement'])
            if supplement['sourceReference'] != published['sourceReference']:
                raise CatalogError('补充配置清单必须来自当前已发布协议的原文')
            supplements[supplement_key] = supplement
        published = _copy(published)
        if supplement_key in supplements:
            published.setdefault('metadata', {}).setdefault('mqttDetails', {})['configurationFields'] = supplements[supplement_key]['fields']
        generated['drafts'], extra['generationSummary'] = expand_case_drafts(published, generated['drafts'], eligible_history)
        from automation.case_response_contract import use_document_contract
        generated['drafts'] = [use_document_contract(_draft(item), published) for item in generated['drafts']]
        generated["drafts"] = [{**item, "modelId": model_id} for item in generated["drafts"]]
        if any(not _model_has_protocol_binding(item, protocol_document) for item in generated["drafts"]):
            raise CatalogError("指定型号未绑定所选协议版本")
        existing = {(item.get("modelId", ""), item["caseId"]) for item in drafts}
        # Regeneration is append-only: saved edits and reviews are authoritative.
        extra['updatedExpectations'] = 0
        additions = [_draft(item) for item in generated["drafts"]
                     if (model_id, item["caseId"]) not in existing
                     and not is_deleted(protocol_document, model_id, 'case', item['transport'], item['caseId'])]
        drafts.extend(additions)
        count = len(additions)
    elif action == 'review-batch':
        actor = str(reviewer or '').strip()
        model_id = str(body.get('modelId') or '').strip()
        case_ids = body.get('caseIds')
        if not actor or not model_id or not isinstance(case_ids, list) or not case_ids or len(case_ids) > _MAX_DRAFTS or any(not isinstance(v, str) for v in case_ids):
            raise CatalogError('批量审核需要型号、用例列表和服务端审核人')
        reviewed_ids, skipped = [], []
        selected_ids = set(case_ids)
        for case_id in selected_ids:
            index = next((i for i, d in enumerate(drafts) if d['caseId'] == case_id and d['modelId'] == model_id and d['transport'] == body.get('transport')), None)
            if index is None:
                skipped.append({'caseId': case_id, 'reason': '此型号或协议类型下找不到用例'})
                continue
            draft = drafts[index]
            if draft.get('review', {}).get('status') == 'confirmed':
                skipped.append({'caseId': case_id, 'reason': '已经审核'})
                continue
            try:
                require_active(protocol_document, model_id, 'case', draft['transport'], case_id)
                if draft.get('sourceCaseId'):
                    require_active(protocol_document, model_id, 'case', draft['transport'], draft['sourceCaseId'])
                _validate_review(draft, protocol_document, profiles)
            except CatalogError as exc:
                skipped.append({'caseId': case_id, 'reason': str(exc)})
                continue
            drafts[index] = {**draft, 'review': {'status': 'confirmed', 'reviewer': actor,
                'reviewedAt': datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')}}
            reviewed_ids.append(case_id)
        extra['batchReview'] = {'reviewed': reviewed_ids, 'skipped': skipped}
        count = 0
    elif action == "save":
        raw_draft = body.get("draft")
        if not isinstance(raw_draft, dict) or _REVIEW_FIELDS.intersection(raw_draft):
            raise CatalogError("审核元数据由服务端管理，不能随草稿提交")
        updated = _draft(raw_draft)
        updated.pop("reviewRequired", None)
        updated.pop("blockedReason", None)
        index = next((index for index, item in enumerate(drafts)
                      if (item.get("modelId", ""), item["caseId"]) == (updated["modelId"], updated["caseId"])), None)
        assigning_legacy = False
        if index is None and updated["modelId"]:
            index = next((index for index, item in enumerate(drafts)
                          if not item.get("modelId") and item["caseId"] == updated["caseId"]), None)
            assigning_legacy = index is not None
        if index is None:
            from automation.linked_case_review import is_linked, validate_links
            if not is_linked(updated):
                raise CatalogError("用例草稿不存在；请先从已发布协议生成")
            validate_links(updated, protocol_document, profiles)
            drafts.append(updated)
            index = len(drafts) - 1
        if any(drafts[index][key] != updated[key] for key in _IDENTITY if key != "modelId") or (
            drafts[index].get("modelId", "") != updated.get("modelId", "") and not assigning_legacy
        ):
            raise CatalogError("用例草稿的协议版本和身份不可修改")
        drafts[index] = updated
        count = 0
    elif action == "review":
        case_id, model_id = str(body.get("caseId") or ""), str(body.get("modelId") or "").strip()
        index = next((index for index, item in enumerate(drafts)
                      if item["caseId"] == case_id and item.get("modelId", "") == model_id), None)
        if index is None:
            raise CatalogError("用例草稿不存在")
        if not model_id:
            raise CatalogError("旧用例草稿待分配型号，不能审核")
        if drafts[index].get(_REVIEW_FIELD):
            raise CatalogError("此草稿已审核；修改并保存后可重新审核")
        actor = str(reviewer or "").strip()
        if not actor:
            raise CatalogError("缺少服务端审核人身份")
        _validate_review(drafts[index], protocol_document, profiles)
        drafts[index] = {
            **drafts[index],
            _REVIEW_FIELD: {
                "status": "confirmed",
                "reviewer": actor,
                "reviewedAt": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            },
        }
        count = 0
    updated = normalize_document({"schemaVersion": 1, "revision": document["revision"] + 1, "drafts": drafts,
                                  'configurationSupplements': supplements, 'dangerousCases': flags})
    response = {"ok": True, **updated, "generatedCount": count, **extra}
    if body.get('responseMode') == 'compact':
        target = body.get('draft') or body
        response = {"ok": True, "revision": updated['revision'], 'generatedCount': count, **extra,
                    'dangerousCases': flags, 'drafts': [d for d in updated['drafts']
                        if (d['modelId'], d['caseId']) == (target.get('modelId'), target.get('caseId'))]}
    return updated, response


def local_api(action: str, body: dict[str, Any] | None = None, *, path: Path = DRAFT_PATH,
              protocol_document: dict[str, Any] | None = None) -> dict[str, Any]:
    with _LOCK:
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            document = empty_document()
        except (OSError, ValueError) as exc:
            raise CatalogError(f"用例草稿目录读取失败：{exc}") from exc
        if action in {"generate", "review", "review-batch", "simulate", "save", "list", "mark-dangerous"} and protocol_document is None:
            from automation.protocol_catalog_service import local_api as protocol_api
            protocol_document = protocol_api("list")
        if action in {"generate", "simulate", "review", "review-batch"} and body and body.get("modelId"):
            _validate_local_model(str(body["modelId"]))
        if action == "save" and body and isinstance(body.get("draft"), dict):
            raw_draft = body["draft"]
            if raw_draft.get("modelId"):
                _validate_local_model(str(raw_draft["modelId"]))
        from automation.device_profiles import load_device_profile_catalog
        profiles = {profile.model_id: profile for profile in load_device_profile_catalog(strict=True).list_published()}
        updated, response = operate(document, action, body or {}, protocol_document=protocol_document,
                                    reviewer="local" if action in {"review", "review-batch"} else None, profiles=profiles)
        if updated["revision"] != document["revision"]:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(updated, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(path)
        return response

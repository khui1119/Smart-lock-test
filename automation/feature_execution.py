"""Apply only server-published model revisions to existing transport sessions."""
from copy import deepcopy
import re
import time

from automation.protocol_catalog import CatalogError, ProtocolCatalog
from automation.feature_revisions import active_release


def changed_operations(document, model_id, transport, *, catalog=None):
    catalog = catalog or ProtocolCatalog.from_dict(document["catalog"])
    deleted = {operation_id for row in catalog.recycle_bin if row["modelId"] == model_id
               and row.get("transport") == transport and row["kind"] == "feature"
               for operation_id in row.get("operationIds", [])}
    return deleted | {operation_id for selection in catalog.feature_selections
            if selection["base"].get("modelId") == model_id and selection["base"].get("transport") == transport
            for operation_id in _blocked_operation_ids(active_release(catalog, selection["base"], selection["featureId"]))}


def _blocked_operation_ids(release):
    if release["definition"].get("supportStatus") != "supported":
        return [row["id"] for row in release["definition"].get("operationVariants", [])]
    return release.get("contentChangedIds", [])


def published_capabilities(document, model_id, transport, *, catalog=None):
    catalog = catalog or ProtocolCatalog.from_dict(document["catalog"])
    return {selected["featureId"]: active_release(catalog, selected["base"], selected["featureId"])["definition"]["supportStatus"]
            for selected in catalog.feature_selections
            if selected["base"].get("modelId") == model_id and selected["base"].get("transport") == transport
            and selected["base"].get("kind") == "builtin"}


def effective_profile(document, profile, transport):
    from dataclasses import replace
    from automation.device_profiles import CapabilityStatus
    overrides = published_capabilities(document, profile.model_id, transport)
    from automation.catalog_recycle import entries, is_deleted
    if is_deleted(document, profile.model_id) or is_deleted(document, profile.model_id, 'case', transport):
        overrides.update({key: "unsupported" for key in profile.capabilities})
    overrides.update({row["itemId"]: "unsupported" for row in entries(document)
                      if row["kind"] == "feature" and row["modelId"] == profile.model_id and row["transport"] == transport})
    if not overrides:
        return profile
    return replace(profile, capabilities={**profile.capabilities, **{key: CapabilityStatus(value) for key, value in overrides.items()}})


def _workflow_family(transport, case_id):
    # These legacy flows share readback/cleanup operations even when the main ID differs.
    prefixes = (("getConfig", "setConfig", "control"), ("insertPermission", "getPermission", "delPermission", "clearPermission")) if transport == "mqtt" else (("config.", "control."), ("whitelist.",))
    return next((index for index, group in enumerate(prefixes) if str(case_id or "").startswith(group)), None)


def requires_review(document, model_id, transport, case_id):
    changed = changed_operations(document, model_id, transport)
    family = _workflow_family(transport, case_id)
    return case_id in changed or (family is not None and any(_workflow_family(transport, value) == family for value in changed))


def require_builtin_review(document, model_id, transport, case_id):
    from automation.catalog_recycle import require_active
    require_active(document, model_id, "case", transport, case_id)
    if requires_review(document, model_id, transport, case_id):
        raise CatalogError("协议收发已更新；该用例及关联回查/清理需重新审核，未发送。请在用例管理关联新操作后离线模拟")


def operation_for_case(document, model_id, transport, case_id, *, catalog=None):
    catalog = catalog or ProtocolCatalog.from_dict(document["catalog"])
    for selected in catalog.feature_selections:
        base = selected["base"]
        if base.get("modelId") != model_id or base.get("transport") != transport or base.get("kind") != "builtin":
            continue
        release = active_release(catalog, base, selected["featureId"])
        for operation in release["definition"].get("operationVariants", []):
            if operation["id"] == case_id:
                return {"release": release, "operation": deepcopy(operation), "changed": case_id in release.get("contentChangedIds", [])}
    return None


def pinned_operation(document, model_id, transport, request, current):
    """Preserve the loaded naming revision; clients cannot supply its contents."""
    if "protocolRevision" not in request:
        return current
    reference = request["protocolRevision"]
    if reference is None:
        return None
    if not isinstance(reference, dict):
        raise CatalogError("用例协议修订引用无效，请刷新")
    catalog = ProtocolCatalog.from_dict(document["catalog"])
    release = next((item for item in catalog.feature_releases if item["revisionId"] == reference.get("revisionId")
                    and item["base"]["modelId"] == model_id and item["base"]["transport"] == transport), None)
    operation = next((row for row in release["definition"].get("operationVariants", []) if row["id"] == request.get("caseId")), None) if release else None
    if not operation or request.get("caseId") in release["contentChangedIds"]:
        raise CatalogError("用例修订不匹配或收发内容需重新审核，请刷新")
    return {"release": release, "operation": deepcopy(operation), "changed": False}


def materialize(value, request, *, sent=None):
    variables = {"uuid": request.get("uuid"), "time": request.get("time", int(time.time())),
                 "serialNo": (sent or {}).get("serialNo", request.get("serialNo")), "firmwareUrl": request.get("firmwareUrl"),
                 "firmwareMd5": request.get("firmwareMd5")}
    passwords = request.get("testPasswords") or {}
    def replace_variable(match):
        name = match.group(1)
        if name.startswith("testPassword."):
            role = name.removeprefix("testPassword.").removesuffix(".hex")
            result = passwords.get(role)
            if not isinstance(result, str) or not re.fullmatch(r"[0-9]{6}", result):
                raise CatalogError("本轮测试密码尚未生成，未发送协议修订")
            return result.encode("utf-8").hex().upper() if name.endswith(".hex") else result
        result = variables.get(name)
        if result is None:
            raise CatalogError(f"运行时变量 {name} 尚未明确，未发送协议修订")
        return str(result)
    if isinstance(value, dict):
        return {key: materialize(item, request, sent=sent) for key, item in value.items()}
    if isinstance(value, list):
        return [materialize(item, request, sent=sent) for item in value]
    if isinstance(value, str):
        exact = re.fullmatch(r"\$\{([^}]+)\}", value)
        if exact and exact[1] in variables and variables[exact[1]] is not None:
            return variables[exact[1]]
        return re.sub(r"\$\{([^}]+)\}", replace_variable, value).replace("{uuid}", str(request.get("uuid") or ""))
    return value


def prepare_mqtt(request, document, model_id):
    require_builtin_review(document, model_id, "mqtt", request.get("caseId"))
    selected = operation_for_case(document, model_id, "mqtt", request.get("caseId"))
    if not selected:
        return request, pinned_operation(document, model_id, "mqtt", request, None)
    if selected["release"]["definition"].get("supportStatus") != "supported":
        raise CatalogError("已发布协议修订将此功能标为不支持，未发送")
    if not selected["changed"]:
        return request, pinned_operation(document, model_id, "mqtt", request, selected)
    raise CatalogError("协议收发已更新；请在用例管理关联新协议操作、复核回查与清理后离线模拟")


def prepare_ble_preset(preset, request, document, model_id):
    require_builtin_review(document, model_id, "ble", request.get("caseId"))
    selected = operation_for_case(document, model_id, "ble", request.get("caseId"))
    if not selected:
        return preset
    if selected["release"]["definition"].get("supportStatus") != "supported":
        raise CatalogError("已发布协议修订将此功能标为不支持，未发送")
    if not selected["changed"]:
        pinned = pinned_operation(document, model_id, "ble", request, selected)
        return {**preset, "title": pinned["operation"]["label"]} if pinned else preset
    raise CatalogError("协议收发已更新；旧 BLE 流程需重新审核，未发送")


def _contains(actual, expected):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(key in actual and _contains(actual[key], value) for key, value in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, list) and len(actual) == len(expected) and all(_contains(a, b) for a, b in zip(actual, expected))
    return type(actual) is type(expected) and actual == expected


def attach_revision_result(result, selected, request, transport):
    if not selected:
        return result
    release, operation = selected["release"], selected["operation"]
    result["protocolRevision"] = {"revisionId": release["revisionId"], "version": release["version"], "featureId": release["featureId"],
                                  "operationId": operation["id"], "label": operation["label"], "modelId": release["base"]["modelId"], "transport": transport}
    return result


def decorate_cases(document, model_id, transport, presets, cases):
    presets, cases = deepcopy(presets), deepcopy(cases)
    from automation.catalog_recycle import is_deleted
    cases = [case for case in cases if not is_deleted(document, model_id, "case", transport, case["id"])]
    presets = {key: value for key, value in presets.items() if not is_deleted(document, model_id, "case", transport, key)}
    catalog = ProtocolCatalog.from_dict(document['catalog'])
    capabilities = published_capabilities(document, model_id, transport, catalog=catalog)
    changed = changed_operations(document, model_id, transport, catalog=catalog)
    changed_families = {_workflow_family(transport, value) for value in changed} - {None}
    for case in cases:
        case["protocolCapabilities"] = deepcopy(capabilities)
        case["needsProtocolReview"] = case['id'] in changed or _workflow_family(transport, case['id']) in changed_families
        selected = operation_for_case(document, model_id, transport, case["id"], catalog=catalog)
        if not selected:
            continue
        release, operation = selected["release"], selected["operation"]
        case["title"] = operation["label"]
        case["protocolSupportStatus"] = release["definition"].get("supportStatus")
        case["protocolRevision"] = {"revisionId": release["revisionId"], "version": release["version"], "featureId": release["featureId"]}
        if case["id"] in presets:
            preset = presets[case["id"]]
            preset["title"] = operation["label"]
            if selected["changed"]:
                if transport == "mqtt":
                    # Keep original runtime password generation; the server resolves published templates.
                    preset["expectedCode"] = operation["expectedResponse"]["code"]
                else:
                    preset["expectedStatus"] = operation["expectedResponse"]["statusHex"]
                    preset["expectedDataHex"] = operation["expectedResponse"].get("dataHex", "")
            preset["protocolRevision"] = deepcopy(case["protocolRevision"])
    return presets, cases

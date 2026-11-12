"""Keep extracted common-field rules separate from actual document uncertainties."""

from copy import deepcopy
import re
import json

LEGACY_SCHEMA_REVIEW = "已按通用字段表提取，需核对各接口例外及条件必填规则"


def is_example_heading(row):
    return (isinstance(row, dict) and not row.get("type") and not row.get("description") and row.get("required") is None
            and bool(re.fullmatch(r"(?:发送|请求|返回|回复)(?:成功|失败)?示例[：:]?", row.get("name", ""))))


def documented_envelope(row):
    if isinstance(row.get("value"), dict):
        return row["value"]
    # Read only root field names/types from broken examples; never repair their payload.
    raw = row.get("raw", "").strip()
    if not raw.startswith("{") or not raw.endswith("}"):
        return {}
    tokens = re.findall(r'"(?:\\.|[^"\\])*"|[{}\[\]:,]|[^\s{}\[\]:,"]+', raw)
    depth, result = 0, {}
    for i, token in enumerate(tokens):
        if depth == 1 and token.startswith('"') and tokens[i + 1:i + 2] == [":"]:
            value = tokens[i + 2] if i + 2 < len(tokens) else ""
            try:
                result[json.loads(token)] = {} if value == "{" else [] if value == "[" else json.loads(value)
            except (ValueError, TypeError):
                return {}
        if token in ("{", "["):
            depth += 1
        elif token in ("}", "]"):
            depth -= 1
    return result if depth == 0 else {}


def example_schema(fields, example, side):
    """Apply documented interface exceptions only to unchanged imported common rules."""
    schema = fields[side + "Schema"]
    details = fields.get("mqttDetails", {})
    if (not isinstance(details, dict) or details.get("topicMode") != "per_operation"
            or schema != common_field_schema(details.get(side + "Parameters", []))):
        return schema
    feature = next((f for f in fields.get("features", []) if f.get("id") == example.get("featureId")), {})
    samples = [sample for r in feature.get("documentExamples", {}).get(side, []) if (sample := documented_envelope(r))]
    if side == "response":
        response = example.get("expectedResponse")
        code = response.get("code") if isinstance(response, dict) else None
        samples = [s for s in samples if s.get("code") == code]
    if not samples:
        return schema
    result = deepcopy(schema)
    result["required"] = [name for name in schema.get("required", []) if all(name in s for s in samples)]
    for name, rule in result.get("properties", {}).items():
        values = [s[name] for s in samples if name in s]
        types = {"null" if v is None else "boolean" if isinstance(v, bool) else
                 "object" if isinstance(v, dict) else "array" if isinstance(v, list) else
                 "string" if isinstance(v, str) else "integer" if isinstance(v, int) else "number" for v in values}
        if len(types) == 1:
            rule["type"] = types.pop()
        elif types:
            rule.pop("type", None)
    return result


def common_field_schema(rows):
    common = [row for row in rows if row.get("scope") == "common"]
    return {"type": "object", "properties": {
        row["name"]: {"type": row["type"]} if row.get("type") in
        {"string", "number", "integer", "boolean", "object", "array"} else {}
        for row in common}, "required": [row["name"] for row in common if row.get("required") is True]}


def normalize_imported_schema_evidence(fields, evidence):
    """Recognize only unchanged legacy importer defaults; retain specific doubts."""
    details = fields.get("mqttDetails") or {}
    if fields.get("transport") != "mqtt" or details.get("topicMode") != "per_operation":
        return evidence
    result = dict(evidence)
    for side in ("request", "response"):
        key = side + "Schema"
        item = evidence.get(key, {})
        rows = details.get(side + "Parameters")
        if (item.get("status") != "unknown" or item.get("conflictDetails") != LEGACY_SCHEMA_REVIEW
                or not item.get("source") or item.get("resolution") or not isinstance(rows, list)
                or any(not isinstance(row, dict) or not row.get("name") for row in rows)):
            continue
        if fields.get(key) == common_field_schema(rows):
            result[key] = {**item, "status": "confirmed", "conflictDetails": ""}
    return result

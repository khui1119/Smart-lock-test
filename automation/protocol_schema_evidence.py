"""Keep extracted common-field rules separate from actual document uncertainties."""

LEGACY_SCHEMA_REVIEW = "已按通用字段表提取，需核对各接口例外及条件必填规则"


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

"""Additive report classification, compatible with records from older runners."""

RESULT_CATEGORIES = {
    "passed": "通过",
    "device-error": "设备返回不符",
    "verification-mismatch": "业务校验不符",
    "malformed-reply": "回复格式/字段异常",
    "no-reply": "未收到回复",
    "skipped": "已跳过",
    "not-supported": "型号不支持",
    "blocked": "执行已阻止",
    "manual-verification": "待人工验证",
    "execution-error": "执行异常",
    "unclassified": "失败待定位",
}


def result_category(record):
    if record.get("status") == "成功":
        return "passed"
    status_category = {"已跳过": "skipped", "不支持": "not-supported", "已阻止": "blocked", "待人工验证": "manual-verification"}.get(record.get("status"))
    if status_category:
        return status_category
    category = record.get("resultCategory")
    if category in RESULT_CATEGORIES and category != "passed":
        return category
    if record.get("message") in ("未收到回复", "监听窗口内未收到设备上报"):
        return "no-reply"
    return "unclassified"


def summarize_results(records, planned_total=0):
    counts = dict.fromkeys(RESULT_CATEGORIES, 0)
    for record in records:
        counts[result_category(record)] += 1
    return {
        "total": planned_total or len(records),
        "completed": len(records),
        "passed": sum(record.get("status") == "成功" for record in records),
        "failed": sum(record.get("status") == "失败" for record in records),
        "noReply": counts["no-reply"],
        "skipped": counts["skipped"],
        "notSupported": counts["not-supported"],
        "blocked": counts["blocked"],
        "manualVerification": counts['manual-verification'],
        "categoryCounts": counts,
    }


def verification_labels(record):
    check = record.get('functionalVerification')
    if not isinstance(check, dict):
        return None
    protocol = record.get('protocolVerdict')
    verdict = check.get('verdict') or {}
    functional = ('未完成' if not protocol or not protocol.get('passed') else
                  '待人工验证' if check.get('kind') == 'manual' else
                  '通过' if verdict.get('passed') else
                  '待人工验证' if verdict.get('resultCategory') == 'manual-verification' else '失败')
    return {'protocol': ('协议应答未执行' if not protocol else '协议应答通过' if protocol.get('passed') else '协议应答未通过'),
            'functional': functional}


def result_headline(record):
    labels = verification_labels(record)
    return labels['protocol'] if labels else f"{record.get('status', '')} · {RESULT_CATEGORIES[result_category(record)]}"


def result_diagnostic_text(record):
    labels = verification_labels(record)
    lines = [labels['protocol'], f"功能验证：{labels['functional']}"] if labels else [f"结果分类：{RESULT_CATEGORIES[result_category(record)]}"]
    for key, label in (("resultStage", "判定阶段"), ("diagnosticExpected", "预期"), ("diagnosticActual", "实际")):
        if record.get(key):
            lines.append(f"{label}：{record[key]}")
    return "；".join(lines)


def category_summary_text(records):
    counts = summarize_results(records)["categoryCounts"]
    return "；".join(f"{RESULT_CATEGORIES[key]} {value}" for key, value in counts.items() if value)

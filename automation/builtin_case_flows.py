"""Read-only case parameters for known configuration write/readback flows."""
from copy import deepcopy
import json

import ble_protocol
from automation.capability_catalog import required_capabilities_for_case
from automation.case_definitions import COMMAND_PRESETS


def _operation(features, operation_id):
    matches = [(feature, row) for feature in features
               if feature["definition"].get("supportStatus") == "supported"
               for row in feature["definition"].get("operationVariants", []) if row["id"] == operation_id]
    if not matches:
        return None
    def signature(pair):
        feature, row = pair
        return json.dumps({"source": feature["source"], "row": {key: value for key, value in row.items()
                           if key not in {"label", "description"}},
                           "topics": [row.get(key) or feature["definition"].get(key) or ""
                                      for key in ("requestTopic", "responseTopic")]}, sort_keys=True)
    # Feature-level revisions may have different IDs, but their shared wire values must agree.
    if len({signature(pair) for pair in matches}) != 1:
        return None
    return matches[0][1]


def _step(transport, row, *, role=None, request=None, expected=None):
    result = {"operationId": row["id"], "requiredCapabilities": required_capabilities_for_case(transport, row["id"]),
              "phase": "main", "label": row["label"], "request": deepcopy(request if request is not None else row["request"]),
              "expectedResponse": deepcopy(expected if expected is not None else row["expectedResponse"])}
    if role:
        result.update(role=role, label=f"回查：{row['label']}")
    return result


def configuration_case_flows(features, transport):
    """Expand existing setConfig / BLE 0x07 TLV readback rules, without device IO."""
    flows = {}
    ids = {row["id"] for feature in features for row in feature["definition"].get("operationVariants", [])}
    operations = {operation_id: _operation(features, operation_id) for operation_id in ids}
    for operation_id in sorted(ids):
        main = operations[operation_id]
        if not main or not isinstance(main.get("request"), dict) or not isinstance(main.get("expectedResponse"), dict):
            continue
        request, expected = main["request"], main["expectedResponse"]
        steps = [_step(transport, main)]
        pending = []
        if transport == "mqtt" and request.get("cmd") == "setConfig" and expected.get("code") == "000000":
            data = request.get("data")
            if not isinstance(data, dict):
                continue
            # Same grouping as app.js buildVerificationRequests: one query per configuration section.
            for section, values in data.items():
                query_id = next((key for key, preset in COMMAND_PRESETS.items()
                                 if preset.get("cmd", key) == "getConfig" and preset.get("data") == section
                                 and not preset.get("allowInvalid")), None)
                query = operations.get(query_id)
                if not query or not query.get("request") or not query.get("expectedResponse"):
                    pending.append(f"{section} 的配置回查操作待关联")
                    continue
                reply = {**deepcopy(query["expectedResponse"]), "data": {section: deepcopy(values)}}
                query_request = {**deepcopy(query["request"]), "data": section}
                steps.append(_step(transport, query, role="readback", request=query_request, expected=reply))
            flows[operation_id] = {"steps": steps, "pendingFields": pending}
        elif transport == "ble" and str(request.get("commandHex", "")).lower() == "0x07" and expected.get("statusHex") == "0x00":
            data_hex = request.get("dataHex")
            if not isinstance(data_hex, str) or "${" in data_hex:
                continue
            try:
                fields = ble_protocol.decode_tlv(ble_protocol.bytes_from_hex(data_hex))
            except ValueError:
                continue
            if not fields or any(not item["length"] for item in fields):
                continue
            for field in fields:
                query_data = ble_protocol.tlv(int(field["tag"], 16), b"").hex().upper()
                query = next((operations[key] for key in sorted(ids)
                              if (operations[key] or {}).get("request") ==
                              {"commandHex": "0x07", "dataHex": query_data}), None)
                if not query or not query.get("expectedResponse"):
                    pending.append(f"{field['tag']} 的配置回查操作待关联")
                    continue
                reply = {**deepcopy(query["expectedResponse"]), "dataHex":
                         ble_protocol.tlv(int(field["tag"], 16), ble_protocol.bytes_from_hex(field["valueHex"])).hex().upper()}
                steps.append(_step(transport, query, role="readback", expected=reply))
            flows[operation_id] = {"steps": steps, "pendingFields": pending}
    return flows

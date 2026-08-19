from __future__ import annotations

import json
from pathlib import Path

import pytest

from automation import custom_case_catalog


def test_catalog_persists_mqtt_and_ble_sections_in_platform_directory(monkeypatch, tmp_path: Path):
    path = tmp_path / "config" / "custom_cases.json"
    monkeypatch.setattr(custom_case_catalog, "CATALOG_PATH", path)

    mqtt = custom_case_catalog.save_custom_case_catalog({
        "protocol": "mqtt",
        "catalog": {
            "cases": [{
                "id": "custom.mqtt.query",
                "title": "查询新功能",
                "category": "自定义协议",
                "cmd": "queryFeature",
                "expectedCode": "000000",
            }],
            "hiddenCaseIds": ["builtin.hidden"],
        },
    })
    ble = custom_case_catalog.save_custom_case_catalog({
        "protocol": "ble",
        "catalog": {
            "cases": [{
                "id": "custom.ble.nfc",
                "title": "新增 NFC 白名单",
                "category": "NFC",
                "command": "0x10",
                "dataHex": "0104AABBCCDD",
                "expectedStatus": "00",
                "expectedDataHex": "AA55",
                "requiredCapabilities": ["credential.nfc"],
            }],
            "hiddenCaseIds": [],
        },
    })

    assert mqtt["catalog"]["cases"][0]["cmd"] == "queryFeature"
    assert ble["catalog"]["cases"][0] | {
        "command": 0x10,
        "dataHex": "0104AABBCCDD",
        "expectedStatus": "0x00",
        "expectedDataHex": "AA55",
    } == ble["catalog"]["cases"][0]
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["mqtt"]["cases"][0]["id"] == "custom.mqtt.query"
    assert stored["ble"]["cases"][0]["requiredCapabilities"] == ["credential.nfc"]


def test_ble_workflow_requires_two_main_steps(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(custom_case_catalog, "CATALOG_PATH", tmp_path / "custom_cases.json")
    with pytest.raises(Exception, match="至少需要两个主流程步骤"):
        custom_case_catalog.save_custom_case_catalog({
            "protocol": "ble",
            "catalog": {"cases": [{
                "id": "custom.ble.bad",
                "title": "不完整闭环",
                "caseType": "workflow",
                "workflowSteps": [{
                    "label": "新增",
                    "phase": "main",
                    "command": "10",
                    "dataHex": "0104AABBCCDD",
                    "expectedStatus": "00",
                }],
            }]},
        })


def test_catalog_rejects_invalid_ble_hex(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(custom_case_catalog, "CATALOG_PATH", tmp_path / "custom_cases.json")
    with pytest.raises(Exception, match="偶数位 HEX"):
        custom_case_catalog.save_custom_case_catalog({
            "protocol": "ble",
            "catalog": {"cases": [{
                "id": "custom.ble.bad-hex",
                "title": "错误 HEX",
                "command": "10",
                "dataHex": "ABC",
                "expectedStatus": "00",
            }]},
        })

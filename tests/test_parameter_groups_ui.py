"""Offline contract checks for manually created MQTT/BLE parameter groups."""

import subprocess
from pathlib import Path

import pytest

from automation import custom_case_catalog

ROOT = Path(__file__).resolve().parents[1]


def test_parameter_groups_require_explicit_inputs_and_expected_results():
    script = r'''
import assert from "node:assert/strict";
import { parseParameterGroupJson, saveParameterGroup } from "./web/parameter-groups.mjs";

let mqttSaveCalls = 0;
let mqttSavedCases;
const mqttCases = await saveParameterGroup({
  text: JSON.stringify([
  { label: "quiet", data: { mode: 0 }, expectedCode: "000012" },
  { label: "loud", data: { mode: 1 }, expectedCode: "000013" },
  ]),
  transport: "mqtt", token: "stable", runOrder: 90010, existingCases: [],
  baseCase: { title: "Set sound", cmd: "setSound", category: "config", dangerous: false },
  save: async (cases) => { mqttSaveCalls++; mqttSavedCases = cases; },
});
assert.equal(mqttSaveCalls, 1);
assert.equal(mqttSavedCases.length, 2);
assert.equal(mqttCases.length, 2);
assert.notEqual(mqttCases[0].id, mqttCases[1].id);
assert.notEqual(mqttCases[0].title, mqttCases[1].title);
assert.equal(mqttCases[0].parameterGroupId, mqttCases[1].parameterGroupId);
assert.deepEqual(mqttCases.map((item) => item.parameterIndex), [1, 2]);
assert.deepEqual(mqttCases.map((item) => item.parameterLabel), ["quiet", "loud"]);
assert.deepEqual(mqttCases.map((item) => item.expectedCode), ["000012", "000013"]);
assert.throws(() => parseParameterGroupJson('[{"label":"missing code","data":{}}]', "mqtt"), /expectedCode/);
assert.throws(() => parseParameterGroupJson('[{"label":"missing data","expectedCode":"000000"}]', "mqtt"), /data/);

let invalidSaveCalls = 0;
await assert.rejects(saveParameterGroup({
  text: JSON.stringify([
    { label: "valid first", data: {}, expectedCode: "000000" },
    { label: "invalid second", data: {} },
  ]),
  transport: "mqtt", existingCases: [], baseCase: { title: "batch", cmd: "test" },
  save: async () => { invalidSaveCalls++; },
}), /expectedCode/);
assert.equal(invalidSaveCalls, 0);

let bleSaveCalls = 0;
let bleSavedCases;
const bleCases = await saveParameterGroup({
  text: '[{"label":"empty payload","dataHex":"","expectedStatus":"0xa"},{"label":"payload","dataHex":"ab","expectedStatus":"01"}]',
  transport: "ble", token: "ble", existingCases: [], baseCase: { title: "Read state", command: 1 },
  save: async (cases) => { bleSaveCalls++; bleSavedCases = cases; },
});
assert.equal(bleSaveCalls, 1);
assert.equal(bleSavedCases.length, 2);
assert.notEqual(bleCases[0].id, bleCases[1].id);
assert.notEqual(bleCases[0].title, bleCases[1].title);
assert.equal(bleCases[0].parameterGroupId, bleCases[1].parameterGroupId);
assert.deepEqual(bleCases.map((item) => item.parameterIndex), [1, 2]);
assert.equal(bleCases[0].dataHex, "");
assert.equal(bleCases[0].expectedStatus, "0x0A");
assert.equal(bleCases[0].expectedDataHex, "");
await assert.rejects(saveParameterGroup({
  text: '[{"label":"missing status","dataHex":""},{"label":"second","dataHex":"","expectedStatus":"00"}]',
  transport: "ble", existingCases: [], baseCase: { title: "test", command: 1 },
  save: async () => { invalidSaveCalls++; },
}), /expectedStatus/);
assert.equal(invalidSaveCalls, 0);
await assert.rejects(saveParameterGroup({
  text: JSON.stringify(Array.from({length: 51}, (_, index) => ({ label: String(index), data: {}, expectedCode: "000000" }))),
  transport: "mqtt", existingCases: [], baseCase: { title: "test", cmd: "test" }, save: async () => {},
}), /1~50/);
'''
    result = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr


def test_parameter_groups_use_single_case_submission_and_atomic_catalog_save():
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    ble = (ROOT / "web" / "ble-case-manager.mjs").read_text(encoding="utf-8")
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")

    assert 'id="mqttParameterGroupJson"' in html
    assert 'id="bleParameterGroupJson"' in html
    assert 'text: fields.mqttParameterGroupJson.value' in app
    assert 'text: byId("bleParameterGroupJson").value' in ble
    assert "saveParameterGroup({" in app
    assert "saveParameterGroup({" in ble
    assert "catalog.cases.push(...caseRecords)" in app
    assert "await saveMqttCaseCatalog(catalog)" in app
    assert "catalog.cases.push(...records)" in ble
    assert "await saveBleCaseCatalog(catalog)" in ble


@pytest.mark.parametrize(
    ("protocol", "records"),
    [
        ("mqtt", [
            {"id": "custom.mqtt.group.g1.1", "title": "状态 · 1 · one", "cmd": "setState", "data": {"v": 1}, "expectedCode": "000001", "parameterGroupId": "custom.mqtt.group.g1", "parameterIndex": 1, "parameterLabel": "one"},
            {"id": "custom.mqtt.group.g1.2", "title": "状态 · 2 · two", "cmd": "setState", "data": {"v": 2}, "expectedCode": "000002", "parameterGroupId": "custom.mqtt.group.g1", "parameterIndex": 2, "parameterLabel": "two"},
        ]),
        ("ble", [
            {"id": "custom.ble.group.g2.1", "title": "状态 · 1 · one", "command": 1, "dataHex": "", "expectedStatus": "0x00", "parameterGroupId": "custom.ble.group.g2", "parameterIndex": 1, "parameterLabel": "one"},
            {"id": "custom.ble.group.g2.2", "title": "状态 · 2 · two", "command": 1, "dataHex": "AB", "expectedStatus": "0x01", "parameterGroupId": "custom.ble.group.g2", "parameterIndex": 2, "parameterLabel": "two"},
        ]),
    ],
)
def test_case_catalog_round_trip_preserves_parameter_group_metadata(monkeypatch, tmp_path, protocol, records):
    monkeypatch.setattr(custom_case_catalog, "CATALOG_PATH", tmp_path / "custom_cases.json")
    custom_case_catalog.save_custom_case_catalog({"protocol": protocol, "catalog": {"cases": records}})
    loaded = custom_case_catalog.load_custom_case_catalog({"protocol": protocol})["catalog"]["cases"]
    assert [(item["parameterGroupId"], item["parameterIndex"], item["parameterLabel"]) for item in loaded] == [
        (records[0]["parameterGroupId"], 1, "one"), (records[0]["parameterGroupId"], 2, "two"),
    ]

"""Offline checks for generated protocol case draft safety and UI isolation."""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_generated_case_draft_save_keeps_unknown_expectations_non_executable():
    script = r'''
import assert from "node:assert/strict";
import { draftForSave } from "./web/generated-case-drafts.mjs";
const original = { caseId: "draft-1", status: "published", executable: true, expectedStatus: "unknown", expectedResponse: null,
  review: { status: "confirmed", reviewer: "local", reviewedAt: "2026-01-01T00:00:00Z" } };
const saved = draftForSave(original);
assert.equal(saved.status, "draft");
assert.equal(saved.executable, false);
assert.equal(saved.expectedStatus, "unknown");
assert.equal(saved.expectedResponse, null);
assert.equal("review" in saved, false);
assert.equal(original.executable, true);
'''
    result = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr


def test_generated_drafts_have_separate_mqtt_and_ble_managers():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    module = (ROOT / "web" / "generated-case-drafts.mjs").read_text(encoding="utf-8")
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")

    assert html.count('class="mqtt-existing-case-manager generated-case-draft-panel"') == 2
    assert 'data-generated-case-draft-panel="mqtt"' in html
    assert 'data-generated-case-draft-panel="ble"' in html
    assert '"/api/generated-case-drafts/generate"' in module
    assert '"/api/generated-case-drafts/save"' in module
    assert '"/api/generated-case-drafts/delete"' in module
    assert '"/api/generated-case-drafts/review"' in module
    assert "window.confirm(" in module
    assert "模拟不发送设备命令" in html
    assert 'data-generated-model-select' in html
    assert '"/api/generated-case-drafts/simulate"' in module
    assert "createGeneratedCaseDraftManager" in app
    assert "state.cases" not in module
    assert 'getElementById("mqttOpenCustomCaseDialog")?.addEventListener("click", () => loadForTransport(getTransport()))' in module
    assert 'getElementById("bleOpenCustomCaseDialog")?.addEventListener("click", () => loadForTransport(getTransport()))' in module

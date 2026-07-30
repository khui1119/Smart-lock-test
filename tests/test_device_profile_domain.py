import json
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_domain(expression: str):
    module_uri = (ROOT / "web" / "device-profile-domain.mjs").as_uri()
    script = f'import * as domain from {json.dumps(module_uri)}; console.log(JSON.stringify({expression}));'
    result = subprocess.run(
        ["node", "--input-type=module", "--eval", script],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return json.loads(result.stdout)


def test_capability_decision_preserves_unknown_and_unsupported_reasons():
    result = run_domain(
        "domain.evaluateCaseCapabilities("
        "{requiredCapabilities:['lock.remote','resource.type2','feature.future']},"
        "{modelId:'M1',profileVersion:'7',capabilities:{"
        "'lock.remote':'supported','resource.type2':'unsupported','feature.future':'unknown'}})"
    )

    assert result["status"] == "blocked"
    assert result["sendAllowed"] is False
    assert result["reasons"] == [
        "resource.type2：unsupported",
        "feature.future：unknown",
    ]


def test_missing_profile_and_missing_capability_fail_closed():
    result = run_domain(
        "["
        "domain.evaluateCaseCapabilities({requiredCapabilities:[]},null),"
        "domain.evaluateCaseCapabilities({requiredCapabilities:['feature.x']},"
        "{modelId:'M1',profileVersion:'1',capabilities:{}})"
        "]"
    )

    assert result[0]["status"] == "blocked"
    assert result[1]["status"] == "blocked"
    assert result[1]["decisions"] == [{"capability": "feature.x", "status": "unknown"}]


def test_template_snapshot_preview_applies_only_explicit_differences():
    result = run_domain(
        "domain.effectiveCapabilities("
        "{capabilities:{a:'supported',b:'unknown'}},"
        "{b:'unsupported',c:'supported',invalid:'manual'})"
    )

    assert result == {
        "a": "supported",
        "b": "unsupported",
        "c": "supported",
    }


def test_profile_draft_unknown_override_means_inherit_template():
    result = run_domain(
        "domain.buildProfileDraft({"
        "modelId:'007',displayName:'007',templateId:'LOCK_BASELINE',"
        "templateVersion:'1',capabilityOverrides:{"
        "a:'supported',b:'unsupported',c:'unknown'}})"
    )

    assert result["capabilityOverrides"] == {
        "a": "supported",
        "b": "unsupported",
    }


def test_editor_prefers_draft_and_keeps_published_baseline():
    result = run_domain(
        "domain.profileEditorEntries(["
        "{modelId:'007',version:'1',status:'published',capabilities:{}},"
        "{modelId:'007',version:'2',status:'draft',capabilities:{}}"
        "])"
    )

    assert result[0]["editable"]["lifecycleStatus"] == "draft"
    assert result[0]["draft"]["profileVersion"] == "2"
    assert result[0]["published"]["profileVersion"] == "1"


def test_frontend_evidence_uses_canonical_report_fields():
    result = run_domain(
        "domain.evaluateCaseCapabilities("
        "{requiredCapabilities:['resource.type2']},"
        "{modelId:'004_FP',version:'1',status:'published',"
        "capabilities:{'resource.type2':'unsupported'}},"
        "'manual')"
    )

    assert result["source"] == "manual"
    assert result["capabilityDecisions"] == [
        {"capability": "resource.type2", "status": "unsupported"}
    ]
    assert result["resultStatuses"] == ["not-supported"]

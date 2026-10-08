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


def test_custom_cases_require_matching_assigned_model():
    result = run_domain(
        "['002','001',''].map(modelId=>domain.evaluateCaseCapabilities("
        "{custom:true,modelId,requiredCapabilities:[]},"
        "{modelId:'002',profileVersion:'1',capabilities:{}}))"
    )
    assert [item["sendAllowed"] for item in result] == [True, False, False]
    assert "尚未分配型号" in result[2]["reasons"][0]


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


def test_profile_template_selection_keeps_legacy_lock_baseline_snapshot():
    result = run_domain(
        "domain.profileTemplateSelection({templateSnapshot:{"
        "templateId:'LOCK_BASELINE',templateVersion:'4',"
        "capabilities:{feature:'unknown'}}},["
        "{modelId:'001',profileVersion:'6',capabilities:{feature:'supported'}},"
        "{modelId:'BLANK_PROFILE',profileVersion:'1',capabilities:{}}])"
    )

    assert result["selected"]["historical"] is True
    assert result["selected"]["modelId"] == "LOCK_BASELINE"
    assert result["selected"]["profileVersion"] == "4"
    assert result["selected"]["capabilities"] == {"feature": "unknown"}


def test_profile_template_selection_keeps_old_source_version_when_newer_is_available():
    result = run_domain(
        "domain.profileTemplateSelection({templateSnapshot:{"
        "templateId:'001',templateVersion:'5',capabilities:{feature:'unknown'}}},["
        "{modelId:'001',profileVersion:'6',capabilities:{feature:'supported'}},"
        "{modelId:'BLANK_PROFILE',profileVersion:'1',capabilities:{}}])"
    )

    assert result["selected"]["historical"] is True
    assert result["selected"]["profileVersion"] == "5"
    assert result["selected"]["capabilities"] == {"feature": "unknown"}
    assert next(item for item in result["choices"] if item["profileVersion"] == "6")["capabilities"] == {
        "feature": "supported"
    }


def test_model_management_stages_identification_after_published_ble_binding():
    result = run_domain(
      "["
        "domain.profileManagementStepIds(),"
        "domain.profileManagementStepIds({isPublished:true}),"
        "domain.profileManagementStepIds({isPublished:true,hasBleBinding:true}),"
        "domain.profileManagementStepIds({hasExistingProfile:true,hasManufacturerId:true}),"
        "domain.profileManagementStepIds({isPublished:true,hasExistingProfile:true,hasManufacturerId:true})"
        "]"
    )

    assert result == [
        ["identity", "capabilities"],
        ["identity", "capabilities", "protocolBindings"],
        ["identity", "capabilities", "protocolBindings", "recognition"],
        ["identity", "capabilities", "recognition"],
        ["identity", "capabilities", "protocolBindings", "recognition"],
    ]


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


def test_published_model_options_use_public_names_without_versions_and_fixed_order():
    result = run_domain(
        "domain.sortPublishedProfiles(["
        "{modelId:'004_FP',displayName:'004_FP',profileVersion:'2'},"
        "{modelId:'K004',displayName:'004',profileVersion:'2'},"
        "{modelId:'002',displayName:'002',profileVersion:'2'},"
        "{modelId:'001',displayName:'001',profileVersion:'2'}"
        "]).map((profile)=>({value:profile.modelId,label:domain.publishedProfileOptionLabel(profile)}))"
    )

    assert result == [
        {"value": "001", "label": "001"},
        {"value": "002", "label": "002"},
        {"value": "K004", "label": "004"},
        {"value": "004_FP", "label": "004_FP"},
    ]


def test_mqtt_firmware_target_uses_selected_profile_payload():
    result = run_domain(
        "[0,1,2].map((type)=>domain.mqttFirmwareTarget({mqttFirmwareTargets:{"
        "'0':{label:'蓝牙',versionKey:'sysInfo.version'},"
        "'1':{label:'英飞凌',versionKey:'sysInfo.subVersion1'},"
        "'2':{label:'WiFi',versionKey:'sysInfo.subVersion2'}}},type))"
    )

    assert result == [
        {"label": "蓝牙", "versionKey": "sysInfo.version"},
        {"label": "英飞凌", "versionKey": "sysInfo.subVersion1"},
        {"label": "WiFi", "versionKey": "sysInfo.subVersion2"},
    ]


def test_capability_catalog_keeps_backend_groups_labels_and_scopes():
    result = run_domain(
        "domain.normalizeProfileCatalog({profiles:[],templates:[],capabilityCatalog:{"
        "groups:[{id:'device_info',label:'设备信息',scope:'shared'}],"
        "capabilities:[{id:'device.status.read',group_id:'device_info',"
        "label:'读取设备状态',scope:'ble'}]}}).capabilityCatalog"
    )

    assert result == {
        "groups": [
            {"id": "device_info", "label": "设备信息", "scope": "shared"}
        ],
        "capabilities": [
            {
                "id": "device.status.read",
                "groupId": "device_info",
                "label": "读取设备状态",
                "scope": "ble",
            }
        ],
    }


def test_capability_editor_keeps_catalog_only_items_unknown():
    result = run_domain(
        "domain.capabilityEditorGroups("
        "{groups:[{id:'basic',label:'基础'},{id:'ble',label:'蓝牙'}],"
        "capabilities:["
        "{id:'a',group_id:'basic',label:'功能甲',scope:'shared'},"
        "{id:'b',group_id:'ble',label:'功能乙',scope:'ble'},"
        "{id:'c',group_id:'basic',label:'功能丙',scope:'mqtt'}]},"
        "{capabilities:{a:'supported',b:'unknown'}},"
        "{a:'unsupported',c:'supported'},'all')"
    )

    by_id = {item["id"]: item for item in result["capabilities"]}
    assert result["counts"] == {"all": 3, "differences": 2, "pending": 1}
    assert by_id["a"]["isDifference"] is True
    assert by_id["b"]["isPending"] is True
    assert by_id["c"]["baselineStatus"] == "unknown"
    assert by_id["c"]["overrideStatus"] == "supported"
    assert result["groups"][0]["label"] == "基础"
    assert by_id["b"]["scope"] == "ble"


def test_default_difference_filter_has_explicit_empty_model():
    result = run_domain(
        "(() => {const catalog={groups:[{id:'basic',label:'基础'}],"
        "capabilities:[{id:'a',group_id:'basic',label:'功能甲'}]};"
        "return [domain.capabilityEditorGroups(catalog,{capabilities:{}},{},'differences'),"
        "domain.capabilityEditorGroups(catalog,{capabilities:{}},{},'pending')];})()"
    )

    assert result[0]["counts"] == {"all": 1, "differences": 0, "pending": 1}
    assert result[0]["groups"] == []
    assert result[1]["groups"][0]["capabilities"][0]["baselineStatus"] == "unknown"


def test_group_actions_and_draft_keep_only_real_template_differences():
    result = run_domain(
        "(() => {"
        "const template={capabilities:{a:'supported',b:'unknown'}};"
        "const supported=domain.applyCapabilityGroupAction("
        "template,{a:'unsupported'},['a','b'],'supported');"
        "return {supported,"
        "inherited:domain.applyCapabilityGroupAction("
        "template,supported,['a','b'],'inherit'),"
        "draft:domain.buildProfileDraft({modelId:'007',templateId:'BASE',"
        "templateVersion:'1',templateCapabilities:template.capabilities,"
        "capabilityOverrides:{a:'supported',b:'unsupported'}})};"
        "})()"
    )

    assert result["supported"] == {"b": "supported"}
    assert result["inherited"] == {}
    assert result["draft"]["capabilityOverrides"] == {"b": "unsupported"}


def test_publish_summary_counts_inheritance_pending_and_case_impacts():
    result = run_domain(
        "["
        "domain.capabilityDraftSummary("
        "{groups:[{id:'g',label:'功能'}],capabilities:["
        "{id:'a',group_id:'g',label:'甲'},"
        "{id:'b',group_id:'g',label:'乙'}]},"
        "{capabilities:{a:'supported',b:'unknown'}},{a:'unsupported'},"
        "{caseImpacts:["
        "{caseId:'allowed',status:'allowed'},"
        "{caseId:'one',status:'not-supported'},"
        "{caseId:'one',resultStatuses:['not-supported']},"
        "{caseId:'two',status:'blocked'}]}),"
        "domain.capabilityDraftSummary("
        "{groups:[{id:'g',label:'功能'}],capabilities:["
        "{id:'a',group_id:'g',label:'甲'}]},"
        "{capabilities:{}},{},null)"
        "]"
    )

    assert result[0] == {
        "totalCount": 2,
        "inheritedCount": 1,
        "differenceCount": 1,
        "pendingCount": 1,
        "affectedCaseCount": 2,
    }
    assert result[1]["affectedCaseCount"] is None


def test_publish_summary_counts_only_real_baseline_capabilities_as_inherited():
    result = run_domain(
        "domain.capabilityDraftSummary({groups:[{id:'g'}],capabilities:["
        "{id:'baseline',group_id:'g'},{id:'catalog-only',group_id:'g'}]},"
        "{modelId:'001',capabilities:{baseline:'supported'}},{},null)"
    )
    assert result["totalCount"] == 2
    assert result["inheritedCount"] == 1


def test_blank_profile_preview_summary_counts_no_capabilities_but_keeps_affected_cases():
    result = run_domain(
        "domain.capabilityDraftSummary({groups:[{id:'g',label:'功能'}],"
        "capabilities:[{id:'a',group_id:'g',label:'甲'}]},"
        "{modelId:'BLANK_PROFILE',capabilities:{}},{},"
        "{caseImpacts:[{caseId:'blocked.case',status:'blocked'}]})"
    )

    assert result == {
        "totalCount": 0,
        "inheritedCount": 0,
        "differenceCount": 0,
        "pendingCount": 0,
        "affectedCaseCount": 1,
    }

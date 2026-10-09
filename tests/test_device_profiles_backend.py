from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

import pytest

from automation import device_profiles
from automation.capability_catalog import CAPABILITIES
from automation.device_profiles import (
    CapabilityStatus,
    DeviceProfileCatalog,
    ProfileConflictError,
    ProfileStatus,
    ProfileValidationError,
    evaluate_required_capabilities,
    load_device_profile_catalog,
    validate_device_profile_document,
)


PROFILE_STORE = Path(__file__).resolve().parent.parent / "profiles" / "device_profiles.json"
NOW = datetime(2026, 7, 30, 8, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("winerror", [5, 32, 33])
def test_atomic_save_retries_temporary_windows_lock(tmp_path, monkeypatch, winerror):
    target = tmp_path / "profiles.json"
    target.write_text("original", encoding="utf-8")
    real_replace = device_profiles.os.replace
    attempts = []
    sleeps = []

    def replace(source, destination):
        attempts.append(source)
        if len(attempts) < 3:
            error = PermissionError("temporarily locked")
            error.winerror = winerror
            raise error
        real_replace(source, destination)

    monkeypatch.setattr(device_profiles.os, "replace", replace)
    monkeypatch.setattr(device_profiles.time, "sleep", sleeps.append)
    device_profiles._write_document_atomic(target, {"value": "saved"})

    assert __import__("json").loads(target.read_text(encoding="utf-8")) == {"value": "saved"}
    assert len(attempts) == 3
    assert sleeps == [0.05, 0.05]
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize("winerror, expected_attempts", [(5, 5), (32, 5), (33, 5), (None, 1), (1314, 1)])
def test_atomic_save_failure_preserves_original_and_cleans_temporary_file(
    tmp_path, monkeypatch, winerror, expected_attempts
):
    target = tmp_path / "profiles.json"
    target.write_bytes(b"original")
    attempts = []
    sleeps = []
    error = PermissionError("locked or denied")
    if winerror is not None:
        error.winerror = winerror

    def replace(source, destination):
        attempts.append(source)
        raise error

    monkeypatch.setattr(device_profiles.os, "replace", replace)
    monkeypatch.setattr(device_profiles.time, "sleep", sleeps.append)
    with pytest.raises(PermissionError) as caught:
        device_profiles._write_document_atomic(target, {"value": "saved"})

    assert caught.value is error
    assert len(attempts) == expected_attempts
    assert sleeps == [0.05] * (expected_attempts - 1)
    assert target.read_bytes() == b"original"
    assert list(tmp_path.iterdir()) == [target]


def _copy_catalog(tmp_path: Path) -> DeviceProfileCatalog:
    source = load_device_profile_catalog(PROFILE_STORE, strict=True)
    target = tmp_path / "device_profiles.json"
    target.write_text(
        __import__("json").dumps(source.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return load_device_profile_catalog(target, strict=True)


def _draft_definition(
    *,
    model_id: str = "TEST_001",
    alias: str = "T001",
    manufacturer_id: int = 0x0200,
    version: str = "1",
    status: str = "unknown",
) -> dict:
    return {
        "modelId": model_id,
        "displayName": model_id,
        "aliases": [alias],
        "manufacturerId": manufacturer_id,
        "version": version,
        "templateSnapshot": {
            "templateId": "LOCK_BASELINE",
            "templateVersion": "1",
            "capabilities": {"resource.type2": "unknown"},
        },
        "capabilityOverrides": (
            {} if status == "unknown" else {"resource.type2": status}
        ),
    }


def test_initial_store_is_strictly_valid_and_contains_only_confirmed_facts():
    catalog = load_device_profile_catalog(PROFILE_STORE, strict=True)

    assert catalog.integrity_issues() == ()
    assert {profile.profile_id for profile in catalog.list_published()} == {
        "001",
        "002",
        "K004",
        "004_FP",
    }
    assert catalog.list_drafts() == ()
    expected = {
        "001": CapabilityStatus.SUPPORTED,
        "002": CapabilityStatus.SUPPORTED,
        "K004": CapabilityStatus.SUPPORTED,
        "004_FP": CapabilityStatus.UNSUPPORTED,
    }
    for profile_id, status in expected.items():
        profile = catalog.get_profile(profile_id)
        assert profile is not None
        assert profile.status is ProfileStatus.PUBLISHED
        assert set(profile.capabilities) == set(CAPABILITIES)
        assert set(profile.template_snapshot.capabilities) == set(CAPABILITIES)
        assert profile.template_snapshot.template_version == "4"
        assert profile.template_snapshot.capabilities["credential.nfc"] is CapabilityStatus.UNKNOWN
        assert all(
            value is CapabilityStatus.SUPPORTED
            for capability, value in profile.template_snapshot.capabilities.items()
            if capability not in {"credential.nfc", "calibration.auto"}
        )
        assert profile.capabilities["credential.nfc"] is CapabilityStatus.UNSUPPORTED
        assert profile.capabilities["resource.type2"] is status
        assert all(
            value is CapabilityStatus.SUPPORTED
            for capability, value in profile.capabilities.items()
            if capability not in {"resource.type2", "credential.nfc", "configuration.ble_advertising.write", "device.binding.write", "calibration.auto", "configuration.alerts", "event.tamper"}
        )
        expected_overrides = {"credential.nfc": CapabilityStatus.UNSUPPORTED}
        if profile_id in {"001", "002"}:
            expected_overrides.update({"configuration.alerts": CapabilityStatus.UNSUPPORTED, "event.tamper": CapabilityStatus.UNSUPPORTED})
        if profile_id == "002":
            expected_overrides["device.binding.write"] = CapabilityStatus.UNSUPPORTED
            expected_overrides["calibration.auto"] = CapabilityStatus.SUPPORTED
        if profile_id in {"004_FP", "K004"}:
            expected_overrides["configuration.ble_advertising.write"] = CapabilityStatus.UNSUPPORTED
        if profile_id == "004_FP":
            expected_overrides["resource.type2"] = CapabilityStatus.UNSUPPORTED
        assert profile.capability_overrides == expected_overrides


def test_published_resolvers_support_aliases_and_unique_manufacturer_ids():
    catalog = load_device_profile_catalog(PROFILE_STORE, strict=True)

    assert catalog.resolve_model("l001").profile.profile_id == "001"
    assert catalog.resolve_model("K004-FP").profile.profile_id == "004_FP"
    assert catalog.resolve_manufacturer("0x0004").profile.profile_id == "002"
    assert catalog.resolve_manufacturer(0x0003).profile.profile_id == "K004"
    assert catalog.resolve_model("unknown").to_dict() == {
        "status": "blocked",
        "source": "model",
        "lookupValue": "unknown",
        "profile": None,
        "reason": "no published profile matches model",
        "candidates": [],
    }
    assert catalog.resolve_manufacturer(None).blocked is True
    assert catalog.resolve_manufacturer("not-a-number").blocked is True


def test_schema_rejects_environment_fields_manual_and_unpinned_results():
    document = load_device_profile_catalog(PROFILE_STORE).to_dict()
    profile = document["profiles"][0]["published"]
    profile["broker"] = {"host": "example.invalid"}
    profile["templateSnapshot"]["capabilities"]["resource.type2"] = "manual"
    profile["finalCapabilities"]["resource.type2"] = "unknown"

    errors = validate_device_profile_document(document)

    assert any("unsupported fields: broker" in error for error in errors)
    assert any("supported, unsupported, or unknown" in error for error in errors)
    assert any("does not match the pinned template" in error for error in errors)


def test_preview_and_saved_draft_do_not_affect_published_resolution(tmp_path):
    catalog = _copy_catalog(tmp_path)
    definition = _draft_definition(
        model_id="001",
        alias="NEW_001",
        manufacturer_id=0x0201,
        version="6",
        status="unsupported",
    )
    before = catalog.path.read_text(encoding="utf-8")

    preview = catalog.preview_draft("001", definition, actor="maintainer", now=NOW)

    assert preview.status is ProfileStatus.DRAFT
    assert preview.capabilities["resource.type2"] is CapabilityStatus.UNSUPPORTED
    assert catalog.path.read_text(encoding="utf-8") == before
    assert catalog.resolve_model("NEW_001").blocked is True
    assert catalog.resolve_manufacturer(0x0201).blocked is True

    saved = catalog.save_draft("001", definition, actor="maintainer", now=NOW)

    assert saved == preview
    assert catalog.resolve_model("L001").profile.version == "5"
    assert catalog.resolve_model("NEW_001").blocked is True
    reloaded = load_device_profile_catalog(catalog.path, strict=True)
    assert reloaded.get_profile("001", "draft").version == "6"
    assert reloaded.get_profile("001", "published").version == "5"


def test_publish_replaces_current_snapshot_atomically_and_clears_draft(tmp_path):
    catalog = _copy_catalog(tmp_path)
    definition = _draft_definition(
        model_id="001",
        alias="NEW_001",
        manufacturer_id=0x0201,
        version="6",
        status="unsupported",
    )
    catalog.save_draft("001", definition, actor="maintainer", now=NOW)

    published = catalog.publish("001", actor="publisher", now=NOW)

    assert published.status is ProfileStatus.PUBLISHED
    assert published.version == "6"
    assert published.actor == "publisher"
    assert published.published_at == NOW.isoformat(timespec="seconds")
    assert catalog.get_profile("001", "draft") is None
    assert catalog.resolve_model("L001").blocked is True
    assert catalog.resolve_model("NEW-001").profile.version == "6"
    assert catalog.resolve_manufacturer(0x0201).profile.profile_id == "001"
    reloaded = load_device_profile_catalog(catalog.path, strict=True)
    assert reloaded.get_profile("001").to_dict() == published.to_dict()


def test_publish_can_validate_supplied_definition_without_intermediate_draft(tmp_path):
    catalog = _copy_catalog(tmp_path)
    definition = _draft_definition(version="1", status="supported")

    published = catalog.publish(
        "TEST_001",
        actor="publisher",
        now=NOW,
        definition=definition,
    )

    assert published.profile_id == "TEST_001"
    assert catalog.get_profile("TEST_001", "draft") is None
    assert load_device_profile_catalog(catalog.path, strict=True).resolve_model(
        "T001"
    ).profile.profile_id == "TEST_001"


def test_conflicting_draft_can_be_saved_but_cannot_be_published(tmp_path):
    catalog = _copy_catalog(tmp_path)
    conflicting = _draft_definition(
        model_id="NEW_LOCK",
        alias="L001",
        manufacturer_id=0x0002,
    )
    catalog.save_draft("NEW_LOCK", conflicting, actor="maintainer", now=NOW)

    issues = catalog.publication_issues("NEW_LOCK")

    assert any("L001" in issue for issue in issues)
    assert any("0x0002" in issue for issue in issues)
    with pytest.raises(ProfileConflictError) as caught:
        catalog.publish("NEW_LOCK", actor="publisher", now=NOW)
    assert caught.value.errors == issues
    assert catalog.resolve_model("L001").profile.profile_id == "001"
    assert catalog.resolve_manufacturer(0x0002).profile.profile_id == "001"


def test_corrupt_published_conflicts_resolve_as_blocked_and_fail_strict_validation():
    document = load_device_profile_catalog(PROFILE_STORE).to_dict()
    duplicate = deepcopy(document["profiles"][0])
    duplicate["profileId"] = "CONFLICT"
    duplicate["published"]["modelId"] = "CONFLICT"
    duplicate["published"]["displayName"] = "CONFLICT"
    document["profiles"].append(duplicate)

    catalog = DeviceProfileCatalog.from_document(document, strict=False)

    assert catalog.resolve_model("L001").blocked is True
    assert catalog.resolve_model("L001").candidates == ("001", "CONFLICT")
    assert catalog.resolve_manufacturer(0x0002).blocked is True
    with pytest.raises(ProfileValidationError):
        DeviceProfileCatalog.from_document(document, strict=True)


def test_capability_decisions_preserve_all_evidence_and_profile_version():
    catalog = load_device_profile_catalog(PROFILE_STORE, strict=True)
    supported = catalog.get_profile("001")
    unsupported = catalog.get_profile("004_FP")

    supported_decision = evaluate_required_capabilities(
        supported, ["resource.type2"]
    )
    unsupported_decision = catalog.evaluate_required_capabilities(
        unsupported, ["resource.type2"]
    )
    mixed_decision = evaluate_required_capabilities(
        supported, ["resource.type2", "operation.unconfirmed"]
    )
    multi_result_decision = evaluate_required_capabilities(
        unsupported, ["resource.type2", "operation.unconfirmed"]
    )
    missing_profile = evaluate_required_capabilities(
        None, ["resource.type2", "operation.unconfirmed"]
    )

    assert supported_decision.allows_execution is True
    assert supported_decision.profile_version == "5"
    assert unsupported_decision.outcome == "not-supported"
    assert unsupported_decision.evidence[0].status is CapabilityStatus.UNSUPPORTED
    assert mixed_decision.outcome == "blocked"
    assert multi_result_decision.result_statuses == (
        "not-supported",
        "blocked",
    )
    assert multi_result_decision.to_dict()["resultStatuses"] == [
        "not-supported",
        "blocked",
    ]
    assert [item.status for item in mixed_decision.evidence] == [
        CapabilityStatus.SUPPORTED,
        CapabilityStatus.UNKNOWN,
    ]
    assert missing_profile.outcome == "blocked"
    assert len(missing_profile.to_dict()["evidence"]) == 2


def test_missing_store_and_invalid_override_are_blocked_before_persistence(tmp_path):
    with pytest.raises(ProfileValidationError, match="profile store is missing"):
        load_device_profile_catalog(tmp_path / "missing.json")

    catalog = _copy_catalog(tmp_path)
    before = catalog.path.read_bytes()
    definition = _draft_definition()
    definition["capabilityOverrides"] = {"operation.unconfirmed": "supported"}

    with pytest.raises(ProfileValidationError, match="absent from the pinned template"):
        catalog.save_draft("TEST_001", definition, actor="maintainer", now=NOW)
    assert catalog.path.read_bytes() == before

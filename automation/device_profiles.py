from __future__ import annotations

import json
import os
import re
import tempfile
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from automation.runtime_paths import seed_data_file


DEFAULT_DEVICE_PROFILES_PATH = seed_data_file("profiles", "device_profiles.json")

_MODEL_SEPARATOR = re.compile(r"[^A-Z0-9]+")
_CAPABILITY_ID = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)+$")
_ROOT_KEYS = frozenset({"schemaVersion", "profiles"})
_RECORD_KEYS = frozenset({"profileId", "published", "draft"})
_PROFILE_KEYS = frozenset(
    {
        "modelId",
        "displayName",
        "aliases",
        "manufacturerId",
        "version",
        "status",
        "templateSnapshot",
        "capabilityOverrides",
        "finalCapabilities",
        "createdAt",
        "updatedAt",
        "publishedAt",
        "actor",
        "protocolTypes",
    }
)
_TEMPLATE_KEYS = frozenset({"templateId", "templateVersion", "capabilities"})
_DRAFT_INPUT_KEYS = frozenset(
    {
        "modelId",
        "displayName",
        "aliases",
        "manufacturerId",
        "version",
        "templateSnapshot",
        "capabilityOverrides",
        "protocolTypes",
    }
)


class ProfileStatus(str, Enum):
    DRAFT = "draft"
    PUBLISHED = "published"


class CapabilityStatus(str, Enum):
    SUPPORTED = "supported"
    UNSUPPORTED = "unsupported"
    UNKNOWN = "unknown"


class ProfileError(ValueError):
    """Base error for Device Profile data and lifecycle operations."""


class ProfileValidationError(ProfileError):
    def __init__(self, errors: Iterable[str]):
        self.errors = tuple(str(error) for error in errors)
        super().__init__("; ".join(self.errors))


class ProfileConflictError(ProfileValidationError):
    """Raised when a draft cannot be published without creating ambiguity."""


@dataclass(frozen=True)
class TemplateSnapshot:
    template_id: str
    template_version: str
    capabilities: Mapping[str, CapabilityStatus]

    def to_dict(self) -> dict[str, Any]:
        return {
            "templateId": self.template_id,
            "templateVersion": self.template_version,
            "capabilities": {
                capability: status.value
                for capability, status in sorted(self.capabilities.items())
            },
        }


@dataclass(frozen=True)
class DeviceProfile:
    profile_id: str
    model_id: str
    display_name: str
    aliases: tuple[str, ...]
    manufacturer_id: int | None
    version: str
    status: ProfileStatus
    template_snapshot: TemplateSnapshot
    capability_overrides: Mapping[str, CapabilityStatus]
    capabilities: Mapping[str, CapabilityStatus]
    created_at: str
    updated_at: str
    published_at: str | None
    actor: str
    protocol_types: tuple[str, ...] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "modelId": self.model_id,
            "displayName": self.display_name,
            "aliases": list(self.aliases),
            "manufacturerId": self.manufacturer_id,
            "version": self.version,
            "status": self.status.value,
            "templateSnapshot": self.template_snapshot.to_dict(),
            "capabilityOverrides": {
                capability: status.value
                for capability, status in sorted(self.capability_overrides.items())
            },
            "finalCapabilities": {
                capability: status.value
                for capability, status in sorted(self.capabilities.items())
            },
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
            "publishedAt": self.published_at,
            "actor": self.actor,
        }
        if self.protocol_types is not None:
            payload["protocolTypes"] = list(self.protocol_types)
        return payload


@dataclass(frozen=True)
class ProfileResolution:
    status: str
    source: str
    lookup_value: str | int | None
    profile: DeviceProfile | None = None
    reason: str | None = None
    candidates: tuple[str, ...] = ()

    @property
    def blocked(self) -> bool:
        return self.status == "blocked"

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "source": self.source,
            "lookupValue": self.lookup_value,
            "profile": (
                {
                    "profileId": self.profile.profile_id,
                    **self.profile.to_dict(),
                }
                if self.profile
                else None
            ),
            "reason": self.reason,
            "candidates": list(self.candidates),
        }


@dataclass(frozen=True)
class CapabilityEvidence:
    capability: str
    status: CapabilityStatus
    reason: str

    def to_dict(self) -> dict[str, str]:
        return {
            "capability": self.capability,
            "status": self.status.value,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class CapabilityDecision:
    outcome: str
    profile_id: str | None
    model_id: str | None
    profile_version: str | None
    evidence: tuple[CapabilityEvidence, ...]
    reason: str | None = None

    @property
    def allows_execution(self) -> bool:
        return self.outcome == "supported"

    @property
    def result_statuses(self) -> tuple[str, ...]:
        statuses = {item.status for item in self.evidence}
        results = []
        if CapabilityStatus.UNSUPPORTED in statuses:
            results.append("not-supported")
        if CapabilityStatus.UNKNOWN in statuses:
            results.append("blocked")
        return tuple(
            results
            or ["supported" if self.outcome == "supported" else self.outcome]
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome,
            "resultStatuses": list(self.result_statuses),
            "allowsExecution": self.allows_execution,
            "profileId": self.profile_id,
            "modelId": self.model_id,
            "profileVersion": self.profile_version,
            "evidence": [item.to_dict() for item in self.evidence],
            "reason": self.reason,
        }


@dataclass(frozen=True)
class _ProfileRecord:
    profile_id: str
    published: DeviceProfile | None
    draft: DeviceProfile | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "profileId": self.profile_id,
            "published": self.published.to_dict() if self.published else None,
            "draft": self.draft.to_dict() if self.draft else None,
        }


class DeviceProfileCatalog:
    """Protocol-neutral, versioned source of model capability facts."""

    def __init__(
        self,
        records: Iterable[_ProfileRecord] = (),
        *,
        path: str | Path | None = None,
    ):
        self._records = {record.profile_id: record for record in records}
        self.path = Path(path).resolve() if path is not None else None

    @classmethod
    def from_document(
        cls,
        document: Mapping[str, Any],
        *,
        path: str | Path | None = None,
        strict: bool = False,
    ) -> DeviceProfileCatalog:
        errors: list[str] = []
        if not isinstance(document, Mapping):
            raise ProfileValidationError(["root must be an object"])
        _reject_unknown_keys(document, _ROOT_KEYS, "root", errors)
        if document.get("schemaVersion") != 1:
            errors.append("schemaVersion must be 1")
        raw_records = document.get("profiles")
        if not isinstance(raw_records, list):
            errors.append("profiles must be an array")
            raw_records = []

        records: list[_ProfileRecord] = []
        seen_profile_ids: set[str] = set()
        for index, raw_record in enumerate(raw_records):
            location = f"profiles[{index}]"
            if not isinstance(raw_record, Mapping):
                errors.append(f"{location} must be an object")
                continue
            _reject_unknown_keys(raw_record, _RECORD_KEYS, location, errors)
            profile_id = _required_identifier(
                raw_record.get("profileId"), f"{location}.profileId", errors
            )
            if profile_id in seen_profile_ids:
                errors.append(f"duplicate profileId {profile_id!r}")
            seen_profile_ids.add(profile_id)
            published = _parse_profile(
                profile_id,
                raw_record.get("published"),
                ProfileStatus.PUBLISHED,
                f"{location}.published",
                errors,
            )
            draft = _parse_profile(
                profile_id,
                raw_record.get("draft"),
                ProfileStatus.DRAFT,
                f"{location}.draft",
                errors,
            )
            if published is None and draft is None:
                errors.append(f"{location} must contain published or draft data")
            records.append(_ProfileRecord(profile_id, published, draft))

        if errors:
            raise ProfileValidationError(errors)
        catalog = cls(records, path=path)
        if strict:
            issues = catalog.integrity_issues()
            if issues:
                raise ProfileValidationError(issues)
        return catalog

    def to_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": 1,
            "profiles": [
                self._records[profile_id].to_dict()
                for profile_id in sorted(self._records)
            ],
        }

    def list_all(self) -> tuple[DeviceProfile, ...]:
        result: list[DeviceProfile] = []
        for profile_id in sorted(self._records):
            record = self._records[profile_id]
            if record.published:
                result.append(record.published)
            if record.draft:
                result.append(record.draft)
        return tuple(result)

    def list_published(self) -> tuple[DeviceProfile, ...]:
        return tuple(
            record.published
            for _, record in sorted(self._records.items())
            if record.published is not None
        )

    def list_drafts(self) -> tuple[DeviceProfile, ...]:
        return tuple(
            record.draft
            for _, record in sorted(self._records.items())
            if record.draft is not None
        )

    def get_profile(
        self, profile_id: str, status: ProfileStatus | str = ProfileStatus.PUBLISHED
    ) -> DeviceProfile | None:
        normalized_id = normalize_model_id(profile_id)
        record = self._records.get(normalized_id)
        if record is None:
            return None
        selected_status = ProfileStatus(status)
        return record.published if selected_status is ProfileStatus.PUBLISHED else record.draft

    def resolve_model(self, model_or_alias: str | None) -> ProfileResolution:
        normalized = normalize_model_id(model_or_alias)
        if not normalized:
            return _blocked_resolution(
                "model", model_or_alias, "model is missing"
            )
        matches = [
            profile
            for profile in self.list_published()
            if normalized
            in {
                normalize_model_id(profile.model_id),
                *(normalize_model_id(alias) for alias in profile.aliases),
            }
        ]
        return _resolution_from_matches("model", model_or_alias, matches)

    def resolve_manufacturer(
        self, manufacturer_id: int | str | None
    ) -> ProfileResolution:
        parsed = _parse_manufacturer_lookup(manufacturer_id)
        if parsed is None:
            return _blocked_resolution(
                "manufacturerId",
                manufacturer_id,
                "manufacturer ID is missing or invalid",
            )
        matches = [
            profile
            for profile in self.list_published()
            if profile.manufacturer_id == parsed
        ]
        return _resolution_from_matches("manufacturerId", parsed, matches)

    def evaluate_required_capabilities(
        self,
        profile: DeviceProfile | None,
        required_capabilities: Iterable[str],
    ) -> CapabilityDecision:
        return evaluate_required_capabilities(profile, required_capabilities)

    def integrity_issues(
        self, profiles: Sequence[DeviceProfile] | None = None
    ) -> tuple[str, ...]:
        selected = tuple(profiles) if profiles is not None else self.list_published()
        issues: list[str] = []
        model_owners: dict[str, set[str]] = {}
        manufacturer_owners: dict[int, set[str]] = {}
        for profile in selected:
            for value in (profile.model_id, *profile.aliases):
                normalized = normalize_model_id(value)
                model_owners.setdefault(normalized, set()).add(profile.profile_id)
            if profile.manufacturer_id is not None:
                manufacturer_owners.setdefault(profile.manufacturer_id, set()).add(
                    profile.profile_id
                )
        for model, owners in sorted(model_owners.items()):
            if len(owners) > 1:
                issues.append(
                    f"model or alias {model!r} conflicts across profiles "
                    f"{', '.join(sorted(owners))}"
                )
        for manufacturer_id, owners in sorted(manufacturer_owners.items()):
            if len(owners) > 1:
                issues.append(
                    f"manufacturer ID 0x{manufacturer_id:04X} conflicts across profiles "
                    f"{', '.join(sorted(owners))}"
                )
        return tuple(issues)

    def publication_issues(self, profile_id: str) -> tuple[str, ...]:
        normalized_id = normalize_model_id(profile_id)
        record = self._records.get(normalized_id)
        if record is None or record.draft is None:
            return (f"draft profile {normalized_id or profile_id!r} is missing",)
        return self._publication_issues_for_draft(normalized_id, record.draft)

    def preview_draft(
        self,
        profile_id: str,
        definition: Mapping[str, Any],
        *,
        actor: str,
        now: datetime | None = None,
    ) -> DeviceProfile:
        """Validate and calculate a draft without mutating memory or disk."""
        normalized_id = _normalize_required_id(profile_id, "profile_id")
        return self._build_draft(
            normalized_id,
            definition,
            actor=actor,
            now=now,
        )

    def _publication_issues_for_draft(
        self, normalized_id: str, draft: DeviceProfile
    ) -> tuple[str, ...]:
        record = self._records.get(normalized_id)
        if record and record.published and record.published.version == draft.version:
            return (
                f"draft version {draft.version!r} must differ from the "
                "current published version",
            )
        candidates = [
            current.published
            for current in self._records.values()
            if current.published is not None and current.profile_id != normalized_id
        ]
        candidates.append(draft)
        return self.integrity_issues(candidates)

    def save_draft(
        self,
        profile_id: str,
        definition: Mapping[str, Any],
        *,
        actor: str,
        now: datetime | None = None,
    ) -> DeviceProfile:
        normalized_id = _normalize_required_id(profile_id, "profile_id")
        draft = self._build_draft(
            normalized_id,
            definition,
            actor=actor,
            now=now,
        )
        existing = self._records.get(normalized_id)
        new_record = _ProfileRecord(
            normalized_id,
            existing.published if existing else None,
            draft,
        )
        new_records = {**self._records, normalized_id: new_record}
        self._commit(new_records)
        return draft

    def _build_draft(
        self,
        normalized_id: str,
        definition: Mapping[str, Any],
        *,
        actor: str,
        now: datetime | None,
    ) -> DeviceProfile:
        if not isinstance(definition, Mapping):
            raise ProfileValidationError(["draft definition must be an object"])
        unknown = sorted(set(definition) - _DRAFT_INPUT_KEYS)
        if unknown:
            raise ProfileValidationError(
                [f"draft definition contains unsupported fields: {', '.join(unknown)}"]
            )
        actor_value = str(actor or "").strip()
        if not actor_value:
            raise ProfileValidationError(["actor is required"])
        timestamp = _timestamp(now)
        existing = self._records.get(normalized_id)
        created_at = (
            existing.draft.created_at
            if existing and existing.draft
            else (
                existing.published.created_at
                if existing and existing.published
                else timestamp
            )
        )
        template_raw = definition.get("templateSnapshot")
        if isinstance(template_raw, Mapping):
            template_capabilities = template_raw.get("capabilities")
        else:
            template_capabilities = None
        overrides = definition.get("capabilityOverrides", {})
        final_capabilities = _calculate_raw_capabilities(
            template_capabilities, overrides
        )
        raw_profile = {
            **definition,
            "status": ProfileStatus.DRAFT.value,
            "finalCapabilities": final_capabilities,
            "createdAt": created_at,
            "updatedAt": timestamp,
            "publishedAt": None,
            "actor": actor_value,
        }
        errors: list[str] = []
        draft = _parse_profile(
            normalized_id,
            raw_profile,
            ProfileStatus.DRAFT,
            "draft",
            errors,
        )
        if errors or draft is None:
            raise ProfileValidationError(errors or ["draft is invalid"])
        return draft

    def publish(
        self,
        profile_id: str,
        *,
        actor: str,
        now: datetime | None = None,
        definition: Mapping[str, Any] | None = None,
    ) -> DeviceProfile:
        normalized_id = _normalize_required_id(profile_id, "profile_id")
        actor_value = str(actor or "").strip()
        if not actor_value:
            raise ProfileValidationError(["actor is required"])
        record = self._records.get(normalized_id)
        draft = (
            self._build_draft(
                normalized_id,
                definition,
                actor=actor_value,
                now=now,
            )
            if definition is not None
            else (record.draft if record else None)
        )
        if draft is None:
            raise ProfileConflictError(
                [f"draft profile {normalized_id or profile_id!r} is missing"]
            )
        issues = self._publication_issues_for_draft(normalized_id, draft)
        if issues:
            raise ProfileConflictError(issues)
        timestamp = _timestamp(now)
        published = replace(
            draft,
            status=ProfileStatus.PUBLISHED,
            updated_at=timestamp,
            published_at=timestamp,
            actor=actor_value,
        )
        new_records = {
            **self._records,
            normalized_id: _ProfileRecord(normalized_id, published, None),
        }
        self._commit(new_records)
        return published

    def save(self, path: str | Path | None = None) -> None:
        target = Path(path).resolve() if path is not None else self.path
        if target is None:
            raise ProfileError("catalog has no persistence path")
        _write_document_atomic(target, self.to_dict())
        self.path = target

    def _commit(self, records: Mapping[str, _ProfileRecord]) -> None:
        previous = self._records
        self._records = dict(records)
        try:
            self.save()
        except Exception:
            self._records = previous
            raise


def normalize_model_id(value: Any) -> str:
    text = str(value or "").strip().upper()
    return _MODEL_SEPARATOR.sub("_", text).strip("_")


def load_device_profile_catalog(
    path: str | Path | None = None, *, strict: bool = False
) -> DeviceProfileCatalog:
    source = Path(path or DEFAULT_DEVICE_PROFILES_PATH).resolve()
    try:
        document = json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ProfileValidationError([f"profile store is missing: {source}"]) from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise ProfileValidationError(
            [f"profile store cannot be read: {source}: {exc}"]
        ) from exc
    return DeviceProfileCatalog.from_document(document, path=source, strict=strict)


def validate_device_profile_document(
    document: Mapping[str, Any], *, strict: bool = True
) -> tuple[str, ...]:
    try:
        DeviceProfileCatalog.from_document(document, strict=strict)
    except ProfileValidationError as exc:
        return exc.errors
    return ()


def evaluate_required_capabilities(
    profile: DeviceProfile | None,
    required_capabilities: Iterable[str],
) -> CapabilityDecision:
    required = tuple(
        dict.fromkeys(str(capability or "").strip() for capability in required_capabilities)
    )
    if any(not capability for capability in required):
        raise ProfileValidationError(["required capability IDs must not be empty"])
    if profile is None:
        evidence = tuple(
            CapabilityEvidence(
                capability,
                CapabilityStatus.UNKNOWN,
                "no published profile is available",
            )
            for capability in required
        )
        return CapabilityDecision(
            "blocked",
            None,
            None,
            None,
            evidence,
            "published profile is missing",
        )

    if not profile.capabilities and not required:
        return CapabilityDecision(
            "blocked",
            profile.profile_id,
            profile.model_id,
            profile.version,
            (),
            "已发布型号尚未声明任何可执行能力",
        )

    evidence = tuple(
        CapabilityEvidence(
            capability,
            profile.capabilities.get(capability, CapabilityStatus.UNKNOWN),
            (
                "declared by the published profile"
                if capability in profile.capabilities
                else "capability is absent from the published profile"
            ),
        )
        for capability in required
    )
    statuses = {item.status for item in evidence}
    if (
        CapabilityStatus.UNKNOWN in statuses
        and CapabilityStatus.UNSUPPORTED in statuses
    ):
        outcome = "blocked"
        reason = "required capabilities include unsupported and unknown values"
    elif CapabilityStatus.UNKNOWN in statuses:
        outcome = "blocked"
        reason = "one or more required capabilities are unknown"
    elif CapabilityStatus.UNSUPPORTED in statuses:
        outcome = "not-supported"
        reason = "one or more required capabilities are unsupported"
    else:
        outcome = "supported"
        reason = None
    return CapabilityDecision(
        outcome,
        profile.profile_id,
        profile.model_id,
        profile.version,
        evidence,
        reason,
    )


def _parse_profile(
    profile_id: str,
    raw: Any,
    expected_status: ProfileStatus,
    location: str,
    errors: list[str],
) -> DeviceProfile | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        errors.append(f"{location} must be an object or null")
        return None
    _reject_unknown_keys(raw, _PROFILE_KEYS, location, errors)
    model_id = _required_identifier(raw.get("modelId"), f"{location}.modelId", errors)
    display_name = _required_text(
        raw.get("displayName"), f"{location}.displayName", errors
    )
    version = _required_text(raw.get("version"), f"{location}.version", errors)
    actor = _required_text(raw.get("actor"), f"{location}.actor", errors)
    status = _parse_status(raw.get("status"), expected_status, location, errors)
    aliases = _parse_aliases(raw.get("aliases"), model_id, location, errors)
    manufacturer_id = _parse_manufacturer_id(
        raw.get("manufacturerId"), f"{location}.manufacturerId", errors
    )
    template = _parse_template(raw.get("templateSnapshot"), location, errors)
    overrides = _parse_capabilities(
        raw.get("capabilityOverrides"),
        f"{location}.capabilityOverrides",
        errors,
        allow_unknown=False,
    )
    final_capabilities = _parse_capabilities(
        raw.get("finalCapabilities"),
        f"{location}.finalCapabilities",
        errors,
        allow_unknown=True,
    )
    created_at = _parse_timestamp(raw.get("createdAt"), f"{location}.createdAt", errors)
    updated_at = _parse_timestamp(raw.get("updatedAt"), f"{location}.updatedAt", errors)
    published_at = _parse_published_timestamp(
        raw.get("publishedAt"), expected_status, location, errors
    )
    protocol_types = None
    if "protocolTypes" in raw:
        value = raw.get("protocolTypes")
        if not isinstance(value, list) or not value or any(not isinstance(item, str) or not item.strip() for item in value):
            errors.append(f"{location}.protocolTypes must be a non-empty array of non-empty strings")
            protocol_types = ()
        else:
            protocol_types = tuple(dict.fromkeys(item.strip() for item in value))
            if len(protocol_types) != len(value):
                errors.append(f"{location}.protocolTypes must not contain duplicates")
    if template:
        unexpected_overrides = sorted(set(overrides) - set(template.capabilities))
        if unexpected_overrides:
            errors.append(
                f"{location}.capabilityOverrides contains capabilities absent from "
                f"the pinned template: {', '.join(unexpected_overrides)}"
            )
        calculated = dict(template.capabilities)
        calculated.update(overrides)
        if calculated != final_capabilities:
            errors.append(
                f"{location}.finalCapabilities does not match the pinned template "
                "snapshot plus overrides"
            )
    if not all(
        (
            profile_id,
            model_id,
            display_name,
            version,
            actor,
            status,
            template,
            created_at,
            updated_at,
        )
    ):
        return None
    return DeviceProfile(
        profile_id,
        model_id,
        display_name,
        aliases,
        manufacturer_id,
        version,
        status,
        template,
        overrides,
        final_capabilities,
        created_at,
        updated_at,
        published_at,
        actor,
        protocol_types,
    )


def _parse_template(
    raw: Any, profile_location: str, errors: list[str]
) -> TemplateSnapshot | None:
    location = f"{profile_location}.templateSnapshot"
    if not isinstance(raw, Mapping):
        errors.append(f"{location} must be an object")
        return None
    _reject_unknown_keys(raw, _TEMPLATE_KEYS, location, errors)
    template_id = _required_identifier(
        raw.get("templateId"), f"{location}.templateId", errors
    )
    template_version = _required_text(
        raw.get("templateVersion"), f"{location}.templateVersion", errors
    )
    capabilities = _parse_capabilities(
        raw.get("capabilities"),
        f"{location}.capabilities",
        errors,
        allow_unknown=True,
    )
    if not template_id or not template_version:
        return None
    return TemplateSnapshot(template_id, template_version, capabilities)


def _parse_capabilities(
    raw: Any,
    location: str,
    errors: list[str],
    *,
    allow_unknown: bool,
) -> dict[str, CapabilityStatus]:
    if not isinstance(raw, Mapping):
        errors.append(f"{location} must be an object")
        return {}
    result: dict[str, CapabilityStatus] = {}
    allowed = (
        set(CapabilityStatus)
        if allow_unknown
        else {CapabilityStatus.SUPPORTED, CapabilityStatus.UNSUPPORTED}
    )
    for capability, raw_status in raw.items():
        capability_id = str(capability or "").strip()
        if not _CAPABILITY_ID.fullmatch(capability_id):
            errors.append(f"{location} contains invalid capability ID {capability!r}")
            continue
        try:
            status = CapabilityStatus(raw_status)
        except ValueError:
            errors.append(
                f"{location}.{capability_id} must be supported, unsupported"
                + (", or unknown" if allow_unknown else "")
            )
            continue
        if status not in allowed:
            errors.append(
                f"{location}.{capability_id} must be an enable/disable "
                "override (supported or unsupported)"
            )
            continue
        result[capability_id] = status
    return result


def _parse_aliases(
    raw: Any, model_id: str, location: str, errors: list[str]
) -> tuple[str, ...]:
    if not isinstance(raw, list):
        errors.append(f"{location}.aliases must be an array")
        return ()
    result: list[str] = []
    seen = {normalize_model_id(model_id)}
    for index, value in enumerate(raw):
        normalized = normalize_model_id(value)
        if not normalized:
            errors.append(f"{location}.aliases[{index}] must not be empty")
        elif normalized in seen:
            errors.append(f"{location}.aliases[{index}] duplicates a model or alias")
        else:
            seen.add(normalized)
            result.append(normalized)
    return tuple(result)


def _parse_status(
    raw: Any,
    expected: ProfileStatus,
    location: str,
    errors: list[str],
) -> ProfileStatus | None:
    try:
        status = ProfileStatus(raw)
    except ValueError:
        errors.append(f"{location}.status must be draft or published")
        return None
    if status is not expected:
        errors.append(f"{location}.status must be {expected.value}")
    return status


def _parse_manufacturer_id(
    raw: Any, location: str, errors: list[str]
) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or not 0 <= raw <= 0xFFFF:
        errors.append(f"{location} must be null or an integer from 0 to 65535")
        return None
    return raw


def _parse_manufacturer_lookup(raw: int | str | None) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        parsed = int(raw, 0) if isinstance(raw, str) else int(raw)
    except (TypeError, ValueError):
        return None
    return parsed if 0 <= parsed <= 0xFFFF else None


def _required_identifier(raw: Any, location: str, errors: list[str]) -> str:
    normalized = normalize_model_id(raw)
    if not normalized:
        errors.append(f"{location} is required")
    elif str(raw).strip() != normalized:
        errors.append(f"{location} must be normalized as {normalized!r}")
    return normalized


def _normalize_required_id(raw: Any, location: str) -> str:
    errors: list[str] = []
    normalized = _required_identifier(raw, location, errors)
    if errors:
        raise ProfileValidationError(errors)
    return normalized


def _required_text(raw: Any, location: str, errors: list[str]) -> str:
    value = str(raw or "").strip()
    if not value:
        errors.append(f"{location} is required")
    return value


def _parse_timestamp(raw: Any, location: str, errors: list[str]) -> str:
    value = _required_text(raw, location, errors)
    if value:
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            errors.append(f"{location} must be an ISO-8601 timestamp")
    return value


def _parse_published_timestamp(
    raw: Any,
    status: ProfileStatus,
    location: str,
    errors: list[str],
) -> str | None:
    if status is ProfileStatus.DRAFT:
        if raw is not None:
            errors.append(f"{location}.publishedAt must be null for a draft")
        return None
    return _parse_timestamp(raw, f"{location}.publishedAt", errors)


def _calculate_raw_capabilities(
    template_capabilities: Any, overrides: Any
) -> dict[str, Any]:
    if not isinstance(template_capabilities, Mapping):
        return {}
    result = dict(template_capabilities)
    if isinstance(overrides, Mapping):
        result.update(overrides)
    return result


def _reject_unknown_keys(
    data: Mapping[str, Any],
    allowed: frozenset[str],
    location: str,
    errors: list[str],
) -> None:
    unknown = sorted(set(data) - allowed)
    if unknown:
        errors.append(f"{location} contains unsupported fields: {', '.join(unknown)}")


def _resolution_from_matches(
    source: str,
    lookup_value: str | int | None,
    matches: Sequence[DeviceProfile],
) -> ProfileResolution:
    unique = {profile.profile_id: profile for profile in matches}
    if not unique:
        return _blocked_resolution(
            source, lookup_value, f"no published profile matches {source}"
        )
    if len(unique) > 1:
        return _blocked_resolution(
            source,
            lookup_value,
            f"multiple published profiles match {source}",
            tuple(sorted(unique)),
        )
    return ProfileResolution(
        "resolved",
        source,
        lookup_value,
        next(iter(unique.values())),
    )


def _blocked_resolution(
    source: str,
    lookup_value: str | int | None,
    reason: str,
    candidates: tuple[str, ...] = (),
) -> ProfileResolution:
    return ProfileResolution(
        "blocked",
        source,
        lookup_value,
        reason=reason,
        candidates=candidates,
    )


def _timestamp(value: datetime | None) -> str:
    current = value or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.isoformat(timespec="seconds")


def _write_document_atomic(path: Path, document: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(document, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(5):
            try:
                os.replace(temporary_name, path)
                break
            except PermissionError as error:
                # Windows readers may briefly prevent replacing a closed file.
                if getattr(error, "winerror", None) not in {5, 32, 33} or attempt == 4:
                    raise
                time.sleep(0.05)
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise

from pathlib import Path

from automation import runtime_paths


def test_source_checkout_uses_project_root_for_resources_and_data():
    assert runtime_paths.is_frozen() is False
    assert runtime_paths.resource_root() == Path(__file__).resolve().parents[1]
    assert runtime_paths.data_root() == runtime_paths.resource_root()


def test_portable_build_script_bundles_only_safe_runtime_assets():
    script = Path(__file__).resolve().parents[1] / "scripts" / "build_portable_exe.ps1"
    text = script.read_text(encoding="utf-8")

    assert "--onefile" in text
    assert '--name "SmartLockTestPlatform"' in text
    assert "--collect-all bleak" in text
    assert "config\\default.json;config" in text
    assert "profiles\\device_profiles.json;profiles" in text
    assert "local.json;config" not in text

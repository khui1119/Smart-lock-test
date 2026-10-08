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
    assert "--collect-all webview" in text
    assert "config\\default.json;config" in text
    assert "profiles\\device_profiles.json;profiles" in text
    assert "local.json;config" not in text
    assert '"SmartLockTestPlatform"' in text
    assert '"$output\\reports"' in text


def test_frozen_app_stores_data_next_to_its_executable(monkeypatch, tmp_path):
    executable = tmp_path / "SmartLockTestPlatform.exe"
    monkeypatch.setattr(runtime_paths.sys, "frozen", True, raising=False)
    monkeypatch.setattr(runtime_paths.sys, "executable", str(executable))
    monkeypatch.delenv("SMARTLOCK_AUTOMATION_DATA_DIR", raising=False)

    assert runtime_paths.data_root() == tmp_path


def test_frozen_seeded_defaults_preserve_existing_edits(monkeypatch, tmp_path):
    bundle = tmp_path / "bundle"
    (bundle / "config").mkdir(parents=True)
    (bundle / "config" / "default.json").write_text('{"mqtt": {"timeout": 15}}', encoding="utf-8")
    executable = tmp_path / "install" / "SmartLockTestPlatform.exe"
    monkeypatch.setattr(runtime_paths.sys, "frozen", True, raising=False)
    monkeypatch.setattr(runtime_paths.sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setattr(runtime_paths.sys, "executable", str(executable))
    monkeypatch.delenv("SMARTLOCK_AUTOMATION_DATA_DIR", raising=False)

    seeded = runtime_paths.seed_data_file("config", "default.json")
    assert seeded == executable.parent / "config" / "default.json"
    assert seeded.read_text(encoding="utf-8") == '{"mqtt": {"timeout": 15}}'

    seeded.write_text('{"mqtt": {"timeout": 21}}', encoding="utf-8")
    assert runtime_paths.seed_data_file("config", "default.json") == seeded
    assert seeded.read_text(encoding="utf-8") == '{"mqtt": {"timeout": 21}}'


def test_frozen_runner_uses_embedded_desktop_webview_not_system_browser():
    runner = Path(__file__).resolve().parents[1] / "mqtt_visual_runner.py"
    text = runner.read_text(encoding="utf-8")

    assert "def run_desktop_window" in text
    assert 'webview.start(gui="edgechromium", debug=False)' in text
    assert "webbrowser.open" not in text

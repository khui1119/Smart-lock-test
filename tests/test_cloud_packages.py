import os
import subprocess
import sys
import textwrap
from pathlib import Path
from zipfile import ZipFile

import scripts.build_cloud_packages as builder


def test_release_packages_have_explicit_update_boundaries(tmp_path, monkeypatch):
    monkeypatch.setattr(builder, "DIST", tmp_path)
    builder.build()
    release = next(tmp_path.iterdir())
    names = {path.name: set(ZipFile(path).namelist()) for path in release.glob("*.zip")}

    assert names["devicetest-daily-update.zip"] == {
        "devicetest-server.pyz",
        "devicetest-web.zip",
        "start_server.sh",
        "requirements-cloud.txt",
    }
    assert names["devicetest-device-bridge-update.zip"] == {"downloads/DeviceTestBridge.exe"}
    first = names["devicetest-first-deploy.zip"]
    assert "config/server.example.toml" in first
    assert "docs/CLOUD_DEPLOYMENT.md" in first
    assert "downloads/DeviceTestBridge.exe" in first
    for package in names.values():
        assert not any(name == "config/server.toml" or name.startswith("data/") or name.endswith("master.key") for name in package)
    assert not any(name == "downloads/DeviceTestBridge.exe" for name in names["devicetest-daily-update.zip"])


def test_web_archive_contains_public_entrypoints(tmp_path, monkeypatch):
    monkeypatch.setattr(builder, "DIST", tmp_path)
    builder.build()
    release = next(tmp_path.iterdir())
    with ZipFile(release / "devicetest-web.zip") as archive:
        assert {
            "index.html", "cloud.html", "app.js", "cloud-session.js",
            "markdown-editor.html", "markdown-editor.mjs",
            "vendor/marked.esm.js", "vendor/purify.es.mjs",
            "vendor/marked.LICENSE.md", "vendor/dompurify.LICENSE",
        } <= set(archive.namelist())
    with ZipFile(release / 'devicetest-server.pyz') as archive:
        assert not any(name.startswith(('artifacts/', 'tests/', 'build/', 'dist/', '.venv/')) for name in archive.namelist())
        assert 'automation/cloud_model_transfer.py' in archive.namelist()


def test_zipapp_loads_bundled_defaults_and_keeps_data_outside_archive(tmp_path):
    archive = tmp_path / "release" / "devicetest-server.pyz"
    archive.parent.mkdir()
    builder.zip_server(archive)
    data_root = tmp_path / "external-data"
    other_cwd = tmp_path / "unrelated-cwd"
    other_cwd.mkdir()
    code = textwrap.dedent(
        """
        import json
        import os
        import sys
        from pathlib import Path

        archive = Path(sys.argv[1]).resolve()
        sys.path.insert(0, str(archive))
        from automation import runtime_paths
        assert runtime_paths.zipapp_archive() == archive
        assert runtime_paths.data_root() == archive.parent / "data"

        os.environ["SMARTLOCK_AUTOMATION_DATA_DIR"] = sys.argv[2]
        os.environ.pop("AUTOMATION_ENV", None)
        os.environ.pop("AUTOMATION_CONFIG", None)
        from automation import configuration, device_profiles
        from automation.device_profiles import load_device_profile_catalog

        root = Path(sys.argv[2]).resolve()
        assert runtime_paths.data_root() == root
        profiles = load_device_profile_catalog(strict=True)
        assert profiles.list_published()
        profile_path = device_profiles.DEFAULT_DEVICE_PROFILES_PATH
        assert profile_path == root / "profiles" / "device_profiles.json"
        profile_path.write_bytes(profile_path.read_bytes() + b"\\n")
        profile_edit = profile_path.read_bytes()
        assert runtime_paths.seed_data_file("profiles", "device_profiles.json") == profile_path
        assert profile_path.read_bytes() == profile_edit

        config_path = configuration.DEFAULT_CONFIG_PATH
        assert config_path == root / "config" / "default.json"
        default = configuration.load_configuration(environment="", override_path="")
        assert default["values"]["mqtt"]["timeout"] > 0
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config["mqtt"]["timeout"] = 17
        config_path.write_text(json.dumps(config), encoding="utf-8")
        assert runtime_paths.seed_data_file("config", "default.json") == config_path
        assert json.loads(config_path.read_text(encoding="utf-8"))["mqtt"]["timeout"] == 17

        local_path = root / "config" / "local.json"
        local_path.write_text('{"mqtt":{"timeout":21}}', encoding="utf-8")
        local = configuration.load_configuration(environment="")
        assert local["values"]["mqtt"]["timeout"] == 21
        override = root / "overrides.json"
        override.write_text('{"mqtt":{"timeout":23}}', encoding="utf-8")
        explicit = configuration.load_configuration(environment="", override_path=override)
        assert explicit["values"]["mqtt"]["timeout"] == 23

        from automation.protocol_catalog_service import CATALOG_PATH, local_api
        assert CATALOG_PATH == root / "profiles" / "protocol_catalog.json"
        changed = local_api("add-type", {"revision": 0, "id": "offline-test", "displayName": "Offline test"})
        assert changed["revision"] == 1
        assert local_api("list")["revision"] == 1
        assert not archive.is_dir()
        assert archive not in profile_path.parents and archive not in config_path.parents
        """
    )
    environment = os.environ.copy()
    environment.pop("SMARTLOCK_AUTOMATION_DATA_DIR", None)
    environment.pop("AUTOMATION_ENV", None)
    environment.pop("AUTOMATION_CONFIG", None)
    result = subprocess.run(
        [sys.executable, "-c", code, str(archive), str(data_root)],
        cwd=other_cwd,
        env=environment,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr

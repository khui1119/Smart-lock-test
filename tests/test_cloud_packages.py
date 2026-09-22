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

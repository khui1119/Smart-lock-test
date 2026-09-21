"""Create clean source deployment zips; never package credentials, reports or logs."""
from datetime import datetime
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]


def build():
    output = ROOT / "dist" / ("cloud-deployment-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    output.mkdir(parents=True, exist_ok=True)
    common = [p for p in (ROOT / "web").iterdir() if p.is_file()]
    cloud = [ROOT / name for name in (
        "cloud_server.py", "start_server.sh", "requirements-cloud.txt", "mqtt_protocol.py",
        "config/server.example.toml", "config/default.json", "profiles/device_profiles.json",
        "automation/__init__.py", "automation/cloud_hub.py", "automation/cloud_protocol.py",
        "automation/cloud_content.py", "automation/cloud_database.py", "automation/cloud_settings.py",
        "automation/configuration.py", "automation/connection_parameters.py", "automation/runtime_paths.py",
        "automation/custom_case_catalog.py", "automation/device_profile_service.py", "automation/device_profiles.py",
        "automation/capability_catalog.py", "automation/ble_profiles.py", "automation/cases.py",
        "automation/case_definitions.py", "automation/ble_case_data.py", "automation/case_templates.py",
        "deploy/Dockerfile", "deploy/nginx.conf", ".dockerignore", "docs/CLOUD_DEPLOYMENT.md",
    )] + common
    worker = [ROOT / name for name in (
        "windows_executor.py", "mqtt_visual_runner.py", "mqtt_protocol.py", "ble_protocol.py",
        "requirements-executor.txt", "启动云端执行器.cmd", "config/default.json", "profiles/device_profiles.json",
        "docs/CLOUD_DEPLOYMENT.md",
    )] + common + list((ROOT / "automation").glob("*.py"))
    # Mosquitto is an optional existing bundled executable, with its redistribution notices.
    runtime = ROOT / "runtime" / "mosquitto"
    worker += [p for p in runtime.rglob("*") if p.is_file() and p.suffix.lower() in {".exe", ".dll", ".txt", ".md"}]
    for name, files in (("smartlock-cloud.zip", cloud), ("smartlock-windows-executor.zip", worker)):
        with ZipFile(output / name, "w", ZIP_DEFLATED) as archive:
            for path in sorted(set(files)):
                archive.write(path, path.relative_to(ROOT).as_posix())
        print(output / name)


if __name__ == "__main__":
    build()

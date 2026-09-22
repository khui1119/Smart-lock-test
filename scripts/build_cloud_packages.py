"""Build immutable cloud release artifacts."""
from datetime import datetime
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"

def zip_web(target: Path) -> None:
    with ZipFile(target, "w", ZIP_DEFLATED) as z:
        for path in sorted((ROOT / "web").rglob("*")):
            if path.is_file():
                z.write(path, path.relative_to(ROOT / "web").as_posix())

def zip_server(target: Path) -> None:
    with ZipFile(target, "w", ZIP_DEFLATED) as z:
        z.writestr("__main__.py", "from cloud_server import main\nmain()\n")
        for path in sorted(ROOT.rglob("*.py")):
            if "cloud-wheels" not in path.parts and ".venv" not in path.parts:
                z.write(path, path.relative_to(ROOT).as_posix())
        for relative in ("config/default.json", "profiles/device_profiles.json"):
            z.write(ROOT / relative, relative)

def zip_files(target: Path, files: list[Path], root_files: set[Path] | None = None) -> None:
    root_files = root_files or set()
    with ZipFile(target, "w", ZIP_DEFLATED) as z:
        for path in files:
            arcname = path.name if path in root_files else path.relative_to(ROOT).as_posix()
            z.write(path, arcname)

def build() -> None:
    out = DIST / ("cloud-release-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    out.mkdir(parents=True, exist_ok=True)
    bridge = ROOT / "downloads" / "DeviceTestBridge.exe"
    if not bridge.is_file(): raise SystemExit("缺少 downloads/DeviceTestBridge.exe，请先运行 scripts/build_device_bridge.ps1")
    web, server = out / "devicetest-web.zip", out / "devicetest-server.pyz"
    zip_web(web); zip_server(server)
    common = [ROOT / "start_server.sh", ROOT / "requirements-cloud.txt", ROOT / "config/server.example.toml", ROOT / "docs/CLOUD_DEPLOYMENT.md"]
    zip_files(out / "devicetest-first-deploy.zip", [server, web, *common, bridge], {server, web})
    zip_files(out / "devicetest-daily-update.zip", [server, web, ROOT / "start_server.sh", ROOT / "requirements-cloud.txt"], {server, web})
    zip_files(out / "devicetest-device-bridge-update.zip", [bridge])
    print(out)
    for path in sorted(out.iterdir()): print(f"{path.name}: {path.stat().st_size} bytes")

if __name__ == "__main__": build()

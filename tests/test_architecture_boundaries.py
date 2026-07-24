from pathlib import Path

from mqtt_visual_runner import static_content_type


ROOT = Path(__file__).resolve().parents[1]


def test_runner_remains_an_orchestration_entrypoint():
    runner = (ROOT / "mqtt_visual_runner.py").read_text(encoding="utf-8")

    assert "class BleConnectionSession" not in runner
    assert "def save_report" not in runner
    assert "COMMAND_PRESETS:" not in runner
    assert "from automation.ble_runtime import" in runner
    assert "from automation.cases import" in runner
    assert "from automation.reporting import" in runner
    assert len(runner.splitlines()) < 700


def test_frontend_loads_pure_rule_modules():
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")

    assert 'from "./domain.mjs"' in app
    assert 'from "./crypto.mjs"' in app
    assert 'from "./ble-domain.mjs"' in app
    assert 'from "./ble-workflows.mjs"' in app
    assert 'from "./persistence.mjs"' in app
    assert '<script type="module" src="/app.js"></script>' in index
    assert "function firmwareVersionFromUrl" not in app
    assert "function md5Bytes" not in app
    assert "function buildBlePreparationRequests" not in app
    assert "function buildBleVerificationRequests" not in app
    assert "function buildBleRestorationRequests" not in app


def test_javascript_modules_have_browser_compatible_mime_types():
    assert static_content_type(Path("app.js")) == "text/javascript; charset=utf-8"
    assert static_content_type(Path("domain.mjs")) == "text/javascript; charset=utf-8"
    assert static_content_type(Path("ble-domain.mjs")) == "text/javascript; charset=utf-8"
    assert static_content_type(Path("ble-workflows.mjs")) == "text/javascript; charset=utf-8"
    assert static_content_type(Path("persistence.mjs")) == "text/javascript; charset=utf-8"

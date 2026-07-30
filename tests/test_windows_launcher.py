from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_windows_launcher_is_bundled_and_uses_its_own_directory():
    launcher = ROOT / "启动协议自动化测试面板.exe"
    source = (ROOT / "launcher" / "ProtocolAutomationLauncher.cs").read_text(encoding="utf-8")

    assert launcher.read_bytes()[:2] == b"MZ"
    assert "AppDomain.CurrentDomain.BaseDirectory" in source
    assert 'Path.Combine(root, "mqtt_visual_runner.py")' in source
    assert "IsServiceReady()" in source
    assert 'Address + "/api/device-profiles"' in source
    assert 'body.Contains("\\"profiles\\"")' in source
    assert 'body.Contains("\\"templates\\"")' in source
    assert "IsPortListening()" in source
    assert "旧版测试面板或其他程序" in source
    assert "--no-browser" in source


def test_compatibility_batch_uses_local_python_installation_first():
    batch = (ROOT / "启动协议自动化测试面板-兼容脚本.bat").read_text(encoding="utf-8")

    assert '"C:\\Python314\\python.exe" mqtt_visual_runner.py' in batch
    assert "python mqtt_visual_runner.py" in batch

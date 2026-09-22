import os
import shutil
import subprocess
import sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_start_file_uses_external_config_and_python_from_any_directory(tmp_path):
    bash = shutil.which("bash")
    if not bash: pytest.skip("bash is not installed")
    config = tmp_path / "settings.toml"
    config.write_text('[server]\nport=8765\n[database]\nengine="sqlite"\n[storage]\ndata_dir="data"\n')
    environment = {**os.environ, "PYTHON": sys.executable, "CLOUD_CONFIG": str(config)}
    result = subprocess.run([bash, str(ROOT / "start_server.sh"), "--check-config"], cwd=tmp_path, env=environment, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "data/hub.sqlite3").exists()
    result = subprocess.run([bash, str(ROOT / "start_server.sh"), "--check-db"], cwd=tmp_path, env=environment, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "data/hub.sqlite3").is_file()


def test_start_file_manages_pid_log_and_service_lifecycle():
    script = (ROOT / "start_server.sh").read_text(encoding="utf-8")
    assert "SMARTLOCK_PID_FILE=$SMARTLOCK_RUN_DIR/cloud.pid" in script
    assert 'start) start_service' in script
    assert 'stop) stop_service' in script
    assert 'restart) stop_service; start_service' in script
    assert 'status)' in script
    assert 'nohup "$SMARTLOCK_PYTHON"' in script
    assert 'exec "$SMARTLOCK_PYTHON" "$SMARTLOCK_SERVER" --config "$SMARTLOCK_CONFIG"' in script

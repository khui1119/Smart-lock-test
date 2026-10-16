import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is required")
@pytest.mark.parametrize("script", [
    "web/model-protocol-domain.test.mjs",
    "web/model-protocol-managers.test.mjs",
    "web/ble-whitelist-editor.test.mjs",
    "web/protocol-review-editor.test.mjs",
])
def test_model_protocol_management_navigation_and_catalog_scope(script):
    result = subprocess.run(
        ["node", script], cwd=ROOT, capture_output=True, text=True,
        encoding="utf-8", check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

"""Model-scoped case visibility and the legacy hidden-ID fallback."""

import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_hidden_builtin_id_does_not_hide_another_model():
    script = """
import assert from 'node:assert/strict';
import {hiddenCaseKey, isCaseHidden} from './web/case-ownership.mjs';
const hidden = [hiddenCaseKey('002', 'config.query')];
assert.equal(isCaseHidden(hidden, '002', 'config.query'), true);
assert.equal(isCaseHidden(hidden, '001', 'config.query'), false);
assert.equal(isCaseHidden(['config.query'], '001', 'config.query'), true);
"""
    result = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr

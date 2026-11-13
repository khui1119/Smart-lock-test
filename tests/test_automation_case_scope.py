from pathlib import Path
import subprocess


def test_automation_case_scope():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(['node', 'web/automation-case-scope.test.mjs'], cwd=root,
                            capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stdout + result.stderr

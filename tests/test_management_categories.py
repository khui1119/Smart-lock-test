from pathlib import Path
import subprocess


def test_management_categories():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(['node', 'web/management-categories.test.mjs'], cwd=root,
                            capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stdout + result.stderr
    html = (root / 'web/index.html').read_text(encoding='utf-8')
    script = (root / 'web/case-management.mjs').read_text(encoding='utf-8')
    assert 'caseManagementReadConfiguration' not in html + script
    assert '/api/online-protocol/' not in script


def test_published_protocol_simple_view():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(['node', 'web/protocol-detail-view.test.mjs'], cwd=root,
                            capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stdout + result.stderr

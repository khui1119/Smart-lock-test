from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_ci_runs_the_shared_offline_quality_script():
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "push:" in workflow
    assert "pull_request:" in workflow
    assert "workflow_dispatch:" in workflow
    assert "runs-on: windows-latest" in workflow
    assert 'python-version: "3.12"' in workflow
    assert 'node-version: "22"' in workflow
    assert "python -m pip install -r requirements-dev.txt" in workflow
    assert "./scripts/check_quality.ps1" in workflow
    assert "actions/upload-artifact@v4" in workflow
    assert "retention-days: 7" in workflow


def test_quality_script_excludes_hardware_and_enforces_coverage_floor():
    script = (ROOT / "scripts" / "check_quality.ps1").read_text(encoding="utf-8")
    coverage = (ROOT / ".coveragerc").read_text(encoding="utf-8")

    assert '-m "not integration"' in script
    assert "--cov-branch" not in script
    assert "--cov-config=.coveragerc" in script
    assert "--cov-fail-under=60" in script
    assert "python -m compileall" in script
    assert "node --check" in script
    assert "git diff --check" in script
    assert "branch = True" in coverage
    assert "fail_under = 60" in coverage


def test_development_requirements_include_runtime_and_coverage_tools():
    requirements = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")

    assert "-r requirements.txt" in requirements
    assert "pytest-cov>=7.0" in requirements

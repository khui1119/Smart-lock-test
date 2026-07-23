# Suggested commands
Run from repository root in PowerShell.
- Install: `python -m pip install -r requirements.txt`
- Full offline regression: `python -m pytest -q`
- Narrow tests: `python -m pytest -q tests/<module>.py`
- Real broker only when configured/authorized: `python -m pytest -m integration -q`
- Start panel: `python mqtt_visual_runner.py`
- Python syntax: `python -m py_compile <files>`
- JavaScript syntax: `node --check web/app.js`
- Fast search: `rg <pattern>`; files: `rg --files`
- Diff hygiene: `git diff --check`; state: `git status --short`.
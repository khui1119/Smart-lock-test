# Task completion
- Run narrow affected tests first.
- Run `python -m pytest -q`; integration skip is expected without real broker config.
- For Python changes run `python -m py_compile` on affected entry/modules.
- For JavaScript changes run `node --check` on affected `.js` and relevant Node-backed pytest modules.
- Run `git diff --check` and inspect `git status --short`.
- Update `README.md`/`ARCHITECTURE.md` when behavior or module boundaries change; always update `CHANGELOG.md` for user-visible change.
- Commit verified task locally with clear message.
- Do not claim hardware validation when only offline tests ran.
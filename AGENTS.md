# MQTT/BLE Automation Agent

## Scope

Work on the Windows 10 MQTT and BLE protocol automation suite in this repository. Preserve the existing protocol contract unless the user supplies a newer protocol specification.

## Communication

- Use `/caveman full` for all user-facing responses while working in this repository.
- Keep technical details exact; remove filler and keep status updates compact.
- Follow a user's explicit request to switch intensity or return to normal mode.

## Workflow

0. Use Serena code intelligence for project activation, symbol navigation, reference discovery, diagnostics, and semantic refactoring; use shell commands for tests and ordinary file operations.
1. Read `README.md` and the relevant protocol module before changing behavior.
2. For MQTT work, inspect `mqtt_protocol.py` and the matching tests under `tests/`.
3. For BLE work, inspect `ble_protocol.py`, `tests/test_ble_protocol_contract.py`, and `tests/test_ble_smartlock_connection.py`.
4. For UI or runner work, inspect `mqtt_visual_runner.py` and `web/`.
5. Add or update offline contract tests for every protocol behavior change.
6. Add a concise entry to `CHANGELOG.md` for every user-visible or protocol behavior change.
7. Run `python -m pytest -q` after changes.
8. Commit each completed and verified update to the local Git repository with a clear message.

## Update records

- Group `CHANGELOG.md` entries by date and protocol or functional area.
- State what changed, the resulting behavior, and any important compatibility or safety note.
- Keep entries concise enough to scan without opening the implementation diff.
- Do not combine unrelated unfinished work in the same commit.

## Safety boundaries

- Treat firmware upgrades, device reset, device reboot, permission clearing, door unlock, and door lock as dangerous operations.
- Never execute dangerous operations against real hardware unless the user explicitly requests that exact operation and identifies the target device.
- Do not print MQTT passwords, BLE authentication keys, tokens, or complete production payload secrets.
- Keep real MQTT tests marked `integration`; they must remain skipped when `MQTT_HOST` is absent.
- Prefer offline frame/message construction and validation before contacting a broker or BLE device.

## Implementation conventions

- Use Python 3 and keep compatibility with Windows 10 PowerShell and `.bat` launchers.
- Use `paho-mqtt` for MQTT, `bleak` for BLE, and `pytest` for verification.
- Preserve public names used by `mqtt_visual_runner.py` and the current tests.
- Keep device-specific UUIDs, broker endpoints, credentials, timeouts, and serial numbers configurable.
- Include the sent topic/frame, expected response, actual response, elapsed time, and actionable error detail in reports.


## UI delivery checks

- Use existing cards and form patterns. Do not expose complete internal JSON as the default editor when named business fields suffice; advanced data starts collapsed.
- Related cards share header height, heading typography, padding and collapse controls. Repeated field rows use one grid, consistent column widths and no inherited first/last child indent differences.
- Put explanatory text and status summaries inside aligned containers with 12–16px padding, consistent page margins, line height and wrapping. Checkbox controls must have explicit 18–20px dimensions.
- Verify the actual page at desktop and narrow widths before delivery: no horizontal overflow, equal collapsed header heights, aligned repeated inputs, keyboard focus and readable loading/error states. Inspect the expanded state too.
- Measure affected queries before and after performance changes. Coalesce concurrent identical reads; never cache authorization or execution eligibility across edits without revision invalidation.

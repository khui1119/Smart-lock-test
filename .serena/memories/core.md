# Project core
- Windows 10 smart-lock MQTT/BLE protocol automation with local web runner and optional robot-arm physical closure.
- Entry: `mqtt_visual_runner.py`; protocol codecs: `mqtt_protocol.py`, `ble_protocol.py`.
- Backend orchestration under `automation/`: case catalogs, MQTT/BLE runtimes, physical runtime, firmware profiles, reports.
- Frontend under `web/`: `app.js` orchestration/UI; pure rules in `domain.mjs`, `ble-domain.mjs`, `ble-workflows.mjs`.
- Tests under `tests/`; hardware/broker integration remains opt-in.
- Preserve MQTT-only, BLE-only, and robot physical responsibilities; cross-protocol use only for observing physical results.
- Read stack/dependencies: `mem:tech_stack`; commands: `mem:suggested_commands`; code rules: `mem:conventions`; completion gate: `mem:task_completion`.
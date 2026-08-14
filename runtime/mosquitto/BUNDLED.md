# Bundled Mosquitto runtime

- Version: Eclipse Mosquitto 2.1.2 (Windows x64)
- Upstream installer: `mosquitto-2.1.2-install-windows-x64.exe`
- Installer SHA-256: `58008AD7A22ADA0B4073AFA415801746E027C5F583E4FA52D0F4E9193B98D6AA`
- Source: <https://mosquitto.org/files/binary/win64/>

Only the broker, password utility, required DLLs, native smart-lock trace plugin, notices, and licenses are included in the portable runtime. The pinned import library and minimal plugin ABI header live under `native/mosquitto_trace` and are excluded from the packaged application.

See `epl-v20`, `edl-v10`, and `NOTICE.md` in this directory for licensing notices.

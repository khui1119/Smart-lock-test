# Tech stack
- Python 3, pytest >=8.
- MQTT transport: paho-mqtt >=2; broker integration marked `integration`.
- Windows BLE: bleak >=0.22.
- BLE authentication/crypto: pycryptodome >=3.20.
- Frontend: browser-native ES modules/JavaScript, no package manager or bundler.
- Local HTTP server: Python `ThreadingHTTPServer`; default `127.0.0.1:8765`.
- Runtime target includes Windows 10 PowerShell and `.bat`/`.exe` launchers.
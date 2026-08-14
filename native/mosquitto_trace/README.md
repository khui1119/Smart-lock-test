# Smart-lock Mosquitto trace plugin

This Mosquitto v5 broker plugin records connect/disconnect and publish ingress/egress events as JSONL. It uses Windows precise UTC time and QueryPerformanceCounter without adding a proxy hop to MQTT traffic.

Build on Windows with Visual Studio 2022 C++ Build Tools:

```powershell
powershell -ExecutionPolicy Bypass -File .\native\mosquitto_trace\build.ps1
```

The output is `runtime/mosquitto/plugins/smartlock_trace.dll`.
The pinned Mosquitto 2.1.2 broker import library is kept under `vendor`; the small ABI header contains only the plugin structures and declarations used here. Neither is included in the portable application runtime.

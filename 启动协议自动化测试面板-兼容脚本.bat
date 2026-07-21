@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

echo 正在启动协议自动化测试面板...
echo 地址：http://127.0.0.1:8765
echo.

if exist "C:\Python314\python.exe" (
    "C:\Python314\python.exe" mqtt_visual_runner.py --host 127.0.0.1 --port 8765
) else (
    python mqtt_visual_runner.py --host 127.0.0.1 --port 8765
)

echo.
echo 服务已停止，按任意键关闭窗口。
pause >nul

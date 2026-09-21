@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist ".venv-executor\Scripts\python.exe" (
  ".venv-executor\Scripts\python.exe" windows_executor.py %*
) else (
  echo 请先安装 Python 3.12，并运行：
  echo py -3.12 -m venv .venv-executor
  echo .venv-executor\Scripts\python.exe -m pip install -r requirements-executor.txt
)
pause

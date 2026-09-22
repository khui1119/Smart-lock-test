param(
    [string]$OutputDirectory = (Join-Path $PSScriptRoot "..\downloads")
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$output = [System.IO.Path]::GetFullPath($OutputDirectory)
$buildRoot = Join-Path $projectRoot "build\device-bridge"
$specRoot = Join-Path $projectRoot "build\spec"

New-Item -ItemType Directory -Force -Path $output, $buildRoot, $specRoot | Out-Null

& python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --noconsole `
    --name "DeviceTestBridge" `
    --paths $projectRoot `
    --distpath $output `
    --workpath $buildRoot `
    --specpath $specRoot `
    --add-data "$projectRoot\config\default.json;config" `
    --add-data "$projectRoot\profiles\device_profiles.json;profiles" `
    --add-data "$projectRoot\runtime\mosquitto;runtime\mosquitto" `
    --hidden-import mqtt_visual_runner `
    --collect-all bleak `
    --exclude-module webview `
    --exclude-module PyQt5 `
    --exclude-module pythonnet `
    --exclude-module clr `
    --exclude-module clr_loader `
    "$projectRoot\windows_executor.py"

if ($LASTEXITCODE -ne 0) { throw "DeviceTestBridge.exe 构建失败，退出码：$LASTEXITCODE" }
Write-Host "设备桥已生成：$output\DeviceTestBridge.exe"

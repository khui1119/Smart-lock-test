param(
    [string]$OutputDirectory = (Join-Path $PSScriptRoot "..\dist")
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$output = Join-Path ([System.IO.Path]::GetFullPath($OutputDirectory)) "SmartLockTestPlatform"
$buildRoot = Join-Path $projectRoot "build\pyinstaller"
$specRoot = Join-Path $projectRoot "build\spec"

if (-not (Get-Command pyinstaller -ErrorAction SilentlyContinue)) {
    throw "未找到 PyInstaller。请先执行：python -m pip install pyinstaller"
}

New-Item -ItemType Directory -Force -Path $output, $buildRoot, $specRoot | Out-Null

& python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --noconsole `
    --name "SmartLockTestPlatform" `
    --paths $projectRoot `
    --distpath $output `
    --workpath $buildRoot `
    --specpath $specRoot `
    --add-data "$projectRoot\web;web" `
    --add-data "$projectRoot\config\default.json;config" `
    --add-data "$projectRoot\config\local.example.json;config" `
    --add-data "$projectRoot\profiles\device_profiles.json;profiles" `
    --add-data "$projectRoot\runtime\mosquitto;runtime\mosquitto" `
    --collect-all bleak `
    --collect-all Crypto `
    --collect-all serial `
    --collect-all webview `
    --collect-all clr_loader `
    --collect-all pythonnet `
    "$projectRoot\mqtt_visual_runner.py"

if ($LASTEXITCODE -ne 0) {
    throw "EXE build failed, exit code: $LASTEXITCODE"
}

Copy-Item "$projectRoot\config\local.example.json" "$output\config.local.example.json" -Force
New-Item -ItemType Directory -Force -Path "$output\config", "$output\profiles", "$output\reports", "$output\logs" | Out-Null
Write-Host "Portable folder built: $output"

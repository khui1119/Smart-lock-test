param(
    [string]$Configuration = "Release"
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$mosquittoRoot = Join-Path $projectRoot "runtime\mosquitto"
$outputRoot = Join-Path $mosquittoRoot "plugins"
$buildRoot = Join-Path $projectRoot "build\mosquitto_trace"
$vcvars = "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"

if (-not (Test-Path -LiteralPath $vcvars)) {
    throw "未找到 Visual Studio 2022 C++ Build Tools：$vcvars"
}
New-Item -ItemType Directory -Force -Path $outputRoot, $buildRoot | Out-Null

$source = Join-Path $PSScriptRoot "mosquitto_trace.c"
$output = Join-Path $outputRoot "smartlock_trace.dll"
$include = Join-Path $PSScriptRoot "include"
$library = Join-Path $PSScriptRoot "vendor\mosquitto_broker.lib"
$object = Join-Path $buildRoot "mosquitto_trace.obj"
$importLibrary = Join-Path $buildRoot "mosquitto_trace.lib"
$pdb = Join-Path $buildRoot "mosquitto_trace.pdb"
$command = 'call "{0}" >nul && cl /nologo /W4 /O2 /LD /Fo"{1}" /I"{2}" "{3}" /link /OUT:"{4}" /IMPLIB:"{5}" /PDB:"{6}" "{7}"' -f $vcvars, $object, $include, $source, $output, $importLibrary, $pdb, $library
& $env:ComSpec /d /c $command
if ($LASTEXITCODE -ne 0) { throw "Mosquitto 追踪插件编译失败：$LASTEXITCODE" }
Write-Host "Built: $output"

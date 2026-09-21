$ErrorActionPreference = "Stop"
$qualityRepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$qualityTestResults = Join-Path $qualityRepoRoot "test-results"

Push-Location $qualityRepoRoot
try {
    New-Item -ItemType Directory -Path $qualityTestResults -Force | Out-Null

    python -m compileall -q automation mqtt_protocol.py ble_protocol.py mqtt_visual_runner.py cloud_server.py windows_executor.py
    if ($LASTEXITCODE -ne 0) {
        throw "Python syntax check failed"
    }

    $qualityJavaScriptFiles = Get-ChildItem -LiteralPath (Join-Path $qualityRepoRoot "web") -File |
        Where-Object { $_.Extension -in @(".js", ".mjs") }
    foreach ($qualityJavaScriptFile in $qualityJavaScriptFiles) {
        node --check $qualityJavaScriptFile.FullName
        if ($LASTEXITCODE -ne 0) {
            throw "JavaScript syntax check failed: $($qualityJavaScriptFile.Name)"
        }
    }

    python -m pytest -q -m "not integration" `
        --junitxml="$qualityTestResults\junit.xml" `
        --cov=automation `
        --cov=mqtt_protocol `
        --cov=ble_protocol `
        --cov=mqtt_visual_runner `
        --cov-config=.coveragerc `
        --cov-report=term-missing `
        --cov-report=xml:coverage.xml `
        --cov-report=html:coverage_html `
        --cov-fail-under=60
    if ($LASTEXITCODE -ne 0) {
        throw "Offline tests or coverage check failed"
    }

    git diff --check
    if ($LASTEXITCODE -ne 0) {
        throw "Git diff format check failed"
    }

    Write-Host "Quality checks passed: offline tests, syntax checks, and branch coverage."
}
finally {
    Pop-Location
}

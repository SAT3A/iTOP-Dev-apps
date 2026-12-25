$ErrorActionPreference = 'Stop'
$backend = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $backend '.venv\Scripts\python.exe'

if (-not (Test-Path $python)) {
    throw "Backend virtualenv Python not found: $python"
}

Push-Location $backend
try {
    & $python (Join-Path $PSScriptRoot 'test_env.py') @args
    if ($LASTEXITCODE -ne 0) {
        throw "Isolated database tests failed (exit code $LASTEXITCODE)."
    }
}
finally {
    Pop-Location
}

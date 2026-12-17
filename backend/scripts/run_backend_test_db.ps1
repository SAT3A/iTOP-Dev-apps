param(
    [ValidateRange(1, 8)]
    [int]$CompilerEnrichBatchSize = 4
)
$ErrorActionPreference = 'Stop'

$backend = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $backend 'venv\Scripts\python.exe'
$helper = Join-Path $PSScriptRoot 'run_backend_test_db.py'

if (-not (Test-Path $python)) {
    throw "Backend virtualenv Python not found: $python"
}

$listener = Get-NetTCPConnection -State Listen -LocalPort 8000 -ErrorAction SilentlyContinue |
    Select-Object -First 1
if ($listener) {
    $owner = "PID $($listener.OwningProcess)"
    try {
        $process = Get-Process -Id $listener.OwningProcess -ErrorAction Stop
        $owner += " ($($process.ProcessName))"
    }
    catch {
        # PID alone is still enough to tell the owner what must be stopped.
    }
    throw "Port 8000 sudah dipakai oleh $owner. Hentikan backend/proses itu dari terminal pemiliknya, pastikan bukan pekerjaan penting, lalu jalankan ulang. Skrip ini tidak akan menghentikan proses tersebut."
}

Push-Location $backend
try {
    & docker compose -f ..\compose.yaml up -d --wait db
    if ($LASTEXITCODE -ne 0) {
        throw 'Tidak dapat menyalakan/menunggu service database Docker.'
    }

    & $python $helper --enrich-batch-size $CompilerEnrichBatchSize
    if ($LASTEXITCODE -ne 0) {
        throw "Backend test DB berhenti dengan exit code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}

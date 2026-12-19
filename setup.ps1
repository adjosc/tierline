# One-time setup on Windows. Run from the tierline folder:
#   powershell -ExecutionPolicy Bypass -File .\setup.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path .venv)) {
    Write-Host "Creating virtual environment..."
    py -3.13 -m venv .venv
    if ($LASTEXITCODE -ne 0) { python -m venv .venv }
}
& .\.venv\Scripts\python.exe -m pip install --upgrade pip -q
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt -q

if (-not (Test-Path .env)) { Copy-Item .env.example .env; Write-Host "Created .env (rules-only mode). Edit it to add a model." }

& .\.venv\Scripts\python.exe samples\make_samples.py
& .\.venv\Scripts\python.exe -m pytest -q
Write-Host "`nSetup done. Start the app with: .\start.ps1"

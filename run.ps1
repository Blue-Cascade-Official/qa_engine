$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".\.venv\Scripts\python.exe")) {
    Write-Host "Creating project virtual environment..."
    py -3 -m venv .venv
}

$Python = ".\.venv\Scripts\python.exe"

Write-Host "Installing/updating requirements..."
& $Python -m pip install --upgrade pip
& $Python -m pip install -r requirements.txt

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env. Add OPENAI_API_KEY before starting AI workflows."
}

Write-Host "Starting NEXUS QA at http://127.0.0.1:8000"
& $Python -m uvicorn app:app --host 127.0.0.1 --port 8000

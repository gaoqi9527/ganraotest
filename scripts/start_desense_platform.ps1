# Desense Platform launcher - single port http://127.0.0.1:8000
$ErrorActionPreference = "Continue"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$PlatformDir = Join-Path $RepoRoot "platform"
$BackendDir = Join-Path $PlatformDir "backend"
$FrontendDir = Join-Path $PlatformDir "frontend"
$DistDir = Join-Path $FrontendDir "dist"

if (-not (Test-Path $BackendDir)) {
    Write-Host "ERROR: backend not found" -ForegroundColor Red
    pause
    exit 1
}

Set-Location $BackendDir

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating Python venv..." -ForegroundColor Cyan
    python -m venv .venv
}

Write-Host "Installing backend dependencies..." -ForegroundColor Cyan
& ".\.venv\Scripts\pip.exe" install -r requirements.txt -q 2>$null

# Build frontend if dist missing or older than src
$needBuild = -not (Test-Path $DistDir)
if (-not $needBuild -and (Test-Path $FrontendDir\src)) {
    $srcNewer = (Get-ChildItem $FrontendDir\src -Recurse -File | Sort-Object LastWriteTime -Descending | Select-Object -First 1).LastWriteTime
    $distIndex = Join-Path $DistDir "index.html"
    if ((Test-Path $distIndex) -and $srcNewer -gt (Get-Item $distIndex).LastWriteTime) {
        $needBuild = $true
    }
}

if ($needBuild) {
    Write-Host "Building frontend (first run may take 1-2 min)..." -ForegroundColor Cyan
    Set-Location $FrontendDir
    if (-not (Test-Path "node_modules")) {
        npm install
    }
    npm run build
    if ($LASTEXITCODE -ne 0) {
        Write-Host "ERROR: frontend build failed" -ForegroundColor Red
        pause
        exit 1
    }
    Set-Location $BackendDir
}

$env:PYTHONPATH = $BackendDir

Write-Host ""
Write-Host "========================================" -ForegroundColor Green
Write-Host " Desense Platform" -ForegroundColor Green
Write-Host " URL: http://127.0.0.1:8000" -ForegroundColor Yellow
Write-Host " Phone: EMC Test Tool APK (ADB)" -ForegroundColor Gray
Write-Host " Press Ctrl+C to stop" -ForegroundColor Gray
Write-Host "========================================" -ForegroundColor Green
Write-Host ""

Start-Process "http://127.0.0.1:8000"
& ".\.venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000

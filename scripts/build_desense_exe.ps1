# Build Desense Platform desktop .exe (PyInstaller + embedded WebView)
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$PlatformDir = Join-Path $RepoRoot "platform"
$BackendDir = Join-Path $PlatformDir "backend"
$FrontendDir = Join-Path $PlatformDir "frontend"
$DesktopDir = Join-Path $PlatformDir "desktop"
$BuildVenvDir = Join-Path $DesktopDir ".venv-build"
$DistDir = Join-Path $DesktopDir "dist"
$FrontendDist = Join-Path $FrontendDir "dist"

if (-not (Test-Path $BackendDir)) {
    Write-Host "ERROR: backend not found" -ForegroundColor Red
    exit 1
}

Write-Host "Step 1/4: Build frontend..." -ForegroundColor Cyan
Set-Location $FrontendDir
if (-not (Test-Path "node_modules")) {
    npm install
}
npm run build
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: frontend build failed" -ForegroundColor Red
    exit 1
}

Write-Host "Step 2/4: Prepare build venv..." -ForegroundColor Cyan
if (-not (Test-Path "$BuildVenvDir\Scripts\python.exe")) {
    python -m venv $BuildVenvDir
}
$BuildPython = Join-Path $BuildVenvDir "Scripts\python.exe"
& $BuildPython -m pip install --upgrade pip
& $BuildPython -m pip install -r (Join-Path $BackendDir "requirements.txt")
& $BuildPython -m pip install -r (Join-Path $DesktopDir "requirements-desktop.txt")

Write-Host "Step 3/4: PyInstaller pack..." -ForegroundColor Cyan
Set-Location $DesktopDir
& $BuildPython -m PyInstaller desense_platform.spec --noconfirm --clean
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: PyInstaller failed" -ForegroundColor Red
    exit 1
}

Write-Host ""
Write-Host "========================================" -ForegroundColor Green
Write-Host " Desktop build complete" -ForegroundColor Green
Write-Host " Output: $DistDir\DesensePlatform.exe" -ForegroundColor Yellow
Write-Host " User data: %APPDATA%\DesensePlatform" -ForegroundColor Gray
Write-Host " Requires: ADB in PATH, WebView2 runtime" -ForegroundColor Gray
Write-Host "========================================" -ForegroundColor Green
Write-Host ""

Set-Location $RepoRoot

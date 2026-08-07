# Build Desense Platform desktop .exe (PyInstaller + headless launcher)
param(
    [ValidateSet("V2", "V3")]
    [string]$Edition = "V3"
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$PlatformDir = Join-Path $RepoRoot "platform"
$BackendDir = Join-Path $PlatformDir "backend"
$FrontendDir = Join-Path $PlatformDir "frontend"
$DesktopDir = Join-Path $PlatformDir "desktop"
$BuildVenvDir = Join-Path $DesktopDir ".venv-build"
$DistDir = Join-Path $DesktopDir "dist"
$FrontendDist = Join-Path $FrontendDir "dist"
$ExeName = "DS_Platform_$Edition"

if (-not (Test-Path $BackendDir)) {
    Write-Host "ERROR: backend not found" -ForegroundColor Red
    exit 1
}

$HideCmw500 = ($Edition -eq "V2")
Write-Host "Step 1/4: Build frontend (Edition=$Edition, hideCmw500=$HideCmw500)..." -ForegroundColor Cyan
Set-Location $FrontendDir
if (-not (Test-Path "node_modules")) {
    npm install
}
if ($HideCmw500) {
    $env:VITE_HIDE_CMW500 = "true"
} else {
    Remove-Item Env:VITE_HIDE_CMW500 -ErrorAction SilentlyContinue
}
npm run build
Remove-Item Env:VITE_HIDE_CMW500 -ErrorAction SilentlyContinue
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: frontend build failed" -ForegroundColor Red
    exit 1
}

Write-Host "Step 2/4: Patch spec exe name -> $ExeName..." -ForegroundColor Cyan
$SpecPath = Join-Path $DesktopDir "desense_platform.spec"
$SpecText = Get-Content $SpecPath -Raw -Encoding UTF8
$SpecText = [regex]::Replace($SpecText, 'name="DS_Platform_V\d+"', "name=`"$ExeName`"")
Set-Content -Path $SpecPath -Value $SpecText -Encoding UTF8

Write-Host "Step 3/4: Prepare build venv..." -ForegroundColor Cyan
if (-not (Test-Path "$BuildVenvDir\Scripts\python.exe")) {
    python -m venv $BuildVenvDir
}
$BuildPython = Join-Path $BuildVenvDir "Scripts\python.exe"
& $BuildPython -m pip install --upgrade pip
& $BuildPython -m pip install -r (Join-Path $BackendDir "requirements.txt")
& $BuildPython -m pip install -r (Join-Path $DesktopDir "requirements-desktop.txt")

Write-Host "Step 4/4: PyInstaller pack..." -ForegroundColor Cyan
Set-Location $DesktopDir
& $BuildPython -m PyInstaller desense_platform.spec --noconfirm --clean
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: PyInstaller failed" -ForegroundColor Red
    exit 1
}

Copy-Item (Join-Path $DesktopDir "DS_Platform_${Edition}.bat") $DistDir -Force
Copy-Item (Join-Path $DesktopDir "DS_Platform_${Edition}_headless.bat") $DistDir -Force

Write-Host ""
Write-Host "========================================" -ForegroundColor Green
Write-Host " Desktop build complete ($Edition)" -ForegroundColor Green
Write-Host " Output: $DistDir\$ExeName.exe" -ForegroundColor Yellow
Write-Host " Launcher: $DistDir\DS_Platform_${Edition}.bat" -ForegroundColor Yellow
Write-Host " Headless: $DistDir\DS_Platform_${Edition}_headless.bat" -ForegroundColor Yellow
Write-Host " Embedded WebView: $ExeName.exe --embedded" -ForegroundColor Gray
if ($HideCmw500) {
    Write-Host " CMW500 config: hidden (V2 release)" -ForegroundColor Gray
} else {
    Write-Host " CMW500 config: visible at /config-cmw500" -ForegroundColor Gray
}
Write-Host " Settings only: %APPDATA%\DesensePlatform\app_settings.json" -ForegroundColor Gray
Write-Host " Requires: ADB in PATH" -ForegroundColor Gray
Write-Host "========================================" -ForegroundColor Green
Write-Host ""

Set-Location $RepoRoot

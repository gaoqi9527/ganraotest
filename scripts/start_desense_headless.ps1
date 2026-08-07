# 长跑 / 无人值守：仅启动后端（无 WebView，内存占用更低）
# 用法：先在本机执行一次 frontend build；浏览器打开 http://127.0.0.1:8000/config
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RepoRoot "platform\backend"
$FrontendDist = Join-Path $RepoRoot "platform\frontend\dist"

if (-not (Test-Path (Join-Path $FrontendDist "index.html"))) {
    Write-Host "ERROR: 请先执行 npm run build（platform/frontend）" -ForegroundColor Red
    exit 1
}

$env:DESENSE_FRONTEND_DIST = $FrontendDist
$env:DESENSE_CONFIG_DIR = Join-Path $RepoRoot "platform\config"
$env:DESENSE_BANDLIST_DIR = Join-Path $RepoRoot "bandlist"

Set-Location $BackendDir
Write-Host "Headless Desense backend: http://127.0.0.1:8000/config" -ForegroundColor Green
Write-Host "关闭本窗口即停止服务。长跑推荐用此模式，避免 WebView 内存累积。" -ForegroundColor Gray
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

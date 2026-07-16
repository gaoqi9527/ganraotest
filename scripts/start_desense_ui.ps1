# 已迁移到 React 中控台，请使用:
#   .\scripts\start_desense_platform.ps1
Write-Host '请使用新版中控台: .\scripts\start_desense_platform.ps1' -ForegroundColor Yellow
Write-Host 'Opening start_desense_platform.ps1 ...' -ForegroundColor Cyan
& (Join-Path (Split-Path $PSScriptRoot -Parent) 'scripts\start_desense_platform.ps1')

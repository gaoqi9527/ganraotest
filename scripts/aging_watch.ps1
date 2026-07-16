# APK stability aging watchdog
# Usage: .\scripts\aging_watch.ps1 [-DeviceId 00360365F000034] [-IntervalMin 10]
param(
    [string]$DeviceId = "",
    [int]$IntervalMin = 10,
    [string]$Package = "com.emc.testtool",
    [string]$OutputDir = "aging_reports"
)

$ErrorActionPreference = "Continue"
$adb = "adb"
if ($DeviceId) { $adb = "adb -s $DeviceId" }

function Invoke-Adb([string]$cmd) {
    Invoke-Expression "$adb $cmd"
}

$timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$reportDir = Join-Path $OutputDir $timestamp
New-Item -ItemType Directory -Force -Path $reportDir | Out-Null

Write-Host "=== EMC APK Aging Watch ===" -ForegroundColor Cyan
Write-Host "Report dir: $reportDir"
Write-Host "Interval: ${IntervalMin} min"

if (-not (Test-Path (Join-Path $reportDir "started.marker"))) {
    Invoke-Adb "shell am start -n $Package/.MainActivity" | Out-Null
    Start-Sleep -Seconds 2
    Invoke-Adb "shell am broadcast -a com.emc.test.SCENARIO -n $Package/com.emc.automation.adb.AdbControlReceiver" | Out-Null
    New-Item -ItemType File -Path (Join-Path $reportDir "started.marker") -Force | Out-Null
    Write-Host "SCENARIO broadcast sent."
}

$checkCount = 0
$fatalCount = 0

while ($true) {
    $checkCount++
    $now = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Write-Host "[$now] check #$checkCount"

    $procPid = Invoke-Adb "shell pidof $Package"
    if (-not $procPid -or ($procPid -match "^\s*$")) {
        Write-Host "  [FAIL] process not running" -ForegroundColor Red
        Invoke-Adb "logcat -d -t 300" | Out-File (Join-Path $reportDir "crash_logcat_$checkCount.txt")
        break
    }
    Write-Host "  [OK] pid=$procPid"

    $logText = Invoke-Adb "logcat -d -s AndroidRuntime:E"
    $fatalPattern = "FATAL EXCEPTION|$Package"
    $fatals = $logText | Select-String -Pattern $fatalPattern
    if ($fatals) {
        $fatalCount++
        $fatals | Out-File (Join-Path $reportDir "fatal_$checkCount.txt")
        Write-Host "  [WARN] FATAL detected (total $fatalCount)" -ForegroundColor Yellow
    }

    $localLogDir = Join-Path $reportDir "logs_$checkCount"
    New-Item -ItemType Directory -Force -Path $localLogDir | Out-Null
    Invoke-Adb "pull /data/data/$Package/files/emc_logs/ `"$localLogDir\emc_logs`"" 2>$null | Out-Null
    if (-not (Get-ChildItem -Path $localLogDir -Filter "*.csv" -Recurse -ErrorAction SilentlyContinue)) {
        Invoke-Adb "exec-out run-as $Package cat files/emc_logs/emc_log_$(Get-Date -Format 'yyyy-MM-dd').csv" 2>$null |
            Out-File (Join-Path $localLogDir "emc_log_today.csv") -Encoding utf8
    }

    $stepErrors = 0
    $csvFiles = Get-ChildItem -Path $localLogDir -Filter "*.csv" -Recurse -ErrorAction SilentlyContinue
    foreach ($csv in $csvFiles) {
        $lines = Get-Content $csv -ErrorAction SilentlyContinue | Select-String ",ERROR,"
        $stepErrors += @($lines).Count
    }
    if ($stepErrors -gt 0) {
        Write-Host "  [WARN] CSV ERROR rows: $stepErrors" -ForegroundColor Yellow
    } else {
        Write-Host "  [OK] no CSV ERROR rows"
    }

    Add-Content -Path (Join-Path $reportDir "summary.csv") -Value "$now,$checkCount,$procPid,$fatalCount,$stepErrors"

    Start-Sleep -Seconds ($IntervalMin * 60)
}

Write-Host "Watch stopped. Reports: $reportDir" -ForegroundColor Cyan

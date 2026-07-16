# 新机安装 EMC Test Tool 后的一次性配置（灯带常亮）
# 用法：手机开 USB 调试，连接电脑，在本目录执行：
#   .\scripts\grant_glyph_permission.ps1
# 或指定设备：
#   .\scripts\grant_glyph_permission.ps1 -DeviceId <serial>

param(
    [string]$DeviceId = ""
)

$adb = "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe"
if (-not (Test-Path $adb)) {
    $adb = "adb"
}

$pkg = "com.emc.testtool"
$perm = "android.permission.WRITE_SECURE_SETTINGS"

$adbArgs = @()
if ($DeviceId) { $adbArgs += "-s", $DeviceId }

Write-Host "Granting $perm to $pkg ..."
& $adb @adbArgs shell pm grant $pkg $perm
if ($LASTEXITCODE -ne 0) {
    Write-Error "pm grant failed. Check USB debugging and package installed."
    exit 1
}

$check = & $adb @adbArgs shell dumpsys package $pkg | Select-String "WRITE_SECURE_SETTINGS"
Write-Host "Done. Verify in app: open EMC TEST TOOL -> tap 灯带常亮"
if ($check) { Write-Host $check }

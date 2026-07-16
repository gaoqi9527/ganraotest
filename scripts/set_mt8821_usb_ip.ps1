# 以管理员身份运行：给连接 MT8821C 的 USB 网卡设静态 IP
# 用法：右键 PowerShell -> 以管理员身份运行 -> 
#   cd C:\Users\james.wang\EMCTestTool\scripts
#   .\set_mt8821_usb_ip.ps1

$ErrorActionPreference = "Stop"

$if = Get-NetAdapter -InterfaceDescription "ASIX USB to Gigabit Ethernet Family Adapter" -ErrorAction SilentlyContinue
if (-not $if) {
    Write-Host "错误：未找到 ASIX USB 网卡，请确认 USB 网卡已插入且网线连着仪表" -ForegroundColor Red
    exit 1
}

Write-Host "网卡: $($if.Name)  Index=$($if.InterfaceIndex)  Status=$($if.Status)"

# 删除该网卡上所有 IPv4
Get-NetIPAddress -InterfaceIndex $if.InterfaceIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    ForEach-Object { Remove-NetIPAddress -InterfaceIndex $_.InterfaceIndex -IPAddress $_.IPAddress -Confirm:$false }

# 设置静态 IP（与仪表 192.168.20.4 同网段）
New-NetIPAddress -InterfaceIndex $if.InterfaceIndex -IPAddress 192.168.20.100 -PrefixLength 24 | Out-Null

Write-Host "已设置 IP: 192.168.20.100 / 255.255.255.0" -ForegroundColor Green
Get-NetIPAddress -InterfaceIndex $if.InterfaceIndex -AddressFamily IPv4 | Format-Table IPAddress, PrefixLength

Write-Host "`n正在 Ping 仪表 192.168.20.4 ..."
ping -n 3 192.168.20.4

Write-Host "`n若 Ping 通，再执行 probe："
Write-Host 'Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/instruments/mt8821_lte/probe" -ContentType "application/json" -Body ''{"command":"*IDN?","timeout_s":3}'''

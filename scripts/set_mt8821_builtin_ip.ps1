# 以管理员身份运行：板载网口连接 MT8821C 时设静态 IP
# 用法：
#   cd C:\Users\james.wang\EMCTestTool\scripts
#   .\set_mt8821_builtin_ip.ps1

$ErrorActionPreference = "Stop"

$if = Get-NetAdapter -InterfaceDescription "Intel(R) Ethernet Connection (18) I219-V" -ErrorAction SilentlyContinue
if (-not $if) {
    Write-Host "错误：未找到 Intel 板载网卡" -ForegroundColor Red
    exit 1
}
if ($if.Status -ne "Up") {
    Write-Host "警告：板载网口状态=$($if.Status)，请确认网线已插好" -ForegroundColor Yellow
}

Write-Host "网卡: $($if.Name)  Index=$($if.InterfaceIndex)  Status=$($if.Status)"

Get-NetIPAddress -InterfaceIndex $if.InterfaceIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    ForEach-Object { Remove-NetIPAddress -InterfaceIndex $_.InterfaceIndex -IPAddress $_.IPAddress -Confirm:$false }

New-NetIPAddress -InterfaceIndex $if.InterfaceIndex -IPAddress 192.168.20.1 -PrefixLength 24 | Out-Null

Write-Host "已设置 IP: 192.168.20.1 / 255.255.255.0" -ForegroundColor Green
Get-NetIPAddress -InterfaceIndex $if.InterfaceIndex -AddressFamily IPv4 | Format-Table IPAddress, PrefixLength

Write-Host "`n正在 Ping 仪表 192.168.20.4 ..."
ping -n 3 192.168.20.4

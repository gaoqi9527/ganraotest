@echo off
REM 长跑模式：无 WebView，内存占用更低。首次启动会打开浏览器配置测试，之后可关浏览器。
start "DS_Platform_V1" /D "%~dp0" "%~dp0DS_Platform_V1.exe" --headless --open-browser
echo 已在后台启动 DS_Platform_V1（headless）。请勿关闭标题为 DS_Platform_V1 的控制台窗口。

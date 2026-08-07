@echo off
REM 与 DS_Platform_V3.exe 双击效果相同；不使用 start，避免 Ctrl+C 只关闭启动脚本。
"%~dp0DS_Platform_V3.exe" --headless --open-browser

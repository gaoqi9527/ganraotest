@echo off
REM 直接运行，不用 start 创建额外窗口。
REM Ctrl+C / 关闭本窗口会作用于真正的 V2 进程。
"%~dp0DS_Platform_V2.exe" --headless --open-browser

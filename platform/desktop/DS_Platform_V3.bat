@echo off
REM 直接运行，不用 start 创建额外窗口。
REM Ctrl+C / 关闭本窗口会作用于真正的 V3 进程，并先尝试保存 Excel 快照。
"%~dp0DS_Platform_V3.exe" --headless --open-browser

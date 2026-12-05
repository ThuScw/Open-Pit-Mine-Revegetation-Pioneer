@echo off
setlocal
chcp 65001 >nul
"%~dp0矿绿先锋\runtime\python\python.exe" -B -X utf8 "%~dp0verify_files.py"
set result=%errorlevel%
pause
exit /b %result%

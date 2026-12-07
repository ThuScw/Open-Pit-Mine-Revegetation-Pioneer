@echo off
setlocal
chcp 65001 >nul
"%~dp0runtime\python\python.exe" -B -X utf8 "%~dp0verify_v21.py" %*
set "verify_exit=%errorlevel%"
if "%~1"=="" pause
exit /b %verify_exit%

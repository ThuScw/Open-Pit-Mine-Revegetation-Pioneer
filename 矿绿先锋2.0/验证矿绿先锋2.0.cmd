@echo off
setlocal
chcp 65001 >nul
"%~dp0runtime\python\python.exe" -X utf8 "%~dp0verify_v2.py" %*
set "verify_exit=%errorlevel%"
if "%~1"=="" pause
exit /b %verify_exit%

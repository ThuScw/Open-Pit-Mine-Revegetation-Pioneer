@echo off
setlocal
chcp 65001 >nul
"%~dp0runtime\python\python.exe" -X utf8 "%~dp0check_environment.py"
pause

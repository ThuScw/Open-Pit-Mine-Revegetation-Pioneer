@echo off
setlocal
chcp 65001 >nul
set "MINEGUARD_PYTHON=C:/Program Files/WindowsApps/OpenAI.CodexPrimaryRuntime.v26-1123-915-0_26.1123.915.0_x64__3k8sg7r9htsxt/dependencies/python/python.exe"
if exist "%MINEGUARD_PYTHON%" (
  "%MINEGUARD_PYTHON%" -X utf8 "%~dp0launcher.py" --stop %*
) else (
  python -X utf8 "%~dp0launcher.py" --stop %*
)
set "MINEGUARD_EXIT=%errorlevel%"
if not "%MINEGUARD_EXIT%"=="0" pause
exit /b %MINEGUARD_EXIT%

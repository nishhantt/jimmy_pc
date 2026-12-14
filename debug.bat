@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Jimmy is not set up yet. Run setup.ps1 first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m jimmy --debug
pause

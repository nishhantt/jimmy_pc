@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Jimmy is not set up yet. Run setup.ps1 first.
    pause
    exit /b 1
)
start "Jimmy" ".venv\Scripts\pythonw.exe" -m jimmy

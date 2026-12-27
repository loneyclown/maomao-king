@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\pythonw.exe" (
    echo Please run start.cmd once to prepare the Python environment.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" "tools\memory_calibration.py"

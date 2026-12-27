@echo off
setlocal
cd /d "%~dp0" || exit /b 1
".venv\Scripts\python.exe" tools\update_server.py
pause

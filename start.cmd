@echo off
setlocal
cd /d "%~dp0" || goto :failed

set "VENV_PYTHON=.venv\Scripts\python.exe"
if exist "%VENV_PYTHON%" goto :dependencies

echo Creating the Python environment...
where py.exe >nul 2>&1
if not errorlevel 1 (
    py -3.12 -m venv .venv
    if not errorlevel 1 goto :dependencies
)

where python.exe >nul 2>&1
if not errorlevel 1 (
    python -c "import sys; raise SystemExit(sys.version_info[:2] != (3, 12))" >nul 2>&1
    if not errorlevel 1 (
        python -m venv .venv
        if not errorlevel 1 goto :dependencies
    )
)

set "BUNDLED_PYTHON=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%BUNDLED_PYTHON%" (
    "%BUNDLED_PYTHON%" -m venv .venv
    if not errorlevel 1 goto :dependencies
)

echo Python 3.12 is required. Install it and run start.cmd again.
goto :failed

:dependencies
fc /b "requirements.txt" ".venv\requirements.installed.txt" >nul 2>&1
if not errorlevel 1 goto :launch

echo Installing project dependencies...
"%VENV_PYTHON%" -m pip install -r requirements.txt
if errorlevel 1 goto :failed
copy /y "requirements.txt" ".venv\requirements.installed.txt" >nul
if errorlevel 1 goto :failed

:launch
start "" ".venv\Scripts\pythonw.exe" app.py
if errorlevel 1 goto :failed
exit /b 0

:failed
echo.
echo Startup failed. See the messages above.
pause
exit /b 1

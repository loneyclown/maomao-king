@echo off
setlocal
cd /d "%~dp0" || exit /b 1
call build.cmd
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" tools\update_release.py publish --notes-file release-notes.txt
if errorlevel 1 (
    echo Publish failed.
    pause
    exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\publish_server.ps1"
if errorlevel 1 (
    echo Server upload failed. Check the server release status.
    pause
    exit /b 1
)
echo Release published to the update server.
pause

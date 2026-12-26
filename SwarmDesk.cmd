@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    powershell.exe -NoProfile -File "%~dp0Install.ps1"
    if errorlevel 1 goto fail
)
".venv\Scripts\python.exe" -m swarm %*
if not errorlevel 1 exit /b 0
:fail
pause
exit /b 1

@echo off
setlocal
cd /d "%~dp0"
if exist ".\scripts\Open-Nexus.ps1" (
  pwsh.exe -NoProfile -File ".\scripts\Open-Nexus.ps1" -NoBrowser
  if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" scripts\verify_review.py --present
if not errorlevel 1 exit /b 0
:failed
echo Could not open the isolated review. Check the local services and active models.
pause
exit /b 1

@echo off
setlocal
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONUTF8=1"
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONNOUSERSITE=1"
if exist "runtime\pythonw.exe" (
 start "" "runtime\pythonw.exe" "app\desktop.pyw"
 exit /b
)
if exist ".venv\Scripts\pythonw.exe" (
 start "" ".venv\Scripts\pythonw.exe" "app\desktop.pyw"
 exit /b
)
echo Install dependencies using README.md or extract the complete Windows package.
pause

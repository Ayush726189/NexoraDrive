@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
 echo Run setup.bat first.
 pause
 exit /b 1
)
choice /C YN /M "Reset the first administrator password"
if errorlevel 2 exit /b 0
".venv\Scripts\python.exe" app.py reset-admin
pause

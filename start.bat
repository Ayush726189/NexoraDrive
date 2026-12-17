@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto setup
".venv\Scripts\python.exe" -c "import flask,PIL" >nul 2>&1
if not errorlevel 1 goto run
:setup
call setup.bat
if errorlevel 1 exit /b 1
:run
".venv\Scripts\python.exe" run.py --open
if errorlevel 1 pause

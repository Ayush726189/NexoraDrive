@echo off
setlocal
cd /d "%~dp0"
echo Preparing Nexora Drive ...
if exist ".venv\Scripts\python.exe" goto install
py -3 -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if errorlevel 1 goto python
py -3 -m venv .venv
if errorlevel 1 goto error
goto install
:python
python -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if errorlevel 1 goto missing
python -m venv .venv
if errorlevel 1 goto error
:install
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto error
echo Setup complete. Use start.bat to launch the website.
exit /b 0
:missing
echo Install Python 3.12 or newer from python.org with Add Python to PATH.
pause
exit /b 1
:error
echo Setup failed. Check the messages above and your internet connection.
pause
exit /b 1

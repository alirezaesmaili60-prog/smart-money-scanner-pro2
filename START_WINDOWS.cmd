@echo off
setlocal
title TSE Smart Money Launcher
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto check_environment
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)" >nul 2>nul
if errorlevel 1 goto try_python
py -3 -m venv .venv
if errorlevel 1 goto failed
goto check_environment
:try_python
python -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)" >nul 2>nul
if errorlevel 1 goto missing_python
python -m venv .venv
if errorlevel 1 goto failed
:check_environment
".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)"
if errorlevel 1 goto missing_python
".venv\Scripts\python.exe" -c "import httpx, sqlalchemy, streamlit, filelock, tzdata" >nul 2>nul
if not errorlevel 1 goto check_tk
echo Installing project dependencies. Internet access is needed for this step.
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --no-input -r requirements.txt
if errorlevel 1 goto failed
:check_tk
".venv\Scripts\python.exe" -c "import tkinter" >nul 2>nul
if errorlevel 1 goto missing_tk
echo Opening launcher. Use its Stop or Close buttons to finish.
".venv\Scripts\python.exe" launcher.py
if errorlevel 1 goto failed
exit /b 0
:missing_python
echo Python 3.11 or newer is required. Install it from python.org with the Python launcher enabled.
echo Existing environment files have been preserved.
pause
exit /b 1
:missing_tk
echo This Python installation needs Tcl/Tk. Enable Tcl/Tk and IDLE in the Python installer.
pause
exit /b 1
:failed
echo Startup failed. Read the message above. No system security settings were changed.
pause
exit /b 1

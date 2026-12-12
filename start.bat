@echo off
setlocal
cd /d "%~dp0"
title Photo Sorter

python --version >nul 2>nul
if errorlevel 1 (
  echo Python is not installed. Trying to install it automatically...
  winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
  echo.
  echo If that worked, CLOSE this window and double-click start.bat again.
  echo If not, install Python from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  pause
  exit /b 1
)

if exist .git (
  git --version >nul 2>nul && (
    echo Checking for updates...
    git pull --ff-only -q
  )
)

if not exist venv\Scripts\python.exe (
  echo First run: setting up. This takes a few minutes...
  python -m venv venv || (echo Could not create the Python environment. & pause & exit /b 1)
)
venv\Scripts\python -m pip install -q -r requirements.txt || (echo Setup failed. Check your internet connection. & pause & exit /b 1)

if defined PS_PREPARE_ONLY exit /b 0

echo.
echo Photo Sorter is running. Keep this window open; close it to stop.
venv\Scripts\python app.py
pause

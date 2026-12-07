@echo off
rem Puts a "Photo Sorter" shortcut on your Desktop (double-click it to start the app).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0create-shortcut.ps1"
pause

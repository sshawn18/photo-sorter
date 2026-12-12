@echo off
rem One-time setup: Photo Sorter starts with Windows and the CMS can start it. Double-click once.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup-windows.ps1" %*
pause

@echo off
rem Photo Sorter - one-click installer for Windows. Double-click it. Safe to run again.
setlocal
title Photo Sorter installer
set "PS_ORIGIN=__CMS_ORIGIN__"
set "DIR=%USERPROFILE%\PhotoSorter"
if exist "%~dp0start.bat" set "DIR=%~dp0"
set "REPO=https://github.com/sshawn18/photo-sorter"

if exist "%DIR%\start.bat" goto prepare

echo Installing Photo Sorter into %DIR%
echo.
set "PATH=%PATH%;C:\Program Files\Git\cmd"
where git >nul 2>nul
if not errorlevel 1 goto clone
echo Git is not installed. Trying to install it (this can take a minute)...
winget install -e --id Git.Git --accept-package-agreements --accept-source-agreements >nul 2>nul
where git >nul 2>nul
if errorlevel 1 goto zip

:clone
git clone -q "%REPO%.git" "%DIR%"
if exist "%DIR%\start.bat" goto prepare

:zip
echo Downloading a ZIP instead (no automatic updates)...
powershell -NoProfile -Command "$ErrorActionPreference=Stop; $z=Join-Path $env:TEMP ps.zip; $x=Join-Path $env:TEMP ps_x; Invoke-WebRequest %REPO%/archive/refs/heads/main.zip -OutFile $z; Expand-Archive $z -DestinationPath $x -Force; Move-Item (Join-Path $x photo-sorter-main) %DIR%; Remove-Item $z,$x -Recurse -Force"
if not exist "%DIR%\start.bat" goto failed

:prepare
if defined PS_NO_LAUNCH goto done
echo.
echo Getting Photo Sorter ready. The first time this takes a few minutes...
set "PS_PREPARE_ONLY=1"
call "%DIR%\start.bat"
set "PS_PREPARE_ONLY="
if not exist "%DIR%\venv\Scripts\pythonw.exe" goto notready
powershell -NoProfile -ExecutionPolicy Bypass -File "%DIR%\setup-windows.ps1" -Origin "%PS_ORIGIN%"
echo.
echo All done. Go back to the CMS page and press Reload.
pause
goto done

:notready
echo.
echo Setup is not finished (Python may have just been installed). Close this window and run this file again.
pause
exit /b 1

:failed
echo.
echo Could not download Photo Sorter. Check the internet connection and run this file again.
pause
exit /b 1

:done

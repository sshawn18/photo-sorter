@echo off
rem Photo Sorter - one-click installer for Windows. Double-click it. Safe to run again (it just starts the app).
setlocal
title Photo Sorter installer
set "DIR=%USERPROFILE%\PhotoSorter"
set "REPO=https://github.com/sshawn18/photo-sorter"

if exist "%DIR%\start.bat" goto launch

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
if exist "%DIR%\start.bat" goto shortcut

:zip
echo Downloading a ZIP instead (no automatic updates)...
powershell -NoProfile -Command "$ErrorActionPreference=Stop; $z=Join-Path $env:TEMP ps.zip; $x=Join-Path $env:TEMP ps_x; Invoke-WebRequest %REPO%/archive/refs/heads/main.zip -OutFile $z; Expand-Archive $z -DestinationPath $x -Force; Move-Item (Join-Path $x photo-sorter-main) %DIR%; Remove-Item $z,$x -Recurse -Force"
if not exist "%DIR%\start.bat" goto failed

:shortcut
if defined PS_NO_LAUNCH goto done
powershell -NoProfile -ExecutionPolicy Bypass -File "%DIR%\create-shortcut.ps1"

:launch
if defined PS_NO_LAUNCH goto done
echo.
echo Starting Photo Sorter. The first start installs a few things and takes a few minutes.
call "%DIR%\start.bat"
goto done

:failed
echo.
echo Could not download Photo Sorter. Check the internet connection and run this file again.
pause
exit /b 1

:done

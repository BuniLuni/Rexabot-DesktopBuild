@echo off
setlocal
title Building Rexa
cd /d "%~dp0"

echo ==================================================
echo  Rexa build  -  folder: %CD%
echo ==================================================
echo.

REM ---- 1. find Python (the "py" launcher first; "python" can be the Microsoft Store stub) ----
set "PY="
py -3 --version >nul 2>&1 && set "PY=py -3"
if not defined PY (
  python --version >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo [X] Python was not found. Install it from python.org and tick "Add python.exe to PATH", then run this again.
  goto :fail
)
echo Using: %PY%
%PY% --version
echo.

REM ---- 1b. read the version from config.py so the release tag below is always right ----
set "APPVER=?"
for /f "delims=" %%V in ('%PY% -c "from config import VERSION; print(VERSION)" 2^>nul') do set "APPVER=%%V"
echo Building Rexa v%APPVER%  (GitHub release tag must be v%APPVER%)
echo.

REM ---- 2. make sure nothing is holding the old build open ----
taskkill /f /im Rexa.exe >nul 2>&1

REM ---- 3. packages ----
echo Installing packages (first time takes a few minutes)...
%PY% -m pip install -r requirements.txt pyinstaller
if errorlevel 1 (
  echo.
  echo [X] pip could not install the packages. Read the error above.
  goto :fail
)
echo.

REM ---- 4. clean old output so nothing stale gets reused ----
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist Rexa.spec del /q Rexa.spec

REM ---- 5. build ----
if not exist assets mkdir assets
set "ICON="
if exist "assets\rexa.ico" set "ICON=--icon assets\rexa.ico"
if not exist "assets\default_avatar.png" echo [!] assets\default_avatar.png is missing: she will use the purple R until you add it.
echo Building v%APPVER% (this takes a few minutes, wait for "Done")...
%PY% -m PyInstaller --noconsole --noconfirm --clean --name Rexa --paths "%CD%" ^
  --collect-all pywinauto --collect-all comtypes --collect-all _sounddevice_data ^
  --hidden-import tools --hidden-import tools_plus --hidden-import tools_extra --hidden-import agent ^
  --hidden-import avatar --hidden-import personalities --hidden-import settings --hidden-import settings_window ^
  --hidden-import speech --hidden-import widgets --hidden-import chatter --hidden-import quickchat --hidden-import theme --hidden-import home ^
  --hidden-import hotkeys --hidden-import mic --hidden-import sounddevice ^
  --hidden-import win32timezone --hidden-import win32gui --hidden-import win32con ^
  --hidden-import win32api --hidden-import win32clipboard --hidden-import win32process ^
  --hidden-import win32com --hidden-import win32com.shell --hidden-import pythoncom ^
  --hidden-import keyring.backends.Windows ^
  --hidden-import edge_tts ^
  --hidden-import config --hidden-import updater --hidden-import rexanet --hidden-import desktopfx ^
  --hidden-import personality_editor --hidden-import httpx --hidden-import peeravatar --hidden-import netcenter ^
  --add-data "assets;assets" %ICON% ^
  rexa.pyw
if errorlevel 1 (
  echo.
  echo [X] PyInstaller failed. Read the error above.
  goto :fail
)

if not exist "dist\Rexa\Rexa.exe" (
  echo.
  echo [X] The build finished but dist\Rexa\Rexa.exe is not there. Read the messages above.
  goto :fail
)

REM ---- 6. zip for GitHub releases (this is what her auto-updater downloads) ----
powershell -NoProfile -Command "Compress-Archive -Path 'dist\Rexa' -DestinationPath 'dist\Rexa-windows.zip' -Force"

echo.
echo ==================================================
echo  Done - Rexa v%APPVER%.  Run:  %CD%\dist\Rexa\Rexa.exe
echo  To ship an update: attach  %CD%\dist\Rexa-windows.zip  to a new GitHub release
echo  whose tag is v%APPVER% (it must be higher than what people already have).
echo ==================================================
explorer "dist"
pause
exit /b 0

:fail
echo.
echo Build did not finish. Copy the red/error text above if you need help.
pause
exit /b 1

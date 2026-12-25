@echo off
rem Starts the SM64 tracker, then Super Mario 64 connected to the multiworld.
rem If the GameCube adapter (WUP-028) is plugged in, Delfinovin is started for the
rem session so the game sees the GameCube pad, and a GameCube button layout is used.
setlocal
call "%~dp0..\connection.cmd"
rem room moved to another port? ask for it and save it before anything starts
call "%~dp0room-check.cmd"
if errorlevel 2 exit /b 1
set "BUILDS=%HUB%\SM64\builds\sm64ap\build"
set "EXE="
if exist "%BUILDS%\us_pc\sm64.us.f3dex2e.exe" set "EXE=%BUILDS%\us_pc\sm64.us.f3dex2e.exe"
if not defined EXE if exist "%BUILDS%\jp_pc\sm64.jp.f3dex2e.exe" set "EXE=%BUILDS%\jp_pc\sm64.jp.f3dex2e.exe"
if not defined EXE (
  echo Super Mario 64 has not been compiled yet.
  echo.
  echo Put your Super Mario 64 ^(USA^) ROM in the SM64\rom folder of the hub
  echo and run the "SM64 - Build game" shortcut first.
  echo.
  pause
  exit /b 1
)
call "%~dp0sm64-tracker.cmd"

rem --- GameCube adapter: bridge it to a virtual Xbox pad with Delfinovin ---------
set "DELFI=%HUB%\SM64\Delfinovin\DelfinovinUI.exe"
set "CFG="
set "STARTED_DELFI="
powershell -NoProfile -Command "if(Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | Where-Object { $_.InstanceId -like 'USB\VID_057E&PID_0337*' }){exit 0}else{exit 1}"
if errorlevel 1 goto launch
if not exist "%DELFI%" goto launch
set "CFG=--configfile sm64config_gc.txt"
tasklist /FI "IMAGENAME eq DelfinovinUI.exe" 2>nul | find /I "DelfinovinUI.exe" >nul
if not errorlevel 1 goto launch
start "" /D "%HUB%\SM64\Delfinovin" "%DELFI%"
set "STARTED_DELFI=1"
timeout /t 5 /nobreak >nul

:launch
rem the game needs the runtime libraries from the build toolchain on PATH
set "PATH=%HUB%\SM64\msys64\mingw64\bin;%PATH%"
set "PW="
if not "%AP_PASSWORD%"=="" set PW=--sm64ap_passwd "%AP_PASSWORD%"
for %%I in ("%EXE%") do set "EXEDIR=%%~dpI"
set "EXEDIR=%EXEDIR:~0,-1%"
timeout /t 2 /nobreak >nul
if defined STARTED_DELFI goto launch_wait
start "" /D "%EXEDIR%" "%EXE%" --sm64ap_name "%SLOT_SM64%" --sm64ap_ip %AP_HOST% %PW% %CFG%
exit /b 0

:launch_wait
rem Delfinovin was started by this script, so close it again when the game exits
start "" /wait /D "%EXEDIR%" "%EXE%" --sm64ap_name "%SLOT_SM64%" --sm64ap_ip %AP_HOST% %PW% %CFG%
taskkill /IM DelfinovinUI.exe /F >nul 2>&1
exit /b 0

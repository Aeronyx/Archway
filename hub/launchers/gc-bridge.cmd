@echo off
rem Called by the play scripts (no setlocal here on purpose: the variables below are
rem handed back to the caller).
rem If the GameCube adapter (WUP-028) is plugged in and Delfinovin is not already
rem running, this starts Delfinovin so games see the GameCube pad as an Xbox pad.
rem   GC_PRESENT=1  the adapter is plugged in
rem   GC_STARTED=1  this call started Delfinovin, so the caller closes it afterwards
set "GC_PRESENT="
set "GC_STARTED="
if not exist "%HUB%\SM64\Delfinovin\DelfinovinUI.exe" exit /b 0
powershell -NoProfile -Command "if(Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | Where-Object { $_.InstanceId -like 'USB\VID_057E&PID_0337*' }){exit 0}else{exit 1}"
if errorlevel 1 exit /b 0
set "GC_PRESENT=1"
tasklist /FI "IMAGENAME eq DelfinovinUI.exe" 2>nul | find /I "DelfinovinUI.exe" >nul
if not errorlevel 1 exit /b 0
start "" /D "%HUB%\SM64\Delfinovin" "%HUB%\SM64\Delfinovin\DelfinovinUI.exe"
set "GC_STARTED=1"
ping -n 6 127.0.0.1 >nul
exit /b 0

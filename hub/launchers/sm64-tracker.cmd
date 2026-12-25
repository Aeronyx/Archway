@echo off
rem Opens the Super Mario 64 PopTracker instance and connects it to the multiworld.
setlocal
call "%~dp0..\connection.cmd"
set "PT=%HUB%\Trackers\PopTracker-SM64"
tasklist /FI "WINDOWTITLE eq PopTracker - Super Mario 64*" 2>nul | find /I "poptracker.exe" >nul && exit /b 0
rem room moved to another port? ask for it and save it before anything starts
call "%~dp0room-check.cmd"
if errorlevel 2 exit /b 1
set "PW="
if not "%AP_PASSWORD%"=="" set PW=--ap-password "%AP_PASSWORD%"
start "" /D "%PT%" "%PT%\poptracker.exe" --load-pack pharware-sm64-pack --pack-variant standard --ap-host %AP_HOST% --ap-slot "%SLOT_SM64%" %PW%

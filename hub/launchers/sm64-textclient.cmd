@echo off
rem Optional: Archipelago Text Client on the SM64 slot, for !hint and chat
rem (the SM64 game itself has no text input).
setlocal
call "%~dp0..\connection.cmd"
rem room moved to another port? ask for it and save it before anything starts
call "%~dp0room-check.cmd"
if errorlevel 2 exit /b 1
set "PW="
if not "%AP_PASSWORD%"=="" set PW=--password "%AP_PASSWORD%"
start "" /D "%AP_DIR%" "%AP_DIR%\ArchipelagoTextClient.exe" --connect %AP_HOST% --name "%SLOT_SM64%" %PW%

@echo off
rem Called by every launcher right after connection.cmd (no setlocal here on purpose:
rem the possibly updated AP_HOST is handed back to the caller).
rem
rem Checks that the multiworld room answers at the saved address and is still the
rem same multiworld. If not, a small window asks for today's port and saves it in
rem connection.cmd, so all three games, both trackers and the clients follow.
rem   exit code 0 = carry on launching      exit code 2 = cancelled in the window
rem
rem "-ExecutionPolicy Bypass" applies to this one PowerShell process only, so that it
rem may run room-check.ps1 from this folder. No Windows setting is changed.
if defined AP_ROOM_CHECKED exit /b 0
if not defined AP_DIR set "AP_DIR=C:\ProgramData\Archipelago"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0room-check.ps1" -ApDir "%AP_DIR%" %*
if errorlevel 2 exit /b 2
call "%~dp0..\connection.cmd"
set "AP_ROOM_CHECKED=1"
exit /b 0

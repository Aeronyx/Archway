@echo off
rem "Change room port" shortcut: shows the room window even when the saved address
rem still works, so the port (or the whole address) can be changed at any time.
setlocal
call "%~dp0..\connection.cmd"
if not defined AP_DIR set "AP_DIR=C:\ProgramData\Archipelago"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0room-check.ps1" -ApDir "%AP_DIR%" -Ask
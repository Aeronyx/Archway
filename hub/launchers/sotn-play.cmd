@echo off
rem Starts the SOTN tracker, then opens the seed patch with Archipelago.
rem Archipelago patches the game on first run (later runs reuse the patched
rem files), then starts BizHawk with the connector script plus the BizHawk
rem Client, which connects to the server address stored in the patch file
rem (room-check keeps that address the same as AP_HOST in connection.cmd).
rem If the GameCube adapter is plugged in, Delfinovin runs for the session.
setlocal
call "%~dp0..\connection.cmd"
rem room moved to another port? ask for it and save it before anything starts
call "%~dp0room-check.cmd"
if errorlevel 2 exit /b 1
set "SOTN=%HUB%\SOTN"
set "HUB_FS=%HUB:\=/%"
rem the seed's patch file: the first *.apsotn found in the SOTN folder
set "PATCHNAME="
for %%F in ("%SOTN%\*.apsotn") do if not defined PATCHNAME set "PATCHNAME=%%~nF"
if not defined PATCHNAME goto no_patch
set "BASE=%SOTN%\base"

if exist "%SOTN%\%PATCHNAME%.cue" goto launch
if exist "%BASE%\Castlevania - Symphony of the Night (USA) (Track 1).bin" if exist "%BASE%\Castlevania - Symphony of the Night (USA) (Track 2).bin" goto launch
echo The original game files were not found in %BASE%
echo.
echo Expected there, with exactly these names:
echo   Castlevania - Symphony of the Night (USA) (Track 1).bin
echo   Castlevania - Symphony of the Night (USA) (Track 2).bin
echo.
echo Press a key to continue anyway - Archipelago will then ask you to
echo locate Track 1 and Track 2 by hand - or close this window to stop.
pause >nul

:launch
dir /b "%HUB%\BizHawk\Firmware\*" 2>nul | findstr . >nul
if errorlevel 1 (
  echo NOTE: no PlayStation BIOS found in the BizHawk\Firmware folder of the hub
  echo BizHawk needs one ^(SCPH-5501 for USA games^) or the game will not boot.
  echo.
  pause
)
call "%~dp0gc-bridge.cmd"
call "%~dp0sotn-tracker.cmd"
rem Forward slashes are deliberate: the SOTN patcher locates its output folder by
rem looking for "/" in this path.
if defined GC_STARTED goto launch_wait
start "" /D "%SOTN%" "%AP_DIR%\ArchipelagoLauncher.exe" "%HUB_FS%/SOTN/%PATCHNAME%.apsotn"
exit /b 0

:launch_wait
rem Delfinovin was started by this script: keep this window (minimised) until both the
rem Archipelago client and BizHawk are closed, then close Delfinovin again.
start "" /wait /D "%SOTN%" "%AP_DIR%\ArchipelagoLauncher.exe" "%HUB_FS%/SOTN/%PATCHNAME%.apsotn"
:wait_loop
ping -n 6 127.0.0.1 >nul
tasklist /FI "IMAGENAME eq EmuHawk.exe" 2>nul | find /I "EmuHawk.exe" >nul && goto wait_loop
tasklist /FI "IMAGENAME eq ArchipelagoLauncher.exe" 2>nul | find /I "ArchipelagoLauncher.exe" >nul && goto wait_loop
taskkill /IM DelfinovinUI.exe /F >nul 2>&1
exit /b 0

:no_patch
echo No .apsotn patch file found.
echo Put the patch file for your slot into %SOTN%
echo.
pause
exit /b 1

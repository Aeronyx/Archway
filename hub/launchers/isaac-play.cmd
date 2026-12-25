@echo off
rem Starts The Binding of Isaac through Steam plus the Isaac Client
rem (which contains the Map Tracker and Universal Tracker tabs).
rem Isaac is played on the keyboard: this script deliberately does NOT start Delfinovin.
rem Through Delfinovin the GameCube A button arrives as Xbox B, which is "back" in
rem Isaac's menus - and "back" on the title screen quits the game.
setlocal
call "%~dp0..\connection.cmd"
rem room moved to another port? ask for it and save it before anything starts
call "%~dp0room-check.cmd"
if errorlevel 2 exit /b 1
set "GAME=%ISAAC_DIR%"
if not exist "%GAME%\mods\" (
  echo The Isaac install has no "mods" folder yet.
  echo That means Afterbirth+ / Repentance are not installed, or the game has
  echo not been started since they were. The Archipelago mod needs both DLCs.
  echo See README.txt in the hub folder, section "Isaac".
  echo.
  pause
)
rem Pre-fill the client's address bar with this room and slot, so it is just "Connect".
set "ADDR_PW=None"
if not "%AP_PASSWORD%"=="" set "ADDR_PW=%AP_PASSWORD%"
powershell -NoProfile -Command "$f='%AP_DIR%\_persistent_storage.yaml'; $a='%SLOT_ISAAC%:%ADDR_PW%@%AP_HOST%'; if(Test-Path $f){ $t=[IO.File]::ReadAllText($f); $n=[regex]::Replace($t,'(?m)^(  last_server_address: )[^\r\n]*','${1}'+$a); if($n -ne $t){ [IO.File]::WriteAllText($f,$n) } }"
start "" "steam://rungameid/250900"
start "" /D "%AP_DIR%" "%AP_DIR%\ArchipelagoLauncher.exe" "Isaac Client"
exit /b 0

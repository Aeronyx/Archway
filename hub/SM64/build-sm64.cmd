@echo off
rem Builds Super Mario 64 (Archipelago) with the MSYS2 toolchain in this folder.
rem Either put your SM64 (USA) ROM in the "rom" folder next to this file and
rem double-click this, or drag the ROM file onto this file.
setlocal
title Build Super Mario 64 (Archipelago)
set "MSYSTEM=MINGW64"
set "CHERE_INVOKING=yes"
"%~dp0msys64\usr\bin\bash.exe" -l "%~dp0scripts\build-sm64.sh" "%~1"
echo.
pause
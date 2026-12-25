@echo off
rem ======================================================================
rem  Multiworld connection settings - read by every launcher in the
rem  "launchers" folder next to this file. Fill in the lines marked EDIT.
rem
rem  AP_HOST is the room's address. After the first fill-in there is normally
rem  no need to edit it by hand: every launcher checks the room first. If it
rem  cannot be reached, or the port now belongs to another multiworld, the
rem  launcher looks up the current port on the room's page (AP_ROOM_URL),
rem  waking the room if it is asleep, and saves it here. Only if that fails
rem  does it ask for the port. "change-room.cmd" opens that window on demand.
rem
rem  AP_ROOM_URL is the room's page on the Archipelago site, for example
rem  https://archipelago.gg/room/AbCdEfGhIjKlMnOpQrStUv . Leave it empty to
rem  switch the automatic lookup off.
rem
rem  AP_SEED identifies the multiworld, so that a port which has been handed
rem  to somebody else's room is noticed. Leave it empty: it is filled in from
rem  the first room that answers. Empty it again when joining a new multiworld.
rem ======================================================================
rem  HUB = the folder this file is in. AP_DIR = where Archipelago is installed.
set "HUB=%~dp0"
set "HUB=%HUB:~0,-1%"
set "AP_DIR=C:\ProgramData\Archipelago"
rem  EDIT: where Steam installed The Binding of Isaac
set "ISAAC_DIR=C:\Program Files (x86)\Steam\steamapps\common\The Binding of Isaac Rebirth"

rem  EDIT: room address, room page, room password (empty = none)
set "AP_HOST=archipelago.gg:38281"
set "AP_SEED="
set "AP_ROOM_URL="
set "AP_PASSWORD="
rem  EDIT: your slot names, exactly as in your YAML files
set "SLOT_SM64=YourSM64Slot"
set "SLOT_ISAAC=YourIsaacSlot"
set "SLOT_SOTN=YourSOTNSlot"
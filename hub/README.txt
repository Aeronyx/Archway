ARCHIPELAGO MULTIWORLD - ONE-CLICK HUB
======================================

This folder ("the hub") holds everything for one multiworld: settings, launch scripts,
trackers and the games that need files of their own. Paths below are relative to it.

Settings:  connection.cmd   room address, room page, password, your slot names.
                            Fill it in once; the launchers keep the port current.
Start:     launchers\*.cmd  (make shortcuts to them and set the shortcuts to run minimised)


IF THE ROOM'S PORT CHANGES
--------------------------
  Rooms on archipelago.gg move to a different port now and then, and fall asleep when
  nobody has played for two hours. Every launcher checks the room before it starts
  anything. If the room does not answer, or the old port now belongs to somebody else's
  multiworld, the launcher sorts it out by itself:
    1. it asks the Archipelago site for the room's current port (the room page is saved
       as AP_ROOM_URL in connection.cmd);
    2. if the room is asleep it opens the room page - that is what wakes a room - and
       waits up to a minute for it to come up (a small "Archipelago room" note shows
       while it waits);
    3. the new port is tested, saved, and used by every game, tracker and client from
       then on - including the launch that noticed.
  Nothing needs typing. Only if that fails (site down, room will not start, no room page
  saved) does a window ask for today's port:
    type the digits (e.g. 38281) > "Test and save"
    "Use without testing"   saves what is typed without checking it
    "Cancel"                starts nothing and changes nothing
  The box also takes a full address, or the link to the room's page (which is then saved).
  launchers\change-room.cmd opens that window at any time.
  Programs that are already open keep the old address until restarted; in an Archipelago
  client window you can also type the new address in the bar at the top > Connect.
  The check only reads the server's public greeting; it never logs in as one of the
  slots. History of changes: _logs\room-address.log
  The SOTN patch file stores the address too and is kept in step automatically; its
  untouched original is copied to _backups (...apsotn.original) before the first change.


SUPER MARIO 64
--------------
  launchers\sm64-play.cmd        tracker + game, connects as your SM64 slot
  launchers\sm64-tracker.cmd     PopTracker only
  launchers\sm64-textclient.cmd  optional Archipelago Text Client, for !hint and chat
  SM64\build-sm64.cmd            compiles the game from your own ROM (see docs\GAMES.md
                                 for what has to be in SM64\ first)

  Settings file: %APPDATA%\sm64ex\sm64config.txt (fullscreen, camera, key binds).
  In game: Start > R opens the options menu (controls, camera, display).
  Progress (stars, keys, caps, moves) is kept on the Archipelago server, not in the
  local save file, so a "new" file on the title screen is normal.

  GameCube controller: the official adapter on the Zadig/WinUSB driver (the one Dolphin
  and Slippi need) cannot be read by games directly. When it is plugged in, sm64-play
  starts Delfinovin (SM64\Delfinovin) for the session and closes it when the game exits,
  and uses its own settings file %APPDATA%\sm64ex\sm64config_gc.txt.
  Without the adapter the normal sm64config.txt is used.


SYMPHONY OF THE NIGHT
---------------------
  launchers\sotn-play.cmd        tracker + Archipelago (opens BizHawk + BizHawk Client)
  launchers\sotn-tracker.cmd     PopTracker only

  Put your slot's .apsotn patch file in SOTN\ and your own disc image in SOTN\base\ :
    Castlevania - Symphony of the Night (USA) (Track 1).bin
    Castlevania - Symphony of the Night (USA) (Track 2).bin
  Use the launcher rather than double-clicking the .apsotn file.
  The client may say "No handler was found" once while the PlayStation logo is showing.
  A few seconds later it must say "Running handler for Symphony of the Night" - if it
  never does, the game has not been recognised and nothing will be sent or received.
  Save at the in-game save rooms. Do not load savestates in a multiworld game.
  BizHawk needs a PlayStation BIOS in BizHawk\Firmware (see docs\GAMES.md).


THE BINDING OF ISAAC: REPENTANCE
--------------------------------
  Needs the Afterbirth+ and Repentance DLCs and a save file with the endgame routes
  unlocked. Then, in order:
    1. Subscribe to the Workshop mod "The Archipelago of Isaac", start the game once,
       check the mod is enabled under Mods.
    2. launchers\isaac-play.cmd   game + Isaac Client, address bar already filled in.
    3. Pick your save file and start a run with any character.
    4. Press Connect in the Isaac Client. When it prints
       "Enter save file you're playing on (1-3):", type the number of your save file.
       It only asks once; /savefile N changes it later.
    5. Play once the status indicator in the top-left of the game turns green.
  Tracking is built into the Isaac Client ("Map Tracker" and "Tracker" tabs).
  Controls: keyboard (or an Xbox pad). isaac-play does not start Delfinovin: through it
  the GameCube A button arrives as Xbox B, which is "back" in Isaac's menus, and "back"
  on the title screen quits the game. Esc on the title screen quits it too.


ONE CONTROLLER AT A TIME
------------------------
  The SM64 and SOTN launchers start Delfinovin when the GameCube adapter is plugged in
  and close it when the game exits (Isaac's does not). SM64 and BizHawk only listen to
  the first controller they find, so unplug the adapter to use another pad.


FOLDERS (what the launchers expect)
-----------------------------------
  connection.cmd                 settings
  launchers\                     the scripts
  SM64\builds\sm64ap\            game source + build      SM64\msys64\     build toolchain
  SM64\rom\                      your ROM                 SM64\Delfinovin\ GameCube bridge
  SOTN\                          patch file, patched disc SOTN\base\       your disc image
  BizHawk\                       emulator for SOTN
  Trackers\PopTracker-SM64\      PopTracker (portable) + the SM64 pack
  Trackers\PopTracker-SOTN\      PopTracker (portable) + the SOTN pack
  _logs\  _backups\              created when needed
  Archipelago itself stays where it was installed (AP_DIR in connection.cmd), with the
  Isaac and SOTN APWorlds in its custom_worlds folder.

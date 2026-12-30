# Per-game notes

What Super Mario 64, Symphony of the Night and Isaac needed on the machine Archway was first built on, the exact commands, and the quirks found. `HUB` is the `hub` folder of this repository. The launchers named here are the scripts Archway replaced; they are in the history up to version 0.2.0.

Versions in use: Archipelago 0.6.8, PopTracker 0.36.0, BizHawk 2.9.1, Universal Tracker 0.3.9. The multiworld was generated for Archipelago 0.6.7; both custom worlds below loaded on 0.6.8 without changes.

## Super Mario 64

| | |
|---|---|
| Game | PC port, `N00byKing/sm64ex`, branch `archipelago` (commit `5466b18`) |
| Client | Built into the game |
| Address and slot | Command line |
| Tracker | PopTracker pack `pharware-sm64-pack` 1.5.1, variant `standard` |

**Launch command**

```
sm64.us.f3dex2e.exe --sm64ap_name "<slot>" --sm64ap_ip <host:port> [--sm64ap_passwd "<pw>"] [--configfile <file>]
```

Started with the build folder as working directory and the toolchain's `mingw64\bin` on `PATH`, because the exe needs its runtime DLLs. `--configfile` names a file in `%APPDATA%\sm64ex`. `--savepath <folder>` and `--sm64ap_file <file>` also exist and were useful for offline tests with a throwaway seed.

**Building**

`HUB\SM64\build-sm64.cmd` expects:

- `HUB\SM64\msys64`: MSYS2 with `git make patch unzip python mingw-w64-x86_64-gcc mingw-w64-x86_64-cmake mingw-w64-x86_64-glew mingw-w64-x86_64-sdl2-compat`
- `HUB\SM64\builds\sm64ap`: the source, cloned with its `lib/APCpp` submodule, with the two patches applied:

```
git clone --recursive --branch archipelago https://github.com/N00byKing/sm64ex builds/sm64ap
cd builds/sm64ap
git apply enhancements/60fps_ex.patch
git apply enhancements/nonstop_mode_always_enabled.patch
```

- `HUB\SM64\rom`: your own ROM. The script accepts `.z64`, `.n64` and `.v64`, converts byte order, and checks the SHA-1 (`9bef1128717f958171a4afac3ed78ee2bb4e86ce` for USA) before building.

Make flags: `-j8 BETTERCAMERA=1 NODRAWINGDISTANCE=1 VERSION=us`. The script also registers the build in SM64AP-Launcher's config, if that launcher is in `HUB\SM64\Launcher`.

Move randomisation needs the stock `archipelago` branch. Do not use a "nomoverando" build or a moveset-changing patch for a seed that randomises moves.

**Quirks**

- Progress lives on the server: stars, keys, caps, cannons and moves are restored from the Archipelago server on connect. The local save file is close to cosmetic, and an empty-looking file select after a restart is normal.
- The game has no text input, hence the separate Text Client launcher for `!hint`.
- GameCube pad through Delfinovin: the launcher passes `--configfile sm64config_gc.txt`. If that file does not exist in `%APPDATA%\sm64ex`, the game creates it with its default binds, which come out swapped through Delfinovin. The intended binds (keyboard scancode, then pad buttons), to be put in that file by hand:

```
key_a 0026 1001 ffff
key_b 0033 1000 1003
key_start 0039 1006 ffff
key_l 002a 1002 ffff
key_r 0036 101b ffff
key_z 0025 101a 100a
```

## Castlevania: Symphony of the Night

| | |
|---|---|
| Game | Your own USA disc image, patched by Archipelago |
| World | `sotn.apworld` release b08161 (world version 0.8.16), in Archipelago's `custom_worlds` |
| Client | Archipelago's BizHawk Client with BizHawk 2.9.1 (Nymashock core) |
| Address | `server` field inside the `.apsotn` patch file |
| Slot | Read from the patched game |
| Tracker | PopTracker pack `sotn_ap_maptracker` 0.2.10, variant `standard` |

**Launch command**

```
ArchipelagoLauncher.exe "<HUB with forward slashes>/SOTN/<patch>.apsotn"
```

Archipelago patches the disc image next to the patch file, starts EmuHawk with the generic connector script, and starts the BizHawk Client. The path must use forward slashes: this world's patcher locates its output folder by searching the path for `/`.

**Settings in Archipelago's `host.yaml`**

- `bizhawkclient_options.emuhawk_path`: path to `EmuHawk.exe`
- `sotn_settings.rom_file` and `sotn_settings.audio_file`: Track 1 and Track 2 of the original disc image. Expected MD5: Track 1 `acbb3a2e4a8f865f363dc06df147afa2`, Track 2 `8f4b1df20c0173f7c2e6a30bd3109ac8`

**BizHawk settings changed** (`config.ini`)

- Rewind off; PSX window zoom 4x
- Accept background input, controller only
- Autosave SaveRAM on, flushed every 3600 frames, so the memory card reaches the disk without savestates. BizHawk names the card after the game, not after the patched file: `PSX\SaveRAM\Castlevania - Symphony of the Night (USA).SaveRAM`. Every SOTN seed on the PC therefore shares one memory card, and a second room's game shows the first room's saves. Use a separate save slot per room and copy that file before starting another seed. Not tried: what the client sends when a save from another seed is loaded
- Fast forward on `Tab`, right-stick click and right-stick right
- All savestate hotkeys cleared. Loading a savestate in a multiworld desynchronises the game from the server
- Extra pad binds so a GameCube pad is enough: left stick as D-pad, `LT` also L1, right stick up/down as Select

**The BIOS quirk, worth passing upstream**

The world's client recognises the game by reading 11 bytes at MainRAM `0x009334` and expecting `SLUS_000.67`. That address belongs to the BIOS's own memory, and it depends on which BIOS is loaded. With the `ps1_rom.bin` BIOS taken from PlayStation 3 system software, the string is at `0x008BB4` instead (also seen at `0x009699` and `0x00B116`), found with a Lua memory probe in BizHawk. The symptom is the client saying "No handler was found for this game" forever, while everything else looks connected.

The local workaround was to make the client accept either address. BizHawk's firmware database rates only SCPH-5501 as acceptable for USA games; with that BIOS the original address is presumably right, which was not tested here.

One "No handler was found" line while the BIOS logo shows is normal. "Running handler for Symphony of the Night" must follow within about ten seconds.

BizHawk uses a BIOS other than its preferred one only if told to, with `FirmwareUserSpecifications` in `config.ini`, for example `{"PSX+U": "<path to the BIOS file>"}`.

## The Binding of Isaac: Repentance

| | |
|---|---|
| Game | Steam version with Afterbirth, Afterbirth+ and Repentance |
| World | `tboir.apworld` v0.4.3, in Archipelago's `custom_worlds` |
| Mod | Steam Workshop "The Archipelago of Isaac" (id 3640861678). "External Item Descriptions" (836319872) is optional |
| Client | "Isaac Client", a component the world adds to the Archipelago Launcher |
| Address and slot | Pre-filled address bar; the player presses Connect |
| Tracker | Built into the client |

**Launch commands**

```
start steam://rungameid/250900
ArchipelagoLauncher.exe "Isaac Client"
```

Before that, the launcher writes `<slot>:None@<host:port>` (or the password in place of `None`) to `client: last_server_address` in Archipelago's `_persistent_storage.yaml`, so the client opens with the right address.

**Setting in `host.yaml`**: `tboir_options.game_folder`, the folder containing `isaac-ng.exe`.

**How the client and the game talk**

Through a file: `<game folder>\data\the archipelago of isaac\save<N>.dat`, where N is the save file being played. That is why the client asks "Enter save file you're playing on (1-3):" on first connect. The answer is stored on the Archipelago server, so it is asked once per slot; `/savefile N` changes it.

Order that works: start a run on the save file, press Connect in the client, answer the save-file question, wait for the indicator in the top-left of the game to turn green.

**Quirks**

- The world expects a save file with the endgame routes unlocked. A fully unlocked file can be installed into an unused save slot with Zamiell's `isaac-save-installer`. Repentance saves are `rep_persistentgamedata<N>.dat` in Steam's cloud folder for the game; back that folder up first.
- Keyboard or an Xbox pad. A GameCube pad through Delfinovin sends "back" for its A button, and "back" on the title screen quits the game, which looks like a crash but is a normal exit in the game's log.

## Controller bridge (GameCube adapter)

- Detected by USB id `VID_057E&PID_0337` (`Get-PnpDevice -PresentOnly`).
- Delfinovin 2.0 plus the ViGEmBus driver present it as a virtual Xbox 360 pad. Set `MinimizeOnStartup: True` and `CheckForUpdates: False` in its `settings.txt`.
- Its defaults swap A/B and X/Y: GameCube A arrives as Xbox B, B as A, X as Y, Y as X; Z is RB; the analogue triggers are LT and RT. The per-game binds above are written for that. They were derived from Delfinovin's source. The BizHawk binds were in place during play; the SM64 binds never reached the game on the original machine and are untested.
- SM64 and BizHawk listen to the first controller they find. With the bridge running, switch other pads off.

## PopTracker

- One portable copy per game: `HUB\Trackers\PopTracker-<game>\` with `portable.txt`, the pack zip in `packs\`, and `"check_for_updates": false` in `portable-config\PopTracker\PopTracker.json`.
- Command line: `poptracker.exe --load-pack <uid> --pack-variant <variant> --ap-host <host:port> --ap-slot "<slot>" [--ap-password "<pw>"]`
- Both packs here read their settings from the slot data, so nothing else needs configuring.

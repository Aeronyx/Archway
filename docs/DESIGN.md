# Design notes

These notes describe the original scripts in `hub/` and what running them taught. The launcher that grew out of them is described in [ARCHITECTURE.md](ARCHITECTURE.md).

Written for someone who knows Archipelago and wants to turn this into a general launcher. It says what the scripts do, which Archipelago behaviour each step relies on, how far each step was tested, and what broke on the way.

File and function names in Archipelago's source refer to the `main` branch of `ArchipelagoMW/Archipelago` as read in December 2026. Check them against the current source before relying on them.

## The four annoyances this removes

1. The room's port changes, so every client and tracker has to be given new numbers.
2. The room goes to sleep, so someone has to open the room page before anyone can connect.
3. Each game needs two or three programs started in the right order with the right address and slot.
4. The tracker has to be opened and connected by hand every time.

## One launch, step by step

Every `*-play.cmd` does the same thing:

1. `call connection.cmd` loads the settings into environment variables.
2. `call room-check.cmd` runs `room-check.ps1`. Exit code 2 means the player pressed Cancel, and the launcher stops. Afterwards `connection.cmd` is loaded again, because the address may have changed.
3. The tracker launcher is called. It does nothing if a tracker window for that game is already open.
4. `gc-bridge.cmd` starts the controller bridge if the adapter is plugged in.
5. The game and its client are started with the address and slot name.
6. If this launcher started the bridge, it waits for the game to exit and closes the bridge.

`connection.cmd` is the single source of truth. Anything that keeps its own copy of the address is brought into line by `Sync-Derived` in `room-check.ps1`.

## The room check

### Why ports change

On the Archipelago web host a room that has had no activity for `timeout` seconds is shut down. The room in question reports `timeout: 7200`. When it is started again it asks for its previous port and takes a different one if that port is no longer free (`WebHostLib/customserver.py`, the `last_port` handling). So after a sleep the old port is either closed or, quite plausibly, serving someone else's room. A launcher has to handle both.

### Is it our room? Reading RoomInfo without logging in

An Archipelago server sends a `RoomInfo` packet to every WebSocket client as soon as it connects, before any `Connect` packet. `Get-RoomSeed` opens a WebSocket (`wss` first, then `ws`), reads that one message, takes `seed_name` from it and closes. No `Connect` is sent, so no slot logs in, nothing appears in other players' clients, and no checks can be sent.

The seed name is compared with `AP_SEED` in `connection.cmd`. If `AP_SEED` is empty, the first room that answers fills it in.

Observed: the greeting was about 1.2 KB for a ten-game room and also carries `games`, `version` and `password`. The WebSocket client in .NET Framework does not negotiate compression, and the server answered uncompressed.

The outcome of a test (`Get-Verdict`):

| Verdict | Meaning | What happens |
|---|---|---|
| `ok` | Port answers and the seed matches | Launch continues |
| `ok-unverified` | Port answers but the greeting could not be read | Launch continues. A failed probe never blocks a launch |
| `other-room` | Port answers with a different seed | Treated like an unreachable room |
| `unreachable` | Refused, timed out, name not found | Lookup, then wake-up, then prompt |

### Finding the new port

`GET https://archipelago.gg/api/room_status/<room id>` returns JSON with these keys (`WebHostLib/api/room.py`):

| Key | Content |
|---|---|
| `last_port` | The port the room last used. Stale while the room is asleep. Can be a value that is not a usable port, so validate it |
| `timeout` | Seconds of inactivity before the room sleeps |
| `last_activity` | An HTTP date string |
| `players` | One `[slot name, game]` pair per slot |
| `downloads` | Per slot, the URL of its patch or slot file |
| `tracker` | Id of the room's tracker page |

The room id is the last part of the room page URL. It is also the suffix of patch files downloaded from the room page: `P<player>_<slot name>_<room id>.<ending>` (`WebHostLib/downloads.py`).

`room-check.ps1` only calls the API when the saved address has already failed, so a normal launch makes no request to the site.

### Waking a sleeping room

Requesting the room page, `GET /room/<room id>`, updates the room's `last_activity`, which is what makes the host start a sleeping room (`WebHostLib/misc.py`, `host_room`). The API endpoint does not do this.

`Find-Room` therefore does:

1. Ask the API for the port. If it differs from the one that just failed, test it. If it passes, done.
2. Otherwise request the room page once, then poll the API every 2.5 seconds and test the reported port, for up to 50 seconds (`-WakeSeconds`).
3. If the site did not answer at all, give up at once.

A found address is saved without asking. If nothing is found, the prompt appears.

### The prompt

A small always-on-top window with a text box and three buttons. The box accepts a bare port, `host:port`, a pasted `/connect host:port`, or a room page link. A typed address is tested the same way before it is saved; a room link is used to find the room and is saved only if that works.

### Timings seen

| Case | Time |
|---|---|
| Room up | about 1 s |
| Port moved, found through the site | about 4 s, of which 2.5 s is Windows reporting the refused connection |
| Stand-in site, sleeping room | about 11 s |
| API request alone | 0.5 s |

## Where each program takes its address from

This is the part a general launcher has to get right for every game.

| Program | How the address and slot get in |
|---|---|
| Clients built on `CommonClient` (Text Client and most game clients) | `--connect host:port`, `--name slot`, `--password pw`, or one positional `archipelago://` URL |
| Any `CommonClient` GUI, as a fallback | The address bar is pre-filled from `client: last_server_address` in `_persistent_storage.yaml` in the Archipelago folder. Writing `Slot:None@host:port` there leaves only "Connect" to press |
| BizHawk Client started from a patch file | The `server` field of `archipelago.json` inside the patch file overrides everything else (`worlds/_bizhawk/context.py`, `launch`) |
| sm64ex Archipelago build | `--sm64ap_ip host:port --sm64ap_name slot [--sm64ap_passwd pw]` |
| PopTracker | `--load-pack <uid> --pack-variant <variant> --ap-host host:port --ap-slot slot [--ap-password pw]` |
| SM64AP-Launcher | `launch_opts` in its `SM64APLauncher_config.json` |

Notes:

- **Patch files.** A patch (`.apsotn`, `.apz5`, ...) is a zip. The web host itself rewrites `server` to the room's current port each time a patch is downloaded (`WebHostLib/downloads.py`), so a patch downloaded yesterday carries yesterday's port. `Set-PatchServer` rewrites only that field: it works on a copy, compares every other entry byte for byte, and only then replaces the file. An untouched original is kept. The rewritten file was read back with Python's `zipfile` and has been used for real launches.
- **Launcher arguments.** `ArchipelagoLauncher.exe "<patch file>"` opens the patch with the right client. `ArchipelagoLauncher.exe "<Component name>"` starts a component, with extra arguments after `--`.
- **`archipelago://` URLs.** The launcher accepts one as its argument and picks the client from the URL's `game` query parameter (`Launcher.py`, `handle_uri`). Not used here, but it is the obvious generic entry point.
- **PopTracker remembers** its last host and slot in its own config, so the command-line values matter after a port change.
- **Not yet exercised:** connecting through the pre-filled `Slot:None@host:port` address bar. The value is written and displayed; nobody has pressed Connect on it yet.

## Trackers

Each game gets its own portable PopTracker folder (a `portable.txt` next to the exe makes it keep its config in `portable-config`), so each keeps its own pack, slot and window layout and two games' trackers can be open together. The window title contains the pack name, so a launcher can tell with `tasklist /FI "WINDOWTITLE eq PopTracker - <pack name>*"` whether that game's tracker is already open. Set `check_for_updates` to `false` in `portable-config\PopTracker\PopTracker.json`, otherwise a first-run question blocks the window.

Games whose client has tracking built in (Isaac here) need no PopTracker.

## Controller bridge

Specific to the official GameCube adapter on the WinUSB driver that Dolphin needs: games cannot read it, so Delfinovin presents it as a virtual Xbox pad. `gc-bridge.cmd` detects the adapter by its USB id, starts Delfinovin only if it is not already running, and reports through `GC_STARTED` whether the caller must close it afterwards. Programs the launcher did not start are never closed.

The mapping is the catch. Delfinovin swaps A/B and X/Y by default, so each game needs its own binds, and a game with fixed menu buttons can misbehave: in Isaac the GameCube A button arrives as "back", which quits from the title screen. The Isaac launcher therefore does not start the bridge. A general launcher needs this to be a per-game choice.

## Pitfalls that cost time

- **Minimised shortcuts minimise your window.** Windows applies the launching shortcut's "run minimised" state to the first window a process shows. A dialog opened from a minimised launcher appears as a taskbar button only. `Initialize-Ui` shows and closes an invisible throwaway window first.
- **A refused TCP connection takes about 2.5 seconds on Windows.** Budget for it; it is most of the delay on a day the port changed.
- **`timeout` fails when standard input is redirected.** `ping -n N 127.0.0.1 >nul` works everywhere.
- **Variables inside parenthesised batch blocks.** A path containing `)` ends the block early. The packaged scripts keep path variables out of such blocks.
- **`start "" /D "C:\path\"`** treats the final `\"` as an escaped quote. Strip the trailing backslash.
- **Windows PowerShell does not run script files by default** on desktop editions of Windows. The wrappers pass `-ExecutionPolicy Bypass` for that one process; nothing on the system is changed.
- **Path conventions differ per tool.** The SOTN patcher finds its output folder by searching the patch path for `/`, so that launcher passes forward slashes. MSYS `bash` needs `cygpath -u "$0"` before `dirname` when started with a Windows path.
- **Apps installed as Windows packages (MSIX, Store) write to a private AppData.** A settings file written to `%APPDATA%` from inside such an app lands in that app's own store, and the game never sees it. The SM64 controller config was lost this way. Write such files from an ordinary process, or have the game create them.
- **A message that looks harmless may be the failure.** "No handler was found" from the BizHawk Client was first read as normal title-screen noise and turned out to be the game not being recognised at all (see GAMES.md).

## How it was tested

`room-check.ps1` has switches for this:

| Switch | Use |
|---|---|
| `-Root <folder>` | Work on a test copy of the hub instead of the real one |
| `-ApDir <folder>` | Use a test copy of the Archipelago folder |
| `-Answers save:38281,cancel` | Scripted answers instead of the window: `save:<text>`, `use:<text>`, `cancel` |
| `-WakeSeconds N` | Shorten the wait for a sleeping room |
| `-Ask` | Always show the window |

`tools/mock_site.py` imitates the site's room page and API on `127.0.0.1:8765`, with room ids that behave as "up", "asleep until woken" and "never comes up". Plain `http` room links are accepted for localhost only.

The launchers were checked by dry run: copy them, replace `start`, `taskkill` and the waits with `echo`, and compare the printed command lines.

The window itself was driven through UI Automation, started from a shortcut set to run minimised, since that is how players start it.

What passed, and what has not been seen for real:

| Path | How |
|---|---|
| Room up, right multiworld | Live room, repeatedly. Adds about one second to a launch |
| Port refused, new port typed | Live room, real window driven by UI automation from a minimised shortcut |
| Port answers with a different multiworld | Simulated by changing the expected seed. Not seen with a real foreign room |
| Port moved, found through the site | Live site and live room. About four seconds, no window |
| Room asleep, woken through the room page | `tools/mock_site.py` only. Not yet seen against a really sleeping room |
| Site down, room never comes up | Mock; falls back to the prompt |
| Games connecting on the saved address | SM64 and SOTN played live. Isaac launched, not yet connected |
| Relocatable scripts | Dry runs with the real starts replaced by echoes, on the original layout and in a scratch folder; build script with a stub compile |

## Ideas for a general launcher

None of this has been built or tested. It follows from what the pieces above make possible.

- **Start from the room link and a slot name, nothing else.** The API's `players` list gives each slot's game. `downloads` gives the patch or slot file, already carrying the current address. The seed name from RoomInfo identifies the multiworld from then on.
- **Describe each game with data, not code.** A profile needs: how the game or client is started; which of the mechanisms in the table above delivers the address and slot; the tracker pack id and variant, if any; extra processes to start and stop; files that hold a copy of the address.
- **Consider shipping as an APWorld.** Archipelago's launcher lists whatever is registered in `worlds/LauncherComponents.py` (`components`, `Component`, `Type`, `SuffixIdentifier`), and an APWorld can add to it; Universal Tracker is distributed that way. Running inside Archipelago gives you its Python, `websockets`, the Kivy GUI, the settings API and `Utils.persistent_store`, on every platform, and removes PowerShell and batch entirely.
- **Keep the manners.** Talk to the site only when the saved address has failed. Wake a room only when a player has asked to play. Poll slowly and stop after a bounded time. Never send `Connect` from a probe.
- **Cases this setup never had to handle:** rooms with passwords in the lookup path, self-hosted servers with no site behind them, several multiworlds at once, and a slot whose game changes between seeds.

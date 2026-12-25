# Archway architecture

How the launcher in `archway/` is put together, what each part relies on, and how far each part has been tested. The scripts it grew out of, and the lessons from running them, are in [DESIGN.md](DESIGN.md) and [GAMES.md](GAMES.md).

## What Archway is for

A player in a multiworld juggles a room that moves and falls asleep, a client and a tracker per game, and a text client for hints. Archway puts that behind one window:

- **Play**: one card per slot. Play checks the room, finds it again if it moved or fell asleep, opens the tracker if wanted, starts a controller bridge if chosen, and starts the game and its client with the address filled in.
- **Feed**: who sent what to whom, hints and chat, live, in the colours Archipelago's own clients use.
- **Hints**: the hints for all of the player's slots in one table, and a box to ask for one, with the item names of that slot's game.
- **Settings**: the room link, the player's slots, shared tools.

## Principles

1. **Orchestrate, do not replace.** Games still run through Archipelago's own clients, PopTracker, BizHawk. Archway decides what to start, in which order, with which address.
2. **One source of truth for the room.** The address lives in one settings file. Anything that keeps its own copy (a patch file, a client's address bar) is written from it.
3. **Games are data.** Everything about starting a game is a JSON profile. Supporting a new game should mean writing a profile.
4. **The room link is the root.** From the room page link come the current port, the slots and their games, and a way to wake the room.
5. **Never log in unasked.** Checking the room reads the server's public greeting and sends nothing. A slot is only logged in when the player connects the feed or sends a command, because the rest of the room sees that.
6. **Standard library only.** No packages to install, and the same code runs inside Archipelago's bundled Python.
7. **One window, nothing left behind.** Archway exits a few seconds after its window closes. It never closes a program it did not start.
8. **Familiar words and colours.** Slots, hints, `!commands`, and the item and player colours players already know.

## Two ways to run

| | How | Python |
|---|---|---|
| Inside Archipelago | `archway.apworld` in Archipelago's `custom_worlds`; start "Archway" from the Archipelago Launcher or `ArchipelagoLauncher.exe "Archway"` | Archipelago's own (3.13 in 0.6.8) |
| On its own | `python -m archway` from a checkout | 3.10 or newer; tested on 3.12 |

Inside Archipelago, `archway/__init__.py` appends a `Component` to `worlds.LauncherComponents.components`, the same hook Universal Tracker uses. Three things about Archipelago 0.6.8's loader matter here:

- A packaged world must be a zip named in lower case with one folder of the same name inside, and its `archipelago.json` must carry `game`, `version` and `compatible_version`. `tools/build_apworld.py` builds exactly that.
- In an installed (frozen) Archipelago, `custom_worlds` only loads `.apworld` files. A loose folder there fails with "No module named worlds.archway"; loose folders only load from `lib/worlds`.
- Files inside the package are read with `pkgutil.get_data`, which works from inside the zip. That is why the page and the profiles live under `archway/data/`.

Inside Archipelago, Archway uses a handful of its helpers when present: `Utils.local_path` and `Utils.user_path` (where Archipelago and the settings file are), `Utils.cache_path` (cache), `Utils.init_logging` (log file) and `Utils.persistent_store` (the clients' address bar). Everything else is its own code, so an Archipelago update is unlikely to break it.

## The parts

| File | Job |
|---|---|
| `ws.py` | WebSocket client: `ws`/`wss`, text frames, per-message compression on receive, ping/pong, close |
| `room.py` | Probe an address without logging in; ask the web host for the port; wake a sleeping room; parse what a player may type |
| `apclient.py` | A text-only Archipelago session: login, data package cache, messages with ids turned into names, received items, hint lists |
| `feed.py` | The sessions behind the Feed and Hints pages; short-lived sessions for commands of other slots |
| `profiles.py`, `data/profiles/*.json` | Game profiles |
| `config.py` | The settings file |
| `launch.py` | Profile + choices → launch plan → execution; patch-file and address-bar writing; watching for the game to end |
| `system.py` | Everything asked of the operating system: processes, windows, the controller adapter, opening the app window |
| `httpd.py` | The local web server for the page |
| `hub.py` | State, room logic, and every API route |
| `app.py` | Command line, start-up, exit when the window is closed |
| `data/ui/` | The page: plain HTML, CSS and JavaScript, no build step |

## The page and the hub

The page is static files plus two calls: `GET /api/state` for everything it shows, and `GET /api/events`, a server-sent event stream that pushes each change (`room`, `games`, `devices`, `feed`, `feed_entry`, `hints`, `items`, `toast`). Buttons are small JSON `POST`s. The page never says what to run; it names a game and the hub plans the launch from the profile.

The API can start programs, so `httpd.py` guards it against other web pages open on the same machine:

- it listens on `127.0.0.1` only, on a port chosen at start;
- the `Host` header must name that address;
- every `/api/` call needs the token generated at start-up, which reaches the page in the address Archway opens and is then removed from the address bar;
- calls that change something must be `application/json`.

Text from other players (names, chat, item names) is only ever placed on the page as text.

The window is the page opened with a Chromium browser's `--app` switch (Edge is always present on Windows), falling back to the default browser. Archway notices the page going away because the event stream's connection closes, and exits after `--idle-seconds`, unless a game it must tidy up after is still running.

## The room

`Hub.room_check` is the tested logic from the scripts:

1. Probe the saved address: TCP connect, then read the `RoomInfo` greeting and compare its `seed_name` with the saved one (learned from the first room that answers).
2. If that fails and the room page link is known: ask `/api/room_status/<id>` for the port and test it; if the room is asleep, request the room page, which is what wakes it, and poll until it answers.
3. If that fails too, the page asks the player for the port.

When Archway opens it only probes. It looks the room up and wakes it when the player presses Play, connects the feed, or presses "Check / wake". A new address is saved, written into the patch files of the player's games, and followed by the feed.

## The feed and hints

One session logs in as the player's first slot with the `TextOnly` tag and `items_handling` 7, exactly as Archipelago's Text Client does. What that one connection gives:

- every item message in the room, because the server broadcasts them to the whole team;
- the list of items that slot has received, with sender and location;
- the hint lists of **all** the player's slots, read from the server's data storage (`_read_hints_<team>_<slot>`) and kept current with `SetNotify`;
- that slot's hint points, and the cost of a hint computed the way the server does.

`!hint` must come from the slot that owns the item. For a slot without an open session, `FeedService.say` logs that slot in for a few seconds, sends the command, lets the answer arrive, and logs out. Setting `"feed": {"slots": "all"}` keeps one session per slot instead; duplicates of the same broadcast are dropped.

Names need the data package. Each game's package is fetched once and cached by checksum; Archipelago's own cache is read too, when it is there.

## Profiles

A profile describes one game. `data/profiles/sm64ex.json` is a compact example:

```json
{
  "id": "sm64ex",
  "name": "Super Mario 64",
  "ap_games": ["Super Mario 64"],
  "settings": {
    "exe": {"label": "Game executable", "kind": "file", "required": true},
    "runtime_path": {"label": "Runtime DLL folder", "kind": "folder"},
    "tracker_exe": {"label": "PopTracker", "kind": "file"}
  },
  "address": {"via": "args"},
  "steps": [
    {"start": "{exe}", "cwd": "{exe:dir}", "path_prepend": ["{runtime_path}"], "role": "game",
     "args": ["--sm64ap_name", "{slot}", "--sm64ap_ip", "{address}",
              {"if": "password", "args": ["--sm64ap_passwd", "{password}"]}]}
  ],
  "watch": {"step": 0},
  "tracker": {"kind": "poptracker", "pack": "pharware-sm64-pack", "variant": "standard",
              "window_title": "PopTracker - Super Mario 64"},
  "controllers": {
    "pad": {"label": "Keyboard or Xbox pad"},
    "gamecube": {"label": "GameCube adapter (Delfinovin)", "bridge": "delfinovin",
                 "args": ["--configfile", "sm64config_gc.txt"]}
  }
}
```

| Key | Meaning |
|---|---|
| `ap_games` | Archipelago game names this profile fits. Empty for the generic profiles |
| `settings` | What the player must supply; shown as the card's setup form |
| `address.via` | `args`: the address is in a step's arguments. `patch`: written into the `server` field of the patch file named by `file`. `prefill`: written to the address bar of Archipelago's clients |
| `steps` | `{"start": exe, "args", "cwd", "path_prepend"}` or `{"open": link}`. `"optional": true` skips a step whose program is not set |
| `watch` | How to tell the game ended: `{"step": n}` waits for that step's process; `{"image": "EmuHawk.exe"}` waits for a program of that name to appear and go |
| `tracker` | `poptracker` with pack id and variant, or `builtin` with a label |
| `controllers` | Named ways to play. One may ask for the controller bridge and add arguments to the game step |

Text may use `{slot} {address} {host} {port} {password} {ap_dir} {ap_launcher}` and any setting by name, with `:dir`, `:fs` (forward slashes) or `:stem` after the name.

Built in: `sm64ex`, `sotn`, `tboir`, and two generic ones, `ap_patch` (any game started by opening a patch file) and `ap_component` (any client listed in the Archipelago Launcher). A folder named `archway-profiles` next to the settings file is loaded as well; a profile there with a built-in id replaces the built-in.

## Launching

`Launcher.plan` turns a game entry into an ordered list of actions and starts nothing; the page shows it under "What will start?". `Launcher.execute` carries it out in this order: tracker, controller bridge (then a five-second pause so the virtual pad exists before the game looks for controllers), patch file or address bar, then the steps.

Problems stop a launch (a required path missing). Warnings do not (tracker switched on but not found).

A session lasts until the profile's `watch` says the game is gone. The controller bridge is closed then, but only if Archway started it and no other running game still uses it.

## Settings file

`archway.json`; see [examples/archway.example.json](../examples/archway.example.json). Inside Archipelago it defaults to Archipelago's folder, on its own to `~/.archway/`, and `--config` or `ARCHWAY_CONFIG` overrides both. It holds the room (page link, address, password, seed), the games (profile, slot, tracker on/off, controller, the profile's settings) and shared tools.

## Testing

```
python -m unittest discover -s tests -t .
```

39 tests, no network and no real programs: a fake WebSocket and Archipelago server (`tests/fakes.py`), the stand-in web host (`tools/mock_site.py`), and stand-in processes.

| What | Tested how |
|---|---|
| WebSocket client, compression, fragments, ping, close | Unit tests against the fake server; a real Archipelago 0.6.8 server |
| Room probe, moved port, sleeping room, stranger on the port, site down | Unit tests with the stand-in web host. The same logic ran against the real site in the scripts |
| Login, names across games, received items, hints, chat, refusals | Unit tests; a real local 0.6.8 server with three slots in two games |
| Hint request over an open and a short-lived session | Real local server |
| Launch plans for SM64, SOTN and Isaac | Unit tests; compared by hand with the commands of the working scripts |
| Bridge started, shared, closed; someone else's bridge left alone | Unit tests with stand-in processes |
| Running inside Archipelago 0.6.8 as an `.apworld` | Real: started by name, page served from the zip, a client launched with its address bar filled, feed connected |
| App window, exit after the window closes | Real, with Edge |
| Page server access rules | Unit tests |

Not yet tested: launching SM64, SOTN or Isaac for real through Archway (their plans are checked, not run); starting Archway from the Archipelago Launcher's window rather than by name; waking a really sleeping room through Archway; anything on Linux or macOS.

`tools/try_session.py` follows a room from the command line and is handy against a local server.

## Next steps worth taking

- **Setup without typing paths.** A browser page cannot hand over a file path. Inside Archipelago, `Utils.open_filename` could provide a native file dialog behind a "Browse" button.
- **Fetch the patch file.** `room_status` lists a download per slot, and the web host writes the current address into the file as it serves it.
- **Files a profile needs in place.** The SM64 GameCube layout needs a config file in the game's settings folder; a profile could carry it and write it when missing.
- **Hint priorities.** `UpdateHint` lets the receiving slot mark a hint as priority, avoid or not needed.
- **Tell the player.** A toast when one of their slots receives a progression item or a hint is answered.
- **More than one room**, and a room picker.
- **`archipelago://` links** as a launch method for clients that support them.
- **Linux and macOS**: `system.py` has plain fallbacks that have never run.

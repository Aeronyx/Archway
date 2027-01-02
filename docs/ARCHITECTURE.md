# Archway architecture

How the launcher in `archway/` is put together, what each part relies on, and how far each part has been tested. Details of single games are in [GAMES.md](GAMES.md).

## What Archway is for

**Its job is to set a game up the first time and to make starting it easy.** It works beside Archipelago's clients, PopTracker and the website and does not replace what they already do well. A feature that serves neither setting up nor starting needs a good reason to be here.

- **A page per game**: what the game still needs, with links and buttons; only once all of it is there, Play ("Play anyway" in the menu is for a list that is wrong). Play checks the room, finds it again if it moved or fell asleep, opens the tracker if wanted, starts a controller bridge if chosen, and starts the game and its client with the address filled in.
- **Archipelago**: the text client. Log, Items and Hints, in the words, order and colours of Archipelago's own client. The log also holds what was found while nobody was connected.
- **Yamls**: the yaml maker.
- **Settings**: the room link and shared tools.

Remaining checks are left to PopTracker and the web tracker. A version with its own checks lists, overviews and per-game logs was built and dropped on 2026-12-29: it repeated what those already show.

## Principles

1. **Orchestrate, do not replace.** Games still run through Archipelago's own clients, PopTracker, BizHawk. Archway decides what to start, in which order, with which address.
2. **One source of truth for the room.** The address lives in one settings file. Anything that keeps its own copy (a patch file, a client's address bar) is written from it.
3. **Games are data.** Everything about starting a game is a JSON profile. Supporting a new game should mean writing a profile.
4. **The room link is the root.** From the room page link come the current port, the slots and their games, and a way to wake the room.
5. **Never log in unasked.** Checking the room reads the server's public greeting and sends nothing. A slot is only logged in when the player presses Play or is already in the game (the game logs it in too), connects the feed or sends a command, because the rest of the room sees that.
6. **Standard library only.** No packages to install, and the same code runs inside Archipelago's bundled Python.
7. **One window, nothing left behind.** Archway exits a few seconds after its window closes, and its window closes if Archway exits. It never closes a program it did not start.
8. **Familiar words and colours.** Slots, hints, `!commands`, and the item and player colours players already know.
9. **A quiet page.** See the next section; it is a rule, not a matter of taste left open.

## The page: games first, nothing extra

The first version of the page was a grid of bordered cards with descriptions, notes and explanations. The person it was built for rejected it as cluttered, and a plain list replaced it. The present layout (2026-12-29, chosen from three drawings) puts the games down the side and gives each a page. What was learned the first time still holds:

- Lists, not boxes inside boxes. The colour comes from the game's picture; everything else stays quiet.
- No text that explains a control. An empty page may say in one line what to do.
- Everything used rarely sits behind the "more" menu.
- One message at the bottom carries every result, progress and error alike.
- The room is a dot and an address. Its states are single words: asleep, waking, no answer.
- One accent colour outside the Archipelago page. That page keeps the client's own colours, on black.
- A list keeps its scroll position when news arrives, and nothing is redrawn under someone who is typing.

### Pictures

`art.py` ships no artwork, only where it is. In this order: the player's own picture (copied to `archway-art/` next to the settings file); the pictures Steam already keeps on the computer (`appcache/librarycache`); Steam's public ones, by the Steam number in the setup checklist; and IGDB's, by the numbers in `data/art.json`. The last two are downloaded once to `archway-art/fetched/`. No key or account is involved, because one inside a public app would not stay secret. Without a picture, a game gets a colour and its initials.

To add a game that Steam does not have, open its page on igdb.com and put the ids of its cover (`co...`) and of an artwork (`ar...`) in `data/art.json`; `at` is how far down the wide picture is cut, in percent.

## Two ways to run

| | How | Python |
|---|---|---|
| Inside Archipelago | `archway.apworld` in Archipelago's `custom_worlds`; start "Archway" from the Archipelago Launcher or `ArchipelagoLauncher.exe "Archway"` | Archipelago's own (3.13 in 0.6.8) |
| On its own | `python -m archway` from a checkout | 3.10 or newer; tested on 3.12 |

Inside Archipelago, `archway/__init__.py` appends a `Component` to `worlds.LauncherComponents.components`, the same hook Universal Tracker uses, and registers its tile picture as `ap:worlds.archway/data/ui/icon.png`. Three things about Archipelago 0.6.8's loader matter here:

- A packaged world must be a zip named in lower case with one folder of the same name inside, and its `archipelago.json` must carry `game`, `version` and `compatible_version`. `tools/build_apworld.py` builds exactly that.
- In an installed (frozen) Archipelago, `custom_worlds` only loads `.apworld` files. A loose folder there fails with "No module named worlds.archway"; loose folders only load from `lib/worlds`.
- Files inside the package are read with `pkgutil.get_data`, which works from inside the zip. That is why the page, the profiles and the icons live under `archway/data/`. Do not replace the `.apworld` while Archway is running: the running copy reads the page from that file.

Inside Archipelago, Archway uses a handful of its helpers when present: `Utils.local_path` and `Utils.user_path` (where Archipelago and the settings file are), `Utils.cache_path` (cache), `Utils.init_logging` (log file), `Utils.persistent_store` (the clients' address bar), and the list of launcher components (offered as client names in the generic profile). Everything else is its own code, so an Archipelago update is unlikely to break it.

Starting inside Archipelago takes about three seconds before Archway's own code runs, because Archipelago loads every installed world first.

## The parts

| File | Job |
|---|---|
| `ws.py` | WebSocket client: `ws`/`wss`, text frames, per-message compression on receive, ping/pong, close |
| `tls.py` | Where trusted certificate roots come from, with a fallback (see "Certificates") |
| `room.py` | Probe an address without logging in; ask the web host for the port; wake a sleeping room; parse what a player may type |
| `apclient.py` | A text-only Archipelago session: login, data package cache, messages with ids turned into names, received items, hint lists |
| `items.py` | Which items a game has, how important they are and how many are missing |
| `feed.py` | The sessions behind the Feed and Hints pages; short-lived sessions for commands of other slots |
| `profiles.py`, `data/profiles/*.json` | Game profiles |
| `mods.py` | Games whose mods are in Thunderstore Mod Manager or r2modman: finding the mods, and the command that starts the game with them |
| `steam.py` | Where Steam and its games are |
| `config.py` | The settings file |
| `launch.py` | Profile + choices → launch plan → execution; patch-file and address-bar writing; watching for the game to end |
| `system.py` | Everything asked of the operating system: processes, windows, the controller adapter, the app window, file dialogs, shortcuts |
| `httpd.py` | The local web server for the page |
| `hub.py` | State, room logic, and every API route |
| `app.py` | Command line, start-up, one copy at a time, exit when the window is closed |
| `update.py` | Archway.exe updating itself from this repository's releases |
| `art.py` | The games' pictures: Steam's, or the player's own |
| `data/ui/` | The page: plain HTML, CSS and JavaScript, no build step |

## The page and the hub

The page is static files plus two calls: `GET /api/state` for everything it shows, and `GET /api/events`, a server-sent event stream that pushes each change (`room`, `games`, `devices`, `launch`, `feed`, `feed_entry`, `hints`, `items`, `settings`). Buttons are small JSON `POST`s. The page never says what to run; it names a game and the hub plans the launch from the profile.

The API can start programs, so `httpd.py` guards it against other web pages open on the same machine:

- it listens on `127.0.0.1` only;
- the `Host` header must name that address;
- every `/api/` call needs the token generated at start-up, which reaches the page in the address Archway opens and is then removed from the address bar;
- calls that change something must be `application/json`.

Text from other players (names, chat, item names) is only ever placed on the page as text. `fill()` and `h()` in `app.js` are the only ways the page builds content; the DOM's own `replaceChildren` and `append` turn `null` into the text "null".

## The window

The window is the page opened with a Chromium browser's `--app` switch (Edge is always present on Windows), falling back to the default browser.

- **Size and position.** A browser that is already running ignores `--window-size`, and it does not remember where an app window was. So the page does: it saves the window's place in the browser's storage for its address and restores it on load, asking again for up to two seconds because a request made while the window is still appearing can be lost. Archway adds `app=1` to the address when it opens an app window; an ordinary tab is left alone.
- **A fixed port.** The page's storage belongs to its address, so Archway asks for port 47823 first and takes any free one only if that is in use.
- **One copy at a time.** The running copy notes its port and token in the cache folder, one note per settings file. A second start reads the note, asks the running copy whether a page is open, and either brings that window forward or opens a new window onto the running copy. This matters beyond tidiness: only the copy that started a game knows it is running and when to close the controller bridge.
- **Closing.** The page notices Archway going away because the event stream stops, and closes its window. Archway notices the page going away the same way, and exits after `--idle-seconds`, unless a game it must tidy up after is still running.

## The room

`Hub.room_check` is the tested logic from the scripts:

1. Probe the saved address: TCP connect, then read the `RoomInfo` greeting and compare its `seed_name` with the saved one (learned from the first room that answers).
2. If that fails and the room page link is known: ask `/api/room_status/<id>` for the port and test it; if the room is asleep, request the room page, which is what wakes it, and poll until it answers.
3. If that fails too, the page asks the player for the port.

When Archway opens it only looks (`find=False`): it probes, and if nothing answers it asks the site where the room is without waking it. A room that moved is followed silently. A room the site knows but that does not answer is reported as **asleep**, which is the normal state between sessions and is not shown as a fault. Play, connecting the feed, and the room dialog's button do the full check, wake included. A new address is saved, written into the patch files of the player's games, and followed by the feed.

### Certificates

Certificate checking is never switched off, but where the trusted roots come from matters. Python on Windows trusts the system's "intermediate" store as well as its root store, and an expired certificate cached there shadows the valid one a server sends. On the machine this was built on, every connection to `archipelago.gg` failed that way ("certificate has expired") with Python's default settings, while browsers and Archipelago itself were fine. `tls.py` therefore offers sources in order: certifi's bundle when importable (Archipelago ships it), the system store as Python loads it, and on Windows the root store alone. A caller moves to the next source only when the certificate check itself fails, and the one that worked is tried first from then on. Both the site lookup and `wss` connections use it.

## The feed and hints

One session logs in as one of the player's slots with the `TextOnly` tag and `items_handling` 7, exactly as Archipelago's Text Client does. What that one connection gives:

- every item message in the room, because the server broadcasts them to the whole team;
- the list of items that slot has received, with sender and location;
- the hint lists of **all** the player's slots, read from the server's data storage (`_read_hints_<team>_<slot>`) and kept current with `SetNotify`;
- that slot's hint points, and the cost of a hint computed the way the server does.

**The Items page** needs to know which items matter before anybody has found or hinted one, and the server does not tell. `data/items.json` has it for about a hundred games, made by `tools/build_items.py <copy of Archipelago>`: each game is generated alone up to about 240 times, with its default yaml and with random options. Per item it keeps

- its flags (progression, useful, trap);
- the fewest and the most copies seen;
- its weight: the percentage of checks that the world's own logic keeps out of reach without that item, and whether the goal is. The page calls an item most important if the goal or 2% of the checks hang on it;
- where the yaml decides how many there are, a rule for it (`tools/item_rules.py`): a small decision tree over the slot data, kept only if it also fits worlds it was not made from.

So the list follows the player's yaml. The slot data comes from the room's page (`/api/slot_data_tracker`) or the live session; only the settings the rules ask for are kept. On the host's own PC `multidata.py` reads the exact numbers from Archipelago's `output/AP_<seed>.zip`, and nothing else from it. An item that stays undecided, because a world picks it at random or does not tell the setting, is marked "maybe absent".

The page shows the items in groups, which are chosen per game in `tools/item_groups.json`: an ordered list of groups, each with item names, patterns (`* Element`) and groups of the world itself (`@Keyblade`, what `!hint` accepts too). `tools/build_items.py <copy> --groups` sorts the items into them, writes the result into `items.json`, and says which important items fit nowhere; the page puts those under "Other".

What a slot has comes from its session or from the site's tracker, whichever has more (`hub.item_list`), so the page needs no connection. Hint points do: `feed.points` keeps the last ones told, also by a short-lived session. Asking for an item that is not in the world costs nothing.

`!hint` must come from the slot that owns the item. For a slot without an open session, `FeedService.say` logs that slot in for a few seconds, sends the command, lets the answer arrive, and logs out. Setting `"feed": {"slots": "all"}` keeps one session per slot instead; duplicates of the same broadcast are dropped.

Names need the data package. Each game's package is fetched once and cached by checksum; Archipelago's own cache is read too, when it is there.

## Profiles

A profile describes one game. `data/profiles/sm64ex.json`, shortened:

```json
{
  "id": "sm64ex",
  "name": "Super Mario 64",
  "ap_games": ["Super Mario 64"],
  "settings": {
    "exe": {"label": "Game executable", "hint": "sm64.us.f3dex2e.exe in the build folder",
            "kind": "file", "pattern": "*.exe", "required": true},
    "runtime_path": {"label": "Runtime DLL folder", "kind": "folder"},
    "tracker_exe": {"label": "PopTracker", "kind": "file", "pattern": "*.exe"}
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
    "pad": {"label": "Keyboard / Xbox pad"},
    "gamecube": {"label": "GameCube adapter", "bridge": "delfinovin",
                 "args": ["--configfile", "sm64config_gc.txt"]}
  }
}
```

| Key | Meaning |
|---|---|
| `about` | One line for whoever reads the profile. Not shown on the page |
| `ap_games` | Archipelago game names this profile fits. Empty for the generic profiles |
| `settings` | What the player must supply, shown in the game's set-up dialog. Each has a `label` and a `kind` (`file`, `folder`, `text`), and may have `required`, `hint` (the empty box's placeholder), `pattern` (file names the Browse dialog offers) and `suggest` (`"clients"`: offer the installed Archipelago clients) |
| `address.via` | `args`: the address is in a step's arguments. `patch`: written into the `server` field of the patch file named by `file`. `prefill`: written to the address bar of Archipelago's clients |
| `steps` | `{"start": exe, "args", "cwd", "path_prepend"}` or `{"open": link}` or `{"modded": true}`. `"optional": true` skips a step whose program is not set |
| `mods` | For a game with a mod manager: `folder`, `needs`, `exe`, `steam`. See "Mod managers" |
| `watch` | How to tell the game ended: `{"step": n}` waits for that step's process; `{"image": "EmuHawk.exe"}` waits for a program of that name to appear and go |
| `tracker` | `poptracker` with pack id and variant, or `builtin` |
| `controllers` | Named ways to play. One may ask for the controller bridge and add arguments to the game step. With more than one, the row offers "Auto", which picks the bridged one when the adapter is plugged in |

Text may use `{slot} {address} {host} {port} {password} {ap_dir} {ap_launcher}` and any setting by name, with `:dir`, `:fs` (forward slashes) or `:stem` after the name.

Built in: `sm64ex`, `sotn`, `tboir`, and two generic ones, `ap_patch` (any game started by opening a patch file) and `ap_component` (any client listed in the Archipelago Launcher). A folder named `archway-profiles` next to the settings file is loaded as well; a profile there with a built-in id replaces the built-in.

## Launching

`Launcher.plan` turns a game entry into an ordered list of actions and starts nothing; "Launch steps" in a row's menu shows it. `Launcher.execute` carries it out in this order: tracker, controller bridge (then a five-second pause so the virtual pad exists before the game looks for controllers), patch file or address bar, then the steps. Each action is announced on the status line.

Problems stop a launch (a required path missing). Warnings do not (tracker switched on but not found).

A session lasts until the profile's `watch` says the game is gone. While it lasts the row says "Running" and Play is off; "Start again" in the menu overrides that. A game that Archway did not start (from Steam, or before Archway was opened or updated) is noticed too: every three seconds `Launcher.notice` compares the running programs with those of the games in the shown room. It then counts as running, and the log goes live if the room is up. The program is the profile's `running`, else that of its `mods`, its `watch` or its game step. Games played in an emulator are not noticed, since the emulator alone does not tell which game it is. The controller bridge is closed when the session ends, but only if Archway started it and no other running game still uses it.

A game that its own mod manager starts can run without its mods by accident; for Kingdom Hearts 2 that makes a save the mods cannot use. Such a profile has `"mods_on"`, see `profiles.py`: `mods.switched_off` reads the manager's list of mods that are on and looks for something only a build with the mods has. When the game runs and either is missing, the page says so and `system.alert` shows it once per start on top of the game. When it cannot be told, nothing is said.

## Mod managers

A player should not have to open a mod manager to play. For a game whose mods are kept in Thunderstore Mod Manager or r2modman, the profile has `"mods"` and a `{"modded": true}` step, as in `data/profiles/skul.json`, and `mods.py` does what the managers do on "Modded":

1. Find the set of mods: the one played last that has the mod loader and the Archipelago mod, switched on. Mods in the game's own folder go first. `mod_profile` in the game's settings names a folder kept elsewhere.
2. Put the loader's few files next to the game, if they are missing or another version. The mods themselves are never touched.
3. Start the game through Steam with `-applaunch` and the switches that point the loader at that folder. A copy that is not Steam's is started directly.

For a new game, copy that profile. `folder` is the game's `internalFolderName` in the managers' `latest-ecosystem-schema.json`, which also has the Steam number and the exe. In the setup list, `{mods}` in a file pattern stands for every place the mods may be. Only the BepInEx loader is supported so far, which about 300 of the managers' games use; the others need a few lines in `mods.py`.

The command for Skul is the same as the one in Thunderstore Mod Manager's log.

## Updates

`update.py` looks at the latest GitHub release at start and every six hours, and only in the packaged Archway.exe. It sends nothing about the player.

- A newer version is downloaded next to the program as `Archway.update.exe`. It is kept only if its SHA-256 is the one GitHub lists for the file and it answers `--version` with the version it should have.
- The swap happens when Archway exits, never while it runs: a packaged Python program still reads modules from its own file. If the swap fails, the old program stays.
- "Update to ..." exits, swaps and starts the new version on the same port with the same token, so the open window carries on. It is refused while a game runs, because the new copy would not know about it.
- `Archway.old.exe` is removed once the new version has started.
- Whoever can publish a release here decides what runs on every player's computer. Keep that group small.

Tested with two real builds and a local feed (`--update-feed`, hidden): the button, closing the window, and a damaged download. The download from GitHub itself was tested from source.

**To release:** raise the version in `archway/__init__.py` and `archway/archipelago.json`, run the tests, run `tools/build_exe.py`, and publish a release tagged `v<version>` with the file named `Archway.exe`. A release marked as pre-release is not offered to anyone.

## Settings file

`archway.json`. Inside Archipelago it defaults to Archipelago's folder, on its own to `~/.archway/`, and `--config` or `ARCHWAY_CONFIG` overrides both. The first time it runs on its own with no settings of its own, it copies the `archway.json` an Archway inside Archipelago left in Archipelago's folder, so moving from the add-on to `Archway.exe` keeps the room and the games; the old file is left as it is. It holds the room (page link, address, password, seed), the games (profile, slot, tracker on/off, controller, the profile's settings) and shared tools.

The desktop shortcut made from Settings (or by `--make-shortcut`) starts Archway the way it is running, `--config` included, and writes its icon next to the settings file as `archway.ico`.

## Testing

```
python -m unittest discover -s tests -t .
```

137 tests, no network and no real programs: a fake WebSocket and Archipelago server (`tests/fakes.py`), the stand-in web host (`tools/mock_site.py`), and stand-in processes.

| What | Tested how |
|---|---|
| WebSocket client, compression, fragments, ping, close | Unit tests against the fake server; a real Archipelago 0.6.8 server |
| Room probe, moved port, sleeping room, stranger on the port, site down | Unit tests with the stand-in web host. The same logic ran against the real site in the scripts |
| Asleep reported without waking; a moved room followed without waking | Unit tests; the real site from the installed copy (a sleeping room reported as asleep, nothing woken) |
| Certificate fallback | Unit test of the order; real: `archipelago.gg` on a machine whose store held the expired certificate, from plain Python, where the third source was the one that worked. Inside Archipelago the first source, certifi, worked |
| Login, names across games, received items, hints, chat, refusals | Unit tests; a real local 0.6.8 server with three slots in two games |
| Hint request over an open and a short-lived session | Real local server |
| Launch plans for SM64, SOTN and Isaac | Unit tests; the installed copy's plans compared with the commands of the working scripts |
| Play through the page's own route: progress, "already running", "start again" | Unit test; real, with a harmless stand-in program, from button to "Running" and back |
| Bridge started, shared, closed; someone else's bridge left alone | Unit tests with stand-in processes |
| Running inside Archipelago 0.6.8 as an `.apworld` | Real, in the install it is used in: started by name, page served from the zip |
| Desktop shortcut, start to window in about five seconds | Real |
| Started from the Archipelago Launcher's window | Real: the entry shows with its icon, Open starts Archway in a process of its own, and the launcher's process stays until Archway exits |
| One copy at a time | Unit test; real: a second start brought the window forward and started nothing |
| Window closes when Archway exits | Real |
| Archway exits after its window is closed | Real, in a throwaway Edge profile: 5.3 s with `--idle-seconds 5` |
| Window size and position kept between runs, without creeping | Real, measured over three runs through Edge's debugging port in a throwaway profile; real shortcut, two runs |
| File and folder dialogs: in front, cancel, a path with non-ASCII characters | Real, driven with window messages |
| First run: room link, slots listed with profiles matched, set-up dialog | Real page against the stand-in web host |
| Page server access rules | Unit tests |

Not yet tested:

- Pressing Play on SM64, SOTN or Isaac inside Archway. Their plans are checked, not run, because that logs the slot in to a live room.
- Waking a really sleeping room through Archway. The stand-in web host covers the logic; the scripts did it on the real site.
- Anything on Linux or macOS. `system.py` has fallbacks there that have never run.

`tools/try_session.py` follows a room from the command line and is handy against a local server.

## Next steps worth taking

- **Fetch the patch file.** `room_status` lists a download per slot, and the web host writes the current address into the file as it serves it.
- **Files a profile needs in place.** The SM64 GameCube layout needs a config file in the game's settings folder; a profile could carry it and write it when missing.
- **Hint priorities.** `UpdateHint` lets the receiving slot mark a hint as priority, avoid or not needed.
- **A quieter probe.** `probe()` opens a bare TCP connection before the WebSocket one; the server logs the first as a rejected request. One WebSocket attempt would do.
- **More than one room**, and a room picker.
- **`archipelago://` links** as a launch method for clients that support them.
- **Linux and macOS.**

## Several rooms, and files from the room page

To the player a room is a multiworld. The side has two levels: the list of multiworlds, and inside one its games. `Hub.room_add` adds one and never changes the one shown. Which slots are one person's is told from their names (`players.py`: ZoeKH2 and ZoeSkul are Zoe), only to propose them: the page shows the slots before adding, and any can be picked by hand. The player chosen is remembered and put first the next time.

- The settings hold a list of rooms, each with its own address, seed and games. One is active, and the page only shows that one. A version 1 file is read as one room and copied to `archway.json.v1` before it is rewritten.
- Pasting a link to another multiworld adds a room. A typed address that turns out to be another multiworld's is refused, with "Add as new room" on offer. "Save anyway" on such an address forgets the old seed and link.
- Patch files are found through the room page's table (`/dl_patch/...`), not the API: its `/slot_file/...` links do not work for games the site does not know. A file is only saved if its manifest names the right slot. They go to `archway-files/<room id>/` next to the settings file.
- A profile setting called `patch` is what gets filled in. `"address": {"via": "ingame"}` marks a game where the player types the address; the page offers copy buttons.

## Setup checklists

- What each game needs is data: `archway/data/setup/<profile id>.json`, or `"setup"` in a player's own profile. `setup.py` lists the kinds of check. It only reads; it never installs or changes anything.
- Items Archway cannot see (a BIOS, a switch inside a game) are ticked by the player and kept per profile under `ticked` in the settings.
- A game added to another room takes over the paths it was given before, except the patch file.
- Not checked yet: whether an installed world is the same version the room was generated with.

## Games page

`library.py` lists every game Archway can help with, best source first: the hand-made profiles, the games that come with Archipelago (`data/recipes.json`), and the rest of the community's list (`data/catalog.json`) or any `.apworld`. For the last two the setup is worked out, not written:

- `worldfile.about` reads from the world how the game is started: a patch file ending means the patch is opened, a client in the Archipelago Launcher means that is started, and neither means the player connects in the game. It also reads which files the world asks for, by their names in `host.yaml`. As with the options, nothing of the world is run.
- `guide.py` reads the setup guide: the one the list links to, the world's own, or the repository's front page, whichever has a list of what is needed. The items under "Required Software" become the checklist. Known things get a check (a Steam game, a ROM in `host.yaml`, BizHawk, PopTracker); the rest the player ticks. A guide without such a list gives an item that says to read it.
- `library.recipe` puts both together as an ordinary profile, so rooms, Play and the checklist need nothing special.
- `library.choose` finds the right file where one author publishes many games together. If that is not clear, the page asks.

Everything is fetched only when the player presses a button, apart from a look for newer releases when a game's page is opened, at most every six hours. A download is checked against the digest GitHub gives. Archway puts a world file in `custom_worlds` only when asked; one that is there already is replaced only after a yes, since a running multiworld may need it, and is kept in `archway-games/replaced/`.

## Installing

`installs.py` gets what a setup item links to, when the player presses Install: PopTracker, its packs, mod loaders, mods and a game's own client. Sources are GitHub releases, a GitHub repository (packs without a release) and Thunderstore. It looks inside the download to decide where it belongs; its first lines list the layouts it knows. What it does not recognise it refuses, and changes nothing.

- Nothing that was downloaded is run. An installer or a separate client is unzipped into `archway-programs/`, and its item is done only when Play starts it or the player ticks it.
- Every file is noted in `archway-programs/installed.json` with its hash, and a file that was there before is kept. Take out removes them, puts the old ones back, and leaves what changed since.
- An item that is there already has no Install button, so mods somebody installed otherwise are never touched.
- For a game whose profile Archway made, an installed pack becomes its tracker, so Play opens it.

A profile's setup item can say more under `"install"`, or `false` where the player's own way is better.

## Host page

`host.py` keeps the yamls of the run being prepared in `archway-host/yamls` and gets them read by the hidden Archipelago (`helper.py`), with the generator's own functions, so what passes here passes there. Problems across yamls, such as two slots of one name, are found by Archway itself.

Generating runs `ArchipelagoGenerate` without a window, each try in a folder of its own. `explain` reads its output:

- a mistake in a yaml or a missing ROM fails every time: it stops at once;
- items that could not be placed are bad luck that another seed may not have: up to 10 tries;
- anything else gets another chance, until the same thing happened three times in a row.

If it still fails, every slot is generated alone, three at a time. Those that fail even then are named as the cause; if none does, the yamls leave too little room together. The result goes to `archway-host/output`. Archway never uploads it.

## Checks page

Which checks are in logic only the game's own world can tell, so `tracker.py` asks the player's Archipelago, which `helper.py` runs hidden with a world of ours in it (`data/tracker`, not shown in the launcher). That world drives the core of Universal Tracker, which rebuilds the slot's game and asks its logic. Universal Tracker is not part of Archway: it is downloaded from its own releases when the player presses "Set it up", and one that is there already is left alone.

- The helper connects to a port on 127.0.0.1 and proves with a one-time key that Archway started it. Then it is one JSON line per question: `start` a slot, `update` it with the items and open checks. It starts when a connected slot's Checks page is first opened, serves all slots, and exits when its connection closes: on disconnect, when another room is opened, or with Archway. It takes about 5 seconds to load and 270 MB.
- Some games tell their client all that is needed. The others need the yaml: `find_yaml` looks in Archway's own yamls and Archipelago's `Players` folder, or takes the file the player chose. The helper gets a copy for this one slot. Options left to `random` are filled in from the slot data where the game tells them, and are named on the page where it does not.
- The page warns when the tracker does not know some of the open checks (another yaml) or when the world's data differs from the room's (another version).
- Checked against the generator's own record of what is reachable when: two multiworlds with 18 different games, played through in simulation. In 14 of them every step was the same; in Metroid Prime, Stardew Valley, Super Mario 64 and Hollow Knight a few checks were listed a step early or late.

## Yaml maker

- `archway/data/options/<id>.json` holds each game's options, exported from a copy of Archipelago with `tools/build_options.py`: every world installed there, about 100. `index.json` lists them, and each is read when it is needed. Run the tool again when a world is updated. Players need neither Archipelago nor the world to make a yaml.
- `worldfile.py` reads the options of any other game out of its `.apworld`. A world is a program from the internet, so nothing of it is run or imported: its text is parsed and only plain values are worked out, with limits on size and time. An option that needs more is named on the page as "not on this form", and a list of allowed names that cannot be told is left unchecked and marked so. Checked against Archipelago itself on 19 custom worlds: about 1,000 options, none read wrong, 8 left to the file. The results are kept in `archway-options/` next to the settings file. A world file with only compiled code cannot be read.
- `yamltext.py` reads and writes the YAML 1.1 that Archipelago reads, without PyYAML. It refuses what it does not support rather than guess.
- `yamls.py` checks values against the options. What the form cannot show in an opened yaml (weights, triggers, item links) is written back as it was; comments are lost.
- Yamls are saved in `archway-yamls/` next to the settings file. A yaml opened from elsewhere is never changed.

## Launch test, 2026-12-29

Against a local `ArchipelagoServer` (`--host 127.0.0.1`), from a copy of Archipelago, with `LOCALAPPDATA` redirected: the KH2 Client keeps its progress in `%LOCALAPPDATA%\KH2AP`, shared by every copy on the PC.

- KH2 Client and Metroid Prime Client joined the room. SOTN and Isaac opened the right client with the right address, and stop there without the disc or the game.
- The file picker of a first start blocks the client long enough for its own connection attempt to time out. Pressing Connect afterwards works.
- Clients share one saved address, so prefilled ones are started at least 15 seconds apart.
- Real games: on 2026-12-29 the user started Monster Sanctuary and Kingdom Hearts 2 from Archway in their real room; both worked. The others have not been tried for real.
- Play copies the room's address to the clipboard once the room has answered, in case the game or client asks for it.

## Trackers

- Six games have a PopTracker pack: SM64, SOTN, KH2, Monster Sanctuary, CrossCode and Metroid Prime. All six opened from Archway.exe against the local room, joined as the right slot and showed their map (PopTracker 0.36.0).
- The window title is `PopTracker - <game_name>-<variant name>`, with `game_name` from the pack's manifest, not the pack's own name.
- A setting of kind `choice` holds the layout (the pack's variant). An unknown value falls back to the default.
- "Tracker only" works before the game itself is set up.
- One PopTracker can serve all games; several windows share its settings file, so they remember one window position between them.

## History and log

- `history.py` keeps each multiworld's feed and the state of the player's slots in `archway-history/`, named by seed.
- `sitelog.py` reads the web host's public tracker API: every item received, by whom it was found and where. That is every check done, so anyone with the room link gets the full log. It logs nobody in. (Checked on a real room: 1085 items, the same set as the 1085 checks done.)
- The site gives no times. An item carries the time Archway first saw it, marked "by" after a gap of over 10 minutes.
- "New" means first seen since the last time Archway looked before it was started.
- Of things first seen together the site only tells the order in which each slot received its own. The slots are laid side by side from first to last, which is near the real order but not exact.
- A find heard while connected replaces the site's copy of it in the log, since its time is exact.
- The site renews its tracker once a minute. Archway asks once a minute while its window is open, and every two minutes while the log is live.
- The live log gets every line as the server sends it. A connection that was up is never given up: it is tried again after 2 seconds, then less and less often up to once a minute, and Archway looks whether the room moved. A server that is silent for 50 seconds, pings included, counts as gone. When reconnecting, a slot is only logged in if the same multiworld answers, since the site reuses ports.

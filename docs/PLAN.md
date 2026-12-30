# Archway plan

Draft, 2026-12-29. Nothing here is built yet. Items marked **test** come from reading source and guides, and have not been tried.

## Goal

**Make first-time setup of a game easy, and make it really easy to start a game and just play** (restated by the user on 2026-12-29).

- Work beside Archipelago's client, PopTracker and the website. Do not rebuild what they do well.
- Log and hints are concise and look like the Archipelago client.
- **For:** one friend group, on Windows.
- **Rooms:** hosted on archipelago.gg. One person generates.
- **Not a focus:** generating, hosting, Linux and Mac.
- **Look:** games with covers down the side; a game's page is its setup list, then Play.
- **Code:** contributed to github.com/Aeronyx/Archway.

## How it works for a friend

1. Install Archway. It finds Archipelago, or links to it.
2. Pick a game, fill in the options, save the yaml and send it to whoever generates.
3. Open the group file that person sends back, and pick their own slots.
4. Work through a short checklist for each game. Each item has a link and, where possible, a "Get it for me" button.
5. Press Play. Archway opens the tracker, client and game.
6. Watch checks and hints for all of their slots in one window.

## Design

### Own app, Archipelago underneath
Archway runs by itself instead of inside the Archipelago Launcher. It starts Archipelago's own programs for patching and game clients, so those clients keep their own windows.

### Helper world
A small `archway.apworld` goes in `custom_worlds`. Archway asks it for the installed worlds, their versions, yaml options, clients, patch types and settings. The answer is saved and refreshed only when worlds change, because loading them all takes a few seconds. **Test**

### Group file
The generator exports one small file from Archway. It holds:
- the room link and slot list
- the exact version of each world, with its download link and checksum
- the matching mod and tracker versions

It never holds ROMs, game files or passwords. Friends open it and Archway compares it with their PC. This matters because versions must match: SOTN refuses to patch on a mismatch, and the newest Stardew mod is a prerelease for a different world.

### Finding worlds
The community sheet ("Playable Worlds") is the catalogue: 399 worlds marked Stable, 369 of them with a GitHub releases link. Stable ones show first and unstable ones stay hidden unless asked for. Skul is not on the sheet, so its links are built in.

### Downloads
- Archway always shows the official link. Fetching is a separate button.
- It names the file and source, checks the checksum when one is published, and keeps the previous version.
- It never fetches ROMs, BIOS files or games.
- Worlds and mods can run any code, so Archway only fetches from links in the group file, the sheet or a built-in profile.

### Rooms
Several rooms can be saved, each with its own games. This also fixes the current bug where typing a new address keeps the old multiworld's identity and blocks Play.

The site's room API appears to give a dead download link for custom games such as SOTN and Metroid Prime. The room page has the working one, so Archway should read that. **Test**

## The nine games

| Game | Archway can do | Player does | Tracker |
|---|---|---|---|
| Metroid Prime | Patch, start client and emulator, connect | Supply ISO, set emulator once | PopTracker, current |
| SOTN | Patch, start client and BizHawk, connect | Supply disc files and PS1 BIOS | PopTracker, use the Michpem pack |
| Monster Sanctuary | Install mod, update the port in existing saves (**test**) | Type room details once | PopTracker, matches our version |
| Stardew Valley | Install SMAPI and the 7.x mod, launch | Type room details once per farm | Pack is from 2023; use Archway's list |
| CrossCode | Install loader, mod and its dependencies | Type room details once | PopTracker, current |
| SM64 | Launch and connect; maybe run the build (**test**) | Supply ROM, install MSYS2, build once | PopTracker |
| Isaac | Open Workshop page, check the mod, start client | Subscribe, enable mod, paste one link | None found; client has a map tab |
| Kingdom Hearts 2 | Fetch OpenKH, place the seed (**test**), start client | OpenKH setup, build each seed, connect | PopTracker, current |
| Skul | Install BepInEx and SkulAPMod | Type room details | None found; use Archway's list |

Where a player must type details, Archway shows copy buttons for address, slot and password.

## Steps

Each step is one or more small pull requests, and each leaves Archway working.

### 0. Prove the risky parts
- Helper world can report options and settings from the installed Archipelago.
- Patch files for custom games download from a real room.
- SM64 builds from a script.
- KH2 seeds can be placed without the Mod Manager window.

**Done when** each has a yes or no. A no changes the plan before anything is built on it.

### 1. Own app and rooms
- Windows app that starts without the Archipelago Launcher.
- Several rooms, room-link import, slot picker, automatic patch download.
- Fix the changed-address bug.
- Pass the address straight to clients that accept it. For the rest, fill it in one game at a time, so two launches cannot mix.

**Done when** a friend can paste a room link and see their games with patches ready.

### 2. Setup and matching versions
- Group file export and import.
- Checklist for each game, with links and "Get it for me".
- World install, version match and rollback.

**Done when** a PC with only Archipelago installed reaches "ready" for Metroid Prime.

### 3. The nine games
- First: Metroid Prime, SOTN, Monster Sanctuary, Stardew Valley, CrossCode.
- Then: SM64, Isaac, Kingdom Hearts 2.
- Then: Skul.

**Done when** each game has been started from Archway, joined a real room and sent a check.

### 4. Yaml maker
- Form built from each world's real options, with search, descriptions and saved presets.
- Open and edit existing yamls without losing advanced settings.
- Check the yaml against the installed world before saving.

**Done when** the nine current yamls open, save and still generate.

### 5. Checks, hints and trackers
- Checks as they happen, across all slots, with history kept after closing.
- Request a hint by item name, see its cost, set its priority and see whether it is found.
- Tracker packs installed and opened with the right slot.
- A list of checked and remaining locations for games with no good pack.

**Done when** a player can follow a whole session without the Text Client.

### 6. Wider and nicer
- Any Stable world from the sheet, using what the helper reports.
- Game art and a library view.

## Next: more games (chosen by the user 2026-12-29)

1. **Yaml maker for every installed world.** `_sandbox/export.json` already holds the options of all 101 worlds, so this needs no new downloads. Keep the nine as they are; pack the rest compressed.
2. **Full support in small batches.** Per game: profile, setup checklist, tracker pack, launch test against a local room. Same steps as the first nine. The user picks each batch.
3. **Everything else** keeps the generic profiles (client name, patch file, or connects in the game).
4. New worlds are not installed in the user's Archipelago until the current multiworld is over.

Later, not decided: Archway fetching downloads itself, Windows notifications, contributing to Aeronyx/Archway. Their own notes ask for a plain page, so show them the new look before offering it.

## Decided

- Replacing the Archipelago launcher is not a goal. Working alongside it is fine; easier play is what matters.
- Skul uses Jeffdev-SkulAPMod 1.0.0 with BepInExPack_Skul 5.4.2100, the Thunderstore defaults (found on the user's PC, enabled).
- Monster Sanctuary stays on Gtaray's 1.3.7, which is what the user has installed.
- Pictures come from the player, Steam or IGDB, without keys; no artwork is shipped with Archway or put in the repository.
- No automatic version matching (checked 2026-12-29). The website runs whatever was generated, so versions only matter on each player's PC, and most games check that themselves: SOTN refuses to patch, the CrossCode mod refuses a newer world, the Isaac client and mod compare versions. Stardew's 7.x rule is in its setup checklist. Three multiworlds (24 slots) and 15 logs on the user's PC show no version error. Reconsider if a friend runs into one.
- Archipelago stays on 0.6.7 until the current multiworld ends. Until then nothing in its folder, or in the user's KH2, Monster Sanctuary and Skul installs, is changed. All tests run on a separate copy.

## Test results, 2026-12-29 (on a copy of Archipelago 0.6.7, in _sandbox, which must stay out of the repo)

- Custom game patches: use the room page's /dl_patch/ links. The API's /slot_file/ links answer "Game download not supported" for SOTN and Metroid Prime. KH2 works with both, but only /dl_patch/ fills in the server.
- Helper world: works. Export took about 22 s including startup, 1.9 MB, 101 worlds, no errors. It covers every option used in the nine yamls. Read path settings with object.__getattribute__, or a missing file opens a picker and hangs. Option names can differ only by case.
- KH2: extracting the seed to mods\kh2\<zip name>\ matches the installed seed (all but archipelago.json). Enabling it is untested, and building still needs Mod Manager; OpenKH ships no command-line builder.
- SM64: Aeronyx's existing Archway setup is proven; it has been in use for the whole current multiworld (confirmed by the user). Keep the sm64ex profile and `hub/SM64/build-sm64.cmd` as they are; do not write another build script.

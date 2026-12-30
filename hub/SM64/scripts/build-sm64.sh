#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# Builds the Archipelago Super Mario 64 PC port (N00byKing/sm64ex, branch
# "archipelago") with the options chosen for this multiworld:
#   make flags : -j8 BETTERCAMERA=1 NODRAWINGDISTANCE=1
#   patches    : 60fps_ex.patch, nonstop_mode_always_enabled.patch (already applied)
# Move randomization stays supported: this is the stock "archipelago" branch,
# with no Extended Moveset patch and not the nomoverando test branch.
#
# Usage: build-sm64.sh [path-to-rom]
#   With no argument it uses the first .z64/.n64/.v64 found in the "rom" folder.
#
# Folder layout (HUB = the hub folder of this repository):
#   HUB/SM64/scripts/build-sm64.sh   this file
#   HUB/SM64/msys64                  MSYS2 with the build toolchain
#   HUB/SM64/builds/sm64ap           git clone of the game source, patches applied
#   HUB/SM64/rom                     your ROM goes here
# ---------------------------------------------------------------------------
set -u

SELF=$(cygpath -u "$0")
ROOT=$(cd "$(dirname "$SELF")/.." && pwd)     # HUB/SM64
HUB=$(cd "$ROOT/.." && pwd)
ROOT_WIN=$(cygpath -m "$ROOT")                 # the same folder as D:/... for Windows programs
BUILD_NAME=sm64ap
SRC="$ROOT/builds/$BUILD_NAME"
ROM_DIR="$ROOT/rom"
MAKE_FLAGS="-j8 BETTERCAMERA=1 NODRAWINGDISTANCE=1"
LOG="$HUB/_logs/sm64_build.log"
mkdir -p "$HUB/_logs"
LAUNCHER_CFG="$ROOT/Launcher/SM64APLauncher_config.json"

export CC=/mingw64/bin/gcc
export CXX=/mingw64/bin/g++

say() { printf '\n=== %s ===\n' "$*"; }

# --- 1. locate the ROM ------------------------------------------------------
rom_in="${1:-}"
if [ -n "$rom_in" ]; then
  rom_in=$(cygpath -u "$rom_in")
else
  rom_in=$(find "$ROM_DIR" -maxdepth 1 -type f \( -iname '*.z64' -o -iname '*.n64' -o -iname '*.v64' \) ! -name 'baserom.*.z64' | head -n1)
  [ -z "$rom_in" ] && rom_in=$(find "$ROM_DIR" -maxdepth 1 -type f -name 'baserom.*.z64' | head -n1)
fi
if [ -z "$rom_in" ] || [ ! -f "$rom_in" ]; then
  echo "No ROM found."
  echo "Put your Super Mario 64 (USA) ROM into $(cygpath -w "$ROM_DIR")"
  echo "(or drag the ROM file onto build-sm64.cmd) and run this again."
  exit 2
fi
say "ROM: $rom_in"

# --- 2. verify it, fixing byte order if it is a .n64/.v64 dump ----------------
region=$(python3 - "$rom_in" "$ROM_DIR" <<'PY'
import hashlib, os, sys
src, out_dir = sys.argv[1], sys.argv[2]
KNOWN = {
    "9bef1128717f958171a4afac3ed78ee2bb4e86ce": "us",
    "8a20a5c83d6ceb0f0506cfc9fa20d8f438cafe51": "jp",
}
data = bytearray(open(src, "rb").read())
magic = bytes(data[:4])
if magic == b"\x80\x37\x12\x40":
    fmt = "z64 (big-endian, correct format)"
elif magic == b"\x37\x80\x40\x12":
    fmt = "v64 (byte-swapped) -> converted to z64"
    data[0::2], data[1::2] = data[1::2], data[0::2]
elif magic == b"\x40\x12\x37\x80":
    fmt = "n64 (little-endian) -> converted to z64"
    data[0::4], data[1::4], data[2::4], data[3::4] = data[3::4], data[2::4], data[1::4], data[0::4]
else:
    sys.stderr.write("This file does not look like an N64 ROM (unknown header).\n")
    print("bad"); sys.exit(0)
sha1 = hashlib.sha1(data).hexdigest()
sys.stderr.write(f"format : {fmt}\nsize   : {len(data)} bytes\nsha1   : {sha1}\n")
region = KNOWN.get(sha1)
if not region:
    sys.stderr.write("This is NOT the supported Super Mario 64 ROM.\n"
                     "Needed: Super Mario 64 (USA), 8,388,608 bytes,\n"
                     "        SHA-1 9bef1128717f958171a4afac3ed78ee2bb4e86ce\n"
                     "(Europe and Shindou versions are not supported.)\n")
    print("bad"); sys.exit(0)
dst = os.path.join(out_dir, f"baserom.{region}.z64")
if os.path.abspath(dst) != os.path.abspath(src) or not os.path.exists(dst):
    open(dst, "wb").write(data)
sys.stderr.write(f"verified: Super Mario 64 ({region.upper()})\n")
print(region)
PY
)
if [ "$region" != "us" ] && [ "$region" != "jp" ]; then
  echo "ROM check failed - nothing was built."
  exit 3
fi

# --- 3. compile ---------------------------------------------------------------
cp "$ROM_DIR/baserom.$region.z64" "$SRC/baserom.$region.z64" || exit 4
cd "$SRC" || exit 4
say "Compiling (make $MAKE_FLAGS VERSION=$region) - this takes a few minutes"
echo "Full log: $(cygpath -w "$LOG")"
make $MAKE_FLAGS VERSION="$region" > "$LOG" 2>&1 &
make_pid=$!
while kill -0 "$make_pid" 2>/dev/null; do
  sleep 10
  printf '  ... %s lines of build output so far\n' "$(wc -l < "$LOG")"
done
wait "$make_pid"
rc=$?
exe="$SRC/build/${region}_pc/sm64.$region.f3dex2e.exe"
if [ $rc -ne 0 ] || [ ! -f "$exe" ]; then
  say "BUILD FAILED (make exit $rc)"
  grep -nE 'error|Error' "$LOG" | tail -n 25
  exit 5
fi

# --- 4. register the build with SM64AP-Launcher -------------------------------
# An older setup kept the slot name and room address in connection.cmd. Archway passes them itself.
CONN="$HUB/connection.cmd"
[ -f "$CONN" ] || CONN=/dev/null
SLOT=$(tr -d '\r' < "$CONN" | sed -n 's/^set "SLOT_SM64=\(.*\)"$/\1/p' | head -n1)
AP_HOST_NOW=$(tr -d '\r' < "$CONN" | sed -n 's/^set "AP_HOST=\(.*\)"$/\1/p' | head -n1)
python3 - "$LAUNCHER_CFG" "$region" "$MAKE_FLAGS" "$ROOT_WIN" "$SLOT" "$AP_HOST_NOW" <<'PY'
import json, os, sys
cfg_path, region, flags, root, slot, host = sys.argv[1:7]
os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
try:
    cfg = json.load(open(cfg_path))
except Exception:
    cfg = {}
cfg.setdefault("advanced", True)
cfg["msys_path"] = f"{root}/msys64"
cfg["default_build_root"] = f"{root}/builds"
roms = cfg.setdefault("rom_paths", {"us": "_None", "jp": "_None"})
roms[region] = f"{root}/rom/baserom.{region}.z64"
cfg.setdefault("builds", {})["sm64ap"] = {
    "repo": "https://github.com/N00byKing/sm64ex",
    "branch": "archipelago",
    "directory": f"{root}/builds",
    "region": region.upper(),
    "make_flags": flags,
    "patches": [
        f"{root}/builds/sm64ap/enhancements/60fps_ex.patch",
        f"{root}/builds/sm64ap/enhancements/nonstop_mode_always_enabled.patch",
    ],
    "launch_opts": f"--sm64ap_name {slot} --sm64ap_ip {host}",
}
json.dump(cfg, open(cfg_path, "w"), separators=(",", ":"))
PY

say "BUILD OK"
echo "Game: $(cygpath -w "$exe")"
echo "In Archway, choose this file under Super Mario 64."
exit 0

#!/usr/bin/env bash
# Assemble the isolated runtime for the source-built VBSP/VVIS/VRAD tools.
#
# Nothing here writes to the retail Portal 2 install or to the game's own bin: the tools get
# their own bin (build_macos/tools/bin), and their game data is copied into a separate content
# tree (build_macos/tools/game) that can be written to by a compile.
#
# Game data (FGDs, lights.rad, detail VBSP, instance VMFs, maps, search-path material trees) is
# copied from the retail install. Steam holds most materials/models inside VPKs that only the
# engine reads; the tools need loose files, so materials are resolved through a checked-in
# minimal set under tools/map_tools_materials/ instead.
#
# Usage: ./setup-map-tools.sh [--game-data DIR]
#   --game-data  the folder holding portal2/ and bin/. Defaults to $PORTAL2_DIR, then ~/portal2,
#                where tools/assets.py unpacks the retail files.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
TOOLS_DIR="$ROOT_DIR/build_macos/tools"
TOOLS_BIN="$TOOLS_DIR/bin"
GAME_DIR="$TOOLS_DIR/game"
DATA_DIR="$GAME_DIR/portal2"
GAME_BIN="$ROOT_DIR/build_macos/game/bin"

GAME_DATA="${PORTAL2_DIR:-$HOME/portal2}"
while [ $# -gt 0 ]; do
  case "$1" in
    --game-data) GAME_DATA="$2"; shift 2 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

if [ ! -d "$GAME_DATA/portal2" ]; then
  echo "No Portal 2 files in $GAME_DATA. See tools/assets.py, or pass --game-data." >&2
  exit 1
fi

for tool in vbsp vvis vrad vvis_dll.dylib vrad_dll.dylib; do
  if [ ! -f "$TOOLS_BIN/$tool" ]; then
    echo "Missing $TOOLS_BIN/$tool. Build the tools first:" >&2
    echo "  python3 build_macos.py map_tools" >&2
    exit 1
  fi
done

mkdir -p "$GAME_DIR" "$DATA_DIR" "$TOOLS_BIN"

# Game runtime modules the tools load by name. The tools also link libtier0/libvstdlib, which are
# taken from the same bin so the whole runtime shares one copy of each.
for module in libtier0.dylib libvstdlib.dylib libtogl.dylib filesystem_stdio.dylib materialsystem.dylib \
              shaderapiempty.dylib vphysics.dylib; do
  if [ ! -f "$GAME_BIN/$module" ]; then
    echo "Missing $GAME_BIN/$module. Build it first: python3 build_macos.py vphysics materialsystem shaderapiempty" >&2
    exit 1
  fi
  cp -p "$GAME_BIN/$module" "$TOOLS_BIN/$module"
done

# gameinfo.txt is the tools' description of the game data. Written, not copied: it points only at
# the isolated content tree.
cat > "$DATA_DIR/gameinfo.txt" <<'GAMEINFO'
"GameInfo"
{
	game		"PORTAL 2 (native map tools)"
	title		"PORTAL 2"
	GameData	"portal2.fgd"
	InstancePath	"maps/instances/"
	gamelogo	1

	FileSystem
	{
		SteamAppId				620
		ToolsAppId				211

		SearchPaths
		{
			Game				|gameinfo_path|.
		}
	}
}
GAMEINFO

# Game data the tools read: FGDs and lights.rad come from the install's bin (where the engine
# looks for them), detail VBSP files and instances from sdk_content.
cp -p "$GAME_DATA"/bin/base.fgd "$GAME_DATA"/bin/portal.fgd "$GAME_DATA"/bin/portal2.fgd \
      "$GAME_DATA"/bin/halflife2.fgd "$DATA_DIR/"
cp -p "$GAME_DATA/portal2/lights.rad" "$DATA_DIR/"

rm -rf "$DATA_DIR/maps"
mkdir -p "$DATA_DIR/maps/instances"
if [ -d "$GAME_DATA/sdk_content/maps/instances/p2editor" ]; then
  cp -R "$GAME_DATA/sdk_content/maps/instances/p2editor" "$DATA_DIR/maps/instances/p2editor"
fi
if [ -d "$GAME_DATA/sdk_content/maps/instances/portal2" ]; then
  cp -R "$GAME_DATA/sdk_content/maps/instances/portal2" "$DATA_DIR/maps/instances/portal2"
fi

for detail in detail.vbsp detail_test.vbsp detail_sp_metal.vbsp; do
  if [ -f "$GAME_DATA/portal2/$detail" ]; then cp -p "$GAME_DATA/portal2/$detail" "$DATA_DIR/"; fi
done

# Loose search-path content (materials/, models/) is small in the install; copy it so the tools
# never open a file inside the retail tree.
for tree in materials models scripts resource; do
  if [ -d "$GAME_DATA/portal2/$tree" ]; then
    rm -rf "$DATA_DIR/$tree"
    cp -R "$GAME_DATA/portal2/$tree" "$DATA_DIR/$tree"
  fi
done

# Minimal loose materials for compile tests. The install keeps its real materials in VPKs, which
# only the engine reads.
if [ -d "$ROOT_DIR/tools/map_tools_materials" ]; then
  cp -R "$ROOT_DIR/tools/map_tools_materials/." "$DATA_DIR/materials/"
fi

echo "Map tool runtime ready:"
echo "  bin:  $TOOLS_BIN"
echo "  game: $GAME_DIR  (game data copied from $GAME_DATA)"

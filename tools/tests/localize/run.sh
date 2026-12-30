#!/bin/bash
# Builds and runs the ILocalize public-interface test against bin/localize.dylib.
# Usage: tools/tests/localize/run.sh [path/to/localize.dylib]
# Exit code is the test's failure count. No game launch and no other target build.
# Generated files (executable, ICvar slot, debug symbols) go to .amp/in/localize-tests.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
SRC="$ROOT/tools/tests/localize"
BIN="$ROOT/build_macos/game/bin"
OUTDIR="$ROOT/.amp/in/localize-tests"
OUT="$OUTDIR/localize_format_test"
LIB="${1:-$BIN/localize.dylib}"
SDK="$(xcrun --sdk macosx --show-sdk-path)"

DEFINES=(GNUC POSIX _POSIX COMPILER_GCC _OSX OSX PLATFORM_OSX PLATFORM_64BITS X64BITS
         PLATFORM_POSIX USE_SDL NDEBUG _DLL_EXT=.dylib NO_CEG PORTAL2 USE_POSIX_MMAP)
INCLUDES=("$ROOT/compat/arm" "$ROOT/build_macos/compat_inc" "$ROOT/common" "$ROOT/public" "$ROOT/public/tier0" "$ROOT/public/tier1")

flags=(-arch arm64 -isysroot "$SDK" -O1 -g -fno-strict-aliasing -fpermissive -std=gnu++11
       -Wno-deprecated-declarations -Wno-unused-value -Wno-format)
for d in "${DEFINES[@]}"; do flags+=("-D$d"); done
for i in "${INCLUDES[@]}"; do flags+=("-I$i"); done

mkdir -p "$OUTDIR"

# Link the engine's own static tier1 so KeyValues semantics are unchanged. The test has no
# AppSystemDict, so it provides the ICvar slot that tier1's ConVar helpers reference.
cat > "$OUTDIR/localize_cvar_slot.cpp" <<'CPP'
#include "icvar.h"
ICvar *g_pCVar = NULL;
CPP
clang++ "${flags[@]}" "$SRC/localize_format_test.cpp" "$OUTDIR/localize_cvar_slot.cpp" \
	"$ROOT/build_macos/lib/libtier1.a" "$ROOT/build_macos/lib/libmathlib.a" \
	"$BIN/libtier0.dylib" "$BIN/libvstdlib.dylib" \
	-liconv -Wl,-rpath,"$BIN" -o "$OUT"

DYLD_LIBRARY_PATH="$BIN" "$OUT" "$LIB"

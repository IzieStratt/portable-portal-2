#!/usr/bin/env bash
# Fetch ccache's own Windows program, which caches Visual C++ under Wine for the 32-bit target.
# Usage: tools/windows/setup-ccache.sh   after setup-toolchain.sh (needs curl, 7z)
set -euo pipefail
# newer releases have no 32-bit program, and the build's wine folder runs no other
NAME=ccache-4.11.2-windows-i686
SHA256=35f24adcff64a95a99eafcfe5b0a0a4c69fba950825091ba82a9984d90ebae84
OUT="$(cd "$(dirname "$0")/../.." && pwd)/build_windows/toolchain"
[ -e "$OUT/ready" ] || { echo "run tools/windows/setup-toolchain.sh first" >&2; exit 1; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
curl -fsSL --retry 3 -o "$TMP/ccache.zip" "https://github.com/ccache/ccache/releases/download/v4.11.2/$NAME.zip"
echo "$SHA256  $TMP/ccache.zip" | sha256sum -c -
7z x -y -o"$TMP" "$TMP/ccache.zip" >/dev/null
mkdir -p "$OUT/ccache"
cp "$TMP/$NAME/ccache.exe" "$OUT/ccache/"
echo "ccache ready in $OUT/ccache"

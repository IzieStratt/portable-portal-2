#!/usr/bin/env bash
# Install Emscripten 7.0.5 in build_browser/toolchain. Pass --chrome to add the Chrome that the tests use.
# Usage: browser/setup.sh [--chrome]   (needs curl, python3 and node)
set -euo pipefail
OUT="$(cd "$(dirname "$0")/.." && pwd)/build_browser/toolchain"
RELEASE=0c579737e35d4ae5609d3984dbda51ac113f7dff
CHROME=159.0.8154.112
case "$(uname -sm)" in
  "Darwin arm64") EMSCRIPTEN=mac/$RELEASE/wasm-binaries-arm64.tar.xz
    EMSCRIPTEN_SHA256=a62346f3b926c82133d6ffea9c82b79532e6ba26de3c3a99bc61dbeb74e3dbbc
    CHROME_BUILD=mac-arm64 CHROME_SHA256=5e17989f49537c43cc79c976d395f59fdae24d3e5c819922fd7ead662d9ad743 ;;
  "Linux x86_64") EMSCRIPTEN=linux/$RELEASE/wasm-binaries.tar.xz
    EMSCRIPTEN_SHA256=7f9040402eddaa48a673ba1d4268a83b3271222fe6534d7d579f8607e715ebd0
    CHROME_BUILD=linux64 CHROME_SHA256=6b10f4a9d82f26bff4c2ad4884f3ff955245de7cd8c9ec0745eee485fdd2f4eb ;;
  *) echo "no pinned Emscripten for $(uname -sm)" >&2; exit 1 ;;
esac

mkdir -p "$OUT"
TMP="$(mktemp -d "$OUT/setup.XXXX")"
trap 'rm -rf "$TMP"' EXIT
fetch() {
  curl -fsSL --retry 3 -o "$TMP/$1" "$2"
  echo "$3  $TMP/$1" | shasum -a 256 -c -
}

if [ ! -e "$OUT/install/ready" ]; then
  fetch emscripten.tar.xz "https://storage.googleapis.com/webassembly/emscripten-releases-builds/$EMSCRIPTEN" "$EMSCRIPTEN_SHA256"
  rm -rf "$OUT/install"
  tar -xJf "$TMP/emscripten.tar.xz" -C "$OUT"
  cat > "$OUT/install/emscripten/.emscripten" <<CONFIG
LLVM_ROOT = '$OUT/install/bin'
BINARYEN_ROOT = '$OUT/install'
NODE_JS = '$(command -v node)'
CONFIG
  # emscripten checks each library that it downloads against a checksum of its own
  "$OUT/install/emscripten/embuilder" build sdl2-mt freetype zlib libjpeg libpng bzip2
  touch "$OUT/install/ready"
fi

if [ "${1:-}" = --chrome ] && [ ! -e "$OUT/chrome" ]; then
  fetch chrome.zip "https://storage.googleapis.com/chrome-for-testing-public/$CHROME/$CHROME_BUILD/chrome-$CHROME_BUILD.zip" "$CHROME_SHA256"
  unzip -q "$TMP/chrome.zip" -d "$TMP"
  mv "$TMP/chrome-$CHROME_BUILD" "$OUT/chrome"
fi
echo "toolchain ready in $OUT"

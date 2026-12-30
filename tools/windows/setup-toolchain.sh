#!/usr/bin/env bash
# Unpack Visual C++ 2010 SP1 and the Windows headers from Microsoft's Windows SDK 7.1 image and its compiler
# update, keep a second copy of the compiler from before the update, and fetch SDL2 and the source of zlib and
# libpng.
# Usage: tools/windows/setup-toolchain.sh   (needs curl, 7z, msiextract)
set -euo pipefail
ISO_URL=https://download.microsoft.com/download/F/1/0/F10113F5-B750-4969-A255-274341AC6BCE/GRMSDK_EN_DVD.iso
ISO_SHA256=27cb38f76095c0acb9b558109f8693b39cbceb796856c15bd575f9e9d0b316c3
SP1_URL=https://download.microsoft.com/download/7/5/0/75040801-126C-4591-BCE4-4CD1FD1499AA/VC-Compiler-KB2519277.exe
SP1_SHA256=46497a249dac03f8a6d6b4f4a737546246752ca751ae16c34127a1d784232645
OUT="$(cd "$(dirname "$0")/../.." && pwd)/build_windows/toolchain"
[ -e "$OUT/ready" ] && [ -e "$OUT/vc-rtm" ] && [ -e "$OUT/zlib-1.2.5" ] && [ -e "$OUT/libpng-1.5.2" ] && { echo "toolchain already in $OUT"; exit 0; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
fetch() {
  curl -fsSL --retry 3 -o "$TMP/$1" "$2"
  echo "$3  $TMP/$1" | sha256sum -c -
}
mkdir -p "$OUT"

if [ ! -e "$OUT/vc/include/ammintrin.h" ] || [ ! -e "$OUT/vc-rtm" ]; then
  fetch sdk.iso "$ISO_URL" "$ISO_SHA256"
  fetch sp1.exe "$SP1_URL" "$SP1_SHA256"
  7z x -y -o"$TMP/iso" "$TMP/sdk.iso" >/dev/null
  for msi in vc_stdx86/vc_stdx86 WinSDKBuild/WinSDKBuild_x86 WinSDKWin32Tools/WinSDKWin32Tools_x86 WinSDKTools/WinSDKTools_x86; do
    msiextract -C "$TMP/x" "$TMP/iso/Setup/$msi.msi" >/dev/null
  done
  # retail's protobuf was compiled before the update, so build.py needs that compiler too
  msiextract -C "$TMP/rtm" "$TMP/iso/Setup/vc_stdx86/vc_stdx86.msi" >/dev/null
  # the update has the same folders, with newer files
  7z x -y -o"$TMP/sp1" "$TMP/sp1.exe" >/dev/null
  msiextract -C "$TMP/x" "$TMP/sp1/vc_stdx86.msi" >/dev/null

  # ninja does not notice a new compiler
  rm -rf "$OUT/vc" "$OUT/vc-rtm" "$OUT/sdk" "$(dirname "$OUT")/obj"
  mv "$TMP/x/Program Files/Microsoft SDKs/Windows/v7.1" "$OUT/sdk"
  for compiler in x:vc rtm:vc-rtm; do
    from="$TMP/${compiler%:*}" to="$OUT/${compiler#*:}"
    mv "$from/Program Files/Microsoft Visual Studio 10.0/VC" "$to"
    cp "$from/Program Files/Microsoft Visual Studio 10.0/Common7/IDE"/{ms*.dll,mspdbsrv.exe} "$from/Win/System/msvcr100.dll" "$to/bin/"
  done
  # cvtres.exe wants the .NET copy of the same runtime
  cp "$OUT/vc/bin/msvcr100.dll" "$OUT/vc/bin/msvcr100_clr0400.dll"
  # the update omits this header, and nothing here uses it
  touch "$OUT/vc/include/ammintrin.h"
fi

if [ ! -e "$OUT/zlib-1.2.5" ]; then
  # build.py compiles it, to the same code as the zlib.lib that Valve committed
  fetch zlib.tar.gz https://zlib.net/fossils/zlib-1.2.5.tar.gz \
    6064e52e513facb0fbb7998c6413406cf253cfb986063d68f4771c2bf7a3f958
  tar -xzf "$TMP/zlib.tar.gz" -C "$OUT"
fi

if [ ! -e "$OUT/libpng-1.5.2" ]; then
  # the version of the libpng.lib that Valve committed
  fetch libpng.tar.gz https://downloads.sourceforge.net/project/libpng/libpng15/older-releases/1.5.2/libpng-1.5.2.tar.gz \
    1ed281810348dbb61d02465c0dff854c17b826f5c5d76cce32bc0e6adca02156
  tar -xzf "$TMP/libpng.tar.gz" -C "$OUT"
fi

if [ ! -e "$OUT/lib/SDL2.lib" ]; then
  # the same version as in setup-toolchain-x64.sh
  fetch sdl2.zip https://github.com/libsdl-org/SDL/releases/download/release-2.32.10/SDL2-devel-2.32.10-VC.zip \
    af347939395a58b365846aaea27391e69f9ec9d4dd650d6ac40802159b418a6e
  7z x -y -o"$TMP/sdl2" "$TMP/sdl2.zip" >/dev/null
  mkdir -p "$OUT/include" "$OUT/lib" "$OUT/bin"
  cp -r "$TMP"/sdl2/*/include "$OUT/include/SDL2"
  cp "$TMP"/sdl2/*/lib/x86/SDL2.dll "$OUT/bin/"
  cp "$TMP"/sdl2/*/lib/x86/SDL2.lib "$OUT/lib/"
fi
touch "$OUT/ready"
echo "toolchain ready in $OUT"

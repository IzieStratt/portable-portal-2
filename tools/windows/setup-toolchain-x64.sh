#!/usr/bin/env bash
# Fetch Microsoft's headers and libraries for 64-bit Windows, plus D3DX, SDL2 and zlib.
# Running this accepts the license of the Microsoft Visual C++ Build Tools and the Windows SDK.
# Usage: tools/windows/setup-toolchain-x64.sh   (needs curl, 7z, clang, lld)
set -euo pipefail
OUT="$(cd "$(dirname "$0")/../.." && pwd)/build_windows_x64/toolchain"
[ -e "$OUT/ready" ] && { echo "toolchain already in $OUT"; exit 0; }

case "$(uname -m)" in
  aarch64) XWIN=aarch64-unknown-linux-musl XWIN_SHA256=6d56d28537a86f37aa3d041318898f25ee3100c6b6ec332ad873c28faf37be23 ;;
  x86_64) XWIN=x86_64-unknown-linux-musl XWIN_SHA256=d870eb4b2f390878af6da1ccd3cf321d22fcb72720984853b4be732ae597fc88 ;;
  *) echo "no xwin build for $(uname -m)" >&2; exit 1 ;;
esac

# xwin moves files into $OUT, which only works inside one file system
mkdir -p "$(dirname "$OUT")"
TMP="$(mktemp -d "$(dirname "$OUT")/setup.XXXX")"
trap 'rm -rf "$TMP"' EXIT
fetch() {
  curl -fsSL --retry 3 -o "$TMP/$1" "$2"
  echo "$3  $TMP/$1" | sha256sum -c -
}
fetch xwin.tar.gz "https://github.com/Jake-Shadle/xwin/releases/download/0.10.0/xwin-0.10.0-$XWIN.tar.gz" "$XWIN_SHA256"
fetch d3dx.zip https://api.nuget.org/v3-flatcontainer/microsoft.dxsdk.d3dx/9.29.952.8/microsoft.dxsdk.d3dx.9.29.952.8.nupkg \
  ead0906ae8a26c18a7525da7490127a2110f7c58f18293738283e30e97c6ea4b
fetch sdl2.zip https://github.com/libsdl-org/SDL/releases/download/release-2.32.10/SDL2-devel-2.32.10-VC.zip \
  af347939395a58b365846aaea27391e69f9ec9d4dd650d6ac40802159b418a6e
fetch zlib.tar.gz https://github.com/madler/zlib/releases/download/v1.3.1/zlib-1.3.1.tar.gz \
  9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23
tar -xzf "$TMP/xwin.tar.gz" -C "$TMP" --strip-components=1
tar -xzf "$TMP/zlib.tar.gz" -C "$TMP"
for name in d3dx.zip sdl2.zip; do
  7z x -y -o"$TMP/${name%.*}" "$TMP/$name" >/dev/null
done

rm -rf "$OUT"
mkdir -p "$OUT/lib" "$OUT/bin" "$OUT/include"
# clang 19 is the oldest compiler that this version of Microsoft's C++ library accepts
"$TMP/xwin" --accept-license --cache-dir "$TMP/cache" --arch x86_64 --crt-version 14.44.17.14 --sdk-version 10.0.22621 \
  splat --use-winsysroot-style --preserve-ms-arch-notation --output "$OUT/winsysroot"
D3DX="$TMP/d3dx/build/native"
cp -r "$D3DX/include" "$OUT/include/d3dx"
cp "$D3DX/release/lib/x64/d3dx9.lib" "$OUT/lib/"
cp "$D3DX/release/bin/x64"/{D3DX9_43,D3DCompiler_43}.dll "$OUT/bin/"
cp -r "$TMP"/sdl2/*/include "$OUT/include/SDL2"
cp "$TMP"/sdl2/*/lib/x64/SDL2.lib "$OUT/lib/"
cp "$TMP"/sdl2/*/lib/x64/SDL2.dll "$OUT/bin/"
(cd "$TMP/zlib-1.3.1" && clang --driver-mode=cl --target=x86_64-pc-windows-msvc /winsysroot "$OUT/winsysroot" \
  /nologo /c /O2 /MT /W0 ./*.c && lld-link /lib /nologo "/out:$OUT/lib/zlib.lib" ./*.obj)
touch "$OUT/ready"
echo "toolchain ready in $OUT"

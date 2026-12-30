#!/usr/bin/env bash
# Build several targets on one Debian 13 x86_64 machine. macOS needs a Mac and is separate.
# Usage: tools/build-targets.sh quick   one 64-bit and one 32-bit target, for use while working
#        tools/build-targets.sh all     every target with the map tools and packages, before a merge
set -euo pipefail
cd "$(dirname "$0")/.."

linux() { python3 build_macos.py --platform linux --arch "$@"; }

case "${1:-}" in
  quick)
    linux x86_64 all
    linux armhf all
    ;;
  all)
    for arch in x86_64 arm64 armhf; do
      linux "$arch" all map_tools app
    done
    tools/windows/setup-toolchain.sh
    python3 tools/windows/build.py --map-tools --app
    tools/windows/setup-toolchain-x64.sh
    python3 tools/windows/build.py --arch x64 --map-tools --app
    ;;
  *)
    sed -n '2,4s/^# //p' "$0" >&2
    exit 2
    ;;
esac

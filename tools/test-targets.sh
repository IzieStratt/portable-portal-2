#!/usr/bin/env bash
# Play the Linux and Windows builds and check what happens. tools/tests/e2e/install-deps.sh has the packages.
# Usage: tools/test-targets.sh quick   Linux x86-64, and each Windows build there is under Wine, 2 to 3
#                                      minutes a build, for use while working
#        tools/test-targets.sh all     also ARM64 and 32-bit ARM under an emulator, before a merge
# With $OLD_BUILD, a build of main, "all" also loads one of its saves and compares the frame rate.
# With the retail files in $PORTAL2_DIR or ~/portal2, "all" also plays the campaign scenarios.
#
# On a Mac both play the retail levels in the Mac build, from $PORTAL2_DIR or ~/portal2, and "all"
# also loads and saves in every level. Without the retail files they skip.
set -uo pipefail
cd "$(dirname "$0")/.."

e2e=tools/tests/e2e
failed=0
SKIPPED=$(mktemp)
export SKIPPED
trap 'rm -f "$SKIPPED"' EXIT
check() { echo "== $*"; python3 "$@" || failed=1; }
skip() { echo "SKIP $1: $2"; echo "$1" >> "$SKIPPED"; }

case "${1:-}" in quick | all) check tools/gaps.py ;; esac
case "$(uname)-${1:-}" in
  Darwin-quick)
    check tools/tests/compilers/run.py
    check tools/tests/campaign/play_all.py --quick
    ;;
  Darwin-all)
    check tools/tests/compilers/run.py
    check tools/tests/campaign/play_all.py
    check tools/tests/campaign/puzzle_maker.py
    check tools/tests/puzzlemaker/functions.py
    check tools/tests/puzzlemaker/maps.py
    ;;
  *-quick)
    check tools/tests/compilers/run.py --platform linux --arch x86_64
    check $e2e/run.py
    for build in build_windows build_windows_x64; do
      if [ -d $build/game ]; then
        check $e2e/run.py --build-dir $build
      else
        skip "Windows build" "no $build, which tools/windows/build.py makes"
      fi
    done
    ;;
  *-all)
    for arch in x86_64 arm64 armhf; do
      check tools/tests/compilers/run.py --platform linux --arch $arch
    done
    check tools/tests/puzzlemaker/functions.py --valve
    for arch in x86_64 arm64 armhf; do
      check tools/tests/puzzlemaker/functions.py --arch $arch
    done
    check $e2e/run.py ${OLD_BUILD:+--old-build "$OLD_BUILD"}
    check $e2e/run.py --build-dir build_linux
    check $e2e/run.py --build-dir build_linux_armhf
    check $e2e/run.py --build-dir build_windows
    check $e2e/run.py --build-dir build_windows_x64
    [ -z "${OLD_BUILD:-}" ] || check $e2e/speed.py --against "$OLD_BUILD"
    if [ -d "${PORTAL2_DIR:-$HOME/portal2}" ]; then
      check $e2e/retail.py
      # Linux and the Mac load and save in every level already
      check $e2e/retail.py --build-dir build_windows --quick
      check $e2e/retail.py --build-dir build_windows_x64 --quick
      for build in build_linux_x86_64 build_linux build_linux_armhf build_windows build_windows_x64; do
        check tools/tests/campaign/puzzle_maker.py --build-dir $build
        check tools/tests/puzzlemaker/maps.py --build-dir $build
      done
    else
      skip "retail levels" "no Portal 2 files in ${PORTAL2_DIR:-$HOME/portal2}"
    fi
    ;;
  *)
    sed -n '2,/^[^#]/s/^# \{0,1\}//p' "$0" >&2
    exit 2
    ;;
esac
if [ -s "$SKIPPED" ]; then
  echo "NOT EVERYTHING RAN. Skipped: $(sort -u "$SKIPPED" | paste -sd, - | sed 's/,/, /g')"
fi
exit $failed

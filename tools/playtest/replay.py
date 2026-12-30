#!/usr/bin/env python3
"""Replay a Source demo recorded by tools/playtest/recorder.py.

    python3 tools/playtest/replay.py .amp/in/playtest/session-20261214-101500
    python3 tools/playtest/replay.py <session> --demo playtest_20261214_101500_2

Copies the demo(s) into the game's data directory (the same place `record`
wrote them) and launches a normal Portal 2 window playing the demo. Playback is
client-only: the game leaves the current map and plays the recorded session back
exactly as it was seen. Use it to re-watch the moment something went wrong, or
with `demo_pause`, `demo_gototick` and `demo_timescale` in the console to step
through it.
"""
import argparse
import glob
import os
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APP_LAUNCHER = os.path.join(REPO, "dist", "Portal 2-mac-needs-game-files.app", "Contents", "MacOS", "Portal 2")
DATA_DIR = os.path.join(os.path.expanduser("~"), "Library", "Application Support", "Portal 2")
DEMO_DIR = os.path.join(DATA_DIR, "game", "portal2")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("session", help="session directory from recorder.py")
    parser.add_argument("--demo", help="demo base name to play (default: the first one found)")
    parser.add_argument("--list", action="store_true", help="list demos in the session and exit")
    args = parser.parse_args()
    demos = sorted(glob.glob(os.path.join(args.session, "demo", "*.dem")))
    if not demos:
        raise SystemExit(f"no demos under {args.session}/demo")
    if args.list:
        for path in demos:
            print(os.path.basename(path))
        return 0
    if args.demo:
        chosen = [p for p in demos if os.path.basename(p).startswith(args.demo)]
        if not chosen:
            raise SystemExit(f"no demo matching {args.demo}")
        path = chosen[0]
    else:
        path = demos[0]
    os.makedirs(DEMO_DIR, exist_ok=True)
    target = os.path.join(DEMO_DIR, os.path.basename(path))
    shutil.copy2(path, target)
    base = os.path.splitext(os.path.basename(path))[0]
    print(f"playing {target}")
    subprocess.call([APP_LAUNCHER, "+playdemo", base], cwd=REPO)
    return 0


if __name__ == "__main__":
    sys.exit(main())

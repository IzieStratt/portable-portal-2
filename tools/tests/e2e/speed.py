#!/usr/bin/env python3
"""Compare the frame rate of two Linux builds on the same recorded walk.

    python3 tools/tests/e2e/speed.py --against ../portal-2-main/build_linux_x86_64

The first build records a demo, then the builds take turns to play it as fast as they can. Exit
status is 1 when the first build is slower than the other by more than --limit percent. Software
OpenGL does the drawing, so this measures the game's own work, not a graphics card.
"""
import argparse
import pathlib
import shutil
import statistics
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import content
import retail
from game import Game

DEMO = "speed.dem"


def record(game):
    """Walk and turn for 40 seconds, since the engine only times demos that take over a second."""
    game.wait(1)
    game.console("record speed", "+forward", "+left")
    game.wait(40)
    game.console("stop", "-forward", "-left")
    game.wait(0.5)


def frame_times(game, plays=3):
    """Milliseconds per frame for each play of the demo."""
    times = []
    for _ in range(plays):
        start = game.log_size()
        game.console("timedemo speed")
        found = game.wait_for_log(r"frames ([\d.]+) seconds .*\( *([\d.]+) ms/f\)", 300, start)
        if float(found[1]) <= 1:
            raise SystemExit("the demo played in under a second, which the engine cannot time")
        times.append(float(found[2]))
    return times


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--build-dir", default=content.REPO / "build_linux_x86_64")
    parser.add_argument("--against", required=True, help="the build to compare with, such as main")
    parser.add_argument("--tools-dir", default=content.REPO / "build_linux_x86_64",
                        help="build whose map tools compile the home-made maps")
    parser.add_argument("--portal2", help="a Portal 2 folder, to measure one of its maps")
    parser.add_argument("--map", help="default: e2e_chamber, or sp_a2_laser_stairs with --portal2")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--limit", type=float, default=10)
    args = parser.parse_args()

    run = pathlib.Path(tempfile.mkdtemp(prefix="portal2-speed-"))
    if args.portal2:
        retail.link_install(args.portal2, run / "content")
        map_name, extra = args.map or "sp_a2_laser_stairs", ()
    else:
        content.build(args.tools_dir, run / "content")
        map_name, extra = args.map or content.MAPS[1], content.ARGS
    times = {"this build": [], "the other": []}
    try:
        for turn in range(args.rounds):
            for name, build in (("this build", args.build_dir), ("the other", args.against)):
                game = Game(build, run / "content", run / "game")
                game.start(*extra, "+fps_max", "0", "+mat_vsync", "0", "+map", map_name)
                try:
                    game.wait_for_player()
                    if not (run / DEMO).exists():
                        record(game)
                        shutil.copy2(game.portal2 / DEMO, run)
                    shutil.copy2(run / DEMO, game.portal2)
                    times[name] += frame_times(game)
                finally:
                    game.stop()
                shutil.rmtree(run / "game")
                print(f"round {turn + 1}, {name}: "
                      + ", ".join(f"{ms:.2f}" for ms in times[name][-3:]) + " ms", flush=True)
    finally:
        shutil.rmtree(run)
    ours, theirs = (statistics.median(times[name]) for name in ("this build", "the other"))
    change = 100 * (ours / theirs - 1)
    print(f"{ours:.2f} ms per frame against {theirs:.2f}, {abs(change):.1f}% "
          f"{'slower' if change > 0 else 'faster'}")
    return change > args.limit


if __name__ == "__main__":
    sys.exit(main())

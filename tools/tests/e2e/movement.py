#!/usr/bin/env python3
"""Play fixed moves in one build and print where the player is in every tick, or compare two such records.

    python3 tools/tests/e2e/movement.py --build-dir build_windows > windows.txt
    python3 tools/tests/e2e/movement.py > linux.txt      on a Mac, the hidden Mac build plays
    python3 tools/tests/e2e/movement.py --compare windows.txt linux.txt

Every frame of the game is one tick, and the keys are pressed in fixed ticks, so two plays of one build
print the same. A scene fails when the player moves something else, because physics does not repeat exactly,
and tools/tests/physics/run.py compares that. The 32-bit Windows build stands in for retail here. Its functions
that move the player match retail's, except where docs/build.md says that the leak's source decides. Exit status of
--compare is 1 when the player is ever more than --limit units apart.
"""
import argparse
import contextlib
import importlib.util
import math
import pathlib
import re
import shutil
import struct
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import content
from game import Game, expect

HALL, CHAMBER, LEVEL, _ = content.MAPS
MAC = sys.platform == "darwin"
SMALL = ("-windowed", "-w", "320", "-h", "240", "-nomouse", "-nomousegrab", "-nojoy", "+joystick", "0")
# one step of a scene per server tick. an event fired with this delay arrives in the next tick
SCRIPT = """
::Play <- function(name, length, keys)
{
	::Scene <- { name = name, length = length, keys = keys, tick = 0, places = Places() }
	Step()
}
::Places <- function()
{
	local places = {}
	for (local thing = null; thing = Entities.FindByName(thing, "*");)
		places[thing] <- thing.GetOrigin()
	return places
}
::Step <- function()
{
	local player = Entities.FindByClassname(null, "player")
	if (Scene.tick in Scene.keys)
		foreach (command in Scene.keys[Scene.tick])
			SendToConsole(command)
	local o = player.GetOrigin()
	local v = player.GetVelocity()
	printl(format("MOVE %d %.9g %.9g %.9g %.9g %.9g %.9g", Scene.tick, o.x, o.y, o.z, v.x, v.y, v.z))
	if (Scene.tick++ < Scene.length)
		EntFireByHandle(player, "RunScriptCode", "Step()", 0.001, null, null)
	else
	{
		foreach (thing, place in Scene.places)
			if (thing.IsValid() && (thing.GetOrigin() - place).Length() > 0.1)
				printl("MOVED " + thing.GetName())
		printl("DONE " + Scene.name)
	}
}
"""


class MacGame(Game):
    """The hidden Mac build, driven like the other builds."""

    def __init__(self, build_dir, folder, run):
        path = content.REPO / "tools/tests/campaign/playback.py"
        spec = importlib.util.spec_from_file_location("playback", path)
        self.playback = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.playback)
        self.campaign = self.playback.campaign
        self.campaign.RETAIL_ROOT = str(folder)
        self.campaign.APP_DIR = str(pathlib.Path(build_dir).parent / "dist/Portal 2-mac-needs-game-files.app")
        (folder / "platform").mkdir(exist_ok=True)
        with contextlib.redirect_stdout(sys.stderr):
            self.game = self.playback.start_game(sound_dir=None)
        self.process = self.game.process
        self.portal2 = pathlib.Path(self.game.data_dir) / "game/portal2"

    def start(self, *extra, window):
        *settings, level = [option.strip() for option in " ".join(extra).split("+") if option]
        self.console(*settings, timeout=60)
        self.game.load_map(level.split()[1])

    def stop(self):
        with contextlib.redirect_stdout(sys.stderr):
            self.playback.stop_game(self.game)

    def died(self):
        return "" if self.game.alive() else self.game.crash_report()

    def console(self, *commands, timeout=20):
        try:
            return self.game.console.query(list(commands), timeout)
        except self.campaign.GameGone as error:
            raise AssertionError(self.died() or str(error)) from error


def turning(first, last, step, yaw=0):
    """Turn a little in every tick. The turn keys go by the clock on the wall, so no two plays would be the same."""
    return {tick: f"setang 0 {yaw + step * (tick - first + 1)} 0" for tick in range(first, last + 1)}


# scene: map, length in ticks, where the player starts and looks, and what is typed in which tick
SCENES = {
    "walk": (LEVEL, 150, (-900, -400, 1), 0, {10: "+forward", 90: "-forward"}),
    "diagonal": (LEVEL, 150, (-900, -500, 1), 0, {10: "+forward;+moveright", 40: "-moveright;+moveleft",
                                                  80: "-forward", 100: "-moveleft"}),
    "turn": (LEVEL, 200, (-500, -400, 1), 0, {**turning(11, 100, 2), **turning(101, 179, -2, 180), 10: "+forward",
                                              180: "-forward"}),
    "jump": (LEVEL, 160, (-900, -400, 1), 0, {10: "+forward", 50: "+jump", 60: "-jump", 110: "+jump",
                                              115: "-jump;-forward"}),
    "air_control": (LEVEL, 140, (-300, -400, 300), 0, {**turning(26, 49, 3), 5: "+forward", 25: "-forward;+moveleft",
                                                       50: "-moveleft;+back", 90: "-back"}),
    "crouch": (LEVEL, 220, (-900, -400, 1), 0, {10: "+duck;+forward", 80: "-duck", 110: "+duck", 125: "-duck",
                                                150: "-forward"}),
    "crouch_jump": (LEVEL, 180, (-900, -400, 1), 0, {10: "+forward", 40: "+jump", 45: "-jump;+duck", 90: "-duck",
                                                     130: "-forward"}),
    "wall_slide": (LEVEL, 160, (-700, -900, 1), -40, {10: "+forward", 90: "+jump", 95: "-jump", 140: "-forward"}),
    "speed_gel": (LEVEL, 260, (-900, 200, 1), 0, {10: "+forward", 150: "+jump", 155: "-jump", 200: "-forward"}),
    "bounce_gel": (CHAMBER, 200, (-750, 800, 200), 0, {90: "+forward", 130: "-forward"}),
    "walk_through_portal": (CHAMBER, 110, (850, 0, 1), 0, {10: "+forward", 80: "-forward"}),
    "fling": (CHAMBER, 200, (0, -500, 350), 0, {100: "+back", 130: "-back"}),
    "faith_plate": (CHAMBER, 200, (-320, 624, 60), 0, {80: "+moveleft", 100: "-moveleft"}),
    "funnel": (CHAMBER, 240, (700, -900, 140), 90, {60: "+moveleft", 100: "-moveleft", 130: "+back", 170: "-back"}),
    "light_bridge": (CHAMBER, 160, (400, -900, 260), 90, {40: "+forward", 120: "-forward"}),
}


def scripted(game, name, length, keys):
    """Type commands in fixed ticks, and return where the player was in every tick."""
    table = ", ".join("[{}] = [{}]".format(t, ", ".join(f'"{k}"' for k in typed.split(";"))) for t, typed in keys.items())
    (game.portal2 / f"scripts/vscripts/{name}.nut").write_text(f'Play("{name}", {length}, {{ {table} }})\n')
    begin = game.log_size()
    game.console(f"script_execute {name}")
    # painting takes minutes under QEMU
    game.wait_for_log(f"DONE {name}", 1800, begin)
    text = (game.portal2 / "console.log").read_bytes()[begin:].decode(errors="replace")
    rows = re.findall(r"MOVE (\d+ .*?)\r?\n", text)
    expect(len(rows) == length + 1, f"{name} left {len(rows)} records")
    # physics lets a cube settle at a slightly different height in every run, even in retail
    moved = re.findall(r"MOVED (.*?)\r?\n", text)
    expect(not moved, f"{name} moved {', '.join(moved)}, so no two plays would be the same")
    return rows


def paint(game):
    """A strip of orange gel."""
    keys = {}
    for number in range(14):
        keys[number * 40] = f"setpos_exact {-600 + 80 * number} 200 1;setang 89 0 0"
        keys[number * 40 + 30] = "cast_ray_paint"
    scripted(game, "paint", 600, keys)


def play(build_dir, folder, run, group, names):
    game = (MacGame if MAC else Game)(build_dir, folder, run / group)
    (game.portal2 / "scripts/vscripts/movement.nut").write_text(SCRIPT)
    game.start(*content.ARGS, "+mat_vsync", "0", "+fps_max", "0", "+map", group, window=SMALL)
    try:
        game.wait_for_player()
        # the game gives every spot of gel a random edge
        game.console("script_execute movement", "host_framerate 60", "paintsplat_noise_enabled 0")
        # what the map places drops to the floor first
        game.wait(3)
        if "speed_gel" in names:
            paint(game)
        if "bounce_gel" in names:
            game.console("setpos_exact -896 0 1", "ent_fire sprayer Start")
            game.wait(4)
            game.console("ent_fire sprayer Stop")
        for name in names:
            _, length, start, yaw, keys = SCENES[name]
            game.console("setpos_exact -896 -200 1", f"setang 0 {yaw} 0")
            game.wait(1.5)
            begin = "setpos_exact {} {} {}".format(*start)
            rows = scripted(game, name, length, {0: begin, **keys})
            print(f"scene {name}", *rows, sep="\n", flush=True)
    finally:
        game.stop()


def read(path):
    scenes = {}
    for line in pathlib.Path(path).read_text().splitlines():
        first, *rest = line.split()
        if first == "scene":
            rows = scenes[rest[0]] = {}
        else:
            # the game's own 32-bit numbers, because Windows and Linux round the last printed digit differently
            rows[int(first)] = struct.unpack("<6f", struct.pack("<6f", *map(float, rest)))
    return scenes


def compare(one, two, limit):
    one, two = read(one), read(two)
    if not one or one.keys() != two.keys():
        sys.exit("The records do not have the same scenes.")
    worst = 0
    print(f"{'scene':22}{'ticks':>6}{'path':>8}{'exact until':>13}{'most apart':>12}{'at the end':>12}")
    for name in one:
        a, b = one[name], two[name]
        ticks = sorted(set(a) & set(b))
        if len(ticks) < len(a) * 0.95:
            print(f"{name:22} has {len(a)} ticks in one record and {len(b)} in the other")
            worst = math.inf
            continue
        apart = [math.dist(a[t][:3], b[t][:3]) for t in ticks]
        path = sum(math.dist(a[s][:3], a[t][:3]) for s, t in zip(ticks, ticks[1:]))
        same = next((t for t in ticks if a[t] != b[t]), "the end")
        worst = max(worst, *apart)
        print(f"{name:22}{len(ticks):6}{path:8.0f}{same:>13}{max(apart):12.6f}{apart[-1]:12.6f}")
    return worst > limit


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    build = content.REPO / ("build_macos" if MAC else "build_linux_x86_64")
    parser.add_argument("--build-dir", default=build)
    parser.add_argument("--tools-dir", default=build,
                        help="build whose map tools compile the maps")
    parser.add_argument("--only", help="comma-separated scene names")
    parser.add_argument("--compare", nargs=2, metavar="RECORD")
    parser.add_argument("--limit", type=float, default=1, help="units, for --compare")
    args = parser.parse_args()
    if args.compare:
        return compare(*args.compare, args.limit)
    names = args.only.split(",") if args.only else list(SCENES)
    run = pathlib.Path(tempfile.mkdtemp(prefix="portal2-movement-"))
    try:
        content.build(args.tools_dir, run / "content")
        for group in content.MAPS:
            wanted = [name for name in names if SCENES[name][0] == group]
            if wanted:
                play(args.build_dir, run / "content", run, group, wanted)
    finally:
        shutil.rmtree(run)


if __name__ == "__main__":
    sys.exit(main())

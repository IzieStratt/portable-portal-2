#!/usr/bin/env python3
"""Play retail chambers from the entrance to the next level. Needs a Portal 2 folder.

    python3 tools/tests/e2e/chambers.py
    python3 tools/tests/e2e/chambers.py --only sp_a2_laser_intro --repeat 10

pilot.nut plays each list of steps with the keys and the view a player has. Every frame of the game is
one tick, so a play does not depend on how fast the computer is. A chamber fails when a step fails, the
player dies or the next level does not start with him alive in it, and the message says at which step.
"""
import argparse
import concurrent.futures
import json
import os
import pathlib
import re
import shutil
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import content
from game import NO_INPUT, Game, expect
from retail import link_install

WINDOW = ("-windowed", "-w", "320", "-h", "240", *NO_INPUT, "+fps_max", "0", "+mat_vsync", "0",
          "+mat_picmip", "2")
# a frame every 1/30 of a second in the game, which is how often it moves things, however long one takes
# to draw. The processor draws them, so the two most expensive effects are off
PACE = ("+host_framerate", "30", "+mat_postprocess_enable", "0", "+r_shadows", "0")

# chamber: the level that must follow, and what the player does. pilot.nut has the steps, and a number
# after one is the most seconds it may take, 20 if there is none
CHAMBERS = {
    # an early chamber where the gun fires only blue portals and the level opens the orange ones. Three cubes
    # go on three buttons
    "sp_a1_intro4": ("sp_a1_intro5", [
        ('Until("Player().GetOrigin().z < -140")', 60),
        "Walk(-1380, 176)",
        "Walk(-1100, 176)",
        "Walk(-980, 176)",
        "Wait(1.5)",
        "Walk(-700, 180)",
        "Walk(-250, 200)",
        "Wait(4)",
        # down to the first cube, back up through the level's portal and onto the button
        "Walk(-60, 170)",
        "Walk(-60, 60)",
        "Wait(1)",
        "Blue(-128, 0, -190)",
        'Approach(Nearest("prop_weighted_cube"))',
        "Wait(0.5)",
        'Grab(Nearest("prop_weighted_cube"))',
        "Enter(-150, 0)",
        "Walk(-448, 110)",
        "Wait(0.5)",
        "Look(-448, 192, 10)",
        "Wait(0.7)",
        'Drop(Nearest("prop_weighted_cube"))',
        "Wait(2)",
        # the next room has two buttons. Its first cube is behind the upper wall
        "Walk(-300, 230)",
        "Walk(0, 240)",
        "Walk(200, 165)",
        "Walk(480, 150)",
        "Walk(530, -20)",
        "Walk(530, -260)",
        "Wait(1.5)",
        "Walk(250, -480)",
        "Walk(170, -420)",
        "Wait(0.5)",
        "Blue(80, -300, 56)",
        "Wait(1)",
        "Enter(60, -300)",
        "Wait(0.5)",
        "Blue(272, -208, 184)",
        "Wait(0.3)",
        "Enter(272, -870)",
        "Wait(0.5)",
        'Grab(Nearest("prop_weighted_cube"))',
        "Walk(300, -360)",
        "Walk(340, -400)",
        "Wait(0.5)",
        "Walk(400, -400)",
        "Wait(0.5)",
        "Look(464, -400, 20)",
        "Wait(0.7)",
        'Drop(Nearest("prop_weighted_cube"))',
        "Wait(1.5)",
        # the second is in the pit
        "Walk(200, -510)",
        "Walk(60, -510)",
        "Wait(1)",
        "Blue(144, -528, -70)",
        "Walk(60, -620)",
        "Wait(0.5)",
        'Approach(Nearest("prop_weighted_cube"))',
        "Wait(0.5)",
        'Grab(Nearest("prop_weighted_cube"))',
        "Enter(170, -528)",
        "Wait(0.5)",
        "Walk(330, -700)",
        "Walk(340, -656)",
        "Wait(0.5)",
        "Walk(400, -656)",
        "Wait(0.5)",
        "Look(464, -656, 20)",
        "Wait(0.7)",
        'Drop(Nearest("prop_weighted_cube"))',
        "Wait(1.5)",
        # a glass floor breaks under him. A fallen panel blocks the way out, so he goes around it
        "Walk(400, -528)",
        "Walk(600, -528)",
        "Walk(700, -528)",
        "Walk(870, -528)",
        "Wait(3)",
        "Blue(1008, -528, 60)",
        "Enter(1030, -528)",
        "Wait(2.5)",
        "Walk(1080, -528)",
        "Walk(1150, -690)",
        "Walk(1280, -690)",
        "Walk(1290, -560)",
        "Walk(1450, -528)",
        "Wait(2)",
        "Walk(1700, -528)",
        "Walk(1900, -528)",
        "Wait(10)",
        "Walk(2150, -528)",
    ]),
    # a laser comes down onto the floor. He sends it through two portals to a catcher, which raises a lift.
    # The last shot has to come from the lift, or it leaves without him
    "sp_a2_laser_intro": ("sp_a2_laser_stairs", [
        ('Until("Player().GetOrigin().z < -260")', 60),
        "Walk(-1140, 0)",
        "Walk(-740, 0)",
        "Walk(-300, 0)",
        (r'Until("Find(\"laser_emitter\").GetOrigin().z < 251")', 60),
        "Wait(2)",
        "Blue(0, 128, -112)",
        "Walk(-120, 0)",
        "Walk(200, 0)",
        "Walk(320, 0)",
        "Orange(0, -128, 256)",
        'Until("Player().GetOrigin().z > -33")',
        "Walk(690, 0)",
        "Walk(1000, 0)",
        "Walk(1240, 0)",
    ]),
    # faith plates throw the player over the pit and back. A cube bounces on a third plate halfway, so he
    # leaves when it is at the top of a bounce and catches it in the air one bounce later
    "sp_a2_catapult_intro": ("sp_a2_trust_fling", [
        ('Until("Player().GetOrigin().z < -400")', 60),
        "Walk(-64, 2100)",
        "Walk(-64, 1900)",
        "Walk(-64, 1300)",
        "Walk(-64, 1130)",
        "Wait(2)",
        "Walk(-64, 960)",
        "Walk(-64, 600)",
        "Walk(-64, 480)",
        "Wait(4)",
        "Walk(-64, -1010)",
        "Wait(0.5)",
        'Use(Find("prop_button"), "OnPressed")',
        "Wait(1)",
        r'Until("Nearest(\"prop_weighted_cube\").GetOrigin().z > 195")',
        r'Until("Nearest(\"prop_weighted_cube\").GetOrigin().z < 100")',
        r'Until("Nearest(\"prop_weighted_cube\").GetOrigin().z > 195")',
        "Walk(-64, -672)",
        'Catch(Nearest("prop_weighted_cube"))',
        "Wait(4)",
        "Walk(-64, 650)",
        "Walk(-64, 480)",
        "Wait(4)",
        "Walk(-192, -1190)",
        "Wait(0.5)",
        "Walk(-192, -1312)",
        "Wait(0.5)",
        "Look(-192, -1376, -420)",
        "Wait(0.7)",
        'Drop(Nearest("prop_weighted_cube"))',
        "Wait(1.5)",
        "Walk(-64, -1330)",
        "Walk(-64, -1480)",
        "Walk(-64, -1700)",
        "Walk(-64, -1900)",
        "Wait(5)",
        "Walk(-64, -2112)",
    ]),
    # a cube falls behind glass into a pit until a light bridge catches it. The player rides the bridge
    # around the corner, brings the cube back through the portals and carries it over the pit to its button
    "sp_a2_bridge_intro": ("sp_a2_bridge_the_gap", [
        ('Until("Player().GetOrigin().z < -143")', 60),
        "Walk(-736, 560)",
        "Walk(-736, 300)",
        "Walk(-736, -200)",
        "Wait(1.5)",
        "Walk(-736, -420)",
        "Wait(2)",
        "Walk(-736, -640)",
        "Walk(-640, -745)",
        "Walk(-300, -768)",
        # over to the exit side, for the button that drops the cube
        "Walk(120, -685)",
        "Wait(0.5)",
        "Orange(192, 576, 56)",
        "Walk(200, -768)",
        "Blue(303, -768, 56)",
        "Enter(330, -768)",
        "Walk(110, 260)",
        'Use(Find("cube_drop_button"), "OnPressed")',
        "Walk(192, 420)",
        "Enter(192, 600)",
        # the bridge goes through the gap in the wall, then north, then west under the dropper
        "Walk(200, -690)",
        "Wait(0.5)",
        "Orange(-256, -256, -56)",
        "Walk(200, -760)",
        "Enter(330, -768)",
        "Walk(705, -256)",
        "Wait(0.5)",
        "Orange(704, 192, -190)",
        "Walk(704, 36)",
        "Wait(0.5)",
        "Orange(768, 36, -320)",
        "Wait(7)",
        'Approach(Nearest("prop_weighted_cube"))',
        "Wait(0.5)",
        'Grab(Nearest("prop_weighted_cube"))',
        "Enter(800, 36)",
        # the bridge now leads to the ledge with the cube's button
        "Walk(120, -720)",
        "Walk(60, -680)",
        'Drop(Nearest("prop_weighted_cube"))',
        "Wait(1)",
        "Orange(384, -256, 184)",
        'Grab(Nearest("prop_weighted_cube"))',
        "Walk(100, -760)",
        "Enter(330, -768)",
        "Walk(-470, -256)",
        "Walk(-478, -350)",
        "Wait(1)",
        "Look(-480, -448, 85)",
        "Wait(0.7)",
        'Drop(Nearest("prop_weighted_cube"))',
        "Wait(1)",
        # back to the start along a bridge under the ledge, and over to the exit
        "Walk(-440, -350)",
        "Walk(-330, -270)",
        "Walk(-320, -300)",
        "Wait(0.5)",
        "Orange(-320, -512, -56)",
        "Enter(-320, -530)",
        "Walk(100, -690)",
        "Wait(0.5)",
        "Orange(192, 576, 56)",
        "Walk(200, -768)",
        "Enter(330, -768)",
        "Walk(100, 480)",
        "Walk(0, 530)",
        "Walk(0, 700)",
        "Walk(0, 1000)",
        "Wait(10)",
        "Walk(0, 1240)",
    ]),
}


def play(build_dir, content_dir, run_dir, name):
    """Play one chamber in a new game. Return its steps, each with the tick and place where it ended."""
    following, steps = CHAMBERS[name]
    steps = [step if isinstance(step, tuple) else (step, 20) for step in steps]
    steps.append((f'Leave("{following}")', 60))
    game = Game(build_dir, content_dir, run_dir)
    scripts = game.portal2 / "scripts/vscripts"
    scripts.mkdir(parents=True, exist_ok=True)
    shutil.copy(HERE / "pilot.nut", scripts)
    listed = ",\n".join("[{}, {}]".format(json.dumps(text), limit) for text, limit in steps)
    (scripts / "chamber.nut").write_text(f"PilotStart([\n{listed}\n])\n")
    game.start(*PACE, "+map", name, window=WINDOW)
    try:
        game.wait_for_player(300)
        game.console("script_execute pilot", "script_execute chamber")
        log = game.portal2 / "console.log"
        level = name
        while level == name:
            ended = game.wait_for_log(r"PILOT (?:FAIL|LEAVE).*", 1800)[0]
            text = log.read_text(errors="replace")
            failed = re.search("PILOT FAIL (.*)", text)
            expect(not failed, failed and failed[1])
            try:
                level = game.value("GetMapName()")
            except AssertionError:
                # the script system does not answer while a level loads
                if game.died():
                    raise
        expect(level == following, f"the next level is {level}, not {following}")
        game.wait_for_player(300)
        game.wait(3)
        player = 'Entities.FindByClassname(null, "player")'
        expect(int(game.value(f"{player}.GetHealth()")) > 0, f"he is dead in {level}")
        return re.findall(r"PILOT STEP (.*?)\r?\n", text)
    finally:
        game.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--portal2", default=os.environ.get("PORTAL2_DIR") or os.path.expanduser("~/portal2"),
                        help="the Portal 2 folder (default: $PORTAL2_DIR or ~/portal2)")
    parser.add_argument("--build-dir", default=content.REPO / "build_linux_x86_64")
    parser.add_argument("--only", help="comma-separated chambers")
    parser.add_argument("--repeat", type=int, default=1, help="how often to play each chamber")
    parser.add_argument("--jobs", type=int, default=2, help="games to run side by side")
    args = parser.parse_args()
    names = args.only.split(",") if args.only else list(CHAMBERS)
    if not set(names) <= set(CHAMBERS):
        parser.error("unknown chambers")
    run = pathlib.Path(tempfile.mkdtemp(prefix="portal2-chambers-"))
    first, failed = {}, 0

    def one(name, number):
        folder = run / f"{name}-{number}"
        begun = time.monotonic()
        try:
            return play(args.build_dir, run / "content", folder, name), "", time.monotonic() - begun
        except AssertionError as error:
            return None, str(error), time.monotonic() - begun
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    try:
        link_install(args.portal2, run / "content")
        with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
            plays = [(name, pool.submit(one, name, number)) for number in range(args.repeat) for name in names]
            for name, play_ in plays:
                steps, why, seconds = play_.result()
                failed += steps is None
                note = why
                if steps:
                    note = f"{len(steps)} steps in {steps[-1].split()[2]} ticks"
                    differs = [pair for pair in zip(first.setdefault(name, steps), steps) if pair[0] != pair[1]]
                    if differs:
                        note += ", not the same path: step {}, and the first time step {}".format(*differs[0][::-1])
                print("FAIL" if steps is None else "PASS", name, f"({seconds:.0f} s)", note, flush=True)
    finally:
        shutil.rmtree(run)
    print(f"{len(plays) - failed} passed, {failed} failed")
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Run the campaign scenarios on a Linux or Windows build. Needs a Portal 2 folder.

    python3 tools/tests/e2e/retail.py --portal2 "/path/to/Portal 2" --quick
    python3 tools/tests/e2e/retail.py --portal2 "/path/to/Portal 2" --jobs 3

The scenarios are the ones in tools/tests/campaign, which that folder's run.py plays on a Mac.
--quick leaves out the sweep that loads, saves and loads again in every map. The Portal 2 folder is
only read.
"""
import argparse
import concurrent.futures
import importlib.util
import json
import os
import pathlib
import queue
import shutil
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import content
from game import NO_INPUT, Game


def load_module(path):
    spec = importlib.util.spec_from_file_location(path.parent.name + "_run", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


campaign = load_module(HERE.parent / "campaign/run.py")
# the game opens files of any other kind for writing, such as its sound cache
LINKED = {".vpk", ".bsp", ".bik"}
OWN = {"bin", "glshaders.cfg", "shaders"}
# the processor draws every frame, which takes nearly all the time. A small window, at most 10 frames
# a second and quarter-size textures still draw everything, and leave time and memory for a second game
WINDOW = ("-windowed", "-w", "640", "-h", "480", *NO_INPUT, "+fps_max", "10", "+mat_picmip", "2")


def link_install(portal2, out):
    """Copy a Portal 2 install's game folders, with links in place of its big files."""
    portal2, out = pathlib.Path(portal2).resolve(), pathlib.Path(out)
    if not (portal2 / "portal2/pak01_dir.vpk").exists():
        raise SystemExit(f"{portal2} is not a Portal 2 folder")

    def link_or_copy(source, target):
        if pathlib.Path(source).suffix in LINKED:
            os.symlink(source, target)
        else:
            shutil.copyfile(source, target)

    for name in ("portal2", "update", "platform", "portal2_dlc1", "portal2_dlc2", "sdk_content"):
        if (portal2 / name).is_dir():
            shutil.copytree(portal2 / name, out / name, copy_function=link_or_copy,
                            ignore=lambda folder, _: OWN if folder == str(portal2 / name) else ())
    (out / "bin").mkdir()
    for pattern in ("dxsupport*.cfg", "*.fgd"):
        for file in (portal2 / "bin").glob(pattern):
            shutil.copy(file, out / "bin")


class ScenarioGame(campaign.Game):
    """What the campaign runner needs from a game, on top of the end-to-end tests' one."""

    def __init__(self, game):
        self.game = game
        self.console = self
        self.home_dir = str(game.run / "home")
        (game.run / "data").mkdir()
        (game.run / "data/game").symlink_to(game.run)
        (game.portal2 / "SAVE").mkdir(exist_ok=True)
        (game.run / "data/SAVE").symlink_to(game.portal2 / "SAVE")

    @property
    def data_dir(self):
        return str(self.game.run / "data")

    @property
    def process(self):
        return self.game.process

    def query(self, commands, timeout=30):
        if isinstance(commands, str):
            commands = commands.split("\n")
        try:
            return self.game.console(*commands, timeout=timeout)
        except AssertionError as error:
            if self.alive():
                raise
            raise campaign.GameGone(str(error)) from error

    def sleep(self, seconds):
        # software rendering runs the game slower than the clock, so a held key would move him less
        self.game.wait(seconds)

    def now(self):
        return float(self.game.value("Time()", timeout=60))

    def wait_for_player(self, timeout=300):
        # a level takes over 2 minutes to start under the 32-bit ARM emulator
        return super().wait_for_player(timeout)

    def alive(self):
        return self.process.poll() is None

    def crash_report(self):
        return self.game.died()


def play(scenarios, build_dir, content_dir, run_dir, extra=()):
    """Take scenarios off the queue and run them in one game, starting it again if it dies."""
    records = []
    game = Game(build_dir, content_dir, run_dir)
    driver = ScenarioGame(game)
    running = False
    try:
        while True:
            try:
                scenario = scenarios.get_nowait()
            except queue.Empty:
                return records
            if not running:
                # the script system answers only in a map
                game.start(*extra, "+map", scenario["map"], window=WINDOW)
                running = True
            try:
                driver.wait_for_player()
                record = campaign.run_scenario(driver, scenario)
            except campaign.GameGone as error:
                record = campaign.crash_record(scenario, str(error))
            except AssertionError as error:
                record = dict(campaign.crash_record(scenario, ""), status="FAIL",
                              errors=[str(error)])
            if not driver.alive():
                game.stop()
                running = False
            records.append(record)
            campaign.print_record(record)
    finally:
        if running:
            game.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--portal2", default=os.environ.get("PORTAL2_DIR") or os.path.expanduser("~/portal2"),
                        help="the Portal 2 folder (default: $PORTAL2_DIR or ~/portal2)")
    parser.add_argument("--build-dir", default=content.REPO / "build_linux_x86_64")
    parser.add_argument("--quick", action="store_true", help="leave out the sweep of every map")
    parser.add_argument("--only", help="comma-separated scenario ids")
    parser.add_argument("--jobs", type=int, default=2, help="games to run side by side")
    parser.add_argument("--results", help="write every value the checks read to this JSON file")
    args = parser.parse_args()
    scenarios = campaign.load_scenarios()
    if args.quick:
        scenarios = [s for s in scenarios if not s["id"].startswith("sweep")]
    if args.only:
        names = args.only.split(",")
        scenarios = [s for s in scenarios if s["id"] in names]
        if len(scenarios) != len(names):
            parser.error("unknown scenario ids")

    run = pathlib.Path(tempfile.mkdtemp(prefix="portal2-retail-"))
    waiting = queue.Queue()
    for scenario in campaign.longest_first(scenarios):
        waiting.put(scenario)
    try:
        link_install(args.portal2, run / "content")
        with concurrent.futures.ThreadPoolExecutor() as pool:
            games = [pool.submit(play, waiting, args.build_dir, run / "content", run / str(n))
                     for n in range(min(args.jobs, len(scenarios)))]
        records = [record for game in games for record in game.result()]
    finally:
        shutil.rmtree(run)
    if args.results:
        pathlib.Path(args.results).write_text(json.dumps(records, indent=1, default=str))
    # a scenario marked expect_fail records a known fault, and passing is the surprise
    wrong = [r["id"] for r in records if (r["status"] == "PASS") == r["expect_fail"]]
    print(f"{len(records) - len(wrong)} as expected, {len(wrong)} not", *wrong)
    return bool(wrong)


if __name__ == "__main__":
    sys.exit(main())

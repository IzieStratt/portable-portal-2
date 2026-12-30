#!/usr/bin/env python3
"""Make, save, build and play a puzzle in the Puzzle Maker, with the mouse and the keyboard.

    python3 tools/tests/campaign/puzzle_maker.py                                   # the Mac build
    python3 tools/tests/campaign/puzzle_maker.py --build-dir build_linux_x86_64    # a Linux or Windows build
    python3 tools/tests/campaign/puzzle_maker.py --pictures /tmp/pictures          # keep what it saw

Starts at the main menu and does what a person would. The Mac game's window stays hidden and the real
cursor does not move. Exit status is 1 when a check fails, and 0 with a note when there are no retail files.
"""
import argparse
import importlib.util
import os
import pathlib
import re
import shutil
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
SIZE = 1280, 720
WINDOW = "-w", str(SIZE[0]), "-h", str(SIZE[1])
# where things are in a window of that size
COMMUNITY_CHAMBERS, CREATE_CHAMBERS, NEW_CHAMBER = (312, 407), (270, 362), (187, 637)
PALETTE, CUBE_BUTTON, SAVE_BUTTON, PLAY_BUTTON = (15, 360), (56, 200), (187, 637), (574, 16)
FLOOR, ANOTHER_FLOOR = (700, 520), (800, 560)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(path.parent))
    spec.loader.exec_module(module)
    return module


lighting = load("lighting_run", HERE.parent / "lighting/run.py")


def expect(condition, message):
    if not condition:
        raise AssertionError(message)


class Mac:
    build_time = 240
    KEYS = {"equal": 24, "z": 6, "y": 16, "s": 1, "e": 14, "t": 17, "Return": 36}

    def __init__(self):
        self.playback = load("playback", HERE / "playback.py")
        self.game = self.playback.start_game(sound_dir=None, window=WINDOW)
        self.root = pathlib.Path(self.game.data_dir) / "game"
        self.game.ui.wait_ready()
        self.alive, self.mouse = self.game.alive, self.game.ui.mouse

    def console(self, *commands):
        return self.game.console.query("\n".join(commands), timeout=120)

    def frames(self):
        """It draws many in the pauses between the steps."""

    def key(self, name, control=False):
        self.game.ui.press(self.KEYS[name], control=control)

    def type(self, text):
        for letter in text:
            self.game.ui.press(self.KEYS[letter], text=letter)

    def stop(self):
        self.playback.stop_game(self.game)


class Desktop:
    """A Linux or Windows build on a desktop of its own that nobody sees."""

    # the map tools are slow under an emulator
    build_time = 1800

    def __init__(self, build_dir):
        retail = load("retail", HERE.parent / "e2e/retail.py")
        self.folder = pathlib.Path(tempfile.mkdtemp(prefix="portal2-puzzle-"))
        portal2 = os.environ.get("PORTAL2_DIR") or os.path.expanduser("~/portal2")
        retail.link_install(portal2, self.folder / "content")
        self.game = retail.Game(build_dir, self.folder / "content", self.folder / "game")
        self.root = self.game.run
        if (emulator := self.game.command[0]).startswith("qemu"):
            # the emulator runs only the game, not the programs that the game starts
            for tool in "vbsp", "vvis", "vrad":
                program = self.root / "bin" / tool
                program.rename(f"{program}.elf")
                program.write_text(f'#!/bin/sh\nexec {emulator} "$0.elf" "$@"\n')
                program.chmod(0o755)
        self.game.start("-nosound", window=("-windowed", "-noborder", *WINDOW, "-nojoy", "+fps_max", "20"),
                        # room for a title bar, which some window managers add anyway
                        screen=(SIZE[0] + 120, SIZE[1] + 140))
        deadline = time.monotonic() + 600
        while True:
            try:
                self.console("echo ready")
                self.window = self.game.window()
                return
            except AssertionError:
                if self.game.died() or time.monotonic() > deadline:
                    self.stop()
                    raise
                time.sleep(2)

    def alive(self):
        return self.game.process.poll() is None

    def console(self, *commands):
        return self.game.console(*commands, timeout=300)

    def frames(self, count=3):
        """Waits until the game has drawn, because a frame can take seconds under an emulator."""
        path = self.root / "portal2/screenshots/frame.tga"
        for _ in range(count):
            path.unlink(missing_ok=True)
            self.console("screenshot frame")
            deadline = time.monotonic() + 120
            while not path.exists():
                if time.monotonic() > deadline:
                    raise AssertionError(self.game.died() or "no frame in 120 seconds")
                time.sleep(0.05)

    def mouse(self, kind, x, y):
        self.game.desktop_tool("mousemove", "--window", self.window, int(x), int(y))
        if kind != "move":
            self.game.desktop_tool("mouse" + kind, 1)

    def key(self, name, control=False):
        if control:
            self.game.desktop_tool("keydown", "ctrl")
        self.game.desktop_tool("keydown", name)
        # a key that is held for longer repeats
        time.sleep(0.4)
        self.game.desktop_tool("keyup", name)
        if control:
            # the editor looks at Ctrl a frame after the other key
            self.frames()
            self.game.desktop_tool("keyup", "ctrl")

    def type(self, text):
        self.game.desktop_tool("type", "--delay", 200, text)

    def stop(self):
        self.game.stop()
        shutil.rmtree(self.folder)


class Editor:
    def __init__(self, game, pictures):
        self.game, self.pictures = game, pictures
        self.puzzles = game.root / "portal2/puzzles/0"

    def log(self):
        return (self.game.root / "portal2/console.log").read_text(errors="replace")

    def wait_for(self, condition, what, timeout=300):
        deadline = time.monotonic() + timeout
        while not (result := condition()):
            expect(self.game.alive(), f"the game quit while waiting for {what}")
            expect(time.monotonic() < deadline, f"no {what} in {timeout} seconds")
            time.sleep(1)
        return result

    def look(self, name):
        path = self.game.root / f"portal2/screenshots/{name}.tga"
        path.unlink(missing_ok=True)
        self.game.console(f"screenshot {name}")
        wide, tall, raw = lighting.read_picture(path, time.monotonic() + 120)
        expect((wide, tall) == SIZE, f"the picture is {wide}x{tall}")
        if self.pictures:
            lighting.write_png(self.pictures / f"{name}.png", wide, tall, raw)
        return raw

    def pause(self, seconds):
        time.sleep(seconds)
        self.game.frames()

    def click(self, place):
        self.game.mouse("move", *place)
        self.pause(0.8)
        self.game.mouse("down", *place)
        self.pause(0.3)
        self.game.mouse("up", *place)
        self.pause(2)

    def drag(self, start, end, steps=60):
        """Small steps, because the editor starts a drag only while the mouse is still over the button."""
        self.game.mouse("move", *start)
        self.pause(0.8)
        self.game.mouse("down", *start)
        self.pause(0.3)
        for step in range(1, steps + 1):
            self.game.mouse("move", *(a + (b - a) * step / steps for a, b in zip(start, end)))
            time.sleep(0.06)
            if step <= 3:
                self.game.frames()
        self.pause(1)
        self.game.mouse("up", *end)
        self.pause(2)

    def key(self, name, control=False):
        self.game.key(name, control)
        self.pause(3)


def changed(before, after):
    """How many of the picture's pixels differ by more than a little."""
    return sum(abs(a - b) > 16 for a, b in zip(before[1::3], after[1::3]))


def visible(picture):
    """Whether a quarter of the picture is not black. The dark entrance is about half black."""
    green = picture[1::3]
    return sum(value > 8 for value in green) > len(green) / 4


def make_and_play(editor, polished=False):
    """A person makes a puzzle, saves it, builds it and plays it."""
    editor.game.console("cm_play_intro_video 0", "con_drawnotify 0", "developer 0", "cl_showfps 0")
    # the menu starts the Puzzle Maker a little after the console answers
    time.sleep(15)
    editor.click(COMMUNITY_CHAMBERS)
    if polished:
        editor.key("Return")
    else:
        editor.click(CREATE_CHAMBERS)
    editor.click(NEW_CHAMBER)
    editor.wait_for(lambda: "END loading assets" in editor.log(), "editor")
    time.sleep(10)
    empty = editor.look("1-new")

    editor.click(FLOOR)
    selected = editor.look("2-selected")
    expect(changed(empty, selected) > 500, "a click on the floor selected nothing")
    editor.key("equal")
    raised = editor.look("3-raised")
    expect(changed(selected, raised) > 2000, "= did not raise the floor")
    editor.key("z", control=True)
    expect(changed(selected, editor.look("4-undone")) < 500, "undo did not lower the floor again")
    editor.key("y", control=True)
    expect(changed(raised, editor.look("5-redone")) < 500, "redo did not raise the floor again")

    editor.click(PALETTE)
    expect(changed(raised, editor.look("6-palette")) > 2000, "the palette did not open")
    editor.drag(CUBE_BUTTON, ANOTHER_FLOOR)
    editor.look("6-cube")

    editor.key("s", control=True)
    # Valve's window does not save a puzzle without a name
    editor.game.type("test")
    time.sleep(1)
    editor.look("7-save")
    editor.click(SAVE_BUTTON)

    def saved():
        return [path for path in editor.puzzles.glob("*.p2c") if path.stem != "autosave"]
    puzzle = editor.wait_for(saved, "saved puzzle", 60)[0].read_text(errors="replace")
    expect('"test"' in puzzle, "the saved puzzle has another name")
    expect('"ITEM_CUBE"' in puzzle, "the saved puzzle has no cube")

    time.sleep(3)
    editor.click((508, 31) if polished else PLAY_BUTTON)
    editor.look("8-building")

    def built():
        failed = re.search(r"^V(BSP|VIS|RAD) failed\.\s+.*", editor.log(), re.M)
        expect(not failed, failed and failed[0])
        return re.search(r"^map +: +puzzlemaker.preview", editor.game.console("status"), re.M | re.I)
    editor.wait_for(built, "built map", editor.game.build_time)
    time.sleep(20)
    editor.wait_for(lambda: visible(editor.look("9-playing")), "chamber in the picture", 600)
    cube = editor.game.console('script printl("cube " + (Entities.FindByClassname(null, "prop_weighted_cube") != null))')
    expect(re.search("cube (true|1)", cube), f"the built map has no cube: {cube[-200:]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--build-dir", type=pathlib.Path, help="a Linux or Windows build (default: the Mac app)")
    parser.add_argument("--polished", action="store_true", help="use the polished menu and toolbar layout")
    parser.add_argument("--pictures", type=pathlib.Path, help="keep a picture of each step in this folder")
    args = parser.parse_args()
    if args.pictures:
        args.pictures.mkdir(parents=True, exist_ok=True)
    if not args.build_dir and load("campaign_run", HERE / "run.py").retail_missing():
        return 0
    begun, game = time.monotonic(), None
    try:
        game = Desktop(args.build_dir) if args.build_dir else Mac()
        editor = Editor(game, args.pictures)
        try:
            make_and_play(editor, polished=args.polished)
        except AssertionError:
            if args.pictures:
                shutil.copy(game.root / "portal2/console.log", args.pictures)
                if game.alive():
                    editor.look("failed")
            raise
        result = "PASS"
    except AssertionError as error:
        result = f"FAIL {error}"
    finally:
        if game:
            game.stop()
    print(f"puzzle_maker {time.monotonic() - begun:.0f} s  {result}")
    return result != "PASS"


if __name__ == "__main__":
    sys.exit(main())

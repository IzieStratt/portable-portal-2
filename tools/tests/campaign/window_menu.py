#!/usr/bin/env python3
"""Check that the Mac window opens centered, and that the retail main menu works from the keyboard.

    python3 tools/tests/campaign/window_menu.py
    python3 tools/tests/campaign/window_menu.py --only main_menu_keys
    python3 tools/tests/campaign/window_menu.py --fullscreen   # takes over the screen for two minutes

Plays the Mac build with the same invisible window as run.py, but where the game puts it, not off the
screen. Keys go through AppKit and SDL. --fullscreen runs only the check that needs the real screen, in
a visible window without sound. It starts only when nobody has used the keyboard or mouse for 10 minutes,
and as soon as someone does, it kills the game and gives the screen back. Exit status is 1 when a check
fails, 75 when --fullscreen could not start or was cut short, and 0 with a note when there are no retail
files.
"""
import argparse
import contextlib
import ctypes
import os
import pathlib
import re
import signal
import subprocess
import sys
import threading
import time

import playback
from playback import campaign, expect

UP, DOWN, LEFT, RIGHT, RETURN, SPACE, ESCAPE = 126, 125, 123, 124, 36, 49, 53
CHECKS = {}


def check(**setup):
    def add(function):
        CHECKS[function.__name__] = function, setup
        return function
    return add


# --------------------------------------------------------------------------- the window

class Rect(ctypes.Structure):
    _fields_ = [(name, ctypes.c_double) for name in "xywh"]


def display():
    """Size of the main display in points, and its pixels per point."""
    quartz = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    quartz.CGDisplayBounds.restype = Rect
    quartz.CGDisplayCopyDisplayMode.restype = ctypes.c_void_p
    quartz.CGDisplayModeGetPixelWidth.argtypes = [ctypes.c_void_p]
    quartz.CGDisplayModeGetPixelWidth.restype = ctypes.c_size_t
    main = quartz.CGMainDisplayID()
    bounds = quartz.CGDisplayBounds(main)
    pixels = quartz.CGDisplayModeGetPixelWidth(quartz.CGDisplayCopyDisplayMode(main))
    return (bounds.w, bounds.h), pixels / bounds.w


def picture(game):
    """Left, top, width and height of the game's picture in points, as macOS sees the window."""
    windows = game.windows()
    expect(windows, "the game has no window" if game.alive() else "the game quit")
    # macOS gives an app in front a 500x500 window that is never shown, so it is on no Space
    shown = [window for window in windows if window.get("spaces") != 0] or windows
    frame = max(shown, key=lambda window: window.get("w", 0) * window.get("h", 0))
    return frame["x"], frame["y"], frame["w"], frame["h"]


def record(game, step):
    """Print every window of the game, whichever one the checks look at."""
    windows = [f"  window {w.get('id')}: {w.get('w', 0):g}x{w.get('h', 0):g} at {w.get('x', 0):g},"
               f"{w.get('y', 0):g}, layer {w.get('layer')}, alpha {w.get('alpha')}, "
               f"on screen {w.get('onscreen')}, on {w.get('spaces')} Spaces" for w in game.windows()]
    now = time.time()
    clock = time.strftime("%H:%M:%S", time.localtime(now)) + f".{int(now * 10 % 10)}"
    print("\n".join([f"  {clock} {step}", *(windows or ["  no window"])]), flush=True)


@contextlib.contextmanager
def recorded(game):
    """Also print the game's windows each time one of them changes."""
    done = threading.Event()
    (wide, tall), scale = display()
    record(game, f"start, on a {wide:g}x{tall:g} screen at {scale:g}x")

    def watch():
        last = game.windows()
        while not done.wait(0.1):
            windows = game.windows()
            if windows != last:
                record(game, "a window changed")
                last = windows

    thread = threading.Thread(target=watch)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()
        record(game, "end")


def expect_centered(game, size, scale):
    """The picture has this size in pixels, and its middle is the middle of the screen."""
    screen, _ = display()
    wide, tall = size[0] / scale, size[1] / scale
    deadline = time.monotonic() + 10
    while True:
        x, y, w, h = picture(game)
        # the title bar is above the picture
        middle = x + w / 2, y + h - tall / 2
        off = max(abs(middle[0] - screen[0] / 2), abs(middle[1] - screen[1] / 2))
        if abs(w - wide) <= 1 and 0 <= h - tall < 50 and off <= 1:
            print(f"  {size[0]}x{size[1]} at {scale:g}x: middle of the picture {middle}, "
                  f"of the screen {(screen[0] / 2, screen[1] / 2)}", flush=True)
            return
        expect(time.monotonic() < deadline,
               f"a {size[0]}x{size[1]} window at {scale:g}x is {w:g}x{h:g} at {x:g},{y:g}, with the "
               f"middle of its picture at {middle}, not {(screen[0] / 2, screen[1] / 2)}")
        time.sleep(0.2)


def centered_at(game, scale, first, others):
    expect_centered(game, first, scale)
    for size in others:
        game.console.query("mat_setvideomode {} {} 1".format(*size), timeout=60)
        expect_centered(game, size, scale)


@check(size=(1280, 720))
def window_centered(game):
    """The window opens in the middle of this screen, stays there at other sizes, and has no edges to drag."""
    centered_at(game, display()[1], (1280, 720), ((640, 480), (1920, 1200), (1024, 768)))
    expect(not game.ui.resizable(), "a person can resize the window, which retail does not allow")


@check(size=(1024, 768), environment={"SDL_VIDEO_HIGHDPI_DISABLED": "1"})
def window_centered_1x(game):
    """The same with one pixel per point, as on a screen that is not Retina."""
    centered_at(game, 1, (1024, 768), ((640, 480), (1280, 720)))


# --------------------------------------------------------------------------- the person at the Mac

def idle():
    """Seconds since someone last used the keyboard or mouse.

    Counts only what the hardware sends. Our keys are posted inside the game, so they do not count.
    """
    quartz = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    seconds = quartz.CGEventSourceSecondsSinceLastEventType
    seconds.argtypes, seconds.restype = [ctypes.c_int32, ctypes.c_uint32], ctypes.c_double
    hardware, any_event = 1, 0xffffffff
    return seconds(hardware, any_event)


class Borrowed:
    """The screen, for as long as nobody uses the Mac. Kills this script's game when someone does."""

    IDLE, LIMIT = 600, 150

    def __enter__(self):
        self.stopped = None
        self.front = campaign.osascript('tell application "System Events" to get unix id of '
                                        'first application process whose frontmost is true').strip()
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.watch)
        self.thread.start()
        return self

    def watch(self):
        end = time.monotonic() + self.LIMIT
        while not self.done.wait(0.1):
            if idle() < self.IDLE:
                self.stopped = "someone used the keyboard or mouse"
            elif time.monotonic() > end:
                self.stopped = f"it took more than {self.LIMIT} seconds"
            if self.stopped:
                # again until the end, in case the game was only just starting
                subprocess.run(["pkill", "-KILL", "-P", str(os.getpid()), "-x", "portal2_osx"])

    def __exit__(self, *_):
        self.done.set()
        self.thread.join()
        if self.front:
            campaign.osascript('tell application "System Events" to set frontmost of '
                               f'(first process whose unix id is {self.front}) to true')


# --------------------------------------------------------------------------- the menu

def visible(game, name):
    return any(panel["visible"] for panel in game.ui.info(name))


def wait_until(game, condition, message):
    deadline = time.monotonic() + 10
    while not condition():
        expect(game.alive(), "the game quit")
        expect(time.monotonic() < deadline, f"{message}, the focus is on {game.ui.focus()}")
        time.sleep(0.1)


def press(game, key):
    game.ui.press(key)
    time.sleep(0.4)
    return game.ui.focus()["name"]


def go_to(game, button, key=DOWN):
    """Press an arrow key until this button has the focus."""
    seen = [game.ui.focus()["name"]]
    while seen[-1] != button:
        expect(len(seen) < 12, f"the arrow keys do not reach {button}, only {seen}")
        seen.append(press(game, key))


def open_row(game, button, menu):
    """Open the menu behind a button, and wait for the flip that ignores every key while it runs."""
    go_to(game, button)
    press(game, RETURN)
    wait_until(game, lambda: visible(game, menu), f"{button} did not open {menu}")
    time.sleep(FLIP)


def open_menu(game, *path):
    """Wait for the main menu, then open the menus behind these buttons."""
    ready = None

    def settled():
        # the first row has the focus for a moment, loses it for about two seconds, and gets it back
        nonlocal ready
        if not visible(game, "MainMenu") or game.ui.focus()["name"] not in MAIN_MENU:
            ready = None
        elif ready is None:
            ready = time.monotonic()
        return ready is not None and time.monotonic() - ready > 1

    wait_until(game, settled, "the main menu did not open")
    for button, menu in path:
        open_row(game, button, menu)


# seconds a menu takes to flip in, with some to spare
FLIP = 1.5
VIDEO = ("BtnOptions", "Options"), ("BtnVideo", "Video")
MAIN_MENU = ["BtnPlaySolo", "BtnCoOp", "BtnCommunity", "BtnOptions", "BtnExtras", "BtnQuit",
             "BtnEconUI"]


@check(size=(1280, 720))
def main_menu_keys(game):
    """The arrow keys go through every row of the main menu, both ways, and around the ends."""
    open_menu(game)
    down = [press(game, DOWN) for _ in MAIN_MENU]
    expect(down == MAIN_MENU[1:] + MAIN_MENU[:1], f"the down arrow went to {down}")
    up = [press(game, UP) for _ in MAIN_MENU]
    expect(up == MAIN_MENU[::-1], f"the up arrow went to {up}")


@check(size=(1280, 720))
def options_and_back(game):
    """Return opens Options and Video, and Escape goes back to the row that opened each."""
    open_menu(game, *VIDEO)
    for menu, row in (("Options", "BtnVideo"), ("MainMenu", "BtnOptions")):
        press(game, ESCAPE)
        wait_until(game, lambda: visible(game, menu) and game.ui.focus()["name"] == row,
                   f"Escape did not go back to {row} in {menu}")
        time.sleep(FLIP)


def apply(game, *presses, on="DrpSplitScreenDirection"):
    """Press keys on rows of the open video menu, apply with Space, and return what was saved.

    Space on a row that lists choices also moves it one step, forward or back by where the mouse is, so
    this presses it on a row that does not matter here. The split screen row is off when the window is
    narrower than 16:10.
    """
    for row, key in presses:
        go_to(game, row)
        press(game, key)
    go_to(game, on)
    folder = pathlib.Path(game.data_dir)
    for config in folder.rglob("video.txt"):
        config.unlink()
    game.ui.press(SPACE)
    wait_until(game, lambda: any(folder.rglob("video.txt")), "the video menu saved nothing")
    time.sleep(1)
    saved = dict(re.findall(r'"setting\.(\w+)"\s+"(\d+)"', next(folder.rglob("video.txt")).read_text()))
    return (int(saved["defaultres"]), int(saved["defaultresheight"])), saved["fullscreen"] == "1"


def back_to_video(game):
    """Applying closes the video menu, so open it again."""
    wait_until(game, lambda: visible(game, "Options"), "Space did not go back to Options")
    time.sleep(FLIP)
    open_row(game, "BtnVideo", "Video")


# overwrites freed memory, so using it fails every time
SCRIBBLE = {"MallocScribble": "1"}


@check(size=(1280, 720), environment=SCRIBBLE)
def video_menu_windowed(game):
    """Resolutions and shapes picked in the video menu are saved, and the window follows, centered."""
    open_menu(game, *VIDEO)
    seen = [(1280, 720)]
    for row, key in (("DrpResolution", RIGHT), ("DrpAspectRatio", RIGHT), ("DrpAspectRatio", LEFT)):
        size, fullscreen = apply(game, (row, key))
        expect(not fullscreen and size not in seen, f"{row} saved {size}, fullscreen {fullscreen}")
        expect_centered(game, size, display()[1])
        seen.append(size)
        # wide again, for the split screen row
        game.console.query("mat_setvideomode 1280 720 1", timeout=60)
        back_to_video(game)


def expect_whole_screen(game):
    """The window covers the screen, but for the strip beside the camera housing on some Macs."""
    (wide, tall), _ = display()
    deadline = time.monotonic() + 10
    while True:
        x, y, w, h = picture(game)
        if x == 0 and w == wide and 0 <= y < 50 and y + h == tall:
            return
        expect(time.monotonic() < deadline, f"the window is {w:g}x{h:g} at {x:g},{y:g} on a "
               f"{wide:g}x{tall:g} screen")
        time.sleep(0.2)


@check(size=(1280, 720), window_shim="visible")
def fullscreen_menu(game):
    """The video menu goes to fullscreen, changes the resolution there, and comes back to a window."""
    with recorded(game):
        # the test settings say no border, which the Mac menu does not list
        game.console.query("mat_setvideomode 1280 720 1 0", timeout=60)
        open_menu(game, *VIDEO)
        record(game, "the video menu is open in a window")
        # fullscreen offers one shape, so Space cannot move that row
        shape = "DrpAspectRatio"
        first, fullscreen = apply(game, ("DrpDisplayMode", LEFT), on=shape)
        record(game, f"saved {first}, fullscreen {fullscreen}")
        expect(fullscreen, f"{first} was saved as a window")
        expect_whole_screen(game)
        back_to_video(game)
        second, fullscreen = apply(game, ("DrpResolution", LEFT), on=shape)
        record(game, f"saved {second}, fullscreen {fullscreen}")
        expect(fullscreen and second != first,
               f"{second} was saved after {first}, fullscreen {fullscreen}")
        expect_whole_screen(game)
        back_to_video(game)
        size, fullscreen = apply(game, ("DrpDisplayMode", RIGHT), on=shape)
        record(game, f"saved {size}, fullscreen {fullscreen}")
        expect(not fullscreen, f"{size} was saved as fullscreen")
        # macOS takes a second to leave the fullscreen space, and must not move the window after that
        expect_centered(game, size, display()[1])
        time.sleep(3)
        record(game, "3 seconds after the window was centered")
        expect_centered(game, size, display()[1])


# --------------------------------------------------------------------------- running

def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", help="comma-separated check names")
    parser.add_argument("--fullscreen", action="store_true",
                        help="run only fullscreen_menu, which takes over the screen")
    parser.add_argument("--list", action="store_true", help="list the checks and exit")
    args = parser.parse_args()
    if args.list:
        for name, (function, _) in CHECKS.items():
            print(f"{name:<20} {function.__doc__}")
        return 0
    hidden = [name for name in CHECKS if name != "fullscreen_menu"]
    names = args.only.split(",") if args.only else hidden
    if args.fullscreen:
        names = ["fullscreen_menu"]
    elif unknown := set(names) - set(hidden):
        parser.error(f"unknown checks: {sorted(unknown)}")
    if campaign.retail_missing():
        return 0
    if names is hidden:
        campaign.skip("fullscreen menu on a Mac", "it takes over the screen. --fullscreen runs it")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    if args.fullscreen:
        if idle() < Borrowed.IDLE:
            print(f"not started: someone used the keyboard or mouse {idle():.0f} seconds ago")
            return 75
        with Borrowed() as screen:
            status = run(names)
        if screen.stopped:
            print(f"cut short: {screen.stopped}")
            return 75
        return status
    return run(names)


def run(names):
    failed = []
    for name in names:
        function, setup = CHECKS[name]
        begun, game = time.monotonic(), None
        try:
            game = start(**setup)
            function(game)
            result = "PASS"
        except (AssertionError, campaign.GameGone) as error:
            result = f"FAIL {error}"
            failed.append(name)
        finally:
            if game:
                playback.stop_game(game)
        print(f"{name:<20} {time.monotonic() - begun:5.1f} s  {result}", flush=True)
    print(f"{len(names) - len(failed)} passed, {len(failed)} failed")
    return bool(failed)


def start(size, environment={}, **options):
    os.environ.update(environment)
    try:
        game = playback.start_game(window=("-w", str(size[0]), "-h", str(size[1])), sound_dir=None,
                                   **options)
    finally:
        for name in environment:
            del os.environ[name]
    game.ui.wait_ready()
    return game


if __name__ == "__main__":
    sys.exit(main())

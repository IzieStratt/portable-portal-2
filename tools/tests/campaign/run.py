#!/usr/bin/env python3
"""Campaign scenario runner for the native macOS Portal 2 port.

Launches one isolated, hidden, silent game,
drives it through the network console, imports every scenarios_*.py next to this
file and runs each scenario: fresh map, wait for the map to be ready, setup,
wait, checks, and optionally save/load/wait/checks again. A scenario fails on a
check mismatch, a VScript error in its console output, or the game dying.

    python3 tools/tests/campaign/run.py                 # all scenarios
    python3 tools/tests/campaign/run.py --quick         # all but the sweep of every map
    python3 tools/tests/campaign/run.py --list
    python3 tools/tests/campaign/run.py --only id1,id2
    python3 tools/tests/campaign/run.py --keep-running  # reuse a game on the port
    python3 tools/tests/campaign/run.py --serial        # old single-game behaviour

The retail files come from $PORTAL2_DIR, by default ~/portal2, and are only
read. Without them the runner says so and exits 0.

Each run gets its own APFS-cloned copy of Portal 2.app, its own HOME, its own
console port from 29020-29029, and its own results file, so several runs can
execute concurrently. The engine's single-instance flock
(/tmp/source_engine_<CRC32(-game)>.lock, launcher/launcher.cpp
GrabSourceMutex) is redirected into the run directory by a test-only DYLD
shim (lockshim/); the game still runs with the canonical `-game portal2`, so
no engine behaviour changes. The shared game.lock is held only while cloning
the app (near-instant with `cp -c`), never for the whole run. Use --serial to
restore the old fully-locked single-game behaviour.

The window itself is invisible: a second DYLD shim (tools/tests/shim/
windowshim.m) gives it alpha 0, parks it outside every display and removes it
from Mission Control, the Dock, Cmd-Tab and keyboard focus. Each launch checks
the result with CGWindowListCopyWindowInfo (tools/tests/cgwin.c) and falls back
to hiding the process if a window is ever visible. `game.windows()` returns
that WindowServer view.

Results are written to .amp/in/milestone/campaign/results-<runid>.json (and
refreshed to results.json for readers of the old path). The runner always
quits the game it started and deletes its copy, including on Ctrl-C/SIGTERM.
"""
import argparse
import atexit
import glob
import importlib.util
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, os.path.join(REPO, "tools", "tests"))
from skips import skip
CAMPAIGN = os.path.join(REPO, ".amp", "in", "milestone", "campaign")
RUNS_DIR = os.path.join(CAMPAIGN, "runs")
HOME_DIR = os.path.join(CAMPAIGN, "home")  # legacy serial home; parallel runs use their own
RESULTS = os.path.join(CAMPAIGN, "results.json")
LOCK_DIR = os.path.join(REPO, ".amp", "in", "milestone", "game.lock")
PORT_CLAIM_DIR = os.path.join(CAMPAIGN, ".port-claims")
RETAIL_ROOT = os.path.realpath(os.environ.get("PORTAL2_DIR") or os.path.expanduser("~/portal2"))
APP_DIR = os.path.join(REPO, "dist", "Portal 2-mac-needs-game-files.app")
APP_LAUNCHER = os.path.join(APP_DIR, "Contents", "MacOS", "Portal 2")
LOCKSHIM_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lockshim")
SHIM_DIR = os.path.join(REPO, "tools", "tests", "shim")
TEST_ROOT = os.path.join(REPO, ".amp", "in")
PORT_RANGE = range(29020, 29030)
PASSWORD = "milestone-7731"
ERROR_PATTERNS = ("SCRIPT ERROR", "AN ERROR HAS OCCURED", "wrong FIELD_ type", "Bad field type")
HELD_KEYS = ("forward", "back", "moveleft", "moveright", "jump", "duck", "use", "attack", "attack2")
OPS = ("==", "!=", "<", ">", "approx", "contains")

# Campaign runs launch windowed 800x600 (-windowed -noborder -w 800 -h 600).
# Retail update/cfg/video.txt ships fullscreen "1"; the engine reapplies it
# over the launch args on relaunch. Seed-pin it windowed (see pin_windowed_video).
VIDEO_PIN_FILES = ("video.txt", "videodefaults.txt")
VIDEO_WINDOWED = {"setting.fullscreen": "0", "setting.nowindowborder": "1",
                  "setting.defaultres": "800", "setting.defaultresheight": "600"}

NOT_HIDDEN = "stopped the game, because it could not be confirmed hidden"

# Outside every display, so a test game can't show through translucent windows.
PARKED = ("-noborder", "-negx", "6000", "-negy", "6000", "-w", "800", "-h", "600")

HIDE_SCRIPT = ('tell application "System Events" to set visible of '
               '(every process whose unix id is {}) to false')
VISIBLE_SCRIPT = ('tell application "System Events" to get visible of '
                  '(every process whose unix id is {})')


VERBOSE = False


def log(message):
    print(message, flush=True)


def debug(message):
    if VERBOSE:
        print("    . " + message.replace("\r\n", "\n").replace("\n", "\n    . "), flush=True)


# --------------------------------------------------------------------------- console

class GameGone(Exception):
    pass


class Console:
    def __init__(self, port):
        self.port = port

    def query(self, commands, timeout=30):
        """Run newline-separated commands; return everything the console printed."""
        if isinstance(commands, str):
            commands = commands.split("\n")
        marker = "CAMPAIGN_END_" + secrets.token_hex(8)
        payload = f"PASS {PASSWORD}\n" + "\n".join(commands) + f"\necho {marker}\n"
        try:
            connection = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        except OSError as error:
            raise GameGone(f"cannot connect to console {self.port}: {error}")
        output = b""
        deadline = time.monotonic() + timeout
        try:
            connection.settimeout(0.2)
            # sendall loops internally, so its own timeout bounds the whole send.
            connection.settimeout(timeout)
            try:
                connection.sendall(payload.encode())
            except OSError as error:
                raise GameGone(f"console connection failed: {error}")
            connection.settimeout(0.2)
            while marker.encode() not in output:
                if time.monotonic() > deadline:
                    raise AssertionError(f"console query timed out after {timeout}s: "
                                         f"{commands!r}\n{output.decode(errors='replace')[-2000:]}")
                try:
                    chunk = connection.recv(65536)
                except socket.timeout:
                    continue
                except OSError as error:
                    raise GameGone(f"console connection failed: {error}")
                if not chunk:
                    raise GameGone("game closed the console connection")
                output += chunk
        finally:
            connection.close()
        text = output.decode(errors="replace")
        debug(f"console: {commands!r} -> {text.strip()[:600]!r}")
        return text


def wait_port(port, process, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            return False
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            time.sleep(0.25)
    return False


# --------------------------------------------------------------------------- vgui

class Ui:
    """Drive the game's VGUI through the uishim socket, without pixel clicks.

    The shim runs inside the game and resolves the engine's own interfaces
    (IPanel/IVGui/IInputInternal in vgui2, ISurface in vguimatsurface, IGameUI
    in client) with CreateInterface; requests execute on the game's main
    thread. Selectors are "name=NAME" (default), "class=CLASS", "path=A/B/C"
    or "id=VPANEL"; names match exactly first, then as a prefix.

        game.ui.tree()                     panel tree from the VGUI roots
        game.ui.text("PauseMenu")          every label under that panel
        game.ui.click("ResumeGame")        press and release the button
        game.ui.command("PauseMenu", "ResumeGame")
        game.ui.gameui("activate")         open the game UI (pause/main menu)
        game.ui.key("pressed", 27)         KEY_ESCAPE
    """

    def __init__(self, path, timeout=20):
        self.path = path
        self.timeout = timeout
        self.connection = None

    def close(self):
        if self.connection is not None:
            try:
                self.connection.close()
            except OSError:
                pass
            self.connection = None

    def request(self, *fields):
        payload = "\t".join(str(field) for field in fields) + "\n"
        for attempt in (1, 2):
            if self.connection is None:
                try:
                    self.connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    self.connection.settimeout(self.timeout)
                    self.connection.connect(self.path)
                except OSError as error:
                    self.close()
                    if attempt == 2:
                        raise AssertionError(f"ui shim socket {self.path}: {error}")
                    time.sleep(0.5)
                    continue
            try:
                self.connection.sendall(payload.encode())
                reply = b""
                while not reply.endswith(b"\n"):
                    chunk = self.connection.recv(65536)
                    if not chunk:
                        raise OSError("ui shim closed the connection")
                    reply += chunk
            except OSError:
                self.close()
                if attempt == 2:
                    raise
                time.sleep(0.5)
                continue
            try:
                result = json.loads(reply.decode(errors="replace"))
            except ValueError:
                raise AssertionError(f"ui shim sent invalid JSON: {reply[:400]!r}")
            if not result.get("ok"):
                raise AssertionError(f"ui shim error: {result.get('error')}")
            return result
        raise AssertionError("unreachable")

    def ping(self):
        return self.request("ping")

    def tree(self, maxdepth=6):
        """The panel tree: roots with name, class, visible, text and children."""
        return self.request("tree", maxdepth)["roots"]

    def find(self, selector):
        return self.request("find", selector)["matches"]

    def info(self, selector):
        return self.request("info", selector)["panels"]

    def text(self, selector):
        """The text of the first matching panel (a button's caption counts)."""
        panels = self.request("text", selector)["panels"]
        for panel in panels:
            if panel.get("text"):
                return panel["text"]
        return ""

    def texts(self, selector):
        return self.request("text", selector)["panels"]

    def click(self, selector, mouse=False):
        verb = "clickmouse" if mouse else "click"
        result = self.request(verb, selector)
        if not result.get("clicked"):
            raise AssertionError(f"ui click: nothing clicked for {selector!r}")
        return result["panels"]

    def command(self, selector, command):
        return self.request("command", selector, command)

    def gameui(self, action):
        return self.request("gameui", action)

    def key(self, action, code):
        return self.request("key", action, code)

    def press(self, keycode, control=False, text=""):
        """Press and release a key through AppKit and SDL, as the keyboard does.

        The code is macOS's own, such as 125 for the down arrow.
        """
        return self.request("press", keycode, 0x40001 if control else 0, text)

    def mouse(self, kind, x, y, n=0):
        """Move, press or release the mouse, or turn its wheel n steps, for SDL's window only.

        The real cursor does not move. x and y are pixels from the window's top left. Button 0 is left and 1 is right.
        """
        return self.request("mouse", kind, x, y, n)

    def viewangles(self, pitch, yaw, roll=0.0):
        """Set the client's view angles (the base of the next usercmd)."""
        return self.request("viewangles", pitch, yaw, roll)

    def angles(self):
        return self.request("angles")

    def clientcmd(self, command):
        """Run a client command in-process (works during demo playback too)."""
        return self.request("clientcmd", command)

    def focus(self):
        return self.request("focus")["focus"]

    def resizable(self):
        return self.request("resizable")["resizable"]

    def wait_ready(self, timeout=60):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                return self.ping()
            except (AssertionError, OSError):
                time.sleep(0.25)
        raise AssertionError(f"ui shim did not answer on {self.path} within {timeout}s")


# --------------------------------------------------------------------------- game process

def osascript(script, timeout=10):
    try:
        return subprocess.run(["osascript", "-e", script], capture_output=True, text=True,
                              timeout=timeout).stdout.strip()
    except subprocess.TimeoutExpired:
        return ""


def game_pids():
    try:
        return [int(p) for p in subprocess.run(["pgrep", "-x", "portal2_osx"],
                                               capture_output=True, text=True).stdout.split()]
    except ValueError:
        return []


def foreign_games():
    """portal2_osx processes that are not test games.

    Parallel runs exec the game directly, so their HOME is in the environment
    (ps -E) under an isolated directory. Every worker's test game lives under
    .amp/in; a game whose HOME is anything else (the owner's real
    HOME, or a hand launch) means the owner is playing: runners must not launch
    over it. A game with no readable HOME counts as foreign. Other workers'
    test games are not foreign: parallel games are allowed up to the machine
    limit, and this run only ever quits the process it started.
    """
    foreign = []
    for pid in game_pids():
        result = subprocess.run(["ps", "-E", "-o", "command=", "-p", str(pid)],
                                capture_output=True, text=True)
        match = re.search(r"HOME=(\S+)", result.stdout)
        home = match.group(1) if match else ""
        if not home or not os.path.abspath(home).startswith(TEST_ROOT + os.sep):
            foreign.append((pid, home or "unknown"))
    return foreign


def port_listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def claim_port(preferred, timeout=120, run_id=None):
    """Claim a free campaign port, honouring an explicit preference.

    A port is free only when nothing listens on it and no live run holds its
    claim file. Claims are directories (atomic mkdir) under PORT_CLAIM_DIR;
    stale claims whose owner process is gone are reclaimed. Returns
    (port, claim_dir); caller must release_port() it.
    """
    os.makedirs(PORT_CLAIM_DIR, exist_ok=True)
    deadline = time.monotonic() + timeout
    order = [preferred] + [p for p in PORT_RANGE if p != preferred] if \
        preferred in PORT_RANGE else list(PORT_RANGE)
    while True:
        for port in order:
            if port_listening(port):
                continue
            claim = os.path.join(PORT_CLAIM_DIR, str(port))
            try:
                os.mkdir(claim)
            except FileExistsError:
                owner_file = os.path.join(claim, "owner")
                stale = False
                try:
                    owner = open(owner_file).read().strip().split()
                    pid = int(owner[0]) if owner else 0
                    if pid:
                        try:
                            os.kill(pid, 0)
                        except ProcessLookupError:
                            stale = True
                        except PermissionError:
                            pass
                except FileNotFoundError:
                    stale = False
                except (OSError, ValueError, IndexError):
                    stale = True
                if stale:
                    shutil.rmtree(claim, ignore_errors=True)
                    try:
                        os.mkdir(claim)
                    except FileExistsError:
                        continue
                else:
                    continue
            try:
                with open(os.path.join(claim, "owner"), "w") as handle:
                    handle.write(f"{os.getpid()} {run_id or ''} {time.ctime()}\n")
            except (FileNotFoundError, NotADirectoryError):
                continue  # reclaimed under us; retry
            if port_listening(port):  # raced with another launcher
                shutil.rmtree(claim, ignore_errors=True)
                continue
            return port, claim
        if time.monotonic() > deadline:
            raise SystemExit(f"no free campaign port in {PORT_RANGE.start}-{PORT_RANGE.stop - 1} "
                             f"after {timeout}s (preferred {preferred})")
        time.sleep(2)


def release_port(claim):
    if claim:
        shutil.rmtree(claim, ignore_errors=True)


def clone_app(dst):
    """APFS-clone the app bundle to dst (`cp -c`); near-instant, no extra disk."""
    parent = os.path.dirname(dst)
    os.makedirs(parent, exist_ok=True)
    tmp = dst + ".tmp-" + str(os.getpid())
    shutil.rmtree(tmp, ignore_errors=True)
    result = subprocess.run(["cp", "-c", "-R", APP_DIR, tmp], capture_output=True, text=True)
    if result.returncode != 0:
        shutil.rmtree(tmp, ignore_errors=True)
        result = subprocess.run(["cp", "-R", APP_DIR, tmp], capture_output=True, text=True)
        if result.returncode != 0:
            raise SystemExit(f"could not copy {APP_DIR}: {result.stderr.strip()}")
    os.rename(tmp, dst)


_shim_lock = threading.Lock()
_shim_paths = {}


def _compiler():
    cc = shutil.which("cc") or shutil.which("clang")
    if not cc:
        raise SystemExit("no C compiler (cc/clang) to build the test harness helpers")
    return cc


def ensure_artifact(name, sources, argv_for, expect_mach_o):
    """Build a test-only helper at most once across processes.

    Every runner process used to rebuild the shared dylib on its first
    launch and atomically rename it over the path other games were loading.
    That churn is unnecessary and can expose a partially published library
    to a concurrent exec/dyld load. Build under an exclusive claim
    directory, validate the result, publish by rename, and reuse any valid
    existing file. A copied dylib is used for the launch itself so the
    shared path can be rebuilt safely later.
    """
    with _shim_lock:
        if _shim_paths.get(name) and os.path.exists(_shim_paths[name]):
            return _shim_paths[name]
        for path in sources:
            if not os.path.exists(path):
                raise SystemExit(f"{name} sources missing: {path}")
        os.makedirs(CAMPAIGN, exist_ok=True)
        dst = os.path.join(CAMPAIGN, f".{name}")
        stamp = dst + ".stamp"
        try:
            source_stamp = ":".join(f"{int(os.stat(x).st_mtime)}:{os.stat(x).st_size}"
                                    for x in sources)
        except OSError:
            source_stamp = None

        def valid():
            if not source_stamp or not (os.path.exists(dst) and os.path.exists(stamp)):
                return False
            try:
                return (open(stamp).read().strip() == source_stamp
                        and os.path.getsize(dst) > 0)
            except OSError:
                return False

        if not valid():
            build_claim = dst + ".build.lock"
            deadline = time.monotonic() + 180
            while True:
                try:
                    os.mkdir(build_claim)
                    break
                except FileExistsError:
                    # Another runner is building; wait briefly, then reuse
                    # its published artifact if it becomes valid.
                    time.sleep(0.25)
                    if valid():
                        break
                    if time.monotonic() > deadline:
                        raise SystemExit(f"timed out waiting for {name} build")
                    continue
            if not valid():
                try:
                    tmp = dst + f".tmp-{os.getpid()}"
                    result = subprocess.run(argv_for(tmp), capture_output=True, text=True)
                    if result.returncode != 0:
                        try: os.unlink(tmp)
                        except OSError: pass
                        raise SystemExit(f"{name} build failed:\n{result.stderr}")
                    # Validate before publishing: a truncated/partial file
                    # must never replace the shared one.
                    check = subprocess.run(["file", tmp], capture_output=True, text=True)
                    if (expect_mach_o and "Mach-O" not in check.stdout) or os.path.getsize(tmp) == 0:
                        try: os.unlink(tmp)
                        except OSError: pass
                        raise SystemExit(f"{name} build produced an invalid file: "
                                         f"{check.stdout} {check.stderr}")
                    os.rename(tmp, dst)
                    if source_stamp:
                        stamp_tmp = stamp + f".tmp-{os.getpid()}"
                        with open(stamp_tmp, "w") as handle:
                            handle.write(source_stamp + "\n")
                        os.rename(stamp_tmp, stamp)
                finally:
                    shutil.rmtree(build_claim, ignore_errors=True)
        _shim_paths[name] = dst
        return dst


def ensure_lockshim():
    """The engine single-instance lock redirect (see lockshim/lockshim.c)."""
    src = os.path.join(LOCKSHIM_DIR, "lockshim.c")
    fish_c = os.path.join(LOCKSHIM_DIR, "fishhook.c")
    fish_h = os.path.join(LOCKSHIM_DIR, "fishhook.h")
    return ensure_artifact(
        "lockshim.dylib", [src, fish_c, fish_h],
        lambda out: [_compiler(), "-arch", "arm64", "-dynamiclib", "-O2", "-o", out,
                     src, fish_c, "-I", LOCKSHIM_DIR, "-ldl"], True)


def ensure_windowshim():
    """The invisible-window shim (see tools/tests/shim/windowshim.m)."""
    src = os.path.join(SHIM_DIR, "windowshim.m")
    return ensure_artifact(
        "windowshim.dylib", [src],
        lambda out: [_compiler(), "-arch", "arm64", "-dynamiclib", "-O2", "-o", out, src,
                     "-framework", "AppKit", "-framework", "AudioToolbox", "-framework",
                     "Foundation"], True)


def ensure_soundshim():
    """Records the game's sound instead of playing it (see tools/tests/shim/soundshim.c)."""
    src = os.path.join(SHIM_DIR, "soundshim.c")
    return ensure_artifact(
        "soundshim.dylib", [src],
        lambda out: [_compiler(), "-arch", "arm64", "-dynamiclib", "-O2", "-o", out, src,
                     "-framework", "AudioToolbox", "-framework", "CoreFoundation"], True)


def ensure_cgwin():
    """CGWindowListCopyWindowInfo probe used to verify invisibility."""
    src = os.path.join(REPO, "tools", "tests", "cgwin.c")
    return ensure_artifact(
        "cgwin", [src],
        lambda out: [_compiler(), "-O2", "-o", out, src,
                     "-framework", "CoreGraphics", "-framework", "CoreFoundation"], False)


def ensure_uishim():
    """The VGUI driving shim (see tools/tests/shim/uishim*.mm/.cpp).

    Built against the same static tier1 the game links, so KeyValues in the
    shim shares the process-wide KeyValuesSystem in libvstdlib; tier0 and
    vstdlib symbols resolve from the game's own loaded libraries.
    """
    sources = [os.path.join(SHIM_DIR, "uishim.mm"),
               os.path.join(SHIM_DIR, "uishim_vgui.cpp"),
               os.path.join(SHIM_DIR, "uishim_vgui.h"),
               os.path.join(SHIM_DIR, "uishim_tier1.cpp"),
               os.path.join(REPO, "build_macos", "lib", "libtier1.a")]
    includes = []
    for path in ("public", "public/tier1", "public/tier0", "common", "tier1", "tier0",
                 "compat/arm", "build_macos/compat_inc", "build_macos/libraries/include",
                 "tools/tests/shim"):
        includes += ["-I", os.path.join(REPO, path)]
    defines = ["-DGNUC", "-DPOSIX", "-D_POSIX", "-DCOMPILER_GCC", "-DPLATFORM_64BITS",
               "-DX64BITS", "-DPLATFORM_POSIX", "-DNDEBUG", "-DPORTAL2", "-D_OSX", "-DOSX",
               "-DPLATFORM_OSX", "-D_DLL_EXT=.dylib", "-DUSE_SDL", "-DGL_GLEXT_PROTOTYPES"]
    return ensure_artifact(
        "uishim.dylib", sources,
        lambda out: [_compiler(), "-arch", "arm64", "-dynamiclib", "-O1", "-fvisibility=hidden",
                     "-o", out, sources[0], sources[1], sources[3], sources[4]] + includes + defines +
                    ["-framework", "Cocoa", "-framework", "Foundation",
                     "-Wl,-undefined,dynamic_lookup"], True)


def hide(pid):
    osascript(HIDE_SCRIPT.format(pid))
    return osascript(VISIBLE_SCRIPT.format(pid)) == "false"


def window_is_visible(window):
    """Would the WindowServer composite this window on a display?

    kCGWindowIsOnscreen only means "not ordered out": it stays true for a
    window parked outside every display, and is false for a window on a Space
    the person is not looking at. So a window is seen only when it is on some
    Space, has a non-zero alpha and overlaps a display. A window that was
    never shown is on no Space.
    """
    if window.get("w", 0) <= 0 or window.get("h", 0) <= 0:
        return False
    if window.get("spaces", -1) == 0 and not window.get("onscreen", True):
        return False
    return window.get("alpha", 1.0) > 0.01 and window.get("visible_area", 0) > 0


def writable_retail_links(home_dir):
    """Links inside the isolated HOME that point into retail.

    The app launcher symlinks retail asset directories and files (maps, VPKs)
    into the isolated tree, which is read-only use. Only the game's data root
    (the HOME itself) and the cfg/SAVE/screenshot/bin paths are written, so a
    retail link at one of those names would let the game write into retail.
    """
    writable = re.compile(r"/(SAVE|save|cfg|bin|screenshots|steam_appid\.txt|"
                          r"gameinfo\.txt|runtime-links\.txt|portal2\.log)$")
    data = os.path.join(home_dir, "Library", "Application Support", "Portal 2")
    found = []
    for root, dirs, files in os.walk(home_dir):
        for name in dirs + files:
            path = os.path.join(root, name)
            if os.path.islink(path):
                target = os.path.realpath(path)
                if target.startswith(RETAIL_ROOT) and writable.search(path):
                    found.append(f"{path} -> {target}")
    for path in (home_dir, data, os.path.join(data, "SAVE")):
        if os.path.islink(path) and os.path.realpath(path).startswith(RETAIL_ROOT):
            found.append(f"{path} -> {os.path.realpath(path)}")
    return found


class Game:
    """One test game.

    Parallel mode (default): launches portal2_osx directly from a per-run
    APFS clone with its own HOME, port, lock directory and console log.
    Serial mode: launches the shared app launcher with the shared HOME,
    exactly as before.
    """

    def __init__(self, port, keep_running=False, run_dir=None, home_dir=None,
                 app_dir=None, serial=False, window_shim=True,
                 sound_dir=None, window=PARKED):
        self.port = port
        self.console = Console(port)
        self.keep_running = keep_running
        self.serial = serial
        self.window_shim = window_shim
        self.sound_dir = sound_dir  # record sound here instead of running silent
        self.window = window  # options for the window's place and size
        self.run_dir = run_dir
        # Keep-running games have no home of their own; fall back to the legacy
        # home only so crash_report() can still locate a log path.
        self.home_dir = home_dir or (HOME_DIR if (serial or keep_running) else None)
        self.app_dir = app_dir
        self.process = None
        self.launched_at = None
        self.started_log = 0
        self.started_console_log = 0
        self.hidden_report = None
        self.ui_socket = None
        self._ui = None
        self._cleaned = False
        self._stderr_handle = None
        self.stderr_path = None
        self._stdout_handle = None
        self.stdout_path = None

    @property
    def data_dir(self):
        return os.path.join(self.home_dir, "Library", "Application Support", "Portal 2")

    def console_log_size(self):
        path = os.path.join(self.data_dir, "game", "portal2", "console.log")
        try:
            return os.path.getsize(path)
        except OSError:
            return 0

    def console_log_since(self, start):
        """console.log bytes written after byte offset ``start``.

        Returns bytes (not decoded text) so callers can slice a window in
        bytes before decoding: decoding first and re-encoding truncates at
        invalid UTF-8 (each bad byte becomes a 3-byte replacement char),
        which can cut a real error out of its window. An offset beyond EOF
        means the log shrank (rotation/truncation); read from 0 so the new
        content is not missed.
        """
        path = os.path.join(self.data_dir, "game", "portal2", "console.log")
        try:
            with open(path, "rb") as handle:
                size = os.fstat(handle.fileno()).st_size
                handle.seek(start if start <= size else 0)
                return handle.read()
        except OSError:
            return b""

    @property
    def log_path(self):
        return os.path.join(self.data_dir, "portal2.log")

    @property
    def exe_path(self):
        if self.serial:
            return APP_LAUNCHER
        return os.path.join(self.app_dir, "Contents", "Resources", "game", "portal2_osx")

    # --- lifecycle
    def launch(self, map_name):
        if self.serial:
            others = game_pids()
            if others:
                raise SystemExit("Refusing to launch: a portal2_osx process is already running "
                                 f"({others}). The owner may be playing.")
        if not self.home_dir:
            raise SystemExit("internal error: parallel game without a home directory")
        others = foreign_games()
        if others:
            raise SystemExit("Refusing to launch: a portal2_osx this run did not start is running "
                             f"({others}). The owner may be playing.")
        os.makedirs(self.home_dir, exist_ok=True)
        links = writable_retail_links(self.home_dir)
        if links:
            raise SystemExit(f"Refusing to launch: isolated HOME links into retail: {links[:10]}")
        # Never fullscreen: a stale seeded video.txt overrides -windowed on
        # relaunch. Parallel runs pin at seed time; this re-asserts for every
        # launch path (serial home, crash relaunch, reused HOME).
        video_summary = assert_windowed_video(self.home_dir)
        log(f"  video check: {video_summary}")
        data = self.data_dir
        for sub in ("SAVE", os.path.join("game", "portal2", "cfg")):
            os.makedirs(os.path.join(data, sub), exist_ok=True)
        log_path = self.log_path
        self.started_log = os.path.getsize(log_path) if os.path.exists(log_path) else 0
        # crash_report() tails console.log from where THIS launch started
        # writing. Record its own offset now: started_log is portal2.log's
        # size, which is wrong for console.log (past EOF loses the tail in
        # serial runs, or includes previous games' output when smaller).
        console_path = os.path.join(data, "game", "portal2", "console.log")
        self.started_console_log = (os.path.getsize(console_path)
                                    if os.path.exists(console_path) else 0)
        env = dict(os.environ)
        env.update(HOME=self.home_dir, PORTAL2_STEAM_DIR=RETAIL_ROOT, PORTAL2_TEST_NO_ALERTS="1",
                   SDL_MAC_BACKGROUND_APP="1", SDL_WINDOW_ACTIVATE_WHEN_SHOWN="0",
                   SDL_WINDOW_ACTIVATE_WHEN_RAISED="0",
                   # movies open their own sound device, which -nosound leaves on
                   SDL_AUDIODRIVER="dummy")
        # -noborder + -negx/-negy (retail flags) park the window off-screen so a
        # hidden test game can't show through translucent windows.
        # Parallel runs exec portal2_osx directly (the .app launcher is a bash
        # script and dyld scrubs DYLD_* across it) with the canonical
        # `-game portal2`; the lock shim redirects only the engine lock file.
        if self.serial:
            # Serial runs exec the .app bash launcher, which scrubs DYLD_* across the
            # exec, so the lock/alert shims do not apply there. That is intentional:
            # serial is the interactive single-game mode and must show dialogs.
            command = [APP_LAUNCHER, "-windowed", "-noborder", "-negx", "6000", "-negy", "6000",
                       "-w", "800", "-h", "600", "-nomouse",
                       "-nomousegrab", "-nosound", "-nojoy", "-condebug",
                       "-netconport", str(self.port), "-netconpassword", PASSWORD,
                       "-ip", "127.0.0.1", "+sv_lan", "1", "+sv_cheats", "1", "+developer", "1",
                       "+fps_max", "60"]
            cwd = REPO
        else:
            shim = ensure_lockshim()
            lock_dir = os.path.join(self.run_dir, "lock")
            os.makedirs(lock_dir, exist_ok=True)
            env["PORTAL2_TEST_LOCKDIR"] = lock_dir
            # the .app launcher sets this, and without it the fonts depend on where the app was built
            env["FONTCONFIG_FILE"] = os.path.join(os.path.dirname(self.exe_path), "fonts.conf")
            existing = env.get("DYLD_INSERT_LIBRARIES", "")
            shims = shim
            if self.window_shim == "visible":
                # the shim only turns system sounds off, and the game takes the screen
                env["PORTAL2_TEST_WINDOW"] = "visible"
                for name in ("SDL_MAC_BACKGROUND_APP", "SDL_WINDOW_ACTIVATE_WHEN_SHOWN",
                             "SDL_WINDOW_ACTIVATE_WHEN_RAISED"):
                    del env[name]
                shims = ensure_windowshim() + ":" + shim
            elif self.window_shim:
                # Invisible window: alpha 0, no Mission Control/Dock/Cmd-Tab
                # entry, never key, parked off screen (tools/tests/shim/windowshim.m).
                env["PORTAL2_TEST_WINDOW"] = "1"
                shims = ensure_windowshim() + ":" + shim
            if self.sound_dir:
                os.makedirs(self.sound_dir, exist_ok=True)
                env["PORTAL2_TEST_SOUND_DIR"] = self.sound_dir
                # the shim records what SDL sends to a real device
                del env["SDL_AUDIODRIVER"]
                shims = ensure_soundshim() + ":" + shims
            # VGUI driving over a Unix socket (tools/tests/shim/uishim.mm).
            # Unix socket paths are short (104 bytes), so this lives in /tmp.
            self.ui_socket = os.path.join("/tmp", f"portal2-ui-{os.path.basename(self.run_dir)}.sock")
            try:
                if os.path.exists(self.ui_socket):
                    os.unlink(self.ui_socket)
            except OSError:
                pass
            env["PORTAL2_TEST_UI_SOCK"] = self.ui_socket
            shims = ensure_uishim() + ":" + shims
            env["DYLD_INSERT_LIBRARIES"] = shims + ((":" + existing) if existing else "")
            command = [self.exe_path, "-game", "portal2", "-novid", "-glmdisablemtgl",
                       "-windowed", *self.window, "-nomouse",
                       "-nomousegrab", "-nosound", "-nojoy", "-condebug",
                       "-netconport", str(self.port), "-netconpassword", PASSWORD,
                       "-ip", "127.0.0.1", "+sv_lan", "1", "+sv_cheats", "1", "+developer", "1",
                       "+fps_max", "60",
                       # the engine tries ten ports from its default, too few for many games
                       "-port", str(27100 + 10 * (self.port - PORT_RANGE.start))]
            if self.sound_dir:
                command.remove("-nosound")
            # cwd must be the run's own game dir holding gameinfo.txt + links.
            cwd = os.path.join(data, "game")
            os.makedirs(cwd, exist_ok=True)
        if map_name:
            command += ["+map", map_name]
        log(f"  launching {os.path.basename(self.exe_path)} (port {self.port}, map {map_name or '-'})")
        # Capture stderr (the old code discarded it, so early dyld/engine
        # failures were undiagnosable) and stdout (printf evidence such as
        # the swap-interval line in sdlmgr ShowPixels, and any temp mode
        # dumps) to per-run files that crash reports quote.
        if self.run_dir:
            self.stderr_path = os.path.join(self.run_dir, "portal2-stderr.log")
            self.stdout_path = os.path.join(self.run_dir, "portal2-stdout.log")
        elif self.home_dir:
            self.stderr_path = os.path.join(self.data_dir, "portal2-stderr.log")
            self.stdout_path = os.path.join(self.data_dir, "portal2-stdout.log")
        self._stderr_handle = None
        self._stdout_handle = None
        stderr_target = subprocess.DEVNULL
        stdout_target = subprocess.DEVNULL
        if self.stderr_path:
            try:
                self._stderr_handle = open(self.stderr_path, "ab", buffering=0)
                stderr_target = self._stderr_handle
            except OSError:
                stderr_target = subprocess.DEVNULL
        if self.stdout_path:
            try:
                self._stdout_handle = open(self.stdout_path, "ab", buffering=0)
                stdout_target = self._stdout_handle
            except OSError:
                stdout_target = subprocess.DEVNULL
        self.process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                        stdout=stdout_target, stderr=stderr_target,
                                        start_new_session=True)
        self.launched_at = time.monotonic()
        if self.window_shim != "visible":
            self.confirm_hidden()

    def confirm_hidden(self, timeout=120):
        """Wait until macOS says the game is hidden, and kill the game if it is not.

        The window shim makes the window invisible before it is ever ordered
        in, so one look at a visible window or a focused game is enough. A
        game that has no window with alpha 0 yet is only waited for. Raises
        SystemExit, so that no runner starts another game that would show too,
        also when something else killed the game while this waited.
        """
        # Serial mode execs the .app bash launcher, which scrubs DYLD_* across
        # its exec, so there only the System Events hide applies.
        deadline = time.monotonic() + (20 if self.serial else timeout)
        while time.monotonic() < deadline:
            if self.process.poll() == -signal.SIGKILL:
                raise SystemExit(f"{NOT_HIDDEN}: something else killed it")
            if self.process.poll() is not None:
                raise GameGone(f"game exited during launch (code {self.process.returncode}); "
                               f"see {self.log_path}")
            if self.serial:
                if hide(self.process.pid):
                    return
            else:
                self.hidden_report = report = self.verify_hidden()
                if not report["ok"]:
                    break
                sized = [w for w in report["windows"] if w.get("w", 0) > 0 and w.get("h", 0) > 0]
                if any(w.get("alpha", 1) == 0 for w in sized):
                    log(f"  window hidden: {len(sized)} sized window(s), none on a display or visible")
                    return
            time.sleep(0.25)
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except OSError:
            pass
        self.quit()
        raise SystemExit(f"{NOT_HIDDEN}: {self.hidden_report}")

    def alive(self):
        """False only when a game this runner launched has exited."""
        return self.process is None or self.process.poll() is None

    @property
    def ui(self):
        """VGUI driving for this game (see Ui): find panels, read text, click."""
        if self._ui is None:
            if not self.ui_socket:
                raise AssertionError("this game has no UI shim (only parallel launches inject it)")
            self._ui = Ui(self.ui_socket)
        return self._ui

    # --- invisibility
    def windows(self):
        """The WindowServer's view of this game's windows.

        CGWindowListCopyWindowInfo is what Mission Control, the Dock and
        Cmd-Tab consult, so it is the evidence for "invisible", not the
        absence of a window in a screenshot or a human looking at the screen.
        """
        if self.process is None:
            return []
        try:
            result = subprocess.run([ensure_cgwin(), str(self.process.pid)],
                                    capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired) as error:
            log(f"  WARNING: window list failed: {error}")
            return []
        windows = []
        for line in result.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                windows.append(json.loads(line))
            except ValueError:
                continue
        return windows

    def visible_windows(self):
        """Windows the WindowServer would composite: on screen or alpha > 0."""
        return [window for window in self.windows() if window_is_visible(window)]

    def frontmost(self):
        """True when this game is the frontmost application."""
        if self.process is None:
            return False
        front = osascript('tell application "System Events" to get unix id of '
                          'first application process whose frontmost is true')
        return front.strip() == str(self.process.pid)

    def verify_hidden(self):
        """Check invisibility with CGWindowListCopyWindowInfo.

        ok means: no window of the game is on screen or has a visible alpha,
        and the game is not the frontmost application.
        """
        windows = self.windows()
        visible = [window for window in windows if window_is_visible(window)]
        frontmost = self.frontmost()
        return {"ok": not visible and not frontmost, "visible": visible,
                "windows": windows, "frontmost": frontmost}

    def crash_report(self):
        if self.process is None:
            return f"game on console port {self.port} stopped answering"
        # The process may still be shutting down when the console drops;
        # give it a moment to record its exit code before describing it.
        if self.process.poll() is None:
            for _ in range(20):
                if self.process.poll() is not None:
                    break
                time.sleep(0.1)
        tail = ""
        log_path = self.log_path
        if os.path.exists(log_path) and self.started_log is not None:
            with open(log_path, "rb") as handle:
                handle.seek(self.started_log)
                tail = handle.read().decode(errors="replace")[-4000:]
        err_tail = ""
        if self.stderr_path and os.path.exists(self.stderr_path):
            try:
                with open(self.stderr_path, "rb") as handle:
                    err_tail = handle.read().decode(errors="replace")[-4000:]
            except OSError:
                err_tail = ""
        out_tail = ""
        if self.stdout_path and os.path.exists(self.stdout_path):
            try:
                with open(self.stdout_path, "rb") as handle:
                    out_tail = handle.read().decode(errors="replace")[-4000:]
            except OSError:
                out_tail = ""
        if self.process.returncode is None:
            report = (f"game process still running (pid {self.process.pid}) but its "
                      f"console stopped answering after "
                      f"{time.monotonic() - self.launched_at:.0f}s\n--- portal2.log tail ---\n{tail}")
        else:
            report = (f"game process exited (code {self.process.returncode}) "
                      f"after {time.monotonic() - self.launched_at:.0f}s\n--- portal2.log tail ---\n{tail}")
        # console.log carries the shutdown sequence (e.g. e1912's
        # "FS: Tried to Close NULL file handle!") that portal2.log misses;
        # tail it from where this launch started writing.
        console_tail = ""
        if self.home_dir:
            console_path = os.path.join(self.data_dir, "game", "portal2", "console.log")
            try:
                with open(console_path, "rb") as handle:
                    size = os.fstat(handle.fileno()).st_size
                    start = getattr(self, "started_console_log", 0) or 0
                    # console.log does not truncate on launch, but a serial
                    # HOME is shared between games: if it shrank since this
                    # launch (rotation/external truncation), the saved offset
                    # is past EOF and the whole current file is the tail.
                    handle.seek(start if start <= size else 0)
                    console_tail = handle.read().decode(errors="replace")[-4000:]
            except OSError:
                console_tail = ""
        if console_tail:
            report += f"\n--- console.log tail ({console_path}) ---\n{console_tail}"
        if out_tail:
            report += f"\n--- stdout tail ({self.stdout_path}) ---\n{out_tail}"
        if err_tail:
            report += f"\n--- stderr tail ({self.stderr_path}) ---\n{err_tail}"
        return report

    def quit(self):
        """Quit only the game this runner started: console quit, then
        SIGTERM to its process group, then SIGKILL. Never touches other runs."""
        if self._cleaned:
            return
        self._cleaned = True
        try:
            if self._stderr_handle is not None:
                self._stderr_handle.close()
        except OSError:
            pass
        self._stderr_handle = None
        try:
            if self._stdout_handle is not None:
                self._stdout_handle.close()
        except OSError:
            pass
        self._stdout_handle = None
        if self._ui is not None:
            self._ui.close()
            self._ui = None
        if self.ui_socket:
            try:
                os.unlink(self.ui_socket)
            except OSError:
                pass
        if self.process is None:
            return
        if self.alive():
            try:
                self.console.query("quit", timeout=5)
            except (GameGone, AssertionError, OSError):
                pass
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                break
            time.sleep(0.25)
        else:
            log("  game did not quit through the console; terminating it")
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
            except OSError:
                pass
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    break
                time.sleep(0.25)
            else:
                try:
                    os.killpg(self.process.pid, signal.SIGKILL)
                except OSError:
                    pass
                try:
                    self.process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    log("  WARNING: game process would not exit even after SIGKILL")
        log("  game quit")

    # --- driving
    def sleep(self, seconds):
        time.sleep(seconds)

    def now(self):
        """The time that sleep counts."""
        return time.monotonic()

    def mark_level(self):
        """Mark the current level's script system, so that ready() waits for the next one.

        The old level still answers after a map or load command, and may be the same map.
        """
        self.console.query("script getroottable().OLD_LEVEL <- true")

    def leave_level(self, timeout=60):
        """Disconnect, and wait until the server is gone, which is a frame or more later."""
        self.console.query("disconnect")
        deadline = time.monotonic() + timeout
        while "IN_LEVEL=true" in self.console.query('script printl("IN_LEVEL="+true)'):
            if time.monotonic() > deadline:
                raise AssertionError(f"the level is still running {timeout:g}s after disconnect")
            time.sleep(0.1)

    def ready(self, map_name, timeout=120):
        """Poll a script printl until the new map's script system answers."""
        token = "CAMPAIGN_READY_" + secrets.token_hex(6)
        deadline = time.monotonic() + timeout
        last = ""
        while time.monotonic() < deadline:
            if not self.alive():
                raise GameGone(self.crash_report())
            try:
                reply = self.console.query(
                    [f'script printl("{token}="+(GetMapName() == "{map_name}" '
                     f'&& !("OLD_LEVEL" in getroottable())))'], timeout=8)
                if f"{token}=true" in reply:
                    return reply
                last = reply
            except (AssertionError, GameGone) as error:
                # Loading a map briefly drops the console connection; a real crash
                # is caught by the process check above (with its report).
                last = str(error)
            time.sleep(0.5)
            if not self.alive():
                raise GameGone(_with_crash_report(Exception(last), self))
        raise AssertionError(f"map {map_name} did not become ready in {timeout:g}s; last console output:\n{last}")

    def wait_for_player(self, timeout=45):
        """Wait until the local client has signed on and spawned its player.

        A listen server only simulates non-player entities when
        `sv.IsMultiplayer()` is true or `GetBaseLocalClient().IsActive()` is true
        (engine/sv_main.cpp SV_Think), and the client only reaches
        SIGNONSTATE_FULL a few seconds after the map starts (it waits for Steam
        resources, then walks NEW -> PRESPAWN -> SPAWN -> FULL). Scenario setup
        must not run before that, or no entity think (env_portal_laser, NPC AI,
        timers) ever fires. The player entity is the direct signal that
        ClientActive has run. His script methods can come later than he does.
        """
        player = 'Entities.FindByClassname(null, "player")'
        token = "CAMPAIGN_PLAYER_" + secrets.token_hex(6)
        deadline = time.monotonic() + timeout
        last = ""
        while time.monotonic() < deadline:
            if not self.alive():
                raise GameGone(self.crash_report())
            try:
                reply = self.console.query(
                    [f'script printl("{token}=" + ({player} != null && "GetOrigin" in {player}))'],
                    timeout=8)
                if f"{token}=true" in reply:
                    return reply
                last = reply
            except (AssertionError, GameGone) as error:
                last = str(error)
            time.sleep(0.25)
            if not self.alive():
                raise GameGone(_with_crash_report(Exception(last), self))
        raise AssertionError(f"the local client did not spawn a player in {timeout:g}s; "
                             f"last console output:\n{last}")

    def load_map(self, map_name, launch_options=()):
        # Extra tokens after the map name become the game's launch options
        # (CServerGameDLL::ApplyGameSettings reads them), e.g. `*mp` allocates two
        # player slots so sv.IsMultiplayer() is true and entity thinks run even
        # without a local client. Scenarios opt in with "launch_options".
        # Right after a map load the console can refuse or drop a connection for a
        # moment; retry unless the process we launched has exited. In
        # --keep-running mode we cannot see the process, so keep retrying until the
        # deadline and report the game as gone only then.
        deadline = time.monotonic() + 60
        while True:
            try:
                # ss_map starts split screen, which gives one game two players
                start = "ss_map" if "*mp" in launch_options else "map"
                command = " ".join([start, map_name] + [str(option) for option in launch_options])
                self.mark_level()
                if start == "ss_map":
                    # as in retail, starting split screen from inside a level hangs
                    self.leave_level()
                reply = self.console.query(command, timeout=30)
                break
            except GameGone as error:
                # Report the exit evidence, not just the dropped socket: if the
                # process we launched is gone, crash_report() carries its exit
                # code and log tails. The console error stays attached so the
                # record shows why the retry gave up.
                if not self.alive() or (self.process is None and time.monotonic() > deadline):
                    raise GameGone(_with_crash_report(error, self))
                if time.monotonic() > deadline:
                    raise GameGone(_with_crash_report(error, self))
                time.sleep(1.0)
        return reply + self.ready(map_name)


# --------------------------------------------------------------------------- scenarios

def retail_missing():
    """True, with a note, when there are no retail files to test with."""
    if os.path.exists(os.path.join(RETAIL_ROOT, "portal2", "pak01_dir.vpk")):
        return False
    skip("retail levels", f"no Portal 2 files in {RETAIL_ROOT}. Set PORTAL2_DIR to a Portal 2 folder.")
    return True


def load_scenarios():
    scenarios = []
    for path in sorted(glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                              "scenarios_*.py"))):
        name = "campaign_" + os.path.basename(path)[:-3]
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for scenario in getattr(module, "SCENARIOS", []):
            scenarios.append(dict(scenario))
    return scenarios


def longest_first(scenarios):
    """Order scenarios by the seconds they ask for, so that no long one is left to run alone at the end."""
    def seconds(scenario):
        pause = scenario.get("steady") or scenario.get("wait", 0)
        total = pause + sum(float(command.split()[1]) for command in scenario.get("setup", ())
                            if command.startswith("sleep "))
        return total + (pause if scenario.get("save_load") else 0)
    return sorted(scenarios, key=seconds, reverse=True)


def validate(scenario):
    problems = []
    for key in ("id", "map", "checks"):
        if not scenario.get(key):
            problems.append(f"missing {key}")
    seen = set()
    for check in scenario.get("checks", []):
        if check.get("op") not in OPS:
            problems.append(f"check {check.get('name')}: unknown op {check.get('op')!r}")
        if check.get("op") == "approx" and "tol" not in check:
            problems.append(f"check {check.get('name')}: approx needs tol")
        if ";" in str(check.get("expr", "")):
            problems.append(f"check {check.get('name')}: expr must not contain ';'")
        seen.add(check.get("name"))
    for command in scenario.get("setup", []):
        if ";" in command:
            problems.append(f"setup entry contains ';' (engine splits on it): {command!r}")
        if command.split()[:1] == ["wait"]:
            problems.append(f"the engine has no wait command, use sleep: {command!r}")
    if "save_load" in scenario and not isinstance(scenario["save_load"], bool):
        problems.append("save_load must be a bool")
    if "script" in scenario and not isinstance(scenario["script"], str):
        problems.append("script must be a string holding Squirrel source")
    if "ready_timeout" in scenario and not isinstance(scenario["ready_timeout"], (int, float)):
        problems.append("ready_timeout must be a number of seconds")
    if "launch_options" in scenario and not isinstance(scenario["launch_options"], (list, tuple)):
        problems.append("launch_options must be a list of extra map-command tokens")
    return problems


def install_scenario_script(game, scenario):
    """Write a scenario's Squirrel source into the run's game dir and run it.

    The source goes to <run home>/.../Portal 2/game/portal2/scripts/vscripts/
    (the run's own tree; its scripts/ is a real dir, not a link to retail),
    where `script_execute` finds it through the GAME search path. The file
    appends its name to the global `EXECUTED_SCRIPTS` so checks can prove it
    ran. Returns the console reply; raises AssertionError when the game
    cannot run it.
    """
    source = scenario["script"]
    name = "campaign_" + re.sub(r"[^A-Za-z0-9_]+", "_", scenario["id"])
    if not game.home_dir:
        raise AssertionError("a scenario script needs a run with its own home directory")
    scripts = os.path.join(game.data_dir, "game", "portal2", "scripts", "vscripts")
    if os.path.islink(os.path.join(game.data_dir, "game", "portal2", "scripts")):
        raise AssertionError(f"refusing to write a scenario script through a link: {scripts}")
    os.makedirs(scripts, exist_ok=True)
    body = ('if (!("EXECUTED_SCRIPTS" in ::getroottable())) { ::EXECUTED_SCRIPTS <- [] }\n'
            f'EXECUTED_SCRIPTS.append("{name}")\n' + source.strip() + "\n")
    with open(os.path.join(scripts, name + ".nut"), "w") as handle:
        handle.write(body)
    # Log_Warning lines reach console.log and the host console, not the
    # netconsole connection, so look at what the file gains while it runs.
    log_path = os.path.join(game.data_dir, "game", "portal2", "console.log")
    start = game.console_log_size()
    reply = game.console.query(f"script_execute {name}.nut")
    for problem in ("Script not found", "FAILED to compile and execute", "AN ERROR HAS OCCURED"):
        if problem in reply:
            raise AssertionError(f"script_execute failed for {name}.nut: {reply[-800:]}")
    if log_path and os.path.exists(log_path):
        with open(log_path, "rb") as handle:
            handle.seek(start)
            written = handle.read().decode(errors="replace")
        if f"{name}.nut" in written and "FAILED to compile" in written:
            raise AssertionError(f"script_execute could not compile {name}.nut:\n{written[-800:]}")
    return reply


def _number_or_text(value):
    if isinstance(value, (int, float)):
        return value
    text = str(value).strip().lower()
    if text in ("true", "false"):
        return text == "true"
    try:
        return float(text)
    except ValueError:
        return text


def compare(actual, check):
    op, expected = check["op"], check["value"]
    try:
        if op == "contains":
            a, b = str(actual), str(expected)
        else:
            # printl turns Squirrel bools into true/false and vectors into "x, y, z".
            a = _number_or_text(actual)
            b = _number_or_text(expected)
        if op == "==":
            ok = a == b
        elif op == "!=":
            ok = a != b
        elif op == "<":
            ok = a < b
        elif op == ">":
            ok = a > b
        elif op == "approx":
            ok = abs(float(actual) - float(expected)) <= float(check["tol"])
        else:
            ok = str(expected) in str(actual)
    except (TypeError, ValueError) as error:
        return False, f"cannot compare {actual!r} {op} {expected!r}: {error}"
    return ok, None


def evaluate(console, checks):
    """Run every check in one console query; return [(check, actual, ok, detail)]."""
    token = "CAMPAIGN_VAL_" + secrets.token_hex(6)
    names = [f"{token}_{index}" for index in range(len(checks))]
    commands = [f'script printl("{names[index]}=" + ({check["expr"]}))'
                for index, check in enumerate(checks)]
    reply = console.query(commands, timeout=30)
    values = {}
    for index, name in enumerate(names):
        match = re.search(re.escape(name) + r"=(.*?)(?:\r?\n|\Z)", reply)
        values[index] = match.group(1).strip() if match else None
    results = []
    for index, check in enumerate(checks):
        actual = values[index]
        if actual is None:
            results.append((check, None, False, "expression printed nothing"))
            continue
        if errors_in(reply):
            results.append((check, actual, False, "script error while evaluating"))
            continue
        ok, detail = compare(actual, check)
        results.append((check, actual, ok, detail))
    return results, reply


def checked(stage, results):
    return [{"stage": stage, "name": check["name"], "actual": actual, "ok": ok,
             "detail": detail, "diagnostic": bool(check.get("diagnostic", False))}
            for check, actual, ok, detail in results]


def errors_in(text):
    """Every line of text that reports an error."""
    if isinstance(text, bytes):
        text = text.decode(errors="replace")
    return [line.strip()[:300] for line in text.splitlines()
            if any(pattern in line for pattern in ERROR_PATTERNS)]


def _with_crash_report(error, game):
    """GameGone message for ``error`` with the crash report attached once.

    Several layers now attach ``crash_report()`` (load_map/ready/
    wait_for_player already embed it in their GameGone), so callers must
    not append it again when the message already carries it: a duplicated
    4 KB-tailed report hides the actual error in the record.
    """
    text = str(error)
    # An attached report carries one of crash_report()'s two stable
    # headers. Check before calling crash_report() again: its
    # "after Ns" text changes between calls (and a hung process costs a
    # 2 s poll first), so a fresh report never matches the attached one
    # and nested handlers would duplicate it.
    if "game process exited (code" in text or "game process still running" in text:
        return text
    report = game.crash_report() if hasattr(game, "crash_report") else ""
    if not report or report in text:
        return text
    return f"{text}\n{report}"


def _player_origin(game):
    """(x, y, z) of the first player, or None when it cannot be read."""
    token = "CAMPAIGN_ORIGIN_" + secrets.token_hex(6)
    try:
        reply = game.console.query(
            f'script printl("{token}=" + Entities.FindByClassname(null, "player").GetOrigin())',
            timeout=15)
    except (AssertionError, GameGone):
        return None
    # printl renders a Vector as "(vector : (x, y, z))"; the audit probes
    # and the selftest expectations use that exact shape.
    match = re.search(re.escape(token) + r"=[^\n]*?\((-?[0-9.eE+-]+),\s*(-?[0-9.eE+-]+),\s*(-?[0-9.eE+-]+)\)",
                      reply)
    if not match:
        return None
    return tuple(float(value) for value in match.groups())


def _save_load_roundtrip(game, scenario, run, stages):
    """Save, prove the save on disk, load, prove the reload really happened.

    The reply check alone (``SAVEGAME:`` present, no ``REJECTING``) proves
    the save command was accepted, not that a load restored state: a load
    that silently no-ops leaves the current map loaded, and ``ready()``
    plus the scenario checks would still pass. So a round trip must also
    show:

    * the named ``.sav`` on disk with a plausible size (sidecars such as
      ``.HL1`` are recorded as evidence but not required: the chosen
      contract is the ``.sav`` itself plus the loading lines and the
      displacement proof below);
    * the engine's own ``Loading game from ...`` lines in console.log
      after the load command (and no missing/invalid-file complaint);
    * for single-player, an observable displacement: capture the player
      origin just before saving, move the player 512 units away under
      noclip after saving, then require the post-load origin to be back
      at the saved anchor and far from the displaced point. A no-op load
      leaves the player at the displaced point and fails. Elevator maps
      are handled by requiring the saved anchor itself to be settled
      (speed checked again post-load by the scenario checks), not by
      assuming the player stays put during the waits: only the
      displacement and the return to the anchor are asserted.

    Non-sweep scenarios (props/portals/gels/selftest) keep their own
    authored post-load checks running after this proof; the displacement
    is harness-only player movement and restores the player by loading.
    Returns a JSON-serialisable evidence dict; ``ok`` is False with
    ``problems`` when any proof step fails.
    """
    evidence = {"ok": False, "problems": [], "save_name": f"campaign_{scenario['id']}",
                "multiplayer": False, "before": None, "moved": None, "after": None,
                "save_files": [], "loading_lines": []}
    problems = evidence["problems"]

    def fail(message):
        problems.append(message)

    # Multiplayer saves are refused by retail; a save_load scenario that
    # somehow runs multiplayer must not claim a round trip. Player count
    # is observable state (no script VM call that could error mid-check).
    # Fail closed: no token (or a script parse error in the reply) means
    # the count was never observed, so it must not default to single-player.
    evidence["multiplayer"] = False
    evidence["player_count"] = None
    try:
        token = "CAMPAIGN_PC_" + secrets.token_hex(6)
        reply = game.console.query(
            f'script printl("{token}=" + (Entities.FindByClassname(null, "player") == null ? 0 '
            f': (Entities.FindByClassname(Entities.FindByClassname(null, "player"), "player") == null ? 1 : 2)))',
            timeout=15)
    except (AssertionError, GameGone) as error:
        fail(f"could not determine player count before save: {error}")
        reply = ""
        token = None
    count = None
    if token is not None:
        match = re.search(re.escape(token) + r"=([0-9]+)", reply or "")
        if match:
            count = int(match.group(1))
    if count is None:
        fail("player-count probe printed no token before save "
             f"(reply: {(reply or '')[-800:]!r}); refusing to assume single-player")
    elif count >= 2:
        evidence["multiplayer"] = True
        evidence["player_count"] = count
    else:
        evidence["player_count"] = count
    if "expression expected" in (reply or "") or "AN ERROR HAS OCCURED" in (reply or ""):
        fail("player-count probe failed to run before save "
             f"(reply: {(reply or '')[-800:]!r})")
    if evidence["multiplayer"]:
        fail("save/load requested in multiplayer (retail refuses multiplayer saves)")

    # Retail maps set map_wants_save_disable 1 at spawn (elevator intros)
    # and clear it from a trigger the player walks through. A headless test
    # player never walks it, so clear the gate the way save_roundtrip.py
    # does (sv_cheats is on).
    run("save", "map_wants_save_disable 0")
    before = None
    if not evidence["multiplayer"]:
        before = _player_origin(game)
        evidence["before"] = list(before) if before else None
    # Remove the named save before saving so a stale file from an earlier
    # run (same scenario id, reused serial HOME) cannot satisfy the disk
    # proof below: only a file this save writes counts.
    save_dir = os.path.join(game.data_dir, "SAVE", "0")
    try:
        os.remove(os.path.join(save_dir, evidence["save_name"] + ".sav"))
    except OSError:
        pass
    save_soft_reply = game.console.query(f"save {evidence['save_name']}")
    stages.append(("save", save_soft_reply))
    time.sleep(1.0)
    if "REJECTING" in save_soft_reply or "SAVEGAME:" not in save_soft_reply:
        fail(f"save did not happen (no SAVEGAME line): {save_soft_reply[-800:]!r}")
    # Disk proof: the engine writes SAVE/0/<name>.sav plus the map's
    # .HL1/.HL2/.HL3 sidecars. Only the .sav is required (see docstring);
    # sidecars are recorded as evidence. Real saves are ~1 MB; an empty
    # stub is not a save.
    saw_sav = False
    for name in sorted(os.listdir(save_dir)) if os.path.isdir(save_dir) else []:
        try:
            size = os.path.getsize(os.path.join(save_dir, name))
        except OSError:
            continue
        evidence["save_files"].append({"name": name, "size": size})
        if name == evidence["save_name"] + ".sav" and size > 100000:
            saw_sav = True
    if not saw_sav:
        fail(f"no plausible save file {evidence['save_name']}.sav on disk "
             f"(found {[f['name'] for f in evidence['save_files']]})")
    # Observable displacement (single-player only): move the player away
    # after saving so only a real load can put it back at the anchor.
    moved = None
    if before is not None:
        try:
            game.console.query("noclip 1", timeout=15)
            game.console.query(
                'script Entities.FindByClassname(null, "player").SetOrigin('
                f'Vector({before[0] + 512.0}, {before[1]}, {before[2]}))', timeout=15)
            time.sleep(1.0)
            moved = _player_origin(game)
            game.console.query("noclip 0", timeout=15)
        except (AssertionError, GameGone):
            moved = None
        evidence["moved"] = list(moved) if moved else None
        if moved is None:
            fail("could not read/confirm the displaced player origin before load")
        else:
            displacement = ((moved[0] - before[0]) ** 2 + (moved[1] - before[1]) ** 2
                            + (moved[2] - before[2]) ** 2) ** 0.5
            evidence["displacement"] = round(displacement, 3)
            if displacement < 100.0:
                fail(f"player displacement before load only {displacement:.1f}u (<100u); "
                     "a no-op load could not be distinguished")
    elif not evidence["multiplayer"]:
        fail("could not read the player origin before save; cannot prove reload")
    log_start = game.console_log_size()
    game.mark_level()
    stages.append(("load", game.console.query(f"load {evidence['save_name']}")))
    stages.append(("load", game.ready(scenario["map"])))
    # Reload recreates the script VM and re-runs client sign-on: entity
    # script instances ("GetOrigin" etc.) only exist after the player
    # spawns again, exactly as at first load. Without this wait, checks
    # after load race sign-on and fail with "the index 'GetOrigin' does
    # not exist" even though the save/load itself was clean.
    stages.append(("load_signon", game.wait_for_player()))
    # Player existence is not enough post-load: the old player entity is
    # still present while the VM/script instances are rebuilt, so handles
    # still lack methods ("GetOrigin does not exist") for a few seconds.
    # Poll an actual method call until it succeeds (harness readiness).
    probe_deadline = time.monotonic() + 30
    while True:
        if not game.alive():
            raise GameGone(game.crash_report())
        try:
            probe = game.console.query(
                'script printl("CAMPAIGN_PROBE=" + Entities.FindByClassname(null, "player").GetOrigin().z)',
                timeout=8)
            probe += game.console.query(
                'script printl("CAMPAIGN_PROBE2=" + Entities.FindByClassname(null, "worldspawn").GetOrigin().z)',
                timeout=8)
        except (AssertionError, GameGone):
            probe = ""
        if "CAMPAIGN_PROBE=" in probe and "CAMPAIGN_PROBE2=" in probe and "AN ERROR" not in probe:
            stages.append(("load_signon", probe))
            break
        if time.monotonic() > probe_deadline:
            raise AssertionError(
                f"script methods never became ready after load: {probe[-800:]!r}")
        time.sleep(0.25)
    # Console-log proof that the engine loaded the named save (the
    # netconsole reply for `load` is silent on success).
    raw_log = game.console_log_since(log_start)
    log_text = (raw_log.decode(errors="replace") if isinstance(raw_log, bytes)
                else raw_log or "")
    evidence["loading_lines"] = [line.strip().replace("\\", "/") for line in log_text.splitlines()
                                 if "Loading game from" in line][-5:]
    expected = f"Loading game from SAVE/0/{evidence['save_name']}.sav"
    if not any(expected in line for line in evidence["loading_lines"]):
        fail(f"console.log has no '{expected}' after load "
             f"(saw {evidence['loading_lines']})")
    for bad in ("File not found or failed to open", "is not valid", "wrong FIELD_ type"):
        if bad in log_text:
            fail(f"console.log reports a failed load ({bad!r})")
    # Post-load origin: must be back at the saved anchor, far from the
    # displaced point. No exact-equality assumption: tolerance covers
    # physics settling after restore (elevator lifts included).
    after = _player_origin(game)
    evidence["after"] = list(after) if after else None
    if before is not None and moved is not None:
        if after is None:
            fail("could not read the player origin after load")
        else:
            def dist(a, b):
                return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2) ** 0.5
            evidence["return_delta"] = round(dist(after, before), 3)
            evidence["moved_delta"] = round(dist(after, moved), 3)
            if evidence["return_delta"] > 25.0:
                fail(f"player not restored to saved anchor after load "
                     f"(delta {evidence['return_delta']}u > 25u)")
            if evidence["moved_delta"] < 100.0:
                fail(f"player stayed at the displaced point after load "
                     f"(moved delta {evidence['moved_delta']}u < 100u); "
                     "load appears to be a no-op")
    evidence["ok"] = not problems
    return evidence


def wait_until_steady(game, scenario, limit):
    """Wait until every check has held for scenario["steady"] seconds in a row, up to a limit.

    One good sample is not enough, because a player in a lift can stop for a moment, and some
    co-op maps hold him in the air for 2 seconds. The caller checks again afterwards, so a player
    who never settles still fails.
    """
    start = game.now()
    since = None
    # by the clock, in case the game's time stops
    deadline = time.monotonic() + 10 * limit
    while time.monotonic() < deadline:
        now = game.now()
        if now - start >= limit:
            return
        try:
            results, _ = evaluate(game.console, scenario["checks"])
            good = all(ok for _, _, ok, _ in results)
        except (AssertionError, GameGone):
            if not game.alive():
                raise GameGone(game.crash_report())
            good = False
        since = (since or now) if good else None
        if since and now - since >= scenario["steady"]:
            return
        time.sleep(0.25)


def sleep_until(game, seconds, expression):
    """Wait until a script expression is true, up to a limit."""
    check = {"name": "over", "expr": expression, "op": "==", "value": True}
    for _ in range(int(seconds)):
        game.sleep(1)
        if evaluate(game.console, [check])[0][0][2]:
            return


def run_scenario(game, scenario):
    """Return a result dict; raises GameGone if the game died."""
    record = {"id": scenario["id"], "risk": scenario.get("risk", ""),
              "map": scenario["map"], "expect_fail": scenario.get("expect_fail") is True,
              "checks": [], "errors": [], "status": None, "seconds": 0.0}
    started = time.monotonic()
    stage = "map"
    stages = []  # (stage, console text) so errors name the stage that printed them
    # Offset snapshots of console.log: engine errors printed outside a
    # queried stage (entity thinks, triggers, VScript prints) never reach
    # the netconsole reply, so the final scan reads what the log gained.
    log_marks = [("map", game.console_log_size())] if hasattr(game, "console_log_size") else []

    def run(stage_name, commands):
        stages.append((stage_name, game.console.query(commands)))
        if hasattr(game, "console_log_size"):
            log_marks.append((stage_name, game.console_log_size()))

    def check(stage_name):
        results, reply = evaluate(game.console, scenario["checks"])
        stages.append((stage_name, reply))
        if hasattr(game, "console_log_size"):
            log_marks.append((stage_name, game.console_log_size()))
        record["checks"].extend(checked(stage_name, results))

    def wait(seconds):
        if scenario.get("steady"):
            wait_until_steady(game, scenario, seconds)
        elif scenario.get("clock"):
            time.sleep(seconds)
        else:
            game.sleep(seconds)

    def describe():
        """Keep the raw values and what the game printed around each stage."""
        record["log"] = [{"stage": stage_name, "text": text[-4000:]}
                         for stage_name, text in stages if text]

    try:
        problems = validate(scenario)
        if problems:
            record["errors"].extend(problems)
            record["status"] = "FAIL"
            return record
        stage = "map"
        # a key the last scenario left held would walk the player through this level too
        game.console.query(["-" + key for key in HELD_KEYS])
        stages.append(("map", game.load_map(scenario["map"], scenario.get("launch_options", ()))))
        stages.append(("signon", game.wait_for_player()))
        if scenario.get("ready_timeout"):
            # GameSystems (the cube spawner's think) come up only once the local
            # player has connected; loading a map alone is not enough.
            stages.append(("ready", game.ready(scenario["map"], float(scenario["ready_timeout"]))))
        if scenario.get("script"):
            stages.append(("script", install_scenario_script(game, scenario)))
        for command in scenario.get("setup", []):
            # Setup entries are console commands, sent as written; Squirrel
            # code goes through an explicit `script ...` entry. `sleep <seconds>`
            # waits on the runner side, which is how a scenario holds a movement
            # key down. `sleep <seconds> <expression>` ends once that is true.
            if command.startswith("sleep "):
                _, seconds, *until = command.split(None, 2)
                if until:
                    sleep_until(game, float(seconds), until[0])
                else:
                    game.sleep(float(seconds))
                continue
            run("setup", command)
        wait(float(scenario.get("wait", 0.0)))
        check("checks")
        if scenario.get("save_load"):
            stage = "save_load"
            roundtrip = _save_load_roundtrip(game, scenario, run, stages)
            record["save_load"] = roundtrip
            if not roundtrip["ok"]:
                raise AssertionError("; ".join(roundtrip["problems"]))
            wait(max(3.0, float(scenario.get("after_load_wait", scenario.get("wait", 0.0)))))
            check("checks_after_load")
    except GameGone as error:
        # A stage query (evaluate/setup) can be the first to notice the
        # game died (e1912 shuts down during the scenario wait, after
        # load_map/wait_for_player succeeded). Attach the exit evidence
        # here so crash_record never loses it, then propagate as CRASH.
        # _with_crash_report avoids duplicating a report load_map/ready
        # already embedded in the GameGone message.
        raise GameGone(_with_crash_report(error, game)) from error
    except AssertionError as error:
        record["errors"].append(f"{stage}: {error}")
    finally:
        describe()
    for stage_name, text in stages:
        record["errors"].extend(f"{stage_name}: {line}" for line in errors_in(text))
    # Asynchronous console.log scan: errors printed while the runner was
    # sleeping between stages (entity thinks, trigger outputs) are in the
    # log but in no netconsole reply. Attribute each hit to the stage whose
    # offset window contains it. Known retail diagnostics are reported,
    # never whitelisted: a scenario that logs one fails honestly (or as an
    # expected failure when the scenario names that error).
    if hasattr(game, "console_log_since") and log_marks:
        # Final mark at the true end of the log: the last stage's own mark
        # (taken right after its query) would miss errors the game printed
        # during the waits that followed it.
        marks = [(name, off) for (name, off) in log_marks]
        marks.append((stage, game.console_log_size()))
        seen = set()
        for (prev_stage, prev_off), (next_stage, next_off) in zip(marks, marks[1:]):
            # Slice underlying bytes BEFORE decoding: console_log_since()
            # reads to EOF, and decoding/re-encoding first truncates at
            # invalid UTF-8 (each bad byte becomes a 3-byte replacement
            # char), which can cut a real error out of its window. A
            # negative width (log shrank since prev_off) means rotation:
            # rescan from 0 so the new content is not missed.
            raw = game.console_log_since(prev_off)
            width = next_off - prev_off
            if width < 0:
                window = raw
            elif isinstance(raw, bytes):
                window = raw[:width]
            else:  # fakes still returning decoded text
                window = raw[:width] if width < len(raw) else raw
            if isinstance(window, bytes):
                window = window.decode(errors="replace")
            for line in errors_in(window):
                if line in seen:
                    continue
                seen.add(line)
                record["errors"].append(f"console.log[{prev_stage}]: {line}")
    # Diagnostic checks are recorded evidence only; a diagnostic failure
    # (e.g. walker stuck) must never flip a verdict either way.
    failed = [c for c in record["checks"] if not c["ok"] and not c.get("diagnostic")]
    record["status"] = "PASS" if not failed and not record["errors"] else "FAIL"
    if isinstance(scenario.get("expect_fail"), str):
        record["expect_fail"] = not failed and all(scenario["expect_fail"] in e for e in record["errors"])
    record["seconds"] = round(time.monotonic() - started, 1)
    return record


def print_record(record):
    label = "PASS" if record["status"] == "PASS" else "FAIL"
    if record["expect_fail"]:
        label = f"EXPECTED FAIL ({label})" if record["status"] != "PASS" else \
            f"UNEXPECTED PASS ({label})"
    log(f"{record['id']:<40} {label:<22} {record['seconds']:>6.1f}s")
    for check in record["checks"]:
        if not check["ok"]:
            tag = " [diagnostic]" if check.get("diagnostic") else ""
            log(f"    {check['stage']}: {check['name']}{tag} = {check['actual']!r} {check['detail'] or ''}")
    for error in record["errors"]:
        first = error.strip().splitlines()[0] if error.strip() else ""
        log(f"    error: {first[:300]}")


def crash_record(scenario, report):
    return {"id": scenario["id"], "risk": scenario.get("risk", ""), "map": scenario["map"],
            "expect_fail": scenario.get("expect_fail") is True, "checks": [],
            "errors": ["CRASH: " + report], "status": "CRASH", "seconds": 0.0}


def _video_setting(text, key):
    """Value of a quoted "key" "value" pair in a Source video.txt, or None."""
    m = re.search(r'"' + re.escape(key) + r'"\s+"([^"]*)"', text)
    return m.group(1) if m else None


def _pin_video_text(text):
    """Return `text` with the windowed campaign settings pinned.

    fullscreen -> 0, nowindowborder -> 1, defaultres[/height] -> 800x600.
    Existing keys are rewritten in place; missing keys are inserted before
    the closing brace of the "config" block. Other settings pass through.
    """
    for key, value in VIDEO_WINDOWED.items():
        pat = re.compile(r'("' + re.escape(key) + r'"\s+")[^"]*(")')
        if pat.search(text):
            text = pat.sub(r"\g<1>" + value + r"\g<2>", text, count=1)
        else:
            text = text.replace("\n}\n", f'\t"{key}"\t\t"{value}"\n}}\n', 1) \
                if "\n}\n" in text else text.replace("}", f'\t"{key}"\t\t"{value}"\n}}', 1)
    return text


def pin_windowed_video(run_dir):
    """Pin every seeded cfg/video*.txt under a run's game dir to windowed.

    Covers both trees the engine reads (update/cfg/ and portal2/cfg/):
    overwrites video.txt and videodefaults.txt in place after seeding, and
    removes a seeded video.bak's influence by pinning it too when present.
    Each file stays a regular copy (never a symlink into retail) so the
    game can rewrite it without touching the retail install. Returns the
    list of pinned paths (relative to run_dir).
    """
    pinned = []
    for sub in (os.path.join("update", "cfg"), os.path.join("portal2", "cfg")):
        cfg = os.path.join(run_dir, sub)
        if not os.path.isdir(cfg):
            continue
        for name in VIDEO_PIN_FILES + ("video.bak",):
            path = os.path.join(cfg, name)
            if not os.path.isfile(path) or os.path.islink(path):
                continue
            with open(path, encoding="utf-8", errors="replace") as handle:
                text = handle.read()
            pinned_text = _pin_video_text(text)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(pinned_text)
            pinned.append(os.path.join(sub, name))
    return pinned


def assert_windowed_video(home_dir):
    """Hard-fail unless every seeded video.txt is windowed. Returns a summary.

    Fullscreen anywhere in a campaign run is a hard failure (never-fullscreen
    rule): a seeded fullscreen video.txt would override the -windowed launch
    args on relaunch and show on-screen strips. Missing files are fine (the
    engine generates windowed defaults from the args); a fullscreen "1", a
    0x0 default res, or an unreadable present file fails the launch.
    video.bak is checked too: pin_windowed_video pins it at seed time, but a
    backup the engine later restores must not smuggle fullscreen back in.
    """
    data = os.path.join(home_dir, "Library", "Application Support", "Portal 2")
    game = os.path.join(data, "game")
    checked = []
    for sub in (os.path.join("update", "cfg"), os.path.join("portal2", "cfg")):
        for name in VIDEO_PIN_FILES + ("video.bak",):
            path = os.path.join(game, sub, name)
            rel = os.path.join(sub, name)
            if not os.path.exists(path):
                checked.append(f"{rel}: absent (engine defaults windowed)")
                continue
            try:
                with open(path, encoding="utf-8", errors="replace") as handle:
                    text = handle.read()
            except OSError as error:
                raise SystemExit(f"Refusing to launch: cannot read seeded {rel}: {error}")
            fs = _video_setting(text, "setting.fullscreen")
            wr = _video_setting(text, "setting.defaultres")
            hr = _video_setting(text, "setting.defaultresheight")
            if fs != "0" or wr in (None, "0") or hr in (None, "0"):
                raise SystemExit(
                    f"Refusing to launch: seeded {rel} is not windowed "
                    f"(fullscreen={fs!r} defaultres={wr!r} defaultresheight={hr!r}); "
                    "campaign runs are windowed-only")
            checked.append(f"{rel}: windowed (fullscreen=0, {wr}x{hr})")
    return "; ".join(checked)


def seed_update_tree(run_dir):
    """Mirror retail's update tree with writable cfg/scripts/save copies.

    The engine prepends update/ to the MOD search path and writes user settings
    (cfg/video.txt, cfg/videodefaults.txt), progress files and the GL shader
    cache there. Linking the whole retail dir would let the game write those
    into retail, so link only the read-only payload and copy the files it
    writes.
    """
    src_root = os.path.join(RETAIL_ROOT, "update")
    dst_root = os.path.join(run_dir, "update")
    if not os.path.isdir(src_root):
        return
    os.makedirs(dst_root, exist_ok=True)
    for name in sorted(os.listdir(src_root)):
        src = os.path.join(src_root, name)
        dst = os.path.join(dst_root, name)
        if name in ("cfg", "scripts", "save"):
            os.makedirs(dst, exist_ok=True)
            for entry in sorted(os.listdir(src)):
                src_entry = os.path.join(src, entry)
                dst_entry = os.path.join(dst, entry)
                if name == "scripts" and entry == "vscripts":
                    if not os.path.lexists(dst_entry):
                        os.symlink(src_entry, dst_entry)
                    continue
                if os.path.isdir(src_entry) and not os.path.islink(src_entry):
                    if not os.path.exists(dst_entry):
                        shutil.copytree(src_entry, dst_entry)
                elif not os.path.exists(dst_entry):
                    shutil.copy2(src_entry, dst_entry)
            continue
        if name == "glshaders.cfg":
            continue  # generated cache: let the game create it in the run
        if not os.path.lexists(dst):
            os.symlink(src, dst)


def seed_run_tree(home_dir, app_dir):
    """Replicate the .app launcher's runtime tree into a per-run HOME.

    Mirrors `Portal 2` (Contents/MacOS): bin/portal2 links to the run's own
    clone, retail asset dirs/files are symlinked read-only, cfg is seeded by
    copy, SAVE is a real directory. The clone (app_dir) is per-run, so its
    bin links stay inside the run.
    """
    bundle_game = os.path.join(app_dir, "Contents", "Resources", "game")
    data = os.path.join(home_dir, "Library", "Application Support", "Portal 2")
    run_dir = os.path.join(data, "game")
    for sub in ("SAVE", os.path.join("game", "portal2", "cfg")):
        os.makedirs(os.path.join(data, sub), exist_ok=True)
    os.makedirs(os.path.join(run_dir, "portal2"), exist_ok=True)
    def link(src, dst):
        if os.path.lexists(dst):
            if os.path.islink(dst) and os.readlink(dst) == src:
                return
            if os.path.isdir(dst) and not os.path.islink(dst):
                shutil.rmtree(dst)
            else:
                os.unlink(dst)
        os.symlink(src, dst)

    # most tests start the game inside the app, where it reads these files of retail's
    for name in os.listdir(os.path.join(RETAIL_ROOT, "bin")):
        if name == "dxsupport_mac.cfg" or name.endswith(".fgd"):
            link(os.path.join(RETAIL_ROOT, "bin", name), os.path.join(bundle_game, "bin", name))
    shutil.copy2(os.path.join(RETAIL_ROOT, "portal2", "gameinfo.txt"),
                 os.path.join(bundle_game, "portal2", "gameinfo.txt"))
    link(os.path.join(bundle_game, "bin"), os.path.join(run_dir, "bin"))
    link(os.path.join(bundle_game, "portal2", "bin"),
         os.path.join(run_dir, "portal2", "bin"))
    link(os.path.join(bundle_game, "steam_appid.txt"),
         os.path.join(run_dir, "steam_appid.txt"))
    link(os.path.join(bundle_game, "portal2", "gameinfo.txt"),
         os.path.join(run_dir, "portal2", "gameinfo.txt"))
    link(os.path.join(data, "SAVE"), os.path.join(run_dir, "portal2", "SAVE"))
    for name in ("portal2_dlc1", "portal2_dlc2", "sdk_content/maps/instances"):
        src = os.path.join(RETAIL_ROOT, name)
        os.makedirs(os.path.dirname(os.path.join(run_dir, name)), exist_ok=True)
        if os.path.exists(src):
            link(src, os.path.join(run_dir, name))
    platform = os.path.join(run_dir, "platform")
    if os.path.islink(platform):
        os.unlink(platform)
    os.makedirs(platform, exist_ok=True)
    for name in os.listdir(os.path.join(RETAIL_ROOT, "platform")):
        # the game writes to platform/config, and the app has its own shaders
        if name not in ("config", "shaders"):
            link(os.path.join(RETAIL_ROOT, "platform", name), os.path.join(platform, name))
    link(os.path.join(bundle_game, "platform", "shaders"), os.path.join(platform, "shaders"))
    seed_update_tree(run_dir)
    retail_portal2 = os.path.join(RETAIL_ROOT, "portal2")
    # scripts/ must expose the full retail tree (surfaceproperties_manifest.txt
    # is fatal if missing: PhysParseSurfaceData Sys_Errors). Seed a real dir
    # whose entries are symlinks into retail, with vscripts/ also real (its
    # entries linked) so scenario scripts can be added without writing retail.
    _scripts_dst = os.path.join(run_dir, "portal2", "scripts")
    _retail_scripts = os.path.join(retail_portal2, "scripts")
    if os.path.isdir(_retail_scripts):
        os.makedirs(_scripts_dst, exist_ok=True)
        for _entry in sorted(os.listdir(_retail_scripts)):
            if _entry == "vscripts":
                continue
            link(os.path.join(_retail_scripts, _entry), os.path.join(_scripts_dst, _entry))
        _vdst = os.path.join(_scripts_dst, "vscripts")
        os.makedirs(_vdst, exist_ok=True)
        _retail_vscripts = os.path.join(_retail_scripts, "vscripts")
        if os.path.isdir(_retail_vscripts):
            for _entry in sorted(os.listdir(_retail_vscripts)):
                link(os.path.join(_retail_vscripts, _entry), os.path.join(_vdst, _entry))
    # the Puzzle Maker makes maps, and the game rewrites its sound index beside them
    _maps_dst = os.path.join(run_dir, "portal2", "maps")
    os.makedirs(_maps_dst, exist_ok=True)
    for _entry in sorted(os.listdir(os.path.join(retail_portal2, "maps"))):
        if _entry == "soundcache":
            shutil.copytree(os.path.join(retail_portal2, "maps", _entry), os.path.join(_maps_dst, _entry),
                            dirs_exist_ok=True)
        elif _entry != "puzzlemaker":
            link(os.path.join(retail_portal2, "maps", _entry), os.path.join(_maps_dst, _entry))
    skip = {"bin", "cfg", "SAVE", "save", "gameinfo.txt", "screenshots", "scripts", "maps", "puzzles",
            "stats.txt", "voice_ban.dt"}
    if os.path.isdir(retail_portal2):
        for name in sorted(os.listdir(retail_portal2)):
            if name in skip or name.endswith((".tmp", ".cache", ".log")):
                continue
            link(os.path.join(retail_portal2, name),
                 os.path.join(run_dir, "portal2", name))
    retail_cfg = os.path.join(retail_portal2, "cfg")
    if os.path.isdir(retail_cfg):
        dest_cfg = os.path.join(run_dir, "portal2", "cfg")
        for name in sorted(os.listdir(retail_cfg)):
            src = os.path.join(retail_cfg, name)
            dest = os.path.join(dest_cfg, name)
            if os.path.isdir(src) and not os.path.islink(src):
                if not os.path.exists(dest):
                    shutil.copytree(src, dest)
            elif not os.path.exists(dest):
                shutil.copy2(src, dest)
    pinned = pin_windowed_video(run_dir)
    lines = [f"Retail content: {RETAIL_ROOT}", f"Clone app: {app_dir}",
             f"Video pinned windowed: {', '.join(pinned) if pinned else 'none seeded'}"]
    for root, dirs, files in os.walk(run_dir):
        for name in dirs + files:
            path = os.path.join(root, name)
            if os.path.islink(path):
                lines.append(f"{path} -> {os.readlink(path)}")
    with open(os.path.join(data, "runtime-links.txt"), "w") as handle:
        handle.write("\n".join(lines) + "\n")


# --------------------------------------------------------------------------- main

def take_lock(thread_id, timeout=300, run_id=None):
    """Take the shared game.lock; return its path, or None if not taken.

    Parallel runs hold it only while cloning the app. Serial runs hold it for
    the whole session (legacy behaviour, via hold_lock below).
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.mkdir(LOCK_DIR)
        except FileExistsError:
            owner = os.path.join(LOCK_DIR, "owner")
            held = open(owner).read().strip() if os.path.exists(owner) else "unknown"
            parts = held.split()
            stale = False
            if parts:
                try:
                    os.kill(int(parts[0]), 0)
                except ProcessLookupError:
                    stale = True
                except (ValueError, PermissionError):
                    stale = held.startswith(thread_id + " ") and not game_pids()
            elif held.startswith(thread_id + " ") and not game_pids():
                stale = True
            if stale:
                log(f"removing stale game.lock: {held}")
                shutil.rmtree(LOCK_DIR, ignore_errors=True)
                continue
            if time.monotonic() > deadline:
                raise SystemExit(f"game.lock held by {held}; giving up after {timeout}s")
            log(f"game.lock held by {held}; waiting (clone step only)")
            time.sleep(5)
            continue
        with open(os.path.join(LOCK_DIR, "owner"), "w") as handle:
            handle.write(f"{os.getpid()} {thread_id} {run_id or ''} {time.ctime()}\n")
        return LOCK_DIR


def release_lock(path=LOCK_DIR):
    if path:
        # Only remove the lock we own (owner pid must be us).
        try:
            owner = open(os.path.join(path, "owner")).read().strip().split()
            if owner and int(owner[0]) != os.getpid():
                return
        except (OSError, ValueError):
            pass
        shutil.rmtree(path, ignore_errors=True)


def make_run_id(thread_id):
    stamp = time.strftime("%Y%m%d-%H%M%S")
    suffix = re.sub(r"[^A-Za-z0-9_-]+", "-", str(thread_id))[:24] or "run"
    return f"{stamp}-{suffix}-{secrets.token_hex(3)}"


def run_results_path(run_id):
    return os.path.join(CAMPAIGN, f"results-{run_id}.json")


def write_results(records, run_id=None, port=None):
    """Write this run's results file, and refresh legacy results.json."""
    os.makedirs(CAMPAIGN, exist_ok=True)
    payload = {"finished": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "run_id": run_id, "port": port, "pid": os.getpid(),
               "results": records}
    text = json.dumps(payload, indent=1, default=str)
    if run_id:
        target = run_results_path(run_id)
        tmp = target + f".tmp-{os.getpid()}"
        with open(tmp, "w") as handle:
            handle.write(text)
        os.rename(tmp, target)
    tmp = RESULTS + f".tmp-{os.getpid()}"
    with open(tmp, "w") as handle:
        handle.write(text)
    os.rename(tmp, RESULTS)



def _pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _owner_pid(path):
    """PID recorded in a claim/lock ``owner`` file, or None."""
    try:
        parts = open(path).read().strip().split()
        return int(parts[0]) if parts else None
    except (OSError, ValueError, IndexError):
        return None


def _owner_text(path):
    try:
        return open(path).read()
    except OSError:
        return ""


def _run_dir_is_live(run_path):
    """True if a game/runner still owns this run dir (never reap those).

    A runner creates its run dir before cloning, then waits (possibly for
    minutes) on the shared game.lock with no game launched yet, so the dir
    and its mtime alone cannot show liveness. Live signals, in order:

    * a live game exec'd from this run's clone, or with cwd inside it;
    * an explicit ``owner`` file in the run dir naming a live PID;
    * a live port-claim or game.lock owner naming this run id (runners
      record "<pid> <run_id> <time>" in both; see claim_port/take_lock);
    * recent activity anywhere inside the dir (clone/seed writes keep
      moving for a queued runner; a merely-old directory mtime does not).
    """
    # A live game exec'd from this run's clone, or cwd inside it.
    try:
        out = subprocess.run(["pgrep", "-x", "portal2_osx"], capture_output=True, text=True).stdout.split()
    except OSError:
        out = []
    for tok in out:
        try:
            pid = int(tok)
        except ValueError:
            continue
        try:
            cmd = subprocess.run(["ps", "-o", "args=", "-p", str(pid)], capture_output=True, text=True).stdout
        except OSError:
            cmd = ""
        if run_path in cmd:
            return True
        try:
            cwd = subprocess.run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"], capture_output=True, text=True).stdout
        except OSError:
            cwd = ""
        if run_path in cwd:
            return True
    # Explicit owner file (written at run-dir creation; see main()).
    if _pid_alive(_owner_pid(os.path.join(run_path, "owner"))):
        return True
    # A live port claim or lock owner whose text names this run id: runners
    # record "<pid> <run_id> <time>" in both (see claim_port/take_lock/main),
    # which ties the claim to this dir specifically. A merely-live claim
    # belonging to another run must not keep this dir alive forever.
    run_name = os.path.basename(os.path.normpath(run_path))
    try:
        claim_names = sorted(os.listdir(PORT_CLAIM_DIR))
    except OSError:
        claim_names = []
    for name in claim_names:
        owner_path = os.path.join(PORT_CLAIM_DIR, name, "owner")
        if run_name in _owner_text(owner_path) and _pid_alive(_owner_pid(owner_path)):
            return True
    lock_owner = os.path.join(LOCK_DIR, "owner")
    if run_name in _owner_text(lock_owner) and _pid_alive(_owner_pid(lock_owner)):
        return True
    # Recent activity inside the dir (clone copy, seed tree), not just the
    # directory's own mtime, which stops moving while queued on the lock.
    newest = 0.0
    try:
        newest = os.path.getmtime(run_path)
    except OSError:
        pass
    for root, dirs, files in os.walk(run_path):
        for entry in dirs + files:
            try:
                newest = max(newest, os.lstat(os.path.join(root, entry)).st_mtime)
            except OSError:
                continue
    if newest and time.time() - newest < 120:
        return True
    return False


def reap_stale_runs(force=False):
    """Delete run dirs whose game and runner are gone.

    Live dirs (game exec from the clone, cwd inside, a live owner/port-claim/
    lock PID, or recent activity inside the dir) are always left alone. This
    runs at parallel-run startup so a previously SIGKILLed runner cannot leak
    disk forever.
    """
    if not force and os.environ.get("CAMPAIGN_NO_REAP_STALE"):
        return []
    removed = []
    try:
        names = sorted(os.listdir(RUNS_DIR))
    except OSError:
        return removed
    for name in names:
        path = os.path.join(RUNS_DIR, name)
        if not os.path.isdir(path) or os.path.islink(path):
            continue
        if _run_dir_is_live(path):
            continue
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.exists(path):
            removed.append(name)
            log(f"  reaped stale run dir {name}")
    return removed


def launch_with_retry(game_factory, port, attempts=3, timeout=180):
    """Launch a game, retrying transient early exits (e.g. exit 0/255 during
    engine init under heavy contention) before giving up.

    Returns the launched Game. Raises the last GameGone/SystemExit after
    `attempts` tries. Each failed attempt's game is quit before retrying so
    at most one of our games exists at a time.
    """
    last = None
    for attempt in range(1, attempts + 1):
        game = game_factory(port)
        try:
            game.launch(None)
        except GameGone as error:
            last = error
            try:
                game.quit()
            except Exception:
                pass
            if attempt < attempts:
                log(f"  launch attempt {attempt} failed ({str(error).splitlines()[0] if str(error) else error}); retrying")
                time.sleep(2)
                continue
            raise
        if not wait_port(port, game.process, timeout):
            last = SystemExit(f"game console never came up on port {port}; see {game.log_path}")
            try:
                game.quit()
            except Exception:
                pass
            if attempt < attempts:
                log(f"  launch attempt {attempt}: console never came up on port {port}; retrying")
                time.sleep(2)
                continue
            raise last
        return game
    raise last  # pragma: no cover


def summarize(records, shown):
    """Print the summary table, and return how many results were not as expected."""
    log("")
    log(f"{'scenario':<40} {'result':<22} {'time':>7}")
    log("-" * 72)
    unexpected = 0
    for record in records:
        label = record["status"]
        if record["expect_fail"]:
            if label != "PASS":
                label = "expected fail"
            else:
                label = "UNEXPECTED pass"
                unexpected += 1
        elif label != "PASS":
            unexpected += 1
        log(f"{record['id']:<40} {label:<22} {record['seconds']:>6.1f}s")
    passed = sum(1 for r in records if r["status"] == "PASS" and not r["expect_fail"])
    expected = sum(1 for r in records if r["status"] != "PASS" and r["expect_fail"])
    log(f"{passed} passed, {unexpected} unexpected failures, {expected} expected failures; "
        f"results in {os.path.relpath(shown, REPO)}")
    return unexpected


def mac_is_busy(load=0.8, memory=30):
    """Whether the load per processor is over a limit, or the percentage of free memory under one."""
    report = subprocess.run(["memory_pressure", "-Q"], capture_output=True, text=True).stdout
    free = re.search(r"free percentage: (\d+)%", report)
    return os.getloadavg()[0] > os.cpu_count() * load or not free or int(free[1]) < memory


def pick(scenarios, quick):
    """All scenarios, or for a quick run all but the sweep of every map."""
    return longest_first(s for s in scenarios if not quick or not s["id"].startswith("sweep"))


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", help="comma-separated scenario ids")
    parser.add_argument("--quick", action="store_true",
                        help="leave out the sweep that loads and saves in every map")
    parser.add_argument("--share", metavar="DIR",
                        help="split the scenarios with other runners given the same folder")
    parser.add_argument("--list", action="store_true", help="list scenarios and exit")
    parser.add_argument("--keep-running", action="store_true",
                        help="reuse a game already listening on the console port; leave it running")
    parser.add_argument("--serial", action="store_true",
                        help="legacy single-game mode: shared HOME/app, game.lock held for the whole run")
    parser.add_argument("--port", type=int, default=int(os.environ.get("CAMPAIGN_PORT", "29020")),
                        help="preferred campaign console port 29020-29029 (default 29020); "
                             "parallel runs take another free port if it is busy")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="print every console exchange")
    parser.add_argument("--thread-id", default=os.environ.get("AMP_THREAD_ID", "campaign-runner"))
    parser.add_argument("--vphysics", help="replace vphysics.dylib in this run's clone with PATH (A/B provider tests)")
    args = parser.parse_args()
    global VERBOSE
    VERBOSE = args.verbose
    if not 29020 <= args.port <= 29029:
        parser.error("--port must be within the campaign range 29020-29029")
    if args.keep_running and args.serial:
        parser.error("--keep-running and --serial are mutually exclusive")

    scenarios = load_scenarios()
    scenarios = pick(scenarios, args.quick)
    if args.only:
        wanted = [item.strip() for item in args.only.split(",") if item.strip()]
        missing = [item for item in wanted if item not in {s["id"] for s in scenarios}]
        if missing:
            parser.error(f"unknown scenario ids: {missing}")
        scenarios = [s for s in scenarios if s["id"] in wanted]
    duplicates = {s["id"] for s in scenarios if [t["id"] for t in scenarios].count(s["id"]) > 1}
    if duplicates:
        parser.error(f"duplicate scenario ids: {sorted(duplicates)}")
    if args.list:
        for scenario in scenarios:
            log(f"{scenario['id']:<40} {scenario.get('map', '?'):<16} "
                f"{scenario.get('risk', '')}")
        return 0
    if not scenarios:
        log("No scenarios found (tools/tests/campaign/scenarios_*.py).")
        return 0
    if retail_missing():
        return 0

    serial = args.serial
    run_id = None if (args.keep_running or serial) else make_run_id(args.thread_id)
    run_dir = home_dir = app_dir = None
    port_claim = None
    held_lock = None
    game = None
    records = []
    interrupted = {"value": False}

    cleanup_state = {"done": False, "cleaning": False}

    def cleanup_game_and_run():
        """Quit our game (never another run's) and delete our copy.

        Idempotent and re-entrancy-safe: a second signal during cleanup or
        the atexit re-run must not skip the rmtree. Deletion happens in its
        own try blocks after the (bounded) quit, so a wedged game cannot
        preserve the run directory.
        """
        nonlocal game
        if cleanup_state["done"] or cleanup_state["cleaning"]:
            return
        cleanup_state["cleaning"] = True
        try:
            if game is not None and not args.keep_running:
                try:
                    game.quit()
                except Exception as error:  # cleanup must not mask the real failure
                    log(f"  WARNING: cleanup quit failed: {error}")
                game = None
            if os.environ.get("CAMPAIGN_KEEP_RUN") and run_dir:
                log(f"  keeping run dir {run_dir} (CAMPAIGN_KEEP_RUN)")
            for victim in (() if os.environ.get("CAMPAIGN_KEEP_RUN") else (app_dir, run_dir)):
                if victim:
                    try:
                        shutil.rmtree(victim, ignore_errors=True)
                    except Exception as error:
                        log(f"  WARNING: could not delete {victim}: {error}")
            cleanup_state["done"] = True
        finally:
            cleanup_state["cleaning"] = False

    _signal_state = {"count": 0}

    def _signal_handler(signum, frame):
        _signal_state["count"] += 1
        interrupted["value"] = True
        if _signal_state["count"] == 1:
            raise KeyboardInterrupt
        # Second signal during cleanup: do not raise inside rmtree/quit;
        # let the in-flight cleanup finish, then exit via the flag.
        log("second signal during cleanup; finishing cleanup first")

    old_handlers = {}
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            old_handlers[sig] = signal.signal(sig, _signal_handler)
        except (ValueError, OSError):
            pass
    atexit.register(cleanup_game_and_run)

    def fresh_game(port):
        if serial:
            return Game(port, serial=True)
        return Game(port, run_dir=run_dir, home_dir=home_dir, app_dir=app_dir)

    try:
        if args.keep_running:
            if not wait_port(args.port, None, 5):
                log(f"--keep-running but nothing listens on {args.port}")
                return 2
            # The game was launched outside this runner, so Game.launch's
            # video assert never ran. Assert here too: driving a fullscreen
            # game headlessly is still a fullscreen launch on this Mac.
            kr_summary = assert_windowed_video(HOME_DIR)
            log(f"  video check (--keep-running): {kr_summary}")
            game = Game(args.port, keep_running=True)
            log(f"Reusing the game on port {args.port}")
        elif serial:
            if args.vphysics:
                parser.error("--vphysics requires parallel mode (serial shares the app)")
            held_lock = take_lock(args.thread_id)
            log("serial mode: holding game.lock for the whole run")
            game = launch_with_retry(lambda prt: Game(prt, serial=True), args.port, attempts=3, timeout=180)
            log(f"  console up after {time.monotonic() - game.launched_at:.1f}s")
        else:
            # Parallel run: claim a port, clone the app under the shared lock
            # (held only for the copy), then run lock-free alongside others.
            port, port_claim = claim_port(args.port, run_id=run_id)
            run_dir = os.path.join(RUNS_DIR, run_id)
            home_dir = os.path.join(run_dir, "home")
            app_dir = os.path.join(run_dir, "Portal 2.app")
            os.makedirs(run_dir, exist_ok=True)
            # Owner file first, before any lock wait: reap_stale_runs() in a
            # concurrent startup must see this queued runner as live even
            # while it waits on game.lock with no game launched yet.
            try:
                with open(os.path.join(run_dir, "owner"), "w") as handle:
                    handle.write(f"{os.getpid()} {time.ctime()}\n")
            except OSError:
                pass
            log(f"run {run_id} port {port} dir {os.path.relpath(run_dir, REPO)}")
            clone_lock = take_lock(args.thread_id, run_id=run_id)
            try:
                t0 = time.monotonic()
                clone_app(app_dir)
                log(f"  cloned app in {time.monotonic() - t0:.2f}s")
            finally:
                release_lock(clone_lock)
                log("released game.lock (clone step done)")
            if args.vphysics:
                _vp_dst = os.path.join(app_dir, "Contents", "Resources", "game", "bin", "vphysics.dylib")
                shutil.copy2(args.vphysics, _vp_dst)
                log(f"  vphysics override from {args.vphysics} -> {_vp_dst}")
            seed_run_tree(home_dir, app_dir)
            reap_stale_runs()
            game = launch_with_retry(fresh_game, port, attempts=3, timeout=180)
            log(f"  console up after {time.monotonic() - game.launched_at:.1f}s")

        for index, scenario in enumerate(scenarios):
            if args.share:
                # looser than for starting a game, so that games do not come and go
                if len(game_pids()) > 1 and mac_is_busy(load=1.5, memory=15):
                    log("the Mac is busy, leaving the rest to the other games")
                    break
                try:
                    os.mkdir(os.path.join(args.share, scenario["id"]))
                except FileExistsError:
                    continue
            log(f"[{index + 1}/{len(scenarios)}] {scenario['id']} ({scenario['map']})")
            try:
                record = run_scenario(game, scenario)
            except GameGone as error:
                record = crash_record(scenario, str(error))
                log(f"  CRASH: {str(error).splitlines()[0]}")
                for line in str(error).splitlines()[1:]:
                    log(f"    {line[:300]}")
                if args.keep_running:
                    records.append(record)
                    for rest in scenarios[index + 1:]:
                        records.append(crash_record(rest, "not run: game died"))
                    break
                crashed = game
                crashed_port = crashed.port
                try:
                    crashed.quit()
                except Exception:
                    pass
                game = launch_with_retry(fresh_game, crashed_port, attempts=3, timeout=180)
                log("  relaunched game for the remaining scenarios")
            records.append(record)
            print_record(record)
            write_results(records, run_id, game.port if game else args.port)
            if args.share:
                with open(os.path.join(args.share, scenario["id"], "result.json"), "w") as handle:
                    json.dump(record, handle, default=str)
    except KeyboardInterrupt:
        interrupted["value"] = True
        log("interrupted")
    except GameGone as error:
        log(f"game failed to start: {str(error).splitlines()[0] if str(error) else error}")
        interrupted["value"] = True
    except SystemExit as error:
        log(f"runner stopping: {error}")
        interrupted["value"] = True
    finally:
        cleanup_game_and_run()
        if port_claim:
            release_port(port_claim)
        if held_lock:
            release_lock(held_lock)
            log("released game.lock")
        for sig, handler in old_handlers.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass

    unexpected = summarize(records, run_results_path(run_id) if run_id else RESULTS)
    if interrupted["value"]:
        return 130
    return 0 if unexpected == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

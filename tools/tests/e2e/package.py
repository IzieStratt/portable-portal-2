#!/usr/bin/env python3
"""Play a finished Linux or Windows package. Takes 2 to 5 minutes.

    python3 tools/tests/e2e/package.py "dist/Portal 2-linux-x86_64-self-contained"
    python3 tools/tests/e2e/package.py "dist/Portal 2-windows-x64-needs-game-files"

It plays the startup movie, a new game from the menu, a save and a load.

The package runs from another folder, with a home folder of its own, and every file it opens is logged. A
self-contained package gets $PORTAL2_STEAM_DIR and a Steam folder that lead to a decoy, and fails if it
looks at either or opens anything that is not its own or the system's. The other kind gets a Steam folder
with the files in $PORTAL2_DIR or ~/portal2.
"""
import argparse
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time

import content
from game import Game, expect

MAPS = ("sp_a1_intro1", "sp_a1_intro2")
STEAM = "home/.local/share/Steam"
# the system's own files. build_windows*/wine holds the Windows folder that Wine made for the build
SYSTEM = re.compile(r"/(usr|lib|lib64|etc|proc|sys|dev|run|tmp/(\.X11|\.wine|wine)|memfd:|var/(cache/fontconfig|lib/dbus)/)|\w+:"
                    + "|" + re.escape(str(content.REPO)) + r"/build_windows(_x64)?/wine/drive_c/windows"
                    + "|" + re.escape(os.path.expanduser("~/.cache/mesa")))


class Package(Game):
    """A package started the way a player does, instead of a build with test content."""

    # the package has its own, and Valve's code drops the option after a second -game
    options = ()

    def __init__(self, package, run):
        self.run = pathlib.Path(run)
        self.own_files = package.name.endswith("-self-contained")
        windows = (package / "portal2.exe").exists()
        self.setup(self.run)
        self.folder = self.run / "package"
        # the game never writes to the big files, so links to them save a copy
        shutil.copytree(package, self.folder, copy_function=lambda a, b: os.link(a, b)
                        if a.endswith((".vpk", ".bsp", ".bik", ".so", ".dll")) else shutil.copy2(a, b))
        install = self.run / STEAM / "steamapps/common/Portal 2"
        install.parent.mkdir(parents=True)
        self.decoy = self.run / "decoy"
        if self.own_files:
            (self.decoy / "portal2").mkdir(parents=True)
            (self.decoy / "portal2/pak01_dir.vpk").write_text("a self-contained package must not read this")
            install.symlink_to(self.decoy)
        else:
            install.symlink_to(pathlib.Path(os.environ.get("PORTAL2_DIR") or "~/portal2").expanduser().resolve())
        self.wine = self.run / "wine" if windows else None
        self.trace = self.run / "trace.txt"
        tracer = ["strace", "-f", "-y", "--seccomp-bpf", "-qq", "-s", "0", "-e", "trace=%file", "-e", "signal=none",
                  "-o", str(self.trace)]
        if windows:
            x64 = "windows-x64" in package.name
            self.program = self.folder / "portal2.exe"
            self.portal2 = self.folder / "portal2"
            self.make_prefix(content.REPO / ("build_windows_x64" if x64 else "build_windows") / "wine")
            wine = "/usr/lib/wine/wine64" if x64 else "wine"
            start = [wine, "portal2.exe"] if self.own_files else [wine, "cmd", "/c", "Play Portal 2.cmd"]
        else:
            self.program = self.folder / "run.sh"
            self.portal2 = self.run / "home/.local/share/Portal 2/game/portal2"
            start = ["./run.sh"]
        self.command = [*tracer, *start]
        self.cwd = self.folder

    def before(self):
        for name in ("XDG_DATA_HOME", "PORTAL2_STEAM_DIR"):
            self.env.pop(name, None)
        # system libraries otherwise start a message bus, which outlives the game
        self.env["DBUS_SESSION_BUS_ADDRESS"] = "disabled:"
        if self.own_files:
            self.env["PORTAL2_STEAM_DIR"] = f"Z:{self.decoy}" if self.wine else str(self.decoy)
        if self.wine:
            subprocess.run(["wine", "reg", "add", r"HKCU\Software\Valve\Steam", "/v", "SteamPath", "/d",
                            f"Z:{self.run / STEAM}", "/f"], env=self.env, check=True, capture_output=True)

    def window(self):
        # xdotool cannot match the title that SDL sets, only its window class
        return self.desktop_tool("search", "--onlyvisible", "--name", "--class", "portal ?2").split()[-1]

    def opened(self):
        """Each path the package opened, as the system resolved it, and each it only asked for."""
        opened, asked = set(), set()
        for line in self.trace.read_text(errors="replace").splitlines():
            if found := re.search(r"\bopen(?:at|at2)?\(.*\) = \d+<(.*)>$", line):
                opened.add(found[1])
            asked.update(re.findall(r'"([^"]*)"', line))
        return opened, asked


def wait_for_map(game, name, timeout):
    deadline = time.monotonic() + timeout
    while True:
        try:
            if game.value("GetMapName()") == name:
                break
        except AssertionError:
            expect(game.process.poll() is None, game.died())
        expect(time.monotonic() < deadline, f"{name} did not load in {timeout} s")
        time.sleep(1)
    game.wait_for_player(timeout)
    game.wait(1)


def play(game, pictures):
    def picture(name):
        if pictures:
            subprocess.run(["import", "-window", "root", str(pictures / f"{name}.png")], env=game.env, check=True)

    game.start("+fps_max", "20", "+mat_picmip", "2", window=("-windowed", "-w", "800", "-h", "600", "-nojoy"))
    deadline = time.monotonic() + 300
    while True:
        try:
            game.console("echo started", timeout=60)
            break
        except AssertionError:
            expect(game.process.poll() is None and time.monotonic() < deadline, f"no game: {game.died()}")
            time.sleep(1)
    time.sleep(15)
    picture("menu")
    # without a save, Play Single Player starts the first level
    game.desktop_tool("mousemove", "--window", game.window(), 180, 262)
    time.sleep(1)
    picture("play single player")
    game.desktop_tool("key", "Return")
    wait_for_map(game, MAPS[0], 240)
    picture("new game")
    game.console(f"changelevel {MAPS[1]}", timeout=60)
    wait_for_map(game, MAPS[1], 240)
    # levels allow no saves until the player has walked out of the elevator
    game.console("map_wants_save_disable 0", "save package", timeout=60)
    game.wait(1)
    expect(list(game.run.rglob("package.sav")), "nothing was saved")
    game.wait(15)
    before = float(game.value("Time()"))
    game.console("load package", timeout=60)
    time.sleep(5)
    wait_for_map(game, MAPS[1], 240)
    # a loaded game goes on at the time it was saved
    after = float(game.value("Time()"))
    expect(after < before - 5, f"the save did not load: the game was at {before} s and is at {after} s")
    game.wait(5)
    picture("loaded")
    game.link.sendall(b"quit\n")
    # Wine's own services outlive the game by a few seconds
    try:
        code = game.process.wait(120)
    except subprocess.TimeoutExpired:
        raise AssertionError("the game still runs 2 minutes after quit") from None
    expect(code == 0, f"the game quit with code {code}")


def check_files(game, log):
    opened, asked = game.opened()
    own = tuple(str(path) + "/" for path in (game.folder, game.run / "home", game.run / "wine"))
    outside = sorted(path for path in opened if not path.startswith(own) and not SYSTEM.match(path)
                     and path != str(game.sound) and not os.path.isdir(path))
    vpks = [path for path in opened if path.endswith(".vpk")]
    expect(any(path.endswith("/media/valve.bik") for path in opened), "the startup movie did not play")
    print(f"{len(opened)} files opened, {len(vpks)} of them VPKs, {len(outside)} outside the package and the system")
    if log:
        (log / "opened.txt").write_text("".join(f"{path}\n" for path in sorted(opened)))
    if not game.own_files:
        return
    expect(vpks, "the log has no VPK, so it does not show what the game opened")
    expect(not outside, "it opened files outside itself:\n" + "\n".join(outside[:40]))
    looked = [path for path in asked if str(game.decoy) in path or "steamapps" in path.lower()]
    expect(not looked, "it looked for another copy of the game:\n" + "\n".join(looked[:40]))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("package", type=pathlib.Path)
    parser.add_argument("--keep", type=pathlib.Path, help="save pictures and the list of opened files in this folder")
    args = parser.parse_args()
    if args.keep:
        args.keep.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    # beside the package, so the big files can be linked
    with tempfile.TemporaryDirectory(prefix="play-", dir=args.package.resolve().parent) as run:
        game = Package(args.package.resolve(), run)
        try:
            play(game, args.keep)
            check_files(game, args.keep)
        except AssertionError as error:
            if args.keep and game.portal2.joinpath("console.log").exists():
                shutil.copy(game.portal2 / "console.log", args.keep)
                shutil.copy(game.run / "stdout.log", args.keep)
            print(f"FAIL {error}")
            return 1
        finally:
            game.stop()
    print(f"PASS {args.package.name} in {time.monotonic() - started:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())

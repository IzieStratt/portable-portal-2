#!/usr/bin/env python3
"""Package made-up game files with tools/package.py, and start the packages. Needs no Portal 2 files or build.

    python3 tools/tests/test_package.py
"""
import hashlib
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
argv, sys.argv = sys.argv, [sys.argv[0], "--platform", "linux", "--arch", "x86_64"]
import build_macos
import package
sys.argv = argv

FILES = {
    "portal2/pak01_dir.vpk": b"files",
    "portal2/maps/soundcache/_master.cache": b"sounds",
    "portal2_dlc2/maps/soundcache/_master.cache": b"more sounds",
    "portal2/cfg/valve.rc": b"commands",
    "platform/config/dialog.vdf": b"servers",
    "platform/vgui/panel.res": b"panel",
    "update/cfg/joy_pc_default.cfg": b"controller",
    "portal2/gameinfo.txt": b"game",
    "bin/dxsupport.cfg": b"windows cards",
    "bin/dxsupport_mac.cfg": b"cards",
    "bin/base.fgd": b"entities",
    "sdk_content/maps/instances/p2editor/piece.vmf": b"piece",
}


def tree(folder):
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


class PackageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.source = self.root / "files"
        listing = ""
        for name, data in FILES.items():
            self.write(self.source / name, data)
            listing += f"{hashlib.sha256(data).hexdigest()}  {name}\n"
        self.write(self.source / "files.sha256", listing.encode())
        self.package = self.root / "package"

    def write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def archive(self):
        path = self.root / "files.tar.zst"
        subprocess.run(f"tar -C '{self.source}' -cf - . | zstd -q -f -o '{path}'", shell=True, check=True)
        return path

    def stops(self, message, source):
        """Neither the check before the build nor the one after it lets this source make a package."""
        with self.assertRaisesRegex(SystemExit, message):
            package.check_source(source, self.package)
            package.add_game_files(source, self.package, "assets")
        self.assertFalse(self.package.exists())

    def test_holds_every_game_file_and_nothing_else(self):
        self.write(self.source / "portal2/SAVE/mine.sav", b"personal")
        for source in (self.source, self.archive()):
            with self.subTest(source=source.name):
                package.check_source(source, self.package)
                package.add_game_files(source, self.package, "assets")
                self.assertEqual(tree(self.package / "assets"), FILES)
                subprocess.run(["rm", "-r", self.package], check=True)

    def test_stops_when_game_files_are_missing_or_changed(self):
        cache = self.source / "portal2/maps/soundcache/_master.cache"
        cache.write_bytes(b"other")
        self.stops("_master.cache", self.source)
        cache.unlink()
        self.stops("_master.cache", self.source)
        self.stops("_master.cache", self.archive())
        damaged = self.archive()
        damaged.write_bytes(damaged.read_bytes()[:-20])
        self.stops("damaged", damaged)
        (self.source / "files.sha256").unlink()
        self.stops("not a Steam install", self.source)
        self.stops("does not exist", self.root / "nothing")

    def test_command_stops_before_it_builds(self):
        run = subprocess.run([sys.executable, ROOT / "tools/package.py", "linux-x86_64", "--self-contained",
                              self.root / "nothing"], capture_output=True, text=True)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("No game files", run.stderr)
        self.assertNotIn("Building", run.stdout)

    def test_builder_home_is_an_absolute_path_not_a_steam_folder(self):
        script = self.package / "run.sh"
        with mock.patch.object(pathlib.Path, "home", return_value=pathlib.Path("/root")):
            self.write(script, b'"$HOME/.steam/root/steamapps/common/Portal 2"')
            self.assertTrue(package.check_builder(self.package, [script]))
            self.write(script, b'"/root/checkout/game"')
            self.assertFalse(package.check_builder(self.package, [script]))
            self.assertFalse(self.package.exists())

    def start(self, mac, self_contained, install=None):
        """Start a package with a stand-in for the game, and return its result and the game's folder."""
        game = self.root / "app/Contents/Resources/game" if mac else self.root / "app"
        program = game / ("portal2_osx" if mac else "portal2_linux")
        script = self.root / "app/Contents/MacOS/Portal 2" if mac else game / "run.sh"
        if not game.exists():
            package.add_game_files(self.source, game, "assets")
            for name in ("bin/engine", "portal2/bin/server", "platform/shaders/ours.vcs"):
                self.write(game / name, b"ours")
            self.write(program, b"#!/bin/sh\n")
            program.chmod(0o755)
        with mock.patch.object(build_macos, "IS_LINUX", not mac):
            self.write(script, build_macos.launcher(self_contained).encode())
        script.chmod(0o755)
        home = self.root / "home"
        env = {"PATH": os.environ["PATH"], "HOME": str(home), "PORTAL2_NO_ALERTS": "1"}
        if install:
            env["PORTAL2_STEAM_DIR"] = str(install)
        run = subprocess.run([script], env=env, capture_output=True, text=True, timeout=60)
        data = "Library/Application Support/Portal 2/game" if mac else ".local/share/Portal 2/game"
        return run, home / data

    def write_everywhere(self, folder):
        """Do what the game may: make a file in any folder of game files, and rewrite its sound index."""
        for name in FILES:
            if not name.startswith("bin/"):
                self.write((folder / name).parent / "new.txt", b"new")
            if name.endswith(".cache"):
                self.write(folder / name, b"rebuilt")

    def test_each_kind_uses_only_its_own_source_of_game_files(self):
        install = self.root / "install"
        theirs = {"portal2/puzzles/1/mine.p2c": b"puzzle", "portal2/maps/puzzlemaker/1/mine.bsp": b"map"}
        for name, data in {**FILES, **theirs, "portal2/extra.txt": b"extra", "platform/shaders/theirs.vcs": b"theirs"}.items():
            self.write(install / name, data)
        files = tree(install)
        for mac in (True, False):
            with self.subTest(mac=mac):
                run, _ = self.start(mac, False)
                self.assertEqual(run.returncode, 1)
                self.assertIn("This package holds none", run.stderr)

                run, folder = self.start(mac, False, install)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual((folder / "portal2/extra.txt").resolve(), install.resolve() / "portal2/extra.txt")
                self.assertFalse([name for name in theirs if (folder / name).exists()])
                self.assertEqual([path.name for path in (folder / "platform/shaders").iterdir()], ["ours.vcs"])

                self.write_everywhere(folder)
                self.assertEqual(tree(install), files)

                before = tree(self.root / "app")
                run, folder = self.start(mac, True, install)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.write_everywhere(folder)
                links = [path for path in folder.rglob("*") if path.is_symlink()]
                self.assertFalse([path for path in links if path.resolve().is_relative_to(install.resolve())])
                self.assertEqual((folder / "update/cfg/joy_pc_default.cfg").read_bytes(), b"controller")
                self.assertEqual((folder / "bin/dxsupport_mac.cfg").read_bytes(), b"cards")
                self.assertEqual((folder / "bin/dxsupport.cfg").exists(), not mac)
                self.assertEqual((folder / "portal2/gameinfo.txt").read_bytes(), b"game")
                after = tree(self.root / "app")
                script = "Contents/MacOS/Portal 2" if mac else "run.sh"
                self.assertEqual({**before, script: b""}, {**after, script: b""})
                subprocess.run(["rm", "-r", self.root / "app", self.root / "home"], check=True)


if __name__ == "__main__":
    unittest.main()

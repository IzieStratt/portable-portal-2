#!/usr/bin/env python3
"""Compare the maps that the Puzzle Maker exports with those of Valve's own compiled library.

    python3 tools/tests/puzzlemaker/maps.py                                   # the Mac build
    python3 tools/tests/puzzlemaker/maps.py --build-dir build_linux_x86_64    # a Linux or Windows build
    python3 tools/tests/puzzlemaker/maps.py --keep /tmp/maps                  # keep the maps, to find a difference

Run it after any change to the translator, its version or compat/puzzlemaker. The checksums below are of the
maps from the 32-bit Windows build, which links Valve's library itself, so that build has to pass as well.

A plugin opens each puzzle in the editor, runs enough frames for the editor to finish it, and exports the map.

Valve's editor numbers the entities of indicators and lights from a counter that never goes back. It also counts
in every frame, and how much of the work a frame does depends on the clock. So all these numbers in a map shift
together, even between two runs on 32-bit Windows. The checksums are of the map with its lowest number taken
from each of them. Any other difference fails.
"""
import argparse
import hashlib
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE.parent / "campaign"))
import puzzle_maker
from puzzle_maker import expect, load

# the checksum of each puzzle's map. puzzles/README.md says where the puzzles come from
PUZZLES = {
    "1529333920": "2fdc5f52c10b15e7440084ef34f4487ef63e4b673180f1cd4282f47938657b26",
    "1549696803": "0265e5c735b9372415ab58c699c53488415084033d5579ecc588419bf8be96b3",
    "1550088227": "8bd702c47d3be65b093a88f5c0943d556efbf055610b0f0970e988c06096c35e",
    "1578414794": "e19054d925a923cd455d2bb4bb95472a755452afc4ebc2c6b229fe4bc8de6459",
}
# the client's pointers that maps.c uses, for MAKER and GLOBALS
POINTERS = "g_pPuzzleMaker", "gpGlobals"
FRAMES = 200
COUNTED = re.compile(rb"(indicator_toggle|indicator_panel|pointlight)(\d+)")


def campaign_run():
    return load("campaign_run", HERE.parent / "campaign/run.py")


def checksum(path):
    text = path.read_bytes()
    lowest = min((int(number) for _, number in COUNTED.findall(text)), default=0)
    return hashlib.sha256(COUNTED.sub(lambda m: b"%s%d" % (m[1], int(m[2]) - lowest), text)).hexdigest()


def windows_addresses(build, arch):
    """Link the client once more with a map file, which says where its pointers are."""
    response = build / "obj/client_portal2/link.rsp"
    text = re.sub(r"(?i)(/(?:OUT|IMPLIB|PDB):[^\r\n]*?)client\.(dll|lib|pdb)", r"\1client_map.\2",
                  response.read_bytes().decode())
    # the build rewrites the first line, so the new option goes after it
    first, rest = text.split("\n", 1)
    mapped = response.with_name("link_map.rsp")
    mapped.write_bytes(f"{first}\n/MAP:client_map.map{chr(13) * first.endswith(chr(13))}\n{rest}".encode())
    client = build / "src/game/client"
    try:
        subprocess.run([sys.executable, build.parent / "tools/windows/build.py", "--arch", arch, "--link", client, mapped],
                       check=True, stdout=subprocess.DEVNULL)
        text = (client / "client_map.map").read_text(errors="replace")
    finally:
        mapped.unlink()
        for file in build.rglob("client_map.*"):
            file.unlink()
    base = re.search(r"Preferred load address is ([0-9a-fA-F]+)", text)[1]
    return [int(re.search(rf"\?{name}@@\S+\s+([0-9a-fA-F]+)", text)[1], 16) - int(base, 16) for name in POINTERS]


def make_plugin(build, folder):
    """Compile maps.c for a build and return the file."""
    names = ",".join(f'{{"puzzles{chr(92) * 2}{name}.p2c","{name}"}}' for name in PUZZLES)
    command = ["clang", "-O1", f"-DPUZZLES={names}", f"-DFRAMES={FRAMES}", HERE / "maps.c"]
    if (build / "game/portal2.exe").exists():
        arch = "x64" if build.name.endswith("x64") else "x86"
        target, machine, name = {"x86": ("i686", "i386", "GetModuleHandleA@4"),
                                 "x64": ("x86_64", "i386:x86-64", "GetModuleHandleA")}[arch]
        maker, pointer = windows_addresses(build, arch)
        (folder / "kernel32.def").write_text(f"LIBRARY kernel32.dll\nEXPORTS\n{name}\n")
        plugin = folder / "maps.dll"
        for step in ([*command, f"--target={target}-pc-windows-msvc", "-ffreestanding", "-c", "-o", folder / "plugin.obj",
                      f"-DMAKER={maker}", f"-DGLOBALS={pointer}"],
                     ["llvm-dlltool", "-m", machine, "-k", "-d", folder / "kernel32.def", "-l", folder / "kernel32.lib"],
                     ["lld-link", "/dll", "/noentry", f"/machine:{arch}", "/nodefaultlib", "/safeseh:no" if arch == "x86" else "/opt:ref",
                      f"/out:{plugin}", folder / "plugin.obj", folder / "kernel32.lib"]):
            subprocess.run(step, check=True)
        return plugin
    mac = (build / "game/portal2_osx").exists()
    suffix = "dylib" if mac else "so"
    # the Mac test plays the packaged app
    client = (pathlib.Path(campaign_run().APP_DIR) / "Contents/Resources" if mac else build) / f"game/portal2/bin/client.{suffix}"
    symbols = subprocess.run(["nm" if mac else "llvm-nm", client], check=True, capture_output=True, text=True).stdout
    maker, pointer = (int(re.search(rf"^(\w+) \w _?{name}$", symbols, re.M)[1], 16) for name in POINTERS)
    target = [] if mac else {183: ["--target=aarch64-linux-gnu"], 62: ["--target=x86_64-linux-gnu"],
                             40: ["--target=arm-linux-gnueabihf"]}[client.read_bytes()[18]]
    plugin = folder / f"maps.{suffix}"
    subprocess.run([*command, *target, "-shared", "-fPIC", f"-DMAKER={maker}", f"-DGLOBALS={pointer}", "-o", plugin], check=True)
    return plugin


def export(game, plugin):
    """Export every puzzle in a running game, and return the folder of the maps."""
    maps, puzzles = game.root / "sdk_content/maps", game.root / "portal2/puzzles"
    for path in maps, puzzles:
        path.mkdir(parents=True, exist_ok=True)
    for name in PUZZLES:
        shutil.copy(HERE / f"puzzles/{name}.p2c", puzzles)
    shutil.copy(plugin, game.root / "portal2")
    # the menu starts the Puzzle Maker a little after the console answers
    time.sleep(15)
    reply = game.console("plugin_load maps")
    expect(game.alive(), "the game quit")
    missing = [name for name in PUZZLES if not (maps / f"{name}.vmf").exists()]
    expect(not missing, f"no map for {missing}: {reply[-500:]}")
    return maps


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--build-dir", type=pathlib.Path, help="a Linux or Windows build (default: the Mac app)")
    parser.add_argument("--keep", type=pathlib.Path, help="keep the maps in this folder")
    args = parser.parse_args()
    if not args.build_dir and campaign_run().retail_missing():
        return 0
    failed, game = False, None
    build = (args.build_dir or ROOT / "build_macos").resolve()
    with tempfile.TemporaryDirectory(dir=build) as folder:
        folder = pathlib.Path(folder)
        plugin = make_plugin(build, folder)
        try:
            game = puzzle_maker.Desktop(args.build_dir) if args.build_dir else puzzle_maker.Mac()
            maps = export(game, plugin)
            if args.keep:
                args.keep.mkdir(parents=True, exist_ok=True)
            for name, expected in PUZZLES.items():
                made = maps / f"{name}.vmf"
                same = checksum(made) == expected
                failed |= not same
                print(f"{'PASS' if same else 'FAIL'} {name}.vmf {made.stat().st_size} bytes {checksum(made)}")
                if args.keep:
                    shutil.copy(made, args.keep)
        except AssertionError as error:
            failed = True
            print(f"FAIL {error}")
        finally:
            if game:
                game.stop()
    return failed


if __name__ == "__main__":
    sys.exit(main())

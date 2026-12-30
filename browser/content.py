#!/usr/bin/env python3
"""Prepare a folder of game files for serve.py. The browser finds files only by lowercase names.

python3 browser/content.py home [--build-dir DIR]   the home-made map. it holds nothing from Valve
python3 browser/content.py retail [--portal2 DIR]   the retail game. never publish this folder
"""
import argparse
import os
import pathlib
import shutil
import subprocess
import sys

import listing

ROOT = pathlib.Path(__file__).resolve().parent.parent
FONT = "platform/resource/linux_fonts/DejaVuSans.ttf"
LEFT_OUT = {"bin", "save", "screenshots"}
KEYS = {"w": "+forward", "s": "+back", "a": "+moveleft", "d": "+moveright", "space": "+jump", "ctrl": "+duck", "e": "+use",
        "mouse1": "+attack", "mouse2": "+attack2", "v": "noclip", "g": "give weapon_portalgun; upgrade_portalgun"}

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("kind", choices=("home", "retail"))
parser.add_argument("--build-dir", type=pathlib.Path, default=ROOT / "build_macos", help="a finished build with map_tools")
parser.add_argument("--portal2", type=pathlib.Path, default=os.environ.get("PORTAL2_DIR") or pathlib.Path.home() / "portal2")
options = parser.parse_args()
out = ROOT / "build_browser" / options.kind

if options.kind == "home":
    sys.path.insert(0, str(ROOT / "tools/tests/e2e"))
    import content
    content.build(options.build_dir.resolve(), out)
    (out / "portal2/cfg/valve.rc").write_text("sv_cheats 1\nstuffcmds\n")
    (out / "portal2/cfg/config_default.cfg").write_text("".join(f'bind "{key}" "{command}"\n' for key, command in KEYS.items()))
    for path in sorted(out.rglob("*"), reverse=True):
        path.rename(path.with_name(path.name.lower()))
else:
    shutil.rmtree(out, ignore_errors=True)
    for folder, folders, files in os.walk(options.portal2):
        folders[:] = [name for name in folders if name.lower() not in LEFT_OUT]
        inside = pathlib.Path(folder).relative_to(options.portal2)
        (out / str(inside).lower()).mkdir(parents=True, exist_ok=True)
        for name in files if inside.parts else []:
            target = out / str(inside / name).lower()
            # a clone takes no space on a mac
            if sys.platform != "darwin" or subprocess.run(["cp", "-c", os.path.join(folder, name), target]).returncode:
                shutil.copyfile(os.path.join(folder, name), target)
    # the engine reads graphics card settings from the folder of the original program
    (out / "bin").mkdir()
    # and the map programs read what each entity can do from there
    for path in [options.portal2 / "bin/dxsupport.cfg", *(options.portal2 / "bin").glob("*.fgd")]:
        shutil.copyfile(path, out / "bin" / path.name.lower())
shutil.copyfile(options.portal2 / FONT, out / "font.ttf")
shutil.copytree(ROOT / "build_shaders/platform/shaders", out / "platform/shaders", dirs_exist_ok=True)
listing.write(out)
print(out)

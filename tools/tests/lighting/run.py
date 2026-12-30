#!/usr/bin/env python3
"""Take the same pictures of retail levels with different builds, and compare them.

    run.py capture OUT --build-dir build_windows                          our 32-bit Windows build
    run.py capture OUT --build-dir build_windows --drawing RETAIL_DLLS    the same, drawn by retail
    run.py capture OUT                                                    the Mac build, hidden
    run.py compare REFERENCE OTHER                                        print differences, and fail if there are any
    run.py compare REFERENCE OTHER --table                                only print them

RETAIL_DLLS is a folder with materialsystem.dll, shaderapidx9.dll, stdshader_dx9.dll and
studiorender.dll from bin in the Portal 2 Steam install. They hold retail's drawing code and do not
use Steam. ../README.md says what each comparison proves.
"""
import argparse
import importlib.util
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
DRAWING = ("materialsystem", "shaderapidx9", "stdshader_dx9", "studiorender")
WIDTH, HEIGHT = 960, 540
BLOCK = 20
EYE_HEIGHT = 64

QUIET = ["developer 0", "con_drawnotify 0", "cl_drawhud 0", "r_drawviewmodel 0", "con_notifytime 0", "crosshair 0", "host_framerate 30",
         "sv_pausable 1", "mat_vsync 0", "god", "notarget", "noclip"]

# retail picks these by graphics card, so they are set to the same values everywhere
QUALITY = ["cpu_level 2", "gpu_level 3", "mem_level 2", "gpu_mem_level 2", "mat_antialias 0", "mat_forceaniso 4", "mat_picmip -1",
           "r_rootlod 0", "mat_grain_enable 0"]

# eye and look are points in the level, and wait is in seconds of game time
SCENES = json.loads((HERE / "scenes.json").read_text())


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(path.parent))
    spec.loader.exec_module(module)
    return module


def view(scene):
    """Console commands that put the player's eye at one point, looking at another."""
    eye, look = scene["eye"], scene["look"]
    x, y, z = (b - a for a, b in zip(eye, look))
    pitch, yaw = -math.degrees(math.atan2(z, math.hypot(x, y))), math.degrees(math.atan2(y, x))
    return [f"setpos_exact {eye[0]} {eye[1]} {eye[2] - EYE_HEIGHT}", f"setang {pitch:.3f} {yaw:.3f} 0"]


def read_picture(path, deadline):
    """The RGB bytes of a TGA the game wrote, top row first."""
    while True:
        data = path.read_bytes() if path.exists() else b""
        if len(data) >= 18:
            wide, tall, bits = int.from_bytes(data[12:14], "little"), int.from_bytes(data[14:16], "little"), data[16]
            if len(data) >= 18 + data[0] + wide * tall * bits // 8:
                break
        if time.monotonic() > deadline:
            raise AssertionError(f"no picture at {path}")
        time.sleep(0.1)
    # ffmpeg takes some TGA pictures for another format, because the format has no signature
    raw = subprocess.run(["ffmpeg", "-v", "error", "-f", "image2", "-c:v", "targa", "-i", path, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, check=True).stdout
    return wide, tall, raw


def write_png(path, wide, tall, raw):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{wide}x{tall}",
                    "-i", "-", path], input=raw, check=True)


def read_png(path):
    return subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                          stdout=subprocess.PIPE, check=True).stdout


def take(driver, screenshots, scenes, out):
    """Every scene of one map, in a game that is already in it."""
    driver.wait_for_player()
    driver.query(QUIET + QUALITY, timeout=300)
    driver.sleep(1)
    # every setting, to tell a different picture from a differently set game
    settings = re.findall(r"^(\w+) +: (\S*) +:", driver.query("cvarlist", timeout=300), re.M)
    (out / "settings.json").write_text(json.dumps(dict(settings), indent=1) + "\n")
    for scene in scenes:
        driver.query(["unpause", *scene.get("setup", []), *view(scene)])
        driver.sleep(scene.get("wait", 10))
        # the speed he arrived with moves him, so he is put back just before the picture
        driver.query(view(scene))
        driver.sleep(0.2)
        driver.query("setpause")
        for name, exposure in ((scene["id"], 0), (f"{scene['id']}-fixed", 1)):
            driver.query(f"mat_force_tonemap_scale {exposure}")
            time.sleep(1)
            driver.query(f"screenshot {name}", timeout=120)
            wide, tall, raw = read_picture(screenshots / f"{name}.tga", time.monotonic() + 300)
            write_png(out / f"{name}.png", wide, tall, raw)
        driver.query(["mat_force_tonemap_scale 0", "unpause", *scene.get("restore", [])], timeout=120)
        print(f"  {scene['id']}", flush=True)


def capture_mac(maps, out, extra):
    playback = load_module("playback", HERE.parent / "campaign/playback.py")
    if playback.campaign.retail_missing():
        raise SystemExit(1)
    size = ("-w", str(WIDTH), "-h", str(HEIGHT))
    game = playback.start_game(sound_dir=None, window=(*playback.campaign.PARKED[:-4], *size))
    try:
        game.query = game.console.query
        game.query([command.lstrip("+") for command in extra] or ["echo"])
        for level, scenes in maps.items():
            game.load_map(level)
            take(game, pathlib.Path(game.data_dir) / "game/portal2/screenshots", scenes, out)
    finally:
        playback.stop_game(game)


def capture_hidden_desktop(maps, out, extra, args):
    retail = load_module("retail", HERE.parent / "e2e/retail.py")
    run = pathlib.Path(tempfile.mkdtemp(prefix="portal2-lighting-", dir=args.scratch))
    window = ("-windowed", "-w", str(WIDTH), "-h", str(HEIGHT), "-nomouse", "-nomousegrab", "-nojoy", "+joystick", "0")
    try:
        retail.link_install(args.portal2, run / "content")
        for level, scenes in maps.items():
            print(level, flush=True)
            game = retail.Game(args.build_dir, run / "content", run / level)
            for name in DRAWING if args.drawing else ():
                shutil.copy2(pathlib.Path(args.drawing) / f"{name}.dll", run / level / "bin")
            game.start("-nosound", *extra, "+map", level, window=window)
            try:
                driver = retail.ScenarioGame(game)
                take(driver, game.portal2 / "screenshots", scenes, out)
            except BaseException:
                for log in ("stdout.log", "portal2/console.log"):
                    if (run / level / log).exists():
                        shutil.copy2(run / level / log, out / f"{level}-{pathlib.Path(log).name}")
                raise
            finally:
                game.stop()
                shutil.rmtree(run / level, ignore_errors=True)
    finally:
        shutil.rmtree(run, ignore_errors=True)


def capture(args, extra):
    names = args.only.split(",") if args.only else [scene["id"] for scene in SCENES]
    maps = {}
    for scene in SCENES:
        if scene["id"] in names:
            maps.setdefault(scene["map"], []).append(scene)
    out = pathlib.Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if args.build_dir:
        capture_hidden_desktop(maps, out, extra, args)
    else:
        capture_mac(maps, out, extra)


def differences(a, b):
    """How two pictures differ: numbers from 0 to 255, and the same after averaging small blocks."""
    apart = bytes(abs(x - y) for x, y in zip(a, b))
    worst = [max(apart[i:i + 3]) for i in range(0, len(apart), 3)]
    blocks = []
    for top in range(0, HEIGHT, BLOCK):
        for left in range(0, WIDTH, BLOCK):
            rows = [((top + y) * WIDTH + left) * 3 for y in range(BLOCK)]
            blocks.append(max(abs(sum(sum(a[r + c:r + BLOCK * 3:3]) - sum(b[r + c:r + BLOCK * 3:3]) for r in rows))
                              for c in range(3)) / BLOCK ** 2)
    return {"equal": a == b, "mean": round(sum(apart) / len(apart), 3),
            "changed": round(100 * sum(w > 2 for w in worst) / len(worst), 2),
            "far": round(100 * sum(w > 16 for w in worst) / len(worst), 2),
            "largest": max(worst), "block": round(max(blocks), 2),
            "brightness": round((sum(b) - sum(a)) / len(a), 2)}, apart


def compare(args):
    reference, other = pathlib.Path(args.reference), pathlib.Path(args.other)
    result, missing = {}, []
    print(f"{'picture':<28} {'mean':>7} {'>2 %':>7} {'>16 %':>7} {'largest':>7} {'block':>7} {'brighter':>8}")
    for picture in [scene["id"] + end for scene in SCENES for end in ("", "-fixed")]:
        name = f"{picture}.png"
        found = [(folder / name).exists() for folder in (reference, other)]
        if not all(found):
            if any(found):
                print(f"{picture:<28} only in {reference if found[0] else other}")
                missing.append(picture)
            continue
        numbers, apart = differences(read_png(reference / name), read_png(other / name))
        result[picture] = numbers
        print(f"{picture:<28} {numbers['mean']:>7} {numbers['changed']:>7} {numbers['far']:>7} "
              f"{numbers['largest']:>7} {numbers['block']:>7} {numbers['brightness']:>8}", flush=True)
        if args.save:
            folder = pathlib.Path(args.save)
            folder.mkdir(parents=True, exist_ok=True)
            write_png(folder / name, WIDTH, HEIGHT, bytes(min(255, 4 * x) for x in apart))
    if not result:
        sys.exit("no picture is in both folders")
    if args.save:
        (pathlib.Path(args.save) / "numbers.json").write_text(json.dumps(result, indent=1) + "\n")
    return not missing and all(numbers["equal"] for numbers in result.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("capture", help="take the pictures. Options after -- go to the game")
    one.add_argument("out")
    one.add_argument("--build-dir", help="a Linux or Windows build. Without it, the Mac build plays")
    one.add_argument("--drawing", help="a folder with retail's drawing libraries, for a 32-bit Windows build")
    one.add_argument("--portal2", default=os.environ.get("PORTAL2_DIR") or os.path.expanduser("~/portal2"))
    one.add_argument("--only", help="comma-separated scene ids")
    one.add_argument("--scratch", help="where to put the game's temporary folder")
    two = commands.add_parser("compare", help="compare two folders of pictures")
    two.add_argument("reference")
    two.add_argument("other")
    two.add_argument("--save", help="write pictures of the differences, four times as strong, and the numbers here")
    two.add_argument("--table", action="store_true", help="do not fail when pictures differ")
    arguments = sys.argv[1:]
    extra = []
    if "--" in arguments:
        arguments, extra = arguments[:arguments.index("--")], arguments[arguments.index("--") + 1:]
    args = parser.parse_args(arguments)
    if args.command == "capture":
        capture(args, extra)
    else:
        sys.exit(not compare(args) and not args.table)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Demo and regression test for the invisible test window (harness part A).

Launches a hidden campaign game through the harness and checks, with
CGWindowListCopyWindowInfo (tools/tests/cgwin.c), that the WindowServer does
not composite its window: every window of the game process is off screen and
has alpha 0, and the game is not the frontmost application. Then it takes an
engine `jpeg` screenshot and checks that the frame is real (right size, not a
blank image), so invisibility did not cost rendering.

    python3 tools/tests/test_windowshim.py
    python3 tools/tests/test_windowshim.py --keep     # leave the game running

Evidence is printed as JSON and copied to .amp/in/artifacts/.
"""
import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ARTIFACTS = os.path.join(REPO, ".amp", "in", "artifacts")
MAP = "sp_a1_wakeup"
PORT = 29024


def load_runner():
    path = os.path.join(REPO, "tools", "tests", "campaign", "run.py")
    spec = importlib.util.spec_from_file_location("campaign_run", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def image_stats(path):
    """Decode the JPEG with ffmpeg and describe it: size, luma mean and stdev."""
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                            "-show_entries", "stream=width,height", "-of", "csv=p=0", path],
                           capture_output=True, text=True)
    if probe.returncode != 0:
        raise AssertionError(f"ffprobe failed on {path}: {probe.stderr.strip()}")
    width, height = (int(v) for v in probe.stdout.strip().split(",")[:2])
    decode = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "rawvideo",
                             "-pix_fmt", "gray", "-"], capture_output=True)
    if decode.returncode != 0 or not decode.stdout:
        raise AssertionError(f"ffmpeg could not decode {path}: {decode.stderr[-400:]!r}")
    pixels = decode.stdout
    count = len(pixels)
    mean = sum(pixels) / count
    variance = sum((value - mean) ** 2 for value in pixels) / count
    return {"path": path, "width": width, "height": height, "bytes": os.path.getsize(path),
            "mean": round(mean, 2), "stdev": round(variance ** 0.5, 2)}


def screenshot(game, name):
    """Take an engine jpeg screenshot and return its decoded statistics.

    `jpeg` only sets a flag: the frame is read and written during the next
    swap, after the console has already echoed our end marker, so wait for the
    file instead of for console text.
    """
    path = os.path.join(game.data_dir, "game", "portal2", "screenshots", f"{name}.jpg")
    if os.path.exists(path):
        os.unlink(path)
    game.console.query(f"jpeg {name} 90", timeout=60)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if os.path.exists(path) and os.path.getsize(path) > 0:
            time.sleep(0.2)  # let the write finish
            return image_stats(path)
        if not game.alive():
            raise AssertionError("game died while taking a screenshot")
        time.sleep(0.25)
    raise AssertionError(f"screenshot {path} was not written")


def launch(runner, run_id, port):
    run_dir = os.path.join(runner.RUNS_DIR, run_id)
    home_dir = os.path.join(run_dir, "home")
    app_dir = os.path.join(run_dir, "Portal 2.app")
    os.makedirs(run_dir, exist_ok=True)
    lock = runner.take_lock("windowshim-demo", timeout=600)
    try:
        runner.clone_app(app_dir)
    finally:
        runner.release_lock(lock)
    runner.seed_run_tree(home_dir, app_dir)
    game = runner.Game(port, run_dir=run_dir, home_dir=home_dir, app_dir=app_dir)
    game.launch(MAP)
    game.ready(MAP, timeout=180)
    return game


def app_type(pid):
    """LaunchServices' classification: UIElement/BackgroundOnly means no Dock
    tile and no Cmd-Tab entry."""
    result = subprocess.run(["lsappinfo", "info", "-only", "ApplicationType", "-pid", str(pid)],
                            capture_output=True, text=True)
    for token in result.stdout.replace("\n", " ").split():
        if token.startswith("type="):
            return token.split("=", 1)[1].strip('"')
    return "unknown"


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--keep", action="store_true", help="leave the last game running")
    args = parser.parse_args()
    runner = load_runner()
    os.makedirs(ARTIFACTS, exist_ok=True)
    evidence = {"map": MAP, "checks": []}
    failures = []

    def check(name, condition, detail):
        entry = {"check": name, "pass": bool(condition), "detail": detail}
        evidence["checks"].append(entry)
        print(("PASS " if condition else "FAIL ") + name + ": " + json.dumps(detail), flush=True)
        if not condition:
            failures.append(name)

    game = None
    try:
        run_id = runner.make_run_id("windowshim")
        print(f"launching hidden game {run_id} on port {PORT}", flush=True)
        game = launch(runner, run_id, PORT)
        report = game.verify_hidden()
        evidence["shim_windows"] = report
        evidence["shim_app_type"] = app_type(game.process.pid)
        check("window exists", bool(report["windows"]), report["windows"])
        check("no window on a display or visible",
              report["ok"] and not report["visible"], report["visible"])
        check("window alpha is 0",
              all(w.get("alpha", 1) == 0 for w in report["windows"] if w.get("w", 0) > 0),
              [w.get("alpha") for w in report["windows"]])
        check("window is off every display",
              all(w.get("visible_area", 0) == 0 for w in report["windows"]),
              [w.get("visible_area") for w in report["windows"]])
        check("app is a UIElement (no Dock tile, no Cmd-Tab entry)",
              evidence["shim_app_type"] in ("UIElement", "BackgroundOnly"),
              evidence["shim_app_type"])
        check("not frontmost", not report["frontmost"], report["frontmost"])
        stats = screenshot(game, "windowshim_hidden")
        evidence["screenshot"] = stats
        check("screenshot is 800x600", (stats["width"], stats["height"]) == (800, 600), stats)
        check("screenshot is a real frame (not blank)", stats["stdev"] > 3.0, stats)
        shutil.copy2(stats["path"], os.path.join(ARTIFACTS, "windowshim-hidden.jpg"))
        # Invisibility must survive a map change (the window is recreated or
        # re-shown on some transitions).
        game.load_map("sp_a1_intro4")
        report_after = game.verify_hidden()
        evidence["shim_windows_after_changelevel"] = report_after
        check("still hidden after changelevel", report_after["ok"], report_after["visible"])
        if not args.keep:
            game.quit()
            game = None
    finally:
        if game is not None and not args.keep:
            try:
                game.quit()
            except Exception:
                pass
        if not args.keep:
            for stale in os.listdir(runner.RUNS_DIR):
                if "-windowshim" in stale:
                    shutil.rmtree(os.path.join(runner.RUNS_DIR, stale), ignore_errors=True)

    path = os.path.join(ARTIFACTS, "windowshim-evidence.json")
    with open(path, "w") as handle:
        json.dump(evidence, handle, indent=2)
    print(f"\nevidence: {os.path.relpath(path, REPO)}")
    if failures:
        print("FAILED: " + ", ".join(failures))
        return 1
    print("PASS: the test game's window is invisible to the WindowServer and still renders")
    return 0


if __name__ == "__main__":
    sys.exit(main())

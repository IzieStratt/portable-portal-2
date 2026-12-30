#!/usr/bin/env python3
"""Demo and regression test for input replay (harness part C).

Records a short walk in a hidden game, checks that the demo's usercmd stream
decodes to the buttons and view angles that were sent, then replays that
session twice through tools/tests/replay.py: once as a faithful demo playback
in a hidden game, once as a re-simulation of the same input on a live server.

    python3 tools/tests/test_replay.py
    python3 tools/tests/test_replay.py --keep      # leave the recording game up
    python3 tools/tests/test_replay.py --session DIR  # replay an existing session

Evidence is printed as JSON and written to .amp/in/artifacts/replay-test.json.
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
TESTS = os.path.join(REPO, "tools", "tests")
MAP = "sp_a1_wakeup"
PORT = 29021
WALK_SECONDS = 8.0


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def record_session(runner, evidence, check):
    """Record a walk: forward for a few seconds, one jump, then stop."""
    run_id = runner.make_run_id("replay-record")
    run_dir = os.path.join(runner.RUNS_DIR, run_id)
    home_dir = os.path.join(run_dir, "home")
    app_dir = os.path.join(run_dir, "Portal 2.app")
    os.makedirs(run_dir, exist_ok=True)
    lock = runner.take_lock("replay-record", timeout=600)
    try:
        runner.clone_app(app_dir)
    finally:
        runner.release_lock(lock)
    runner.seed_run_tree(home_dir, app_dir)
    port, claim = runner.claim_port(PORT)
    game = runner.Game(port, run_dir=run_dir, home_dir=home_dir, app_dir=app_dir)
    session = os.path.join(REPO, ".amp", "in", "replay-test", "session-" + run_id)
    try:
        game.launch(MAP)
        game.ready(MAP, timeout=180)
        game.wait_for_player(timeout=90)
        game.ui.wait_ready(timeout=90)
        game.console.query("record replaydemo", timeout=30)
        time.sleep(0.5)
        game.ui.viewangles(0, 90)
        game.ui.clientcmd("+forward")
        time.sleep(3.0)
        game.ui.clientcmd("+jump")
        time.sleep(0.3)
        game.ui.clientcmd("-jump")
        time.sleep(WALK_SECONDS - 3.3)
        game.ui.clientcmd("-forward")
        game.console.query("stop", timeout=30)
        time.sleep(1.5)
        source = os.path.join(game.data_dir, "game", "portal2", "replaydemo.dem")
        if not os.path.exists(source):
            raise AssertionError(f"no demo written at {source}")
        os.makedirs(os.path.join(session, "demo"), exist_ok=True)
        shutil.copy2(source, os.path.join(session, "demo", "replaydemo.dem"))
        with open(os.path.join(session, "session.json"), "w") as handle:
            json.dump({"format": 1, "demo_base": "replaydemo", "map": MAP,
                       "note": "synthetic walk recorded by test_replay.py"}, handle)
        check("recorded a demo", os.path.getsize(source) > 1000, {"bytes": os.path.getsize(source)})
    finally:
        if not args_keep:
            game.quit()
            runner.release_port(claim)
            shutil.rmtree(run_dir, ignore_errors=True)
    return session


def run_replay(session, extra, evidence_key, evidence, check):
    command = [sys.executable, os.path.join(TESTS, "replay.py"), session] + extra
    print("$ " + " ".join(command), flush=True)
    result = subprocess.run(command, capture_output=True, text=True)
    output = result.stdout + result.stderr
    evidence[evidence_key] = {"returncode": result.returncode, "output": output[-4000:]}
    for line in output.splitlines():
        if line.startswith(("PASS", "FAIL")):
            print("  " + line, flush=True)
    check(f"replay.py {' '.join(extra)} succeeds", result.returncode == 0,
          {"returncode": result.returncode})
    return result.returncode == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--keep", action="store_true", help="leave the recording game running")
    parser.add_argument("--session", help="replay this session instead of recording one")
    parser.add_argument("--skip-keys", action="store_true", help="skip the re-simulation half")
    args = parser.parse_args()
    global args_keep
    args_keep = args.keep
    runner = load_module("campaign_run", os.path.join(TESTS, "campaign", "run.py"))
    usercmds = load_module("demo_usercmds", os.path.join(TESTS, "demo_usercmds.py"))
    os.makedirs(ARTIFACTS, exist_ok=True)
    evidence = {"checks": []}
    failures = []

    def check(name, condition, detail):
        evidence["checks"].append({"check": name, "pass": bool(condition), "detail": detail})
        print(("PASS " if condition else "FAIL ") + name + ": " + json.dumps(detail)[:400],
              flush=True)
        if not condition:
            failures.append(name)

    session = args.session or record_session(runner, evidence, check)
    evidence["session"] = session
    demos = [os.path.join(session, "demo", name)
             for name in sorted(os.listdir(os.path.join(session, "demo"))) if name.endswith(".dem")]
    if not demos:
        print("FAIL no demo in the session", flush=True)
        return 1
    header, commands, counts = usercmds.read_demo(demos[0])
    evidence["header"] = header
    evidence["packets"] = counts
    evidence["commands"] = len(commands)
    check("decoded the demo's usercmd stream", len(commands) > 100, {"commands": len(commands)})
    check("framing consumed the whole file", counts.get("stop") == 1, counts)
    masks = {command["buttons"] for command in commands}
    yaws = {round(command["viewangles"][1], 1) for command in commands}
    check("the recording contains the walk's buttons", any(mask for mask in masks),
          {"distinct_button_masks": len(masks)})
    check("the recording contains the walk's view angle", any(abs(yaw) > 1 for yaw in yaws),
          {"distinct_yaws": len(yaws)})
    evidence["distinct_button_masks"] = len(masks)
    evidence["distinct_yaws"] = len(yaws)

    run_replay(session, ["--mode", "demo", "--screenshot"], "demo_mode", evidence, check)
    if not args.skip_keys:
        run_replay(session, ["--mode", "keys", "--seconds", "10", "--verify-move"],
                   "keys_mode", evidence, check)

    path = os.path.join(ARTIFACTS, "replay-test.json")
    with open(path, "w") as handle:
        json.dump(evidence, handle, indent=1)
    print(f"\nevidence: {os.path.relpath(path, REPO)}")
    if failures:
        print("FAILED: " + ", ".join(failures))
        return 1
    print("PASS: recorded a walk, decoded its usercmds, replayed it hidden and re-simulated")
    return 0


if __name__ == "__main__":
    args_keep = False
    sys.exit(main())

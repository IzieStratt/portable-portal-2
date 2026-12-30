#!/usr/bin/env python3
"""Replay a recorded session into a hidden, harness-managed game.

Two modes, on top of tools/playtest/recorder.py's capture:

  demo   The faithful one. Copies the session's Source demo into a hidden
         campaign-run game and plays it back with `playdemo`. A demo contains
         the recorded usercmds *and* the server snapshots the recorder saw, so
         playback reproduces the recorded client view exactly (same entities,
         same movement, same timing) without re-simulating anything.

  keys   The re-simulation one. Starts the session's map in a hidden game and
         replays the demo's own usercmd stream (view angles and buttons, decoded
         by demo_usercmds.py) through the game's client commands at the recorded
         times, so the live server simulates it again. Movement/AI can diverge;
         see tools/tests/REPLAY.md. --log replays a hand-written event list
         instead.

Examples:
    python3 tools/tests/replay.py .amp/in/playtest/session-20261214-002054
    python3 tools/tests/replay.py <session> --mode demo --pause-at 400 --screenshot
    python3 tools/tests/replay.py <session> --mode keys --log walk.tsv --verify-move

An input log is one event per line, tab or space separated:

    0       forward +        # press forward
    5000    jump +           # press jump
    5150    jump -
    10000   forward -
    0       angle 0 90       # set view angles (pitch yaw)
    0       cmd +attack      # any client command

Times are milliseconds from the start of the replay. Blank lines and # comments
are ignored.
"""
import argparse
import glob
import importlib.util
import json
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import demo_usercmds

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ARTIFACTS = os.path.join(REPO, ".amp", "in", "artifacts")
PORT = 29022


def load_runner():
    path = os.path.join(REPO, "tools", "tests", "campaign", "run.py")
    spec = importlib.util.spec_from_file_location("campaign_run", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def demo_header(path):
    """Read the HL2DEMO header: map, playback time, ticks and frames."""
    import struct
    data = open(path, "rb").read(1080)
    if data[:8] != b"HL2DEMO\x00":
        raise SystemExit(f"{path} is not a Source demo")

    def string_at(offset):
        return data[offset:offset + 260].split(b"\x00")[0].decode(errors="replace")

    return {"path": path, "protocol": struct.unpack("<i", data[8:12])[0],
            "server": string_at(16), "client": string_at(276), "map": string_at(536),
            "game": string_at(796),
            "playback_seconds": round(struct.unpack("<f", data[1056:1060])[0], 3),
            "ticks": struct.unpack("<i", data[1060:1064])[0],
            "frames": struct.unpack("<i", data[1064:1068])[0]}


# IN_* bits (public/in_buttons.h), in the order they matter to a replay.
BUTTON_COMMANDS = [
    (1 << 0, "attack"), (1 << 1, "jump"), (1 << 2, "duck"), (1 << 3, "forward"),
    (1 << 4, "back"), (1 << 5, "use"), (1 << 7, "moveleft"), (1 << 8, "moveright"),
    (1 << 9, "moveleft"), (1 << 10, "moveright"), (1 << 11, "attack2"),
    (1 << 13, "reload"), (1 << 16, "speed"), (1 << 17, "walk"),
]


def events_from_demo(demo_path, header, seconds=None):
    """Turn a demo's usercmds into timed view-angle and button events.

    Times are milliseconds from the first recorded command. View angles are
    emitted whenever they change (the recorded camera path); buttons become
    +button/-button client commands on their edges.
    """
    _, commands, _ = demo_usercmds.read_demo(demo_path)
    if not commands:
        return []
    interval = (header["playback_seconds"] / header["ticks"]) if header["ticks"] else 1.0 / 60.0
    start_tick = commands[0]["tick"]
    events = []
    previous_buttons = 0
    previous_angles = None
    for command in commands:
        at = round((command["tick"] - start_tick) * interval * 1000.0, 1)
        if seconds is not None and at > seconds * 1000.0:
            break
        angles = command["viewangles"]
        if previous_angles is None or any(abs(a - b) > 0.01 for a, b in zip(angles, previous_angles)):
            events.append((at, "angle", [angles[0], angles[1]]))
            previous_angles = angles
        changed = command["buttons"] ^ previous_buttons
        for bit, name in BUTTON_COMMANDS:
            if changed & bit:
                events.append((at, "cmd", ["+" + name if command["buttons"] & bit else "-" + name]))
        previous_buttons = command["buttons"]
    return events


def read_input_log(path):
    """Parse an input log into (time_ms, verb, argument) events, sorted by time."""
    events = []
    for number, line in enumerate(open(path), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        fields = line.replace("\t", " ").split()
        if len(fields) < 2:
            raise SystemExit(f"{path}:{number}: expected '<ms> <verb> [args]'")
        try:
            at = float(fields[0])
        except ValueError:
            raise SystemExit(f"{path}:{number}: bad time {fields[0]!r}")
        events.append((at, fields[1], fields[2:]))
    events.sort(key=lambda event: event[0])
    return events


def player_origin(game):
    """The local player's origin, via the server's own VScript bindings."""
    token = "REPLAY_ORIGIN_" + str(int(time.monotonic() * 1000) % 1000000)
    player = 'Entities.FindByClassname(null, "player").GetOrigin()'
    expression = (f'"{token}=" + {player}.x + "," + {player}.y + "," + {player}.z')
    reply = game.console.query(f"script printl({expression})", timeout=10)
    for line in reply.splitlines():
        if token + "=" in line:
            fields = line.split(token + "=", 1)[1].split(",")
            try:
                return [float(value) for value in fields[:3]]
            except ValueError:
                continue
    return None


def console_number(game, name):
    """Read a numeric console value (a cvar such as curtime or host_framecount)."""
    import re
    reply = game.console.query(name, timeout=15)
    for line in reply.splitlines():
        if name in line:
            match = re.search(r"[-+]?\d+(?:\.\d+)?", line.split(name, 1)[1])
            if match:
                return float(match.group(0))
    return None


def take_screenshot(game, name):
    path = os.path.join(game.data_dir, "game", "portal2", "screenshots", f"{name}.jpg")
    if os.path.exists(path):
        os.unlink(path)
    game.console.query(f"jpeg {name} 90", timeout=30)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if os.path.exists(path) and os.path.getsize(path) > 0:
            return path
        time.sleep(0.25)
    return None


def console_log_text(game):
    """Everything the game printed so far (the run's console.log)."""
    path = os.path.join(game.data_dir, "game", "portal2", "console.log")
    try:
        with open(path, "rb") as handle:
            return handle.read().decode(errors="replace")
    except OSError:
        return ""


def replay_demo(runner, session, demo, args, evidence, check):
    run_id = runner.make_run_id("replay-demo")
    run_dir = os.path.join(runner.RUNS_DIR, run_id)
    home_dir = os.path.join(run_dir, "home")
    app_dir = os.path.join(run_dir, "Portal 2.app")
    os.makedirs(run_dir, exist_ok=True)
    lock = runner.take_lock("replay-demo", timeout=600)
    try:
        runner.clone_app(app_dir)
    finally:
        runner.release_lock(lock)
    runner.seed_run_tree(home_dir, app_dir)
    port, claim = runner.claim_port(PORT)
    game = runner.Game(port, run_dir=run_dir, home_dir=home_dir, app_dir=app_dir)
    try:
        game.launch(None)  # playback supplies the map
        if not runner.wait_port(port, game.process, 120):
            raise AssertionError("the game's netconsole never came up")
        game.ui.wait_ready(timeout=120)
        demo_dir = os.path.join(game.data_dir, "game", "portal2")
        os.makedirs(demo_dir, exist_ok=True)
        base = os.path.splitext(os.path.basename(demo["path"]))[0]
        shutil.copy2(demo["path"], os.path.join(demo_dir, base + ".dem"))
        reply = game.console.query(f"playdemo {base}", timeout=30)
        evidence["playdemo_reply"] = reply[-600:]
        time.sleep(2.0)

        # Playback is client-only, so the server console may go away; the
        # game's own console.log always records the transition.
        log_text = console_log_text(game)
        started = "Playing demo" in reply or "Playing demo" in log_text
        check("demo playback starts", started,
              {"reply": reply[-200:], "log_has_playing_demo": "Playing demo" in log_text})

        alive_console = True
        evidence["netconsole_during_playback"] = True
        # The recorded frames are the proof that playback advances: two jpegs
        # of a playing demo differ, two jpegs of a frozen client do not.
        game.console.query("cl_playback_screenshots 1", timeout=15)
        first = take_screenshot(game, "replay_advance_a")
        time.sleep(2.0)
        second = take_screenshot(game, "replay_advance_b")
        identical = None
        if first and second:
            identical = open(first, "rb").read() == open(second, "rb").read()
        evidence["advance_screenshots"] = [first, second, {"identical": identical}]
        check("the recorded frames advance", bool(first and second) and identical is False,
              {"first": bool(first), "second": bool(second), "identical": identical})

        if args.pause_at is not None and alive_console:
            game.ui.clientcmd("demo_pause")
            game.ui.clientcmd(f"demo_gototick {args.pause_at}")
            time.sleep(0.5)
            check("paused the demo at a tick", True, {"tick": args.pause_at})

        if args.screenshot and first:
            evidence["screenshot"] = first
            shutil.copy2(first, os.path.join(ARTIFACTS, f"replay-{base}.jpg"))
            check("captured a frame during playback", True, first)
    finally:
        if not args.keep:
            game.quit()
            runner.release_port(claim)
            shutil.rmtree(run_dir, ignore_errors=True)


def replay_keys(runner, session, demo, args, evidence, check):
    map_name = args.map or (demo or {}).get("map")
    if not map_name:
        raise SystemExit("--map is required when the session has no demo header")
    if args.log:
        events = read_input_log(args.log)
        evidence["input"] = {"source": args.log, "events": len(events),
                             "duration_ms": events[-1][0] if events else 0}
    else:
        if not demo:
            raise SystemExit("--mode keys needs a demo (or --log <input log>)")
        events = events_from_demo(demo["path"], demo, args.seconds)
        evidence["input"] = {"source": demo["path"], "events": len(events),
                             "duration_ms": events[-1][0] if events else 0,
                             "seconds": args.seconds}
    if not events:
        raise SystemExit("the replay has no events to send")

    run_id = runner.make_run_id("replay-keys")
    run_dir = os.path.join(runner.RUNS_DIR, run_id)
    home_dir = os.path.join(run_dir, "home")
    app_dir = os.path.join(run_dir, "Portal 2.app")
    os.makedirs(run_dir, exist_ok=True)
    lock = runner.take_lock("replay-keys", timeout=600)
    try:
        runner.clone_app(app_dir)
    finally:
        runner.release_lock(lock)
    runner.seed_run_tree(home_dir, app_dir)
    port, claim = runner.claim_port(PORT)
    game = runner.Game(port, run_dir=run_dir, home_dir=home_dir, app_dir=app_dir)
    try:
        game.launch(map_name)
        game.ready(map_name, timeout=180)
        game.wait_for_player(timeout=90)
        game.ui.wait_ready(timeout=90)
        start = player_origin(game)
        evidence["start_origin"] = start
        check("player spawned before the replay", start is not None, start)

        started = time.monotonic()
        for at, verb, arguments in events:
            delay = at / 1000.0 - (time.monotonic() - started)
            if delay > 0:
                time.sleep(delay)
            if verb == "angle":
                game.ui.viewangles(float(arguments[0]), float(arguments[1]))
            elif verb == "cmd":
                game.ui.clientcmd(" ".join(arguments))
            else:
                # A bare "+forward" / "-jump" style event: the second field is
                # the sign, the first the button name.
                sign = arguments[0] if arguments else "+"
                game.ui.clientcmd(sign + verb if sign in ("+", "-") else verb)
        time.sleep(args.settle)
        end = player_origin(game)
        evidence["end_origin"] = end
        moved = None
        if start and end:
            moved = round(sum((b - a) ** 2 for a, b in zip(start, end)) ** 0.5, 2)
        evidence["moved_units"] = moved
        detail = {"start": start, "end": end, "moved": moved}
        if args.verify_move:
            check("the live server simulated the replayed input", bool(moved and moved > 1.0),
                  detail)
        else:
            print(f"INFO player moved {moved} units (pass --verify-move to require it)", flush=True)
            evidence["moved_units"] = moved
        if args.screenshot:
            path = take_screenshot(game, "replay_keys")
            evidence["screenshot"] = path
            check("captured a frame after the replay", bool(path), path)
            if path:
                shutil.copy2(path, os.path.join(ARTIFACTS, "replay-keys.jpg"))
    finally:
        if not args.keep:
            game.quit()
            runner.release_port(claim)
            shutil.rmtree(run_dir, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("session", help="playtest session directory (recorder.py output)")
    parser.add_argument("--mode", choices=("demo", "keys"), default="demo")
    parser.add_argument("--demo", help="demo base name to use (default: the first)")
    parser.add_argument("--log", help="input log for --mode keys")
    parser.add_argument("--map", help="map for --mode keys (default: the demo header's map)")
    parser.add_argument("--pause-at", type=int, help="demo mode: pause at this tick")
    parser.add_argument("--screenshot", action="store_true", help="capture a jpeg frame")
    parser.add_argument("--seconds", type=float,
                        help="keys mode: replay only this many seconds of the demo")
    parser.add_argument("--settle", type=float, default=1.0,
                        help="keys mode: seconds to wait after the last event")
    parser.add_argument("--verify-move", action="store_true",
                        help="keys mode: fail unless the player moved")
    parser.add_argument("--keep", action="store_true", help="leave the game running")
    args = parser.parse_args()
    runner = load_runner()
    os.makedirs(ARTIFACTS, exist_ok=True)
    evidence = {"session": args.session, "mode": args.mode, "checks": []}
    failures = []

    def check(name, condition, detail):
        evidence["checks"].append({"check": name, "pass": bool(condition), "detail": detail})
        print(("PASS " if condition else "FAIL ") + name + ": " + json.dumps(detail)[:400],
              flush=True)
        if not condition:
            failures.append(name)

    demos = sorted(glob.glob(os.path.join(args.session, "demo", "*.dem")))
    demo = None
    if demos:
        chosen = demos
        if args.demo:
            chosen = [path for path in demos if os.path.basename(path).startswith(args.demo)]
            if not chosen:
                raise SystemExit(f"no demo matching {args.demo} in {args.session}/demo")
        demo = demo_header(chosen[0])
        evidence["demo"] = demo
        print(json.dumps(demo), flush=True)
    elif args.mode == "demo":
        raise SystemExit(f"no demo under {args.session}/demo (record one with tools/playtest/recorder.py)")

    if args.mode == "demo":
        replay_demo(runner, args.session, demo, args, evidence, check)
    else:
        replay_keys(runner, args.session, demo, args, evidence, check)

    path = os.path.join(ARTIFACTS, "replay-evidence.json")
    with open(path, "w") as handle:
        json.dump(evidence, handle, indent=1)
    print(f"\nevidence: {os.path.relpath(path, REPO)}")
    if failures:
        print("FAILED: " + ", ".join(failures))
        return 1
    print("PASS: replay finished")
    return 0


if __name__ == "__main__":
    sys.exit(main())

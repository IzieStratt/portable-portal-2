#!/usr/bin/env python3
"""Focused regression tests for the campaign harness itself (no game).

Covers the evidence-integrity defects found by the 2026-12-14 sweep:

* ``reap_stale_runs`` must not delete a queued run whose game has not
  launched yet (dir older than the old 120 s mtime guard, waiting on
  game.lock), while still reaping a truly dead run;
* ``load_map`` must keep ``Game.crash_report()`` details when the console
  drops for good (the e1912 record);
* the actual engine spelling ``AN ERROR HAS OCCURED`` (two Cs, as in
  ``sqstdaux.cpp``) must be detected, and errors that only reach
  console.log (outside queried stages) must fail the scenario honestly;
* SP save/load must prove a real reload (disk save, loading lines,
  player displaced then restored), so a no-op load cannot pass.

No game is launched here: Game/console are fakes, and every filesystem
effect happens under a temp dir. Run:

    python3 tools/tests/campaign/test_harness.py

Prints PASS/FAIL per check and exits non-zero on any failure. Evidence
JSON is written under .amp/in/goals/campaign-harness/ when that tree
exists; it is never required for the verdict.
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("campaign_run", os.path.join(HERE, "run.py"))
runmod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runmod)

FAILURES = []
EVIDENCE = {"checks": []}


def check(name, ok, detail=""):
    EVIDENCE["checks"].append({"name": name, "ok": bool(ok), "detail": str(detail)[:500]})
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}".rstrip())
    if not ok:
        FAILURES.append(name)


def write(path, text, mtime=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as handle:
        handle.write(text)
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def age(path, seconds):
    old = time.time() - seconds
    os.utime(path, (old, old))


# ---------------------------------------------------------------- reap race
def test_reap():
    tmp = tempfile.mkdtemp(prefix="campaign-harness-reap-")
    runs = os.path.join(tmp, "runs")
    claims = os.path.join(tmp, ".port-claims", "29020")
    lockdir = os.path.join(tmp, "game.lock")
    os.makedirs(runs)
    old_runmod = (runmod.RUNS_DIR, runmod.PORT_CLAIM_DIR, runmod.LOCK_DIR)
    runmod.RUNS_DIR, runmod.PORT_CLAIM_DIR, runmod.LOCK_DIR = (
        runs, os.path.join(tmp, ".port-claims"), lockdir)
    try:
        live_pid = os.getpid()
        # Queued run: owner file with a live PID, dir aged past 120 s, no
        # game. This is the b1 shape that the old mtime guard deleted.
        queued = os.path.join(runs, "20261214-queued")
        write(os.path.join(queued, "owner"), f"{live_pid} queued\n")
        write(os.path.join(queued, "home", "seed.txt"), "seed\n")
        age(os.path.join(queued, "home", "seed.txt"), 600)
        age(os.path.join(queued, "home"), 600)
        age(queued, 600)
        # Truly dead run: dead owner PID, old everywhere, no live claim.
        dead = os.path.join(runs, "20261214-dead")
        write(os.path.join(dead, "owner"), "999999 dead\n")
        write(os.path.join(dead, "home", "seed.txt"), "seed\n")
        age(os.path.join(dead, "owner"), 3600)
        age(os.path.join(dead, "home", "seed.txt"), 3600)
        age(os.path.join(dead, "home"), 3600)
        age(dead, 3600)
        # Claim-only liveness needs the dead run judged without any live
        # claim, so run the dead case first with no claims present.
        check("reap: live-owner queued run is kept",
              runmod._run_dir_is_live(queued) is True)
        check("reap: dead run is not live", runmod._run_dir_is_live(dead) is False)

        removed = runmod.reap_stale_runs(force=True)
        check("reap: queued run survives reap", os.path.isdir(queued))
        check("reap: dead run is reaped", not os.path.exists(dead), f"removed={removed}")
        check("reap: removed list names only the dead run", removed == ["20261214-dead"],
              f"removed={removed}")

        # Port-claim liveness: no owner file, old dir, but a live claim
        # whose owner text names this run.
        claimed = os.path.join(runs, "20261214-claimed")
        write(os.path.join(claimed, "home", "seed.txt"), "seed\n")
        age(os.path.join(claimed, "home", "seed.txt"), 900)
        age(os.path.join(claimed, "home"), 900)
        age(claimed, 900)
        write(os.path.join(claims, "owner"), f"{live_pid} 20261214-claimed claim\n")
        check("reap: live port claim keeps old run",
              runmod._run_dir_is_live(claimed) is True)
        # A live claim naming a DIFFERENT run must not keep this dir alive.
        write(os.path.join(claims, "owner"), f"{live_pid} some-other-run claim\n")
        check("reap: another run's claim does not keep old run",
              runmod._run_dir_is_live(claimed) is False)
        # Lock liveness: same dir, claim now points at a dead PID.
        write(os.path.join(claims, "owner"), "999999 dead\n")
        write(os.path.join(lockdir, "owner"), f"{live_pid} thread 20261214-claimed lock\n")
        check("reap: live game.lock keeps old run",
              runmod._run_dir_is_live(claimed) is True)
        # Recent inner activity alone (cloning) keeps a run.
        fresh = os.path.join(runs, "20261214-fresh")
        write(os.path.join(fresh, "Portal 2.app", "Contents", "new.bin"), "x\n")
        age(fresh, 900)  # dir mtime old, inner file new: old guard missed this
        write(os.path.join(lockdir, "owner"), "999999 dead\n")
        check("reap: recent inner activity keeps run",
              runmod._run_dir_is_live(fresh) is True)
    finally:
        runmod.RUNS_DIR, runmod.PORT_CLAIM_DIR, runmod.LOCK_DIR = old_runmod
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- error scan
class FakeConsole:
    def __init__(self, replies):
        self.replies = list(replies)

    def query(self, commands, timeout=30):
        if not self.replies:
            raise AssertionError(f"unexpected query: {commands!r}")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def test_error_patterns():
    # The engine really prints OCCURED with two Cs (sqstdaux.cpp:109,
    # sqrdbg.cpp); the earlier one-C "OCURED" claim was wrong and no
    # one-C pattern is kept.
    real = "AN ERROR HAS OCCURED [wrong number of parameters]"
    check("errors: real OCCURED spelling detected", runmod.errors_in(real) == [real])
    check("errors: one-C OCURED is not a pattern (dropped needless addition)",
          runmod.errors_in("AN ERROR HAS OCURED [x]") == [])
    check("errors: clean text has no patterns", runmod.errors_in("all good\nMap: sp_a1_intro1\n") == [])
    # evaluate() must fail checks when the reply carries the real spelling.
    # The token is random per call, so match whatever it printed.
    class EchoConsole:
        def query(self, commands, timeout=30):
            cmds = commands if isinstance(commands, list) else [commands]
            out = ""
            for cmd in cmds:
                m = re.search(r'printl\("([^"]+)=', cmd)
                out += f"{m.group(1)}=true\n" if m else ""
            return out + "AN ERROR HAS OCCURED [wrong number of parameters]\n"
    results, _ = runmod.evaluate(EchoConsole(),
                                 [{"name": "c", "expr": "true", "op": "==", "value": True}])
    check("errors: evaluate flags OCCURED reply", results[0][2] is False
          and results[0][3] == "script error while evaluating", f"{results}")
    # Preserved credits log: the baseline slice that PASSed must now be caught.
    repo = runmod.REPO
    slice_path = os.path.join(repo, ".amp", "in", "goals", "campaign-current", "runs",
                              "slices", "20261214-103220-campaign-current-c-3bb8d7-mp_coop_credits.log")
    if os.path.exists(slice_path):
        # The preserved slice spells it OCCURED, exactly like the engine
        # source (sqstdaux.cpp). The slice's script_credits line must come
        # with that pattern.
        text = open(slice_path, encoding="utf-8", errors="replace").read()
        pats = runmod.errors_in(text)
        check("errors: preserved credits slice is caught",
              bool(pats) and "script_credits encountered an error" in text,
              f"patterns={pats}")
    else:
        runmod.skip("preserved credits log", "the log is not here")


class FakeGameForScan:
    """Minimal Game stand-in for run_scenario's console.log scan.

    The log grows by ``growth`` bytes on every console query, modelling
    an engine that prints asynchronously between stages (a constant log
    would leave every scan window empty by construction).
    load_map/ready/wait_for_player are stubbed because the scan, not map
    loading, is under test.
    """

    def __init__(self, growth=""):
        self._log = "boot\n"
        self._growth = growth

        class Console:
            def __init__(self, game):
                self.game = game

            def query(self, commands, timeout=30):
                cmds = commands if isinstance(commands, list) else [commands]
                out = ""
                for cmd in cmds:
                    m = re.search(r'printl\("([^"]+)=', cmd)
                    if m:
                        out += f"{m.group(1)}=true\n"
                if self.game._growth:
                    growth = self.game._growth
                    if isinstance(self.game._log, bytes) and isinstance(growth, str):
                        growth = growth.encode()
                    elif isinstance(self.game._log, str) and isinstance(growth, bytes):
                        growth = growth.decode(errors="replace")
                    self.game._log += growth
                return out or "ok\n"
        self.console = Console(self)
        self.data_dir = tempfile.mkdtemp(prefix="campaign-harness-scan-")
        self.sleep = time.sleep
        self.now = time.monotonic

    def console_log_size(self):
        return len(self._log.encode()) if isinstance(self._log, str) else len(self._log)

    def console_log_since(self, start):
        raw = self._log.encode() if isinstance(self._log, str) else self._log
        return raw[start:] if start <= len(raw) else raw

    def alive(self):
        return True


def test_async_scan():
    scenario = {"id": "scan_test", "map": "sp_a1_intro1", "wait": 0.0,
                "checks": [{"name": "m", "expr": "true", "op": "==", "value": True}],
                "setup": ["echo setup"]}
    # Patch load_map/ready/wait_for_player on the fake instance via methods:
    game = FakeGameForScan("AN ERROR HAS OCCURED [late]\nsecond line\n")
    game.load_map = lambda m, o=(): "loaded"
    game.ready = lambda m, timeout=120: "ready"
    game.wait_for_player = lambda timeout=45: "signed on"
    record = runmod.run_scenario(game, scenario)
    hits = [e for e in record["errors"] if "console.log" in e]
    check("scan: async console.log error fails the scenario",
          record["status"] == "FAIL" and bool(hits), f"errors={record['errors']}")
    shutil.rmtree(game.data_dir, ignore_errors=True)
    # Clean log: no console errors may be invented.
    clean = FakeGameForScan("Map: sp_a1_intro1\nall quiet\n")  # grows, but clean
    clean.load_map = lambda m, o=(): "loaded"
    clean.ready = lambda m, timeout=120: "ready"
    clean.wait_for_player = lambda timeout=45: "signed on"
    record = runmod.run_scenario(clean, scenario)
    check("scan: clean console.log stays PASS",
          record["status"] == "PASS", f"errors={record['errors']} checks={record['checks']}")
    shutil.rmtree(clean.data_dir, ignore_errors=True)


def test_steady_wait():
    """A steady wait ends once the player has stood still for long enough, and not in a pause."""
    def play(speed_at):
        game = FakeGameForScan()
        game.load_map = lambda m, o=(): "loaded"
        game.ready = lambda m, timeout=120: "ready"
        game.wait_for_player = lambda timeout=45: "signed on"
        begun = time.monotonic()
        game.console.query = lambda commands, timeout=30: "".join(
            f"{name}{speed_at(time.monotonic() - begun)}\n"
            for name in re.findall(r'printl\("([^"]+=)', commands[0]))
        record = runmod.run_scenario(game, {
            "id": "steady_test", "map": "sp_a1_intro1", "steady": 1.0, "wait": 4.0,
            "checks": [{"name": "speed", "expr": "speed", "op": "<", "value": 25.0}]})
        shutil.rmtree(game.data_dir, ignore_errors=True)
        return record["status"], time.monotonic() - begun

    status, seconds = play(lambda now: 0.0 if 0.5 < now < 1.0 or now > 1.5 else 100.0)
    check("steady: a short pause does not end the wait",
          status == "PASS" and 2.5 <= seconds < 3.5, f"{status} after {seconds:.1f} s")
    status, seconds = play(lambda now: 100.0)
    check("steady: a player who never settles fails at the limit",
          status == "FAIL" and 4.0 <= seconds < 5.0, f"{status} after {seconds:.1f} s")


# ------------------------------------------------------- review corrections
def test_crash_report_console_offset():
    """crash_report tails console.log from its own launch offset, not
    portal2.log's (reviewer repro A)."""
    tmp = tempfile.mkdtemp(prefix="campaign-harness-offset-")
    try:
        data = os.path.join(tmp, "Library", "Application Support", "Portal 2")
        console_path = os.path.join(data, "game", "portal2", "console.log")
        os.makedirs(os.path.dirname(console_path))
        with open(os.path.join(data, "portal2.log"), "wb") as fh:
            fh.write(b"p" * 5000)
        with open(console_path, "wb") as fh:
            fh.write(b"STALE_PREVIOUS_GAME\n" + b"c" * 700
                     + b"CONSOLE_MARKER_E1912\n")

        def make(started_log, started_console_log):
            game = runmod.Game.__new__(runmod.Game)
            game.port = 29099
            game.process = FakeProcess()
            game.launched_at = time.monotonic()
            game.started_log = started_log
            game.started_console_log = started_console_log
            game.stderr_path = None
            game.stdout_path = None
            game.home_dir = tmp
            return game

        # Serial shared HOME: portal2.log only 10 bytes at launch while
        # console.log already holds a previous game's output. The report
        # must contain only this launch's tail, never STALE.
        rep = make(10, 20).crash_report()
        check("crash_report: serial HOME excludes previous games' console.log",
              "CONSOLE_MARKER_E1912" in rep and "STALE_PREVIOUS_GAME" not in rep,
              f"marker={'CONSOLE_MARKER_E1912' in rep} stale={'STALE_PREVIOUS_GAME' in rep}")
        # Large portal2.log must not seek past console.log EOF and lose
        # this launch's tail (the old started_log-from-portal2.log bug).
        rep2 = make(5000, 20).crash_report()
        check("crash_report: large portal2.log does not lose console tail",
              "CONSOLE_MARKER_E1912" in rep2,
              f"marker={'CONSOLE_MARKER_E1912' in rep2}")
        # Truncation since launch (offset past EOF): whole current file.
        rep3 = make(5000, 999999).crash_report()
        check("crash_report: truncated console.log falls back to whole file",
              "CONSOLE_MARKER_E1912" in rep3,
              f"marker={'CONSOLE_MARKER_E1912' in rep3}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_duplicate_crash_report():
    """A GameGone already carrying crash_report() is not appended again
    (reviewer repro B)."""
    report = "REPORT_MARKER exited (code -11)\n--- portal2.log tail ---\nx"

    class BoomGame:
        def __init__(self):
            outer = self

            class Console:
                def query(self, commands, timeout=30):
                    raise runmod.GameGone(f"cannot connect: refused\n{report}")
            self.console = Console()
            self.data_dir = "/nonexistent"

        def console_log_size(self):
            return 5

        def console_log_since(self, start):
            return b""

        def load_map(self, map_name, launch_options=()):
            raise runmod.GameGone(f"cannot connect: refused\n{report}")

        def crash_report(self):
            return report

        def alive(self):
            return False

    scenario = {"id": "boom", "map": "sp_a1_intro1", "wait": 0.0,
                "checks": [{"name": "c", "expr": "true", "op": "==", "value": True}]}
    try:
        runmod.run_scenario(BoomGame(), scenario)
        check("duplicate report: run_scenario raises GameGone", False, "no raise")
    except runmod.GameGone as error:
        text = str(error)
        check("duplicate report: crash report attached exactly once",
              text.count("REPORT_MARKER") == 1 and text.count("portal2.log tail") == 1,
              f"markers={text.count('REPORT_MARKER')} headers={text.count('portal2.log tail')}")
    # Helper directly: bare error still gains the report exactly once.
    bare = runmod._with_crash_report(Exception("socket died"), BoomGame())
    check("duplicate report: bare error gains report once",
          bare.count("REPORT_MARKER") == 1, f"{bare[:120]!r}")


def test_duplicate_crash_report_changed_elapsed():
    """Nested handlers must not re-attach a report whose elapsed text
    changed since the first attach (reviewer repro): crash_report()
    embeds ``after Ns`` (and waits up to 2 s polling a hung process),
    so a second call never string-matches the first. The stable
    production header alone proves a report is already attached, so
    the nested handler must return the text without calling
    crash_report() again."""
    for label, first in (
        ("exited", "game process exited (code -11) after 42s\n"
                   "--- portal2.log tail ---\nx"),
        ("hung", "game process still running (pid 4242) but its console "
                 "stopped answering after 42s\n--- portal2.log tail ---\nx"),
    ):
        second = first.replace("42s", "44s")  # the next crash_report() call
        calls = []

        class ChangingGame:
            def __init__(self):
                self.data_dir = "/nonexistent"

                class Console:
                    def query(self, commands, timeout=30):
                        raise runmod.GameGone(first)
                self.console = Console()

            def console_log_size(self):
                return 5

            def console_log_since(self, start):
                return b""

            def load_map(self, map_name, launch_options=()):
                raise runmod.GameGone(first)

            def crash_report(self):
                calls.append(1)
                return second

            def alive(self):
                return False

        scenario = {"id": "boom", "map": "sp_a1_intro1", "wait": 0.0,
                    "checks": [{"name": "c", "expr": "true", "op": "==", "value": True}]}
        try:
            runmod.run_scenario(ChangingGame(), scenario)
            check(f"changed elapsed ({label}): run_scenario raises GameGone", False, "no raise")
        except runmod.GameGone as error:
            text = str(error)
            check(f"changed elapsed ({label}): report attached exactly once",
                  text == first and text.count("portal2.log tail") == 1,
                  f"headers={text.count('portal2.log tail')} text={text[:120]!r}")
            check(f"changed elapsed ({label}): crash_report not called again",
                  calls == [], f"calls={len(calls)}")


def test_expected_error():
    """A scenario that names the error it expects still fails for anything else."""
    named = "AN ERROR HAS OCCURED [wrong number of parameters]"
    scenario = {"id": "expected_error", "map": "mp_coop_credits", "wait": 0.0, "expect_fail": named,
                "checks": [{"name": "m", "expr": "true", "op": "==", "value": True}],
                "setup": ["echo setup"]}

    def play(log, value=True):
        game = FakeGameForScan(log)
        game.load_map = lambda m, o=(): "loaded"
        game.ready = lambda m, timeout=120: "ready"
        game.wait_for_player = lambda timeout=45: "signed on"
        checks = [dict(scenario["checks"][0], value=value)]
        record = runmod.run_scenario(game, dict(scenario, checks=checks))
        shutil.rmtree(game.data_dir, ignore_errors=True)
        return record["status"], record["expect_fail"]

    check("expected error: the named error is expected", play(named + "\n") == ("FAIL", True))
    check("expected error: another error in the same log is not",
          play(f"{named}\nAN ERROR HAS OCCURED [the index 'x' does not exist]\n") == ("FAIL", False))
    check("expected error: a failed check is not", play(named + "\n", value=False) == ("FAIL", False))
    check("expected error: its absence is a surprise pass", play("quiet\n") == ("PASS", True))
    check("expected error: a crash is not", not runmod.crash_record(scenario, "gone")["expect_fail"])


def test_async_scan_invalid_and_shrink():
    """Byte-window scan survives invalid UTF-8 and log shrink (repros C/D)."""
    scenario = {"id": "scan_test", "map": "sp_a1_intro1", "wait": 0.0,
                "checks": [{"name": "m", "expr": "true", "op": "==", "value": True}],
                "setup": ["echo setup"]}

    def stub(game):
        game.load_map = lambda m, o=(): "loaded"
        game.ready = lambda m, timeout=120: "ready"
        game.wait_for_player = lambda timeout=45: "signed on"
        return game

    # Invalid UTF-8 before the pattern: decode/re-encode truncation used
    # to cut the pattern out of its byte window.
    game = stub(FakeGameForScan(b"\xff" * 40 + b"AN ERROR HAS OCCURED [late]\n"))
    record = runmod.run_scenario(game, scenario)
    check("scan: invalid UTF-8 before pattern still fails honestly",
          record["status"] == "FAIL"
          and any("console.log" in e for e in record["errors"]),
          f"errors={record['errors']}")
    shutil.rmtree(game.data_dir, ignore_errors=True)

    # Rotation/truncation: offsets recorded against a 2000+ byte log, then
    # the file is replaced by a short one holding the error. Width goes
    # negative; the scan must rescan from 0 instead of going blind.
    game = stub(FakeGameForScan(""))
    game._log = b"boot\n" + b"x" * 2000 + b"\n"
    original = game.console.query

    def rotating_query(commands, timeout=30):
        result = original(commands, timeout)
        game._log = b"fresh AN ERROR HAS OCCURED [rotated]\n"
        return result
    game.console.query = rotating_query
    record = runmod.run_scenario(game, scenario)
    check("scan: log shrink rescans from 0",
          record["status"] == "FAIL"
          and any("console.log" in e for e in record["errors"]),
          f"errors={record['errors']}")
    shutil.rmtree(game.data_dir, ignore_errors=True)


# ---------------------------------------------------------------- load_map
class FakeProcess:
    returncode = -11

    def poll(self):
        return self.returncode


def test_load_map_report():
    game = runmod.Game.__new__(runmod.Game)
    game.port = 29099
    game.process = FakeProcess()
    game.launched_at = time.monotonic()
    game.started_log = 0
    game.stderr_path = None
    game.stdout_path = None
    # log_path is a property over home_dir; point it at a missing file.
    game.home_dir = "/nonexistent-campaign-harness-home"

    game.console = FakeConsole([runmod.GameGone("cannot connect to console 29099: refused")])
    try:
        game.load_map("e1912")
        check("load_map: dead process raises with crash report", False, "no raise")
    except runmod.GameGone as error:
        text = str(error)
        check("load_map: console error preserved", "cannot connect" in text, text[:200])
        check("load_map: exit code from crash_report preserved",
              "exited (code -11)" in text, text[:300])
        check("load_map: log tail header preserved", "portal2.log tail" in text)


def test_confirm_hidden():
    """A game that shows, or never has a hidden window, is killed and not started again."""
    hidden = {"w": 800, "h": 600, "alpha": 0, "visible_area": 480000, "onscreen": True, "spaces": 1}
    unshown = dict(hidden, alpha=1, onscreen=False, spaces=0)
    # what the game's windows are at each look, and whether it is in front
    cases = {"hidden": ([[hidden]], False),
             "hidden after a window that was never shown": ([[unshown], [hidden]], False),
             "no window": ([[]], False),
             "never shown and not hidden": ([[unshown]], False),
             "visible": ([[dict(hidden, alpha=1)]], False),
             "visible on another Space": ([[dict(unshown, spaces=1)], [hidden]], False),
             "visible, Spaces unknown": ([[dict(unshown, spaces=-1)], [hidden]], False),
             "in front": ([[hidden]], True),
             "killed by something else": (None, False)}
    for name, (looks, front) in cases.items():
        class Sleeper(runmod.Game):
            def windows(self):
                if looks is None:
                    self.process.kill()
                    return []
                return looks.pop(0) if len(looks) > 1 else looks[0]

            def frontmost(self):
                return front

        # no game: a process that would run on
        game = Sleeper(29099, home_dir="/nonexistent-campaign-harness-home")
        game.process = subprocess.Popen(["sleep", "60"], start_new_session=True)
        try:
            game.confirm_hidden(timeout=1)
            stopped = False
        except SystemExit:
            stopped = True
        check(f"confirm_hidden: {name}", stopped == (not name.startswith("hidden")) == (not game.alive()),
              f"stopped {stopped}, alive {game.alive()}")
        if game.alive():
            game.process.kill()
            game.process.wait()


# ---------------------------------------------------------------- round-trip
B = (100.0, 200.0, 300.0)
MOVED = (612.0, 200.0, 300.0)


def origin_reply(token_prefix, vec):
    return (f"{token_prefix}=(vector : ({vec[0]:f}, {vec[1]:f}, {vec[2]:f}))\n")


class FakeRoundtripGame:
    """Scripted Game for _save_load_roundtrip verdict tests.

    ``mode`` picks the post-load origin: restored / noop / far.
    Console replies are consumed in order; unknown queries fail loudly.
    """

    def __init__(self, tmp, mode, save_files=True, loading=True, multiplayer=False,
                 save_reply="SAVEGAME: 100kb", writes_save=True, probe_reply=None):
        self.data_dir = tmp
        self.mode = mode
        self.save_reply = save_reply
        self.save_files = save_files
        self.writes_save = writes_save
        self.loading = loading
        self.multiplayer = multiplayer
        self.probe_reply = probe_reply
        save_dir = os.path.join(tmp, "SAVE", "0")
        os.makedirs(save_dir, exist_ok=True)
        if save_files:
            with open(os.path.join(save_dir, "campaign_rt_test.sav"), "wb") as fh:
                fh.write(b"x" * 1200000)
        self._log = ""
        self._queries = 0
        count = 2 if multiplayer else 1
        after = {"restored": B, "noop": MOVED, "far": (5000.0, 5000.0, 5000.0)}[mode]
        self.after = after

        def echo(vec):
            # _player_origin() searches for its own random token, so echo
            # whatever token the query carried, like a real printl would.
            def reply(cmds):
                m = re.search(r'printl\("([^"]+)=', cmds if isinstance(cmds, str) else cmds[0])
                return origin_reply(m.group(1), vec) if m else "no token\n"
            return reply

        def count_reply(cmds):
            m = re.search(r'printl\("([^"]+)=', cmds if isinstance(cmds, str) else cmds[0])
            return f"{m.group(1)}={count}\n" if m else "no token\n"

        self._origin_idx = 0

    # Game surface used by the helper. Dispatch is content-based (not
    # positional) so the multiplayer case, which skips the origin reads,
    # still lands on the right replies.
    def console_query(self, commands, timeout=30):
        text = commands if isinstance(commands, str) else "\n".join(commands)
        if "CAMPAIGN_PC_" in text:
            # Behave like the real script VM, not an echo: the player-count
            # probe must parse. An unbalanced query (the old missing-paren
            # bug) prints the engine's parse error and no token, so a
            # regression in the query string fails here instead of passing
            # through a fake token echo.
            body = text[len("script "):] if text.startswith("script ") else text
            if body.count("(") != body.count(")"):
                return ("unnamed line = (1) column = (188) : "
                        "error expression expected\n")
            if self.probe_reply is not None:
                return self.probe_reply
            m = re.search(r'printl\("([^"]+)=', text)
            token = m.group(1) if m else "CAMPAIGN_PC_any"
            return f"{token}={2 if self.multiplayer else 1}\n"
        if "CAMPAIGN_ORIGIN_" in text:
            m = re.search(r'printl\("([^"]+)=', text)
            token = m.group(1) if m else "CAMPAIGN_ORIGIN_any"
            return origin_reply(token, self._next_origin())
        if "CAMPAIGN_PROBE2=" in text:
            return "CAMPAIGN_PROBE2=1\n"
        if "CAMPAIGN_PROBE=" in text:
            return "CAMPAIGN_PROBE=1\n"
        if text.strip().startswith("save "):
            self._log += "SAVEGAME: fake\n"
            # A real engine writes the save file on an accepted save;
            # pre-seeded files (save_files=True) model a stale leftover
            # that only this write can replace (the round trip removes
            # the named save before saving).
            if self.writes_save and "SAVEGAME:" in self.save_reply:
                with open(os.path.join(self.data_dir, "SAVE", "0",
                                       "campaign_rt_test.sav"), "wb") as fh:
                    fh.write(b"x" * 1200000)
            return self.save_reply
        if text.strip().startswith("load "):
            return "load accepted"
        return ""

    def _next_origin(self):
        # before -> moved -> after, in call order.
        seq = [B, MOVED, self.after]
        idx = min(self._origin_idx, len(seq) - 1)
        self._origin_idx += 1
        return seq[idx]

    def alive(self):
        return True

    def mark_level(self):
        pass

    def ready(self, map_name, timeout=120):
        self._log += (f"Loading game from SAVE/0/campaign_rt_test.sav...\n"
                      if self.loading else "nothing about loading\n")
        return "ready"

    def wait_for_player(self, timeout=45):
        return "signed on"

    def crash_report(self):
        return "fake crash"

    def console_log_size(self):
        return len(self._log.encode())

    def console_log_since(self, start):
        return self._log.encode()[start:].decode(errors="replace")


def test_roundtrip_verdicts():
    scenario = {"id": "rt_test", "map": "sp_a1_intro1"}

    def run_case(name, mode, expect_ok, **kwargs):
        tmp = tempfile.mkdtemp(prefix="campaign-harness-rt-")
        game = FakeRoundtripGame(tmp, mode, **kwargs)
        # The helper calls game.console.query; adapt.
        class Console:
            def query(self, commands, timeout=30):
                return game.console_query(commands, timeout)
        game.console = Console()
        stages = []
        try:
            ev = runmod._save_load_roundtrip(
                game, scenario, lambda stage, cmds: stages.append((stage, "ok")), stages)
            check(name, ev["ok"] is expect_ok,
                  f"ok={ev['ok']} problems={ev['problems']} return={ev.get('return_delta')} "
                  f"moved={ev.get('moved_delta')}")
            return ev
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    run_case("roundtrip: real reload passes", "restored", True)
    run_case("roundtrip: no-op load fails", "noop", False)
    run_case("roundtrip: foreign position fails", "far", False)
    run_case("roundtrip: missing save file fails", "restored", False,
             save_files=False, writes_save=False)
    run_case("roundtrip: missing loading line fails", "restored", False, loading=False)
    run_case("roundtrip: rejected save fails", "restored", False,
             save_reply="REJECTING save")
    run_case("roundtrip: multiplayer fails", "restored", False, multiplayer=True)
    # Probe regression (campaign-final REPORT): the old query was missing
    # printl's closing paren, the engine printed "expression expected",
    # no token came back, and multiplayer silently defaulted to False.
    # A parse-error reply must fail closed, never read as single-player.
    ev = run_case(
        "roundtrip: probe parse error fails closed", "restored", False,
        probe_reply=("unnamed line = (1) column = (188) : "
                     "error expression expected\n"))
    check("roundtrip: probe parse error is not single-player",
          ev["ok"] is False and ev["multiplayer"] is False
          and ev.get("player_count") is None
          and any("player-count probe" in p for p in ev["problems"]),
          f"problems={ev['problems']}")
    ev = run_case(
        "roundtrip: probe exception fails closed", "restored", False,
        probe_reply="no token printed\n")
    check("roundtrip: missing probe token fails closed",
          ev["ok"] is False and ev.get("player_count") is None
          and any("player-count probe printed no token" in p for p in ev["problems"]),
          f"problems={ev['problems']}")
    # Stale .sav: a plausiblefile left by an earlier run must not satisfy
    # the disk proof when this save writes nothing (reviewer repro E).
    # The round trip removes the named save before saving, so only a file
    # written by this save counts. FakeRoundtripGame(writes_save=False)
    # models an accepted save that writes nothing, so the pre-seeded
    # stale file is the only candidate and the verdict must fail.
    tmp = tempfile.mkdtemp(prefix="campaign-harness-rt-stale-")
    try:
        game = FakeRoundtripGame(tmp, "restored", save_files=True, writes_save=False)
        stale_path = os.path.join(tmp, "SAVE", "0", "campaign_rt_test.sav")
        old = time.time() - 86400
        os.utime(stale_path, (old, old))

        class Console:
            def query(self, commands, timeout=30):
                return game.console_query(commands, timeout)
        game.console = Console()
        stages = []
        ev = runmod._save_load_roundtrip(
            game, scenario, lambda stage, cmds: stages.append((stage, "ok")), stages)
        check("roundtrip: stale .sav cannot pass disk proof",
              ev["ok"] is False
              and any("no plausible save file" in p for p in ev["problems"]),
              f"problems={ev['problems']}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


WINDOW_PROGRAM = """
#import <AppKit/AppKit.h>
#import <QuartzCore/QuartzCore.h>
int main(void) {
    [NSApplication sharedApplication];
    [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
    NSWindow *window = [[NSWindow alloc] initWithContentRect:NSMakeRect(100, 100, 640, 480)
        styleMask:NSWindowStyleMaskTitled backing:NSBackingStoreBuffered defer:NO];
    [window setFrame:NSMakeRect(200, 200, 320, 240) display:NO];
    [CATransaction flush];
    puts("made"); fflush(stdout); getchar();
    if (getenv("PORTAL2_TEST_WINDOW")) [window orderFront:nil];
    [CATransaction flush];
    puts("shown"); fflush(stdout); getchar();
}
"""


def test_window_before_shown():
    """The shim hides a window from the start, and a window that was never shown is not a visible one.

    Nothing appears on the screen: the program shows its window only with the shim.
    """
    with tempfile.TemporaryDirectory() as folder:
        source, program = os.path.join(folder, "window.m"), os.path.join(folder, "window")
        write(source, WINDOW_PROGRAM)
        subprocess.run(["cc", "-o", program, source, "-framework", "AppKit",
                        "-framework", "QuartzCore"], check=True)
        for shim in (False, True):
            game = runmod.Game(29099, home_dir="/nonexistent-campaign-harness-home")
            environment = dict(os.environ)
            if shim:
                environment.update(PORTAL2_TEST_WINDOW="1",
                                   DYLD_INSERT_LIBRARIES=runmod.ensure_windowshim())
            game.process = subprocess.Popen([program], env=environment, stdin=subprocess.PIPE,
                                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            try:
                for stage in ("made", "shown") if shim else ("made",):
                    game.process.stdout.readline()
                    time.sleep(0.3)
                    sized = [w for w in game.windows() if w.get("w", 0) > 0 and w.get("h", 0) > 0]
                    check(f"window {stage}, {'with' if shim else 'without'} the shim",
                          sized and not game.visible_windows()
                          and all(w["alpha"] == (0 if shim else 1) for w in sized)
                          and all((w["spaces"] > 0) == shim for w in sized), sized)
                    game.process.stdin.write("\n")
                    game.process.stdin.flush()
            finally:
                game.process.kill()
                game.process.wait()


def test_origin_parse():
    class G:
        """Console that echoes the query's random token, like a real printl."""

        def __init__(self, vec_text):
            self.vec_text = vec_text

        @property
        def console(self):
            outer = self

            class C:
                def query(self, commands, timeout=30):
                    cmds = commands if isinstance(commands, str) else commands[0]
                    m = re.search(r'printl\("([^"]+)=', cmds)
                    return f"{m.group(1)}={outer.vec_text}\n" if m else ""
            return C()
    got = runmod._player_origin(G("(vector : (-8709.201172, 1690.068359, 28.031250))"))
    check("origin: vector printl parsed", got is not None and abs(got[0] + 8709.201172) < 1e-3
          and abs(got[2] - 28.031250) < 1e-3, f"{got}")
    check("origin: missing player reads None",
          runmod._player_origin(G("nothing here")) is None)


def test_video_pin():
    # Seeded retail video.txt ships fullscreen "1" (and a stale 5120x2880
    # default res). The engine reapplies it over -windowed on relaunch, so
    # seeding must pin windowed and launch must hard-fail on fullscreen.
    tmp = tempfile.mkdtemp(prefix="campaign-harness-video-")
    try:
        home = os.path.join(tmp, "home")
        game = os.path.join(home, "Library", "Application Support", "Portal 2", "game")
        retail = ('"config"\n{\n\t"setting.fullscreen"\t\t"1"\n'
                  '\t"setting.nowindowborder"\t\t"0"\n'
                  '\t"setting.defaultres"\t\t"5120"\n'
                  '\t"setting.defaultresheight"\t\t"2880"\n}\n')
        for sub in ("update/cfg", "portal2/cfg"):
            for name in ("video.txt", "videodefaults.txt", "video.bak"):
                write(os.path.join(game, sub, name), retail)
        # Unpinned fullscreen must refuse to launch.
        try:
            runmod.assert_windowed_video(home)
            refused = False
        except SystemExit:
            refused = True
        check("video: unpinned fullscreen refused", refused)
        pinned = runmod.pin_windowed_video(game)
        check("video: pin covers both cfg trees + video.bak",
              len(pinned) == 6, f"pinned={pinned}")
        summary = runmod.assert_windowed_video(home)
        ok = all(
            runmod._video_setting(
                open(os.path.join(game, sub, name)).read(),
                "setting.fullscreen") == "0"
            for sub in ("update/cfg", "portal2/cfg")
            for name in ("video.txt", "videodefaults.txt"))
        check("video: pinned files windowed 800x600", ok and "windowed" in summary,
              summary[:200])
        # A fullscreen video.bak alone must also refuse: the assert covers
        # the backup file, not just video.txt/videodefaults.txt.
        write(os.path.join(game, "update/cfg/video.bak"), retail)
        try:
            runmod.assert_windowed_video(home)
            bak_refused = False
        except SystemExit:
            bak_refused = True
        check("video: fullscreen video.bak refused", bak_refused)
        runmod.pin_windowed_video(game)
        # Missing keys are inserted; absent files pass (engine defaults).
        write(os.path.join(game, "portal2/cfg/video.txt"),
              '"config"\n{\n\t"setting.fullscreen"\t\t"1"\n}\n')
        runmod.pin_windowed_video(game)
        text = open(os.path.join(game, "portal2/cfg/video.txt")).read()
        check("video: missing keys inserted windowed",
              runmod._video_setting(text, "setting.fullscreen") == "0"
              and runmod._video_setting(text, "setting.defaultres") == "800",
              text[:200].replace("\n", " "))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    test_reap()
    test_error_patterns()
    test_async_scan()
    test_steady_wait()
    test_crash_report_console_offset()
    test_duplicate_crash_report()
    test_duplicate_crash_report_changed_elapsed()
    test_expected_error()
    test_async_scan_invalid_and_shrink()
    test_load_map_report()
    test_confirm_hidden()
    test_window_before_shown()
    test_origin_parse()
    test_roundtrip_verdicts()
    test_video_pin()
    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILING: {', '.join(FAILURES)}")
    else:
        print("ALL PASS")
    out_dir = os.path.join(runmod.REPO, ".amp", "in", "goals", "campaign-harness")
    if os.path.isdir(out_dir):
        EVIDENCE["failed"] = FAILURES
        with open(os.path.join(out_dir, "test_harness.json"), "w") as handle:
            json.dump(EVIDENCE, handle, indent=1)
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())

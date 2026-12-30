#!/usr/bin/env python3
"""Regression test for the post-disconnect split-screen load hang.

Sequence (the remote-session prerequisite is part of the test and must not
be removed):

  1. Launch a hidden host game on mp_coop_start (through the campaign
     harness's Game class: invisible window, isolated HOME).
  2. Launch a second hidden game and connect it to the host over UDP, so
     the host session has a remote second player (two active players).
  3. Disconnect the victim (the host by default, the client with --role
     client) from that remote session.
  4. Start split-screen co-op on the victim with `ss_map <map>`.
  5. The load must complete: the victim's script system reports the new
     map (Game.ready) within --patience seconds, and `status` then shows
     the new map with BOTH players active (the local player and the
     split-screen partner have each finished signon). Requiring both is
     what catches a half-wedged load where one side stays in
     spawning/connecting while the map itself loaded. The victim goes
     back to net_usesocketsforloopback 0 first, because Valve's
     split-screen code does not read sockets.

The old coop-ss experiments (lanhang.py) stalled exactly at step 4: the
host main thread sat in the loading progress bar's swap
(CEngineVGui::UpdateProgressBar -> V_RenderVGuiOnly -> SwapBuffers ->
Present) with a dead console, and the map took tens of seconds to over
three minutes to become ready, or never reached an active player.

    python3 tools/tests/test_coop_hang.py                # host disconnects
    python3 tools/tests/test_coop_hang.py --role client  # client disconnects
    python3 tools/tests/test_coop_hang.py --ss-map mp_coop_start
    python3 tools/tests/test_coop_hang.py --keep         # leave games running

Evidence (report.json, per-game console/stdout logs under the run dirs)
lands in .amp/in/goals/campaign-coop-hang/<runid>/. Exit 0 = PASS,
1 = hang/failure, 2 = setup refused (budget, foreign game, launch).
"""
import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EVIDENCE_ROOT = os.path.join(REPO, ".amp", "in", "goals", "campaign-coop-hang")
HOST_MAP = "mp_coop_start"
ACTIVE_RE = re.compile(r'^#\s+\d+\s+\d+\s+".*".*\bactive\b', re.MULTILINE)
PLAYER_RE = re.compile(r'^#\s+\d+\s+\d+\s+".*"', re.MULTILINE)


def load_runner():
    path = os.path.join(REPO, "tools", "tests", "campaign", "run.py")
    spec = importlib.util.spec_from_file_location("campaign_run", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def log(message):
    print(message, flush=True)


def free_memory_pct():
    out = subprocess.run(["memory_pressure"], capture_output=True, text=True).stdout
    match = re.search(r"System-wide memory free percentage:\s*(\d+)%", out)
    return int(match.group(1)) if match else -1


def ps_line(pid):
    if not pid:
        return "?"
    out = subprocess.run(["ps", "-o", "%cpu=,stat=,rss=", "-p", str(pid)],
                         capture_output=True, text=True).stdout.strip()
    return out or "(gone)"


def status_text(game, timeout=10):
    return game.console.query("status", timeout=timeout)


def udp_port(status):
    match = re.search(r"udp/ip\s*:\s*[0-9.]+:(\d+)", status)
    return int(match.group(1)) if match else None


def wait_active(game, count, timeout, label):
    """Poll `status` until at least `count` players are active."""
    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        if not game.alive():
            raise AssertionError(f"{label}: game died waiting for {count} active players:\n{game.crash_report()}")
        try:
            last = status_text(game, timeout=8)
            if len(ACTIVE_RE.findall(last)) >= count:
                return last
        except Exception as error:  # console drops briefly during loads
            last = str(error)
        time.sleep(1)
    raise AssertionError(f"{label}: never saw {count} active players in {timeout:g}s:\n{last}")


def launch_game(runner, port, run_dir, home_dir, app_dir, map_name, label):
    last = None
    for attempt in range(1, 3):
        game = runner.Game(port, run_dir=run_dir, home_dir=home_dir, app_dir=app_dir)
        try:
            game.launch(map_name)
            return game
        except Exception as error:
            last = error
            log(f"  {label} launch attempt {attempt} failed: {str(error).splitlines()[0] if str(error) else error}")
            try:
                game.quit()
            except Exception:
                pass
            time.sleep(2)
    raise SystemExit(f"{label}: launch failed after retries: {last}")


def query_soft(game, commands, timeout=15, label=""):
    try:
        return game.console.query(commands, timeout=timeout)
    except Exception as error:
        log(f"  (soft query {label or commands!r} failed: {str(error).splitlines()[0] if str(error) else error})")
        return ""


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--role", choices=("host", "client"), default="host",
                        help="which peer disconnects from the remote session, then ss_maps (default host)")
    parser.add_argument("--ss-map", default="mp_coop_lobby_3",
                        help="split-screen map started after the disconnect (default mp_coop_lobby_3)")
    parser.add_argument("--patience", type=float, default=90.0,
                        help="seconds to wait for the ss_map load to complete (default 90)")
    parser.add_argument("--wait-after-disconnect", type=float, default=2.0,
                        help="pause between disconnect and ss_map (default 2)")
    parser.add_argument("--no-remote-control", action="store_true",
                        help="control only: skip the remote client and the disconnect; ss_map straight after the solo host load")
    parser.add_argument("--victim-cvar", action="append", default=[],
                        help="extra console cvar set on the victim before ss_map, as name=value (repeatable)")
    parser.add_argument("--keep", action="store_true", help="leave both games running")
    parser.add_argument("--cleanup-dirs", action="store_true",
                        help="delete the run directories afterwards (evidence report is kept)")
    parser.add_argument("--no-sample", action="store_true",
                        help="do not run `sample` on the victim if the load stalls")
    parser.add_argument("--thread-id", default="coop-hang")
    args = parser.parse_args()

    runner = load_runner()
    # the game quits when a search path reaches 259 characters, and this name is in it
    run_id = runner.make_run_id(args.role)
    evidence_dir = os.path.join(EVIDENCE_ROOT, run_id)
    runs_root = os.path.join(EVIDENCE_ROOT, "runs", run_id)
    os.makedirs(evidence_dir, exist_ok=True)
    report = {"run_id": run_id, "role": args.role, "ss_map": args.ss_map,
              "patience": args.patience, "steps": [], "started": time.ctime()}

    def step(name, detail=""):
        line = f"{time.strftime('%H:%M:%S')} {name}" + (f": {detail}" if detail else "")
        log(line)
        report["steps"].append(line)

    # --- budget / safety gates
    free = free_memory_pct()
    report["memory_free_pct"] = free
    games = runner.game_pids()
    step("preflight", f"free={free}% games={len(games)} pids={games}")
    if free >= 0 and free < 25:
        report["result"] = "SETUP-REFUSED"
        report["error"] = f"free memory {free}% < 25%"
        log(f"REFUSED: {report['error']}")
        write_report(evidence_dir, report)
        return 2
    if len(games) >= 4:
        report["result"] = "SETUP-REFUSED"
        report["error"] = f"{len(games)} games already running; this test needs 2 slots"
        log(f"REFUSED: {report['error']}")
        write_report(evidence_dir, report)
        return 2
    foreign = runner.foreign_games()
    if foreign:
        report["result"] = "SETUP-REFUSED"
        report["error"] = f"foreign (owner) game running: {foreign}"
        log(f"REFUSED: {report['error']}")
        write_report(evidence_dir, report)
        return 2

    host = client = None
    claims = []
    lock = None
    app_dir = os.path.join(runs_root, "app", "Portal 2.app")
    exit_code = 2
    try:
        host_port, claim = runner.claim_port(29020, run_id=run_id)
        claims.append(claim)
        client_port, claim = runner.claim_port(29021, run_id=run_id)
        claims.append(claim)
        report["console_ports"] = {"host": host_port, "client": client_port}
        step("ports", f"host={host_port} client={client_port}")

        lock = runner.take_lock(args.thread_id, run_id=run_id)
        try:
            runner.clone_app(app_dir)
        finally:
            runner.release_lock(lock)
            lock = None
        step("cloned app", app_dir)

        dirs = {}
        for label in ("host", "client"):
            run_dir = os.path.join(runs_root, label)
            home_dir = os.path.join(run_dir, "home")
            os.makedirs(run_dir, exist_ok=True)
            runner.seed_run_tree(home_dir, app_dir)
            dirs[label] = (run_dir, home_dir)
        report["run_dirs"] = {k: v[0] for k, v in dirs.items()}

        # --- host + remote client session (the prerequisite)
        host = launch_game(runner, host_port, dirs["host"][0], dirs["host"][1], app_dir, None, "host")
        if not runner.wait_port(host_port, host.process, timeout=120):
            raise AssertionError(f"host console {host_port} never came up:\n{host.crash_report()}")
        host.console.query("net_usesocketsforloopback 1", timeout=15)
        host.console.query("maxplayers 2", timeout=15)
        host.load_map(HOST_MAP)
        host_status = wait_active(host, 1, 60, "host solo")
        host_udp = udp_port(host_status)
        if not host_udp:
            raise AssertionError(f"host status has no udp/ip port:\n{host_status}")
        step("host solo active", f"udp={host_udp} pid={host.process.pid}")

        if args.no_remote_control:
            step("control: no remote session, no disconnect (victim is the solo host)")
            report["control"] = "no-remote"
        else:
            client = launch_game(runner, client_port, dirs["client"][0], dirs["client"][1], app_dir, None, "client")
            if not runner.wait_port(client_port, client.process, timeout=120):
                raise AssertionError(f"client console {client_port} never came up:\n{client.crash_report()}")
            client.console.query("net_usesocketsforloopback 1", timeout=15)
            client.console.query(f"connect 127.0.0.1:{host_udp}", timeout=30)
            # Join is proven on the host (two active players); a pure client's
            # script GetMapName() does not report the server map the way a
            # listen server's does, so client.ready() is not used here.
            both = wait_active(host, 2, 90, "host with remote client")
            report["status_with_remote_client"] = both.strip()[-1200:]
            models = query_soft(host, 'script printl("MODELS=" + Entities.FindByClassname(null,"player").GetModelName() + "," + Entities.FindByClassname(Entities.FindByClassname(null,"player"),"player").GetModelName())', timeout=20, label="models")
            report["models_query"] = models.strip()[-400:]
            step("remote session up (2 active)", f"host pid={host.process.pid} client pid={client.process.pid}")
            step("host status with client", "\n" + both.strip())

        # --- disconnect the victim, then ss_map on it
        victim = host if args.role == "host" else client
        if victim is None:
            raise AssertionError(f"victim {args.role} was never launched (control run?)")
        victim_label = args.role
        report["victim_pid"] = victim.process.pid
        report["mat_vsync_before_ss_map"] = query_soft(victim, "mat_vsync", timeout=10, label="mat_vsync").strip()[-300:]
        if not args.no_remote_control:
            report["session_before_disconnect"] = query_soft(victim, "mm_debugprint", timeout=10, label="mm_debugprint").strip()[-500:]
            step(f"{victim_label} disconnect")
            query_soft(victim, "disconnect", timeout=15, label="disconnect")
            time.sleep(args.wait_after_disconnect)
            report["session_after_disconnect"] = query_soft(victim, "mm_debugprint", timeout=10, label="mm_debugprint").strip()[-500:]

        victim.console.query("net_usesocketsforloopback 0", timeout=15)
        for pair in args.victim_cvar:
            name, _, value = pair.partition("=")
            query_soft(victim, f"{name} {value}", timeout=15, label=f"victim-cvar {pair}")
            step(f"victim cvar {pair}")
        report["victim_cvars"] = list(args.victim_cvar)
        step(f"{victim_label} ss_map {args.ss_map}", f"ps={ps_line(victim.process.pid)}")
        t_ss = time.monotonic()
        ss_reply = query_soft(victim, f"ss_map {args.ss_map}", timeout=20, label="ss_map")
        report["ss_map_reply_tail"] = ss_reply.strip()[-600:]
        step(f"ss_map console reply after {time.monotonic() - t_ss:.1f}s", f"ps={ps_line(victim.process.pid)}")

        # Observable loading-completed: the victim's script system reports
        # the new map. A hang leaves this polling until patience expires.
        ready_error = ""
        try:
            victim.ready(args.ss_map, timeout=args.patience)
            load_seconds = time.monotonic() - t_ss
            step(f"map ready {load_seconds:.1f}s after ss_map", f"ps={ps_line(victim.process.pid)}")
        except Exception as error:
            load_seconds = time.monotonic() - t_ss
            ready_error = str(error)
            step(f"map NOT ready after {load_seconds:.1f}s", f"ps={ps_line(victim.process.pid)}")
            if not args.no_sample and victim.alive():
                sample_path = os.path.join(evidence_dir, "sample-victim.txt")
                try:
                    with open(sample_path, "wb") as handle:
                        subprocess.run(["sample", str(victim.process.pid), "5", "-file", sample_path],
                                       stdout=handle, stderr=subprocess.STDOUT, timeout=60)
                    step("sampled victim", sample_path)
                except Exception as sample_error:
                    step("sample failed", str(sample_error))
            report["result"] = "FAIL-HANG"
            report["load_seconds"] = round(load_seconds, 1)
            report["ready_error"] = ready_error[-1500:]
            report["victim_ps"] = ps_line(victim.process.pid)
            report["status_at_failure"] = query_soft(victim, "status", timeout=8, label="status-at-failure").strip()[-1200:]
            exit_code = 1
            raise _Done()

        report["load_seconds"] = round(load_seconds, 1)
        # Two-player control after the load: status on the new map with
        # both players active (a half-wedged load passes the map check
        # but leaves the split-screen partner connecting).
        final_status = ""
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and victim.alive():
            try:
                final_status = status_text(victim, timeout=8)
                players = PLAYER_RE.findall(final_status)
                active = ACTIVE_RE.findall(final_status)
                if len(players) >= 2 and len(active) >= 2 and f"map     : {args.ss_map}" in final_status:
                    break
            except Exception as error:
                final_status = str(error)
            time.sleep(2)
        report["status_after_ss_map"] = final_status.strip()[-1500:]
        players = PLAYER_RE.findall(final_status)
        active = ACTIVE_RE.findall(final_status)
        step("status after ss_map", "\n" + final_status.strip())
        if victim.alive() and f"map     : {args.ss_map}" in final_status and len(players) >= 2 and len(active) >= 2:
            report["result"] = "PASS"
            step("PASS", f"load completed in {load_seconds:.1f}s with {len(players)} players ({len(active)} active)")
            exit_code = 0
        else:
            report["result"] = "FAIL-PLAYERS"
            report["ready_error"] = f"players={len(players)} active={len(active)} alive={victim.alive()}"
            report["victim_ps"] = ps_line(victim.process.pid)
            if not args.no_sample and victim.alive():
                sample_path = os.path.join(evidence_dir, "sample-victim-players.txt")
                try:
                    with open(sample_path, "wb") as handle:
                        subprocess.run(["sample", str(victim.process.pid), "5", "-file", sample_path],
                                       stdout=handle, stderr=subprocess.STDOUT, timeout=60)
                    step("sampled victim (players stuck)", sample_path)
                except Exception as sample_error:
                    step("sample failed", str(sample_error))
            step("FAIL", report["ready_error"])
            exit_code = 1
    except _Done:
        pass
    except Exception as error:
        report["result"] = report.get("result") or "FAIL-SETUP"
        report["error"] = f"{type(error).__name__}: {error}"[-2000:]
        step("ERROR", report["error"].splitlines()[0] if report["error"] else "")
        exit_code = 1 if report["result"] == "FAIL-SETUP" else exit_code
    finally:
        for game, label in ((client, "client"), (host, "host")):
            if game is not None:
                report[f"{label}_pid"] = game.process.pid if game.process else None
                report[f"{label}_ps_end"] = ps_line(game.process.pid if game.process else None)
                if not args.keep:
                    try:
                        game.quit()
                    except Exception as error:
                        log(f"  WARNING: quitting {label} failed: {error}")
        if lock:
            runner.release_lock(lock)
        for claim in claims:
            runner.release_port(claim)
        write_report(evidence_dir, report)
        log(f"evidence: {evidence_dir} (result={report.get('result')})")
        if args.cleanup_dirs and not args.keep:
            for target in (os.path.join(runs_root, "app"),):
                shutil.rmtree(target, ignore_errors=True)
    return exit_code


class _Done(Exception):
    pass


def write_report(evidence_dir, report):
    os.makedirs(evidence_dir, exist_ok=True)
    with open(os.path.join(evidence_dir, "report.json"), "w") as handle:
        json.dump(report, handle, indent=2)


if __name__ == "__main__":
    sys.exit(main())

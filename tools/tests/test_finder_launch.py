#!/usr/bin/env python3
"""Finder-style (LaunchServices) launch validation for the shipped .app.

The campaign harness (campaign/run.py) execs portal2_osx directly. A real
user instead double-clicks the app, so LaunchServices starts the bash
launcher: dyld scrubs DYLD_* across bash, the launcher is parented to
launchd (pid 1), its working directory is /, and it inherits the launchd
session environment unless `open --env` overrides it. This test proves
that path end to end, hidden (window shim via a clone-local trampoline,
exactly as the direct-launcher validation did):

  1. APFS-clone the self-contained app under game.lock, transplant a tiny
     trampoline into the clone's portal2_osx slot (real binary kept
     byte-identical as portal2_osx.real; trampoline shuts the game out of
     Homebrew, Steam, CrossOver and the unpacked game files, re-injects
     DYLD_INSERT_LIBRARIES and execve()s it with argv[0] preserved).
  2. Launch through LaunchServices itself:
         open -g -j -n --env HOME=<isolated> --env ... "<clone>.app" --args ...
     Verify with ps -E, BEFORE trusting the run, that the isolated HOME
     and shim env reached the game and PORTAL2_STEAM_DIR stayed unset
     (bundled-assets design). If HOME is wrong the run aborts: a
     real-HOME launch writes the owner's settings.
  3. Drive the hidden session (netconsole + uishim): map ready, player
     spawned, pause menu, engine JPEGs, a save and a load. Quit via console.
  4. Relaunch the same way and quit via console (clean). Only with
     --crash-leg (explicit opt-in): kill our own game with SIGABRT and
     verify crashcapture. SIGABRT makes ReportCrash write an .ips and
     pop a "quit unexpectedly" dialog on the owner's screen (measured
     2026-12-15: repeated runs flood the screen), so the
     crash leg must never run by default. Always verify the bounded
     no-report path (bogus pid, short wait: one log line, exit 0).
  5. codesign --verify --deep --strict on the shipped app before/after
     (the clone's seal is intentionally broken by the transplant).

Video state is pinned per run (session_gameplay): a known windowed
800x600 cfg/video.txt + cfg/videodefaults.txt are written into the
isolated HOME before launch. Retail/leak precedence is registry
(video.txt) first, then command line (-windowed/-w/-h) wins
(engine/matsys_interface.cpp InitMaterialSystemConfig), so the launch
args always decide the live mode. Note the pin is inert by design of
the engine: because videodefaults.txt then mismatches the derived
defaults, VerifyDefaultVideoConfig (videocfg.cpp RecommendedVideoConfig
-> CreateDefaultVideoKeyValues, setting.fullscreen=1 at the desktop
size) renames video.txt and rewrites both files to fullscreen
desktop-size defaults BEFORE the registry read. The pin therefore only
guarantees a known starting file for diagnostics; it neither sets the
live mode nor masks a precedence regression -- if saved video state
ever stopped yielding to the command line, the hidden-window check
would catch it. No game code changes.

Usage:
    python3 tools/tests/test_finder_launch.py [--keep-clone] [--port N]
        [--map NAME] [--out DIR] [--no-build] [--crash-leg]

--crash-leg is required for the deliberate-SIGABRT crash leg; without
it the crash session still launches and quits cleanly and no signal
that produces a ReportCrash report/dialog is ever sent.
Evidence JSON lands in <out>/finder-evidence.json (default out:
.amp/in/finder-launch-validate). The big clone is deleted unless
--keep-clone. It guards against other games and checks the machine budget.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
LOCK_DIR = os.path.join(REPO, ".amp", "in", "milestone", "game.lock")
SHIPPED_APP = os.path.join(REPO, "dist", "Portal 2-mac-self-contained.app")
DONOR = os.environ.get("PORTAL2_DIR") or os.path.expanduser("~/portal2")
REAL_HOME = os.path.expanduser("~")

TRAMPOLINE_C = r"""
/* Clone-local test trampoline: lives at the clone's portal2_osx slot.
 * The byte-unchanged bash launcher execs it as its game child. dyld
 * scrubbed DYLD_INSERT_LIBRARIES across bash, so re-inject the harness
 * shims from PORTAL2_TEST_SHIMS, then execve portal2_osx.real with
 * argv[0] preserved so the executable-derived base dir is unchanged. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <libgen.h>
#include <mach-o/dyld.h>
extern char **environ;
extern int sandbox_init(const char *profile, unsigned long long flags, char **error);
int main(int argc, char **argv) {
    char self[4096];
    uint32_t size = sizeof(self);
    if (_NSGetExecutablePath(self, &size) != 0) {
        snprintf(self, sizeof(self), "%s", (argc > 0 && argv[0]) ? argv[0] : "");
    }
    char canon[4096];
    if (realpath(self, canon)) snprintf(self, sizeof(self), "%s", canon);
    char *d = dirname(self);
    char target[4096];
    snprintf(target, sizeof(target), "%s/portal2_osx.real", d);
    const char *shims = getenv("PORTAL2_TEST_SHIMS");
    if (shims && shims[0]) setenv("DYLD_INSERT_LIBRARIES", shims, 1);
    fprintf(stderr, "[tramp] exe=%s target=%s\n", self, target);
    fprintf(stderr, "[tramp] PORTAL2_STEAM_DIR=%s HOME=%s SHIMS=%s\n",
            getenv("PORTAL2_STEAM_DIR") ? getenv("PORTAL2_STEAM_DIR") : "(unset)",
            getenv("HOME") ? getenv("HOME") : "(unset)",
           	shims ? shims : "(none)");
    char *error = NULL;
    if (sandbox_init(getenv("PORTAL2_TEST_SANDBOX"), 0, &error) != 0) {
        fprintf(stderr, "[tramp] no sandbox: %s\n", error);
        return 99;
    }
    if (access(getenv("PORTAL2_TEST_BLOCKED"), R_OK) == 0) {
        fprintf(stderr, "[tramp] the outside files are not blocked\n");
        return 98;
    }
    execve(target, argv, environ);
    perror("[tramp] execve portal2_osx.real failed");
    return 126;
}
"""


def load_module(name, path):
    if REPO not in sys.path:
        sys.path.insert(0, REPO)  # build_macos.py imports build_provenance
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run(argv, timeout=120, **kw):
    return subprocess.run(argv, capture_output=True, text=True,
                          timeout=timeout, **kw)


class Harness:
    def __init__(self, args):
        self.args = args
        self.out = os.path.abspath(args.out)
        self.clone_app = os.path.join(self.out, "clone", "Portal 2.app")
        self.home = os.path.join(self.out, "home")
        self.data_dir = os.path.join(
            self.home, "Library", "Application Support", "Portal 2")
        self.run_dir = os.path.join(self.out, "run")
        self.map = args.map
        self.checks = []
        self.failures = []
        self.lock_held = False
        self.runner = load_module(
            "campaign_run", os.path.join(REPO, "tools/tests/campaign/run.py"))
        # Claim the netconsole port per the campaign convention: two
        # concurrent finder runs sharing one --port would fight over a
        # single console (session 3 lost a run to exactly this collision).
        # claim_port returns (port, claim_dir); keep both -- release_port
        # wants the claim directory, not the pair.
        self.port, self.port_claim = self.runner.claim_port(
            args.port, run_id="finder-launch")
        self.bm = load_module("bm", os.path.join(REPO, "build_macos.py"))

    def check(self, name, cond, detail=""):
        self.checks.append({"check": name, "pass": bool(cond),
                            "detail": str(detail)[:1500]})
        print(("PASS " if cond else "FAIL ") + name + ": "
              + str(detail)[:700], flush=True)
        if not cond:
            self.failures.append(name)

    # --- lock (clone/build only) -------------------------
    def acquire_lock(self, timeout=900):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                os.mkdir(LOCK_DIR)
            except FileExistsError:
                time.sleep(5)
                continue
            with open(os.path.join(LOCK_DIR, "owner"), "w") as f:
                f.write(f"finder-launch pid={os.getpid()} {time.ctime()}\n")
            self.lock_held = True
            return True
        return False

    def release_lock(self):
        if self.lock_held:
            shutil.rmtree(LOCK_DIR, ignore_errors=True)
            self.lock_held = False

    def release_port_claim(self):
        if getattr(self, "port_claim", None):
            self.runner.release_port(self.port_claim)
            self.port_claim = None

    # --- guards ------------------------------------------------------------
    def guard(self, label):
        pids = self.runner.game_pids()
        self.check(f"{label}: game slots <=5", len(pids) <= 5, pids)
        # runner.foreign_games() only trusts this worktree's .amp/in;
        # sibling campaign runs in the main checkout are test games too,
        # not the owner's. Foreign = HOME outside every portal-2 tree.
        foreign = []
        for pid in self.runner.game_pids():
            line = run(["ps", "-E", "-o", "command=", "-p", str(pid)]).stdout
            import re as _re
            m = _re.search(r"HOME=(\S+)", line)
            home = m.group(1) if m else ""
            test_roots = (os.path.join(REPO, ".amp", "in") + os.sep,
                          os.path.join(REPO, ".work") + os.sep)
            if not home or not home.startswith(test_roots):
                foreign.append((pid, home or "unknown"))
        self.check(f"{label}: no foreign (owner) game", not foreign, foreign)
        free = run(["memory_pressure"]).stdout
        pct = 100
        for line in free.splitlines():
            if "free percentage" in line:
                pct = int(line.rsplit(":", 1)[-1].strip().rstrip("%"))
        self.check(f"{label}: memory free >=25%", pct >= 25, f"{pct}%")
        load = float(run(["sysctl", "-n", "vm.loadavg"]).stdout
                     .strip().strip("{}").split()[0])
        self.check(f"{label}: 1-min load <=15", load <= 15, load)
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=1):
                print(f"NOTE {label}: port {self.port} already listening "
                      "(other test game?); netconsole check after launch "
                      "is authoritative", flush=True)
        except OSError:
            pass

    # --- prepare ------------------------------------------------------------
    def prepare(self):
        assert self.acquire_lock(), "game.lock not acquired"
        try:
            os.makedirs(self.out, exist_ok=True)
            os.makedirs(self.run_dir, exist_ok=True)
            if not self.args.no_build:
                r = run([sys.executable, "build_macos.py", "app", "--self-contained", DONOR],
                        timeout=1200, cwd=REPO)
                self.check("build_macos.py app --self-contained",
                           r.returncode == 0,
                           (r.stdout + r.stderr)[-800:])
                if r.returncode != 0:
                    return False
            shipped_launcher = os.path.join(
                SHIPPED_APP, "Contents/MacOS/Portal 2")
            same = (open(shipped_launcher, "rb").read()
                    == self.bm.launcher(True).encode())
            self.check("shipped launcher is the self-contained one", same,
                       sha256(shipped_launcher))
            if not same:
                return False
            # trampoline
            os.makedirs(self.out, exist_ok=True)
            src = os.path.join(self.run_dir, "trampoline.c")
            with open(src, "w") as f:
                f.write(TRAMPOLINE_C)
            tramp = os.path.join(self.run_dir, "trampoline")
            cc = shutil.which("cc") or "clang"
            r = run([cc, "-O2", "-o", tramp, src], timeout=120)
            self.check("trampoline compiles", r.returncode == 0, r.stderr[-400:])
            if r.returncode != 0:
                return False
            # clone (APFS) + transplant + bundled assets
            parent = os.path.dirname(self.clone_app)
            os.makedirs(parent, exist_ok=True)
            shutil.rmtree(self.clone_app, ignore_errors=True)
            tmp = self.clone_app + ".tmp-" + str(os.getpid())
            r = run(["cp", "-c", "-R", SHIPPED_APP, tmp], timeout=600)
            if r.returncode != 0:
                shutil.rmtree(tmp, ignore_errors=True)
                r = run(["cp", "-R", SHIPPED_APP, tmp], timeout=1200)
            assert r.returncode == 0, r.stderr[-800:]
            os.rename(tmp, self.clone_app)
            game_dir = os.path.join(self.clone_app, "Contents/Resources/game")
            real = os.path.join(game_dir, "portal2_osx.real")
            os.rename(os.path.join(game_dir, "portal2_osx"), real)
            shutil.copy2(tramp, os.path.join(game_dir, "portal2_osx"))
            os.chmod(os.path.join(game_dir, "portal2_osx"), 0o755)
            want = sha256(os.path.join(
                SHIPPED_APP, "Contents/Resources/game/portal2_osx"))
            self.check("real binary byte-identical under rename",
                       sha256(real) == want, sha256(real))
            pak = os.path.join(game_dir, "assets/portal2/pak01_dir.vpk")
            self.check("bundled pak01 present + matches donor",
                       os.path.isfile(pak)
                       and sha256(pak) == sha256(os.path.join(
                           DONOR, "portal2/pak01_dir.vpk")), pak)
            self.check("clone crashcapture.py shipped",
                       os.path.isfile(os.path.join(game_dir, "crashcapture.py")),
                       game_dir)
            launcher_clone = os.path.join(
                self.clone_app, "Contents/MacOS/Portal 2")
            self.check("clone launcher byte-identical to shipped",
                       open(launcher_clone, "rb").read()
                       == open(shipped_launcher, "rb").read(), "")
            return True
        finally:
            self.release_lock()

    # --- process discovery ---------------------------------------------------
    def find_ours(self):
        """(game_pid, launcher_pid) for portal2_osx under our isolated HOME."""
        for pid in self.runner.game_pids():
            line = run(["ps", "-E", "-o", "command=", "-p", str(pid)]).stdout
            if f"HOME={self.home}" in line:
                ppid = run(["ps", "-o", "ppid=", "-p", str(pid)]).stdout.strip()
                return pid, (int(ppid) if ppid.isdigit() else None), line
        return None, None, ""

    def wait_ours(self, timeout=60):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            pid, ppid, line = self.find_ours()
            if pid:
                return pid, ppid, line
            time.sleep(0.5)
        return None, None, ""

    def open_launch(self, tag):
        os.makedirs(self.run_dir, exist_ok=True)
        lock_dir = os.path.join(self.run_dir, "lock")
        os.makedirs(lock_dir, exist_ok=True)
        ui_sock = f"/tmp/portal2-ui-finder-{os.getpid()}-{tag}.sock"
        try:
            os.unlink(ui_sock)
        except OSError:
            pass
        windowshim = self.runner.ensure_windowshim()
        lockshim = self.runner.ensure_lockshim()
        uishim = self.runner.ensure_uishim()
        shims = uishim + ":" + windowshim + ":" + lockshim
        blocked = " ".join(f'(subpath "{os.path.realpath(path)}")' for path in (
            "/opt/homebrew", DONOR, os.path.join(REAL_HOME, "Library/Application Support/Steam"),
            os.path.join(REAL_HOME, "Library/Application Support/CrossOver")))
        envs = [
            f"HOME={self.home}",
            f"PORTAL2_TEST_SHIMS={shims}",
            f"PORTAL2_TEST_SANDBOX=(version 1)(allow default)(deny file-read* {blocked})",
            f"PORTAL2_TEST_BLOCKED={DONOR}/files.sha256",
            "PORTAL2_TEST_WINDOW=1",
            "PORTAL2_TEST_NO_ALERTS=1",
            f"PORTAL2_TEST_LOCKDIR={lock_dir}",
            f"PORTAL2_TEST_UI_SOCK={ui_sock}",
            "SDL_MAC_BACKGROUND_APP=1",
            "SDL_WINDOW_ACTIVATE_WHEN_SHOWN=0",
            "SDL_WINDOW_ACTIVATE_WHEN_RAISED=0",
            "SDL_AUDIODRIVER=dummy",
        ]
        stdout_p = os.path.join(self.run_dir, f"open-{tag}-stdout.log")
        stderr_p = os.path.join(self.run_dir, f"open-{tag}-stderr.log")
        cmd = ["open", "-g", "-j", "-n",
               "--stdout", stdout_p, "--stderr", stderr_p]
        for e in envs:
            cmd += ["--env", e]
        cmd += [self.clone_app, "--args",
                "-windowed", "-noborder", "-negx", "6000", "-negy", "6000",
                "-w", "800", "-h", "600", "-nomouse", "-nomousegrab",
                "-nosound", "-nojoy", "-novid", "-condebug",
                "-netconport", str(self.port),
                "-netconpassword", self.runner.PASSWORD,
                "-ip", "127.0.0.1", "+sv_lan", "1", "+sv_cheats", "1",
                "+developer", "1", "+fps_max", "60", "+map", self.map]
        print("OPEN CMD:", " ".join(cmd), flush=True)
        r = run(cmd, timeout=60)
        self.check(f"{tag}: open accepted", r.returncode == 0,
                   (r.stdout + r.stderr)[-400:])
        return ui_sock, shims

    def make_game(self, ui_sock):
        game = self.runner.Game(self.port, run_dir=self.run_dir,
                                home_dir=self.home, app_dir=self.clone_app)
        game.ui_socket = ui_sock
        return game

    def verify_hidden(self, game, game_pid, launcher_pid, timeout=120):
        """Wait until macOS says the game is hidden, and kill the game if it is not."""
        class P:
            pass
        probe = P()
        probe.pid = game_pid
        saved = game.process
        try:
            game.process = probe
            deadline = time.monotonic() + timeout
            report = {"ok": False, "windows": []}
            while time.monotonic() < deadline:
                report = game.verify_hidden()
                sized = [w for w in report["windows"]
                         if w.get("w", 0) > 0 and w.get("h", 0) > 0]
                if report["ok"] and sized:
                    return True, report
                if not report["ok"]:
                    break
                time.sleep(0.25)
            # the launcher first, so that it does not report a crash
            for pid in (launcher_pid, game_pid):
                os.kill(pid, signal.SIGKILL)
            raise AssertionError(f"stopped the game, because it could not be confirmed hidden: {report}")
        finally:
            game.process = saved

    def jpeg(self, game, name):
        d = os.path.join(game.data_dir, "game/portal2/screenshots")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, name + ".jpg")
        if os.path.exists(path):
            os.unlink(path)
        game.console.query(f"jpeg {name} 90", timeout=60)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if os.path.exists(path) and os.path.getsize(path) > 0:
                time.sleep(0.3)
                return path
            time.sleep(0.25)
        raise AssertionError("jpeg not written " + path)

    def wait_launcher_exit(self, launcher_pid, timeout=180):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if launcher_pid is None:
                return True
            r = run(["kill", "-0", str(launcher_pid)], timeout=10)
            if r.returncode != 0:
                return True
            time.sleep(0.5)
        return False

    # --- sessions --------------------------------------------------------------
    # Deterministic video state for every run. The engine reads
    # update/cfg/video.txt (ReadMaterialSystemConfigFromRegistry) and
    # then lets the command line override it
    # (OverrideMaterialSystemConfigFromCommandLine; leak and port are
    # identical here, engine/matsys_interface.cpp:221/326/431). Pin a
    # known windowed 800x600 config so the run starts from a known
    # file. Verified expectation: because the pinned videodefaults.txt
    # mismatches the derived defaults, VerifyDefaultVideoConfig
    # (videocfg.cpp RecommendedVideoConfig -> CreateDefaultVideoKeyValues,
    # fullscreen=1 at the physical desktop size) rewrites BOTH files to
    # fullscreen desktop-size defaults before the registry read, leaving
    # a video.bak beside them. So this pin is a known-state marker for
    # diagnostics, not a mode setter: the -windowed -w 800 -h 600 launch
    # args decide the live session either way, and the hidden-window
    # check would catch any future regression where saved video state
    # stopped yielding to the command line.
    PINNED_VIDEO_TXT = (
        '"config"\n{\n'
        '\t"VendorID"\t\t"1"\n'
        '\t"DeviceID"\t\t"1"\n'
        '\t"setting.fullscreen"\t\t"0"\n'
        '\t"setting.nowindowborder"\t\t"1"\n'
        '\t"setting.aspectratiomode"\t\t"0"\n'
        '\t"setting.mat_vsync"\t\t"1"\n'
        '\t"setting.mat_monitorgamma"\t\t"2.200000"\n'
        '\t"setting.mat_queue_mode"\t\t"-1"\n'
        '\t"setting.cpu_level"\t\t"2"\n'
        '\t"setting.videoconfig_version"\t\t"1"\n'
        '\t"setting.gpu_mem_level"\t\t"2"\n'
        '\t"setting.mat_triplebuffered"\t\t"0"\n'
        '\t"setting.defaultres"\t\t"800"\n'
        '\t"setting.defaultresheight"\t\t"600"\n'
        '}\n'
    )

    def pin_video_config(self):
        cfg_dir = os.path.join(self.data_dir, "game/update/cfg")
        os.makedirs(cfg_dir, exist_ok=True)
        for name in ("video.txt", "videodefaults.txt"):
            with open(os.path.join(cfg_dir, name), "w") as f:
                f.write(self.PINNED_VIDEO_TXT)
        body = open(os.path.join(cfg_dir, "video.txt")).read()
        self.check("gameplay: pinned windowed video.txt in isolated HOME",
                   '"setting.fullscreen"\t\t"0"' in body
                   and '"setting.defaultres"\t\t"800"' in body
                   and '"setting.defaultresheight"\t\t"600"' in body,
                   os.path.join(cfg_dir, "video.txt"))

    def session_gameplay(self):
        shutil.rmtree(self.home, ignore_errors=True)
        os.makedirs(os.path.join(self.data_dir, "SAVE"), exist_ok=True)
        os.makedirs(os.path.join(self.data_dir, "game/portal2/cfg"),
                    exist_ok=True)
        self.pin_video_config()
        ui_sock, shims = self.open_launch("gameplay")
        game_pid, launcher_pid, envline = self.wait_ours(timeout=60)
        self.check("gameplay: game found under LaunchServices",
                   game_pid is not None, f"game={game_pid} launcher={launcher_pid}")
        if not game_pid:
            return
        # Env trust gate: never trust the run unless HOME is isolated.
        self.check("gameplay: ps -E HOME is isolated dir",
                   f"HOME={self.home}" in envline, envline[:300])
        self.check("gameplay: ps -E PORTAL2_STEAM_DIR absent",
                   "PORTAL2_STEAM_DIR=" not in envline, "present!" if
                   "PORTAL2_STEAM_DIR=" in envline else "absent")
        self.check("gameplay: ps -E shim env present",
                   "PORTAL2_TEST_WINDOW=1" in envline
                   and "PORTAL2_TEST_SHIMS=" in envline, "")
        self.check("gameplay: launcher parented to launchd (Finder path)",
                   run(["ps", "-o", "ppid=", "-p", str(launcher_pid)]
                       ).stdout.strip() == "1",
                   run(["ps", "-o", "pid,ppid,comm=", "-p",
                        str(launcher_pid)]).stdout.strip())
        game = self.make_game(ui_sock)
        hidden, report = self.verify_hidden(game, game_pid, launcher_pid)
        self.check("gameplay: window hidden (CGWindowList)", hidden, report)
        okport = self.runner.wait_port(self.port, None, 60)
        self.check("gameplay: netconsole port open", okport, self.port)
        game.ready(self.map, timeout=180)
        self.check("gameplay: map ready " + self.map, True, "")
        game.wait_for_player(timeout=90)
        self.check("gameplay: player spawned", True, "")
        game.ui.wait_ready(timeout=60)
        self.check("gameplay: ui shim ready", True, ui_sock)
        time.sleep(2.0)
        p = self.jpeg(game, "finder_map")
        shutil.copy2(p, os.path.join(self.out, "finder-map.jpg"))
        self.check("gameplay: map jpeg captured", os.path.getsize(p) > 0, p)
        game.ui.gameui("activate")
        time.sleep(1.5)
        p = self.jpeg(game, "finder_menu")
        shutil.copy2(p, os.path.join(self.out, "finder-menu.jpg"))
        self.check("gameplay: pause-menu jpeg captured",
                   os.path.getsize(p) > 0, p)
        try:
            game.ui.key("pressed", 27)
        except Exception as e:
            print("esc:", e, flush=True)
        time.sleep(1.0)
        links_p = os.path.join(self.data_dir, "runtime-links.txt")
        links = open(links_p).read() if os.path.exists(links_p) else ""
        bundled = os.path.join(self.clone_app,
                               "Contents/Resources/game/assets")
        self.check("gameplay: runtime-links Retail = bundled assets",
                   ("Retail content: " + bundled) in links, links[:300])
        self.check("gameplay: runtime-links no CrossOver donor",
                   "/CrossOver/" not in links, "")
        game.load_map("sp_a1_intro2")
        game.ready("sp_a1_intro2", timeout=180)
        game.wait_for_player(timeout=90)
        # levels allow no saves until the player has walked out of the elevator
        game.console.query("map_wants_save_disable 0", timeout=60)
        game.console.query("save finder", timeout=60)
        time.sleep(2.0)
        saves = [name for _, _, names in os.walk(os.path.join(self.data_dir, "SAVE")) for name in names]
        self.check("gameplay: save written", "finder.sav" in saves, saves)
        game.console.query("load finder", timeout=60)
        game.ready("sp_a1_intro2", timeout=180)
        game.wait_for_player(timeout=90)
        self.check("gameplay: save loaded", True, "")
        # Quit via console; launcher must exit on its own (status 0 path,
        # no crashcapture).
        game.console.query("quit", timeout=10)
        exited = self.wait_launcher_exit(launcher_pid, timeout=60)
        self.check("gameplay: launcher exited after console quit", exited,
                   launcher_pid)
        logp = os.path.join(self.data_dir, "portal2.log")
        log = open(logp, errors="replace").read() if os.path.exists(logp) else ""
        self.check("gameplay: no crashcapture line after clean quit",
                   "Portal 2 crashed (pid" not in log, "")
        game._ui = None

    def session_crash(self):
        before = set()
        crashes = os.path.join(self.data_dir, "crashes")
        if os.path.isdir(crashes):
            before = set(os.listdir(crashes))
        ui_sock, _ = self.open_launch("crash")
        game_pid, launcher_pid, envline = self.wait_ours(timeout=60)
        self.check("crash: game found under LaunchServices",
                   game_pid is not None, f"game={game_pid} launcher={launcher_pid}")
        if not game_pid:
            return
        self.check("crash: ps -E HOME is isolated dir",
                   f"HOME={self.home}" in envline, envline[:300])
        self.check("crash: ps -E PORTAL2_STEAM_DIR absent",
                   "PORTAL2_STEAM_DIR=" not in envline, "")
        game = self.make_game(ui_sock)
        hidden, report = self.verify_hidden(game, game_pid, launcher_pid)
        self.check("crash: window hidden (CGWindowList)", hidden, report)
        self.runner.wait_port(self.port, None, 60)
        game.ready(self.map, timeout=180)
        game.wait_for_player(timeout=90)
        self.check("crash: map+player ready before kill", True, "")
        logp = os.path.join(self.data_dir, "portal2.log")
        log_before = os.path.getsize(logp) if os.path.exists(logp) else 0
        if self.args.crash_leg:
            # Deliberate crash: SIGABRT -> ReportCrash .ips + user dialog.
            # Opt-in only; see module docstring. Never the default.
            print(f"KILL own game pid {game_pid} SIGABRT", flush=True)
            os.kill(game_pid, signal.SIGABRT)
            exited = self.wait_launcher_exit(launcher_pid, timeout=180)
            self.check("crash: launcher exited after game signal death",
                       exited, launcher_pid)
        else:
            # Default: clean console quit only. No crash signal is sent,
            # so no .ips and no "quit unexpectedly" dialog can appear.
            self.runner.skip("crash report from the Finder", "needs --crash-leg")
            game.console.query("quit", timeout=10)
            exited = self.wait_launcher_exit(launcher_pid, timeout=60)
            self.check("crash: launcher exited after clean console quit",
                       exited, launcher_pid)
            game._ui = None
            return
        time.sleep(2.0)
        new = sorted(set(os.listdir(crashes)) - before) \
            if os.path.isdir(crashes) else []
        ips = [n for n in new if n.endswith(".ips")]
        txts = [n for n in new if n.endswith(".txt")]
        self.check("crash: crashes/*.ips copied next to portal2.log",
                   bool(ips), new)
        self.check("crash: crashes/*.txt backtrace written", bool(txts), new)
        log = ""
        if os.path.exists(logp):
            with open(logp, "rb") as f:
                f.seek(log_before)
                log = f.read().decode(errors="replace")
        self.check("crash: portal2.log gained backtrace header",
                   "Portal 2 crashed (pid" in log
                   and "backtrace saved to" in log, log[:600])
        # portal2.log gets the faulting frames (no "Thread" header, by
        # design); the full "Thread 0 (faulting)" header is in crashes/*.txt.
        txt_all = ""
        for n in txts:
            txt_all += open(os.path.join(crashes, n)).read()
        self.check("crash: portal2.log has faulting frames",
                   "Faulting thread:" in log and "engine.dylib:" in log, "")
        self.check("crash: crashes/*.txt has Thread (faulting) header",
                   "Thread " in txt_all and "(faulting)" in txt_all, "")
        # Where did ReportCrash write? Record candidates + pid match.
        real_dir = os.path.join(REAL_HOME, "Library/Logs/DiagnosticReports")
        iso_dir = os.path.join(self.home, "Library/Logs/DiagnosticReports")
        self.check("crash: real-HOME DiagnosticReports exists (recorded)",
                   os.path.isdir(real_dir), real_dir)
        print(f"ReportCrash candidates: real={real_dir} isolated={iso_dir} "
              f"new={new}", flush=True)
        game._ui = None

    def no_report_check(self):
        bundle_game = os.path.join(self.clone_app,
                                   "Contents/Resources/game")
        tmpdata = os.path.join(self.run_dir, "noreport-data")
        shutil.rmtree(tmpdata, ignore_errors=True)
        os.makedirs(tmpdata)
        open(os.path.join(tmpdata, "portal2.log"), "w").close()
        r = run([sys.executable, os.path.join(bundle_game, "crashcapture.py"),
                 "--pid", "424242", "--since", str(time.time()),
                 "--bundle", bundle_game, "--data-dir", tmpdata,
                 "--wait", "2"], timeout=60)
        log = open(os.path.join(tmpdata, "portal2.log")).read()
        self.check("noreport: crashcapture exits 0", r.returncode == 0,
                   r.returncode)
        self.check("noreport: exactly one no-report line logged",
                   log.count("no DiagnosticReports report appeared") == 1
                   and len([l for l in log.splitlines() if l.strip()]) == 1,
                   log[:400])

    def codesign(self, label):
        r = run(["codesign", "--verify", "--deep", "--strict", SHIPPED_APP],
                timeout=300)
        self.check(f"codesign shipped {label}", r.returncode == 0,
                   (r.stdout + r.stderr)[-400:])
        return r.returncode == 0

    def cleanup_ours(self):
        pid, ppid, _ = self.find_ours()
        if pid:
            print(f"cleanup: killing OUR leftover game {pid} launcher {ppid}",
                  flush=True)
            for p in (pid, ppid):
                if p:
                    try:
                        os.kill(p, signal.SIGTERM)
                    except OSError:
                        pass
            time.sleep(2)

    def main(self):
        os.makedirs(self.out, exist_ok=True)
        names = ["shipped-codesign-before.log"]
        with open(os.path.join(self.out, names[0]), "w") as f:
            f.write(run(["codesign", "--verify", "--deep", "--strict",
                         SHIPPED_APP]).stderr)
        self.codesign("before")
        real_log = os.path.join(
            REAL_HOME, "Library/Application Support/Portal 2/portal2.log")
        real_before = (os.path.getmtime(real_log), os.path.getsize(real_log)) \
            if os.path.exists(real_log) else None
        self.guard("pre")
        ok = self.prepare()
        self.check("prepare ok", ok, "")
        if ok:
            try:
                self.session_gameplay()
            except Exception as e:
                self.check("gameplay session raised", False, repr(e))
                self.cleanup_ours()
            try:
                self.session_crash()
            except Exception as e:
                self.check("crash session raised", False, repr(e))
                self.cleanup_ours()
            try:
                self.no_report_check()
            except Exception as e:
                self.check("noreport raised", False, repr(e))
        self.cleanup_ours()
        self.release_port_claim()
        self.codesign("after")
        real_after = (os.path.getmtime(real_log), os.path.getsize(real_log)) \
            if os.path.exists(real_log) else None
        self.check("real HOME portal2.log untouched", real_before == real_after,
                   f"before={real_before} after={real_after}")
        clone_kept = bool(self.args.keep_clone)
        if not clone_kept:
            shutil.rmtree(os.path.join(self.out, "clone"), ignore_errors=True)
            self.check("clone deleted", not os.path.exists(self.clone_app), "")
        evidence = {"checks": self.checks, "failures": self.failures,
                    "port": self.port, "map": self.map,
                    "clone": self.clone_app, "clone_kept": clone_kept,
                    "home": self.home}
        with open(os.path.join(self.out, "finder-evidence.json"), "w") as f:
            json.dump(evidence, f, indent=1)
        print("FAILURES=", self.failures, flush=True)
        print("evidence ->", os.path.join(self.out, "finder-evidence.json"),
              flush=True)
        return 1 if self.failures else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=29027)
    ap.add_argument("--map", default="sp_a1_intro1")
    ap.add_argument("--out", default=os.path.join(
        REPO, ".amp/in/finder-launch-validate"))
    ap.add_argument("--keep-clone", action="store_true")
    ap.add_argument("--no-build", action="store_true",
                    help="skip build_macos.py app refresh in prepare")
    ap.add_argument("--crash-leg", action="store_true",
                    help="opt-in: deliberately SIGABRT the test game to "
                    "exercise crashcapture (writes a real .ips and pops "
                    "a quit-unexpectedly dialog; off by default)")
    args = ap.parse_args()
    return Harness(args).main()


if __name__ == "__main__":
    sys.exit(main())

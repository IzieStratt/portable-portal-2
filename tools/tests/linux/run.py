#!/usr/bin/env python3
"""Linux runtime harness for the Portal 2 port.

Runs the already-built Linux game inside a container with Mesa llvmpipe
under Xvfb and retail assets mounted read-only. One game at a time, driven
over the network console, quit through the console.

    python3 tools/tests/linux/run.py --check menu
    python3 tools/tests/linux/run.py --check map --map sp_a1_intro1
    python3 tools/tests/linux/run.py --check save --map sp_a1_intro1
    python3 tools/tests/linux/run.py --arch x86_64 --check menu

--arch (default arm64) selects the build tree: build_linux/game natively,
or build_linux_x86_64/game under qemu-x86_64-static. The container itself
stays native ARM64 either way (Xvfb/glxinfo native; only the game process
is emulated, against the amd64 libraries co-installed in the single
multiarch runtime image), so one runtime image serves both arches.

The run tree mirrors the macOS harness (tools/tests/campaign/run.py):
retail payload is symlinked read-only, cfg/scripts/SAVE and the update/
tree's writable files are real copies, so the game never writes retail.
Evidence (stdout/stderr/console.log/results) lands under
.amp/in/linux-runtime/runs/<runid>/ on the host.

Protocol: the shared game.lock is held only while seeding the run tree
(build/copy steps serialize; the Linux game then runs lock-free in
parallel, like campaign runs). Colima counts as 2 of the 6 game slots
while it runs, so those slots are counted separately from the lock: this
script refuses to launch over a foreign host portal2_osx, if more than
the 4 remaining slots are already in use, or if memory free < 25% /
1-min load > 15. Guards fail closed and are re-checked at launch.
"""
import argparse
import atexit
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
ARCHES = ("arm64", "x86_64")  # --arch choices; arm64 is the default
GAME_DIRS = {
    "arm64": os.path.join(REPO, "build_linux", "game"),
    "x86_64": os.path.join(REPO, "build_linux_x86_64", "game"),
}
# Back-compat alias for the default (native) tree.
GAME_DIR = GAME_DIRS["arm64"]
RETAIL = os.path.realpath(os.environ.get("PORTAL2_DIR") or os.path.expanduser("~/portal2"))
LOCK_DIR = os.path.join(REPO, ".amp", "in", "milestone", "game.lock")
IMAGE = "portal2-linux-runtime"
IMAGE_BUILD = ["docker", "build", "-t", IMAGE, "-f",
               os.path.join(os.path.dirname(os.path.abspath(__file__)), "Dockerfile.runtime"),
               REPO]
GAME_SLOTS = 6  # protocol machine budget across all workers
COLIMA_SLOTS = 2  # Colima (default profile) counts as 2 of the 6
MAX_HOST_GAMES = GAME_SLOTS - COLIMA_SLOTS
MIN_SCREENSHOT_BYTES = 4096  # a real 800x600 scene at quality 90 is far larger
# Retail intro maps hold a white fade for several game seconds after the
# player spawns (cryo hold + fade). Under llvmpipe the game clock runs far
# behind wall clock (a collector saw Time() 4.93 at wall T0+12s), so a fixed
# wall-clock sleep can still capture the fade. Gate final map/save
# screenshots on game Time() instead: at least this many game seconds must
# have elapsed since the player was first observed.
MAP_SETTLE_GAME_SECONDS = 12.0
MAP_SETTLE_TIMEOUT = 300  # wall seconds; llvmpipe game time runs slow
# x86_64 maps through QEMU: measured run map20261214-175434-mapretry
# advanced steadily (+11.57 game s in 300 wall s, 117 successful clock
# queries, no hang/OOM/script errors) but missed the required 12 game
# seconds by 0.43. Give emulation a 330 wall-second settle budget;
# native ARM64 stays at 300 and the required game seconds are unchanged.
MAP_SETTLE_TIMEOUT_X86_64 = 330
# The main menu is really up only when GameUI's root panel (the one
# IsGameUIVisible() checks), the MainMenu frame, and all five menu buttons
# are visible. A loading screen already shows "GameUI Panel" with an empty
# CBaseModPanel, so that name alone proves nothing.
MENU_REQUIRED = ("GameUI Panel", "MainMenu", "BtnPlaySolo", "BtnCoOp",
                 "BtnOptions", "BtnExtras", "BtnQuit")
PASSWORD = "linux-runtime-7741"
PORT = 29040  # container-internal; published on 127.0.0.1

def log(msg):
    print(msg, flush=True)


def _run_text(args, timeout=15):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""


def _test_roots():
    """Canonical .amp/in roots whose test games may run beside ours.

    This worktree's own tree plus the main checkout's: parallel runs in
    the main checkout hold their HOMEs there, and refusing
    them would block every Linux run while campaign work is live. The
    main checkout is the parent of the git common dir (a linked
    worktree's common dir is the main checkout's .git; in the main
    checkout it is the relative ".git", absolutized against REPO). Any
    lookup failure fails closed to this worktree only, never wider.
    """
    roots = [os.path.realpath(os.path.join(REPO, ".amp", "in"))]
    common = _run_text(["git", "-C", REPO, "rev-parse", "--git-common-dir"]).strip()
    if common:
        if not os.path.isabs(common):
            common = os.path.normpath(os.path.join(REPO, common))
        main_test = os.path.realpath(
            os.path.join(os.path.dirname(common), ".amp", "in"))
        if main_test not in roots:
            roots.append(main_test)
    return roots


def _is_test_home(home):
    """True only for a HOME strictly inside a known test root.

    Canonicalize HOME first so symlink/``..`` escapes cannot smuggle the
    owner's real HOME (or anything else) under a test root by spelling;
    require a strict descendant so each root itself and near-prefix
    siblings (``.../.amp/in-evil``) never classify as tests. Missing or
    empty HOME is foreign.
    """
    if not home:
        return False
    canon = os.path.realpath(home)
    return any(canon.startswith(root + os.sep) for root in _test_roots())


def foreign_games():
    """Host portal2_osx processes that are not permissioned test games.

    Mirrors campaign/run.py: a test game lives under .amp/in (its HOME in
    ps -E points there, in this worktree or the main checkout); any other
    portal2_osx (the owner's real HOME, or no readable HOME) means someone
    may be playing. Returns (foreign, total) pid lists; other workers'
    test games count toward the slot budget but never block beyond it.
    """
    pids = [p for p in _run_text(["pgrep", "-x", "portal2_osx"]).split() if p.strip()]
    foreign = []
    for pid in pids:
        home = ""
        m = re.search(r"HOME=(\S+)", _run_text(["ps", "-E", "-o", "command=", "-p", pid]))
        if m:
            home = m.group(1)
        if not _is_test_home(home):
            foreign.append(pid)
    return foreign, pids


def host_guards():
    """Return a refusal reason, or None to proceed. Fails closed: any
    guard that cannot be read refuses the launch."""
    try:
        load1 = float(_run_text(["sysctl", "-n", "vm.loadavg"]).strip().strip("{}").split()[0])
    except Exception:
        return "1-min load unreadable (sysctl vm.loadavg); refusing to launch"
    if load1 > 15:
        return f"1-min load {load1} > 15"
    m = re.search(r"System-wide memory free percentage:\s*(\d+)%",
                  _run_text(["memory_pressure"]))
    if not m:
        return "memory free unreadable (memory_pressure); refusing to launch"
    free = int(m.group(1))
    if free < 25:
        return f"memory free {free}% < 25%"
    foreign, total = foreign_games()
    if foreign:
        return (f"host portal2_osx running that this harness did not start "
                f"(pids {foreign}); refusing to launch over it")
    if len(total) >= MAX_HOST_GAMES:
        return (f"{len(total)} host test games already running; with Colima's "
                f"{COLIMA_SLOTS} of {GAME_SLOTS} slots accounted, {MAX_HOST_GAMES} "
                f"is the remaining budget; refusing to launch")
    return None


def port_listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def check_ports_free():
    """Refuse if our published host port is already in use (another run's
    container or any other listener). Never steal it."""
    if port_listening(PORT):
        return f"127.0.0.1:{PORT} already listens; refusing to start over another run"
    return None


def image_ready():
    """True when the runtime image exists locally."""
    return subprocess.run(["docker", "image", "inspect", IMAGE],
                          capture_output=True).returncode == 0


def parse_args(argv=None):
    """The public CLI parser (main() and the harness tests share one)."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", choices=["menu", "map", "save"], required=True)
    ap.add_argument("--arch", choices=ARCHES, default="arm64",
                    help="build tree to run (default: arm64, native)")
    ap.add_argument("--map", default="sp_a1_intro1")
    ap.add_argument("--runid", default=None)
    return ap.parse_args(argv)


def game_dir_for(arch):
    """Build tree for --arch: build_linux/game (arm64) or
    build_linux_x86_64/game (x86_64). Unknown arch fails loudly."""
    if arch not in GAME_DIRS:
        raise ValueError(f"unknown arch {arch!r}; expected one of {ARCHES}")
    return GAME_DIRS[arch]


def game_exec_for(arch, check, map_name):
    """Container shell tail that execs the game for --arch.

    arm64 is the native line, byte-identical to before --arch existed.
    x86_64 keeps Xvfb/glxinfo native and emulates only the game. The
    single multiarch rootfs is its own sysroot, so no QEMU_LD_PREFIX is
    needed (it takes one prefix, not a colon list; the interpreter and
    amd64 libraries resolve at their container paths under qemu's
    fallback). Guest LD_LIBRARY_PATH pins the amd64 dirs ahead of the
    native ld cache. The prefix follows `exec`, so it must start with
    the qemu executable itself, never an assignment.

    The x86_64 guest also gets CPU_MHZ=1000. QEMU x86 user mode on an
    ARM64 host ticks in host nanoseconds (measured 5160076 ticks over
    5164 us), so the guest runs at 1000 ticks per microsecond. Native
    calibration then fails its period < 10000000 check and falls back
    to /proc/cpuinfo "cpu MHz", which the ARM64 container lacks; the
    existing CPU_MHZ override supplies the correct emulated rate
    instead. Native ARM64 is unchanged.
    """
    if arch not in GAME_DIRS:
        raise ValueError(f"unknown arch {arch!r}; expected one of {ARCHES}")
    prefix = ""
    if arch == "x86_64":
        prefix = ("qemu-x86_64-static -E "
                  "LD_LIBRARY_PATH=/usr/lib/x86_64-linux-gnu:/lib/x86_64-linux-gnu "
                  "-E CPU_MHZ=1000 ")
    extra = []
    if check in ("map", "save"):
        extra = ["+map", map_name]
    return (
        f"cd /run/game && exec {prefix}./portal2_linux -game portal2 -novid -windowed "
        "-w 800 -h 600 -nomouse -nomousegrab -nosound -nojoy -condebug "
        f"-netconport {PORT} -netconpassword {PASSWORD} -ip 127.0.0.1 "
        "+sv_lan 1 +sv_cheats 1 +developer 1 +fps_max 60 " + " ".join(extra)
    )


def take_lock(thread_id, timeout=300):
    """Take the shared game.lock (protocol absolute path); caller releases.

    Campaign-style: wait/retry while held, reclaim only when the owner pid
    is verifiably dead and no game is running. Held only for seeding.
    """
    os.makedirs(os.path.dirname(LOCK_DIR), exist_ok=True)
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.mkdir(LOCK_DIR)
        except FileExistsError:
            owner_path = os.path.join(LOCK_DIR, "owner")
            held = _run_text(["cat", owner_path]).strip() if os.path.exists(owner_path) else "unknown"
            parts = held.split()
            stale = False
            if parts:
                try:
                    os.kill(int(parts[0]), 0)
                except ProcessLookupError:
                    stale = True
                except (ValueError, PermissionError):
                    stale = held.startswith(thread_id + " ") and not foreign_games()[1]
            elif held.startswith(thread_id + " ") and not foreign_games()[1]:
                stale = True
            if stale:
                log(f"removing stale game.lock: {held}")
                shutil.rmtree(LOCK_DIR, ignore_errors=True)
                continue
            if time.monotonic() > deadline:
                raise SystemExit(f"game.lock held by {held}; giving up after {timeout}s")
            log(f"game.lock held by {held}; waiting (seeding step only)")
            time.sleep(5)
            continue
        try:
            with open(os.path.join(LOCK_DIR, "owner"), "w") as handle:
                handle.write(f"{os.getpid()} {thread_id} {time.ctime()}\n")
        except BaseException:
            # Interrupted between mkdir and return: release our own dir so
            # the caller's cleanup (which only knows returned locks) cannot
            # leave a stale ownerless lock behind.
            shutil.rmtree(LOCK_DIR, ignore_errors=True)
            raise
        return LOCK_DIR


def release_lock(path=None):
    # Resolve LOCK_DIR at call time (a def-time default would bind the
    # original value and silently release the wrong path if overridden).
    if path is None:
        path = LOCK_DIR
    if not path:
        return
    # Only remove the lock we own (owner pid must be us).
    try:
        owner = open(os.path.join(path, "owner")).read().strip().split()
        if owner and int(owner[0]) != os.getpid():
            return
    except (OSError, ValueError):
        pass
    shutil.rmtree(path, ignore_errors=True)


def thread_id():
    return os.environ.get("AMP_THREAD_ID") or os.environ.get("THREAD_ID") or "linux-runtime-runner"


def link(src, dst):
    if os.path.lexists(dst):
        if os.path.islink(dst) and os.readlink(dst) == src:
            return
        if os.path.isdir(dst) and not os.path.islink(dst):
            shutil.rmtree(dst)
        else:
            os.unlink(dst)
    os.symlink(src, dst)


def copy_tree(src, dst):
    if not os.path.isdir(src):
        return
    os.makedirs(dst, exist_ok=True)
    for name in sorted(os.listdir(src)):
        s, d = os.path.join(src, name), os.path.join(dst, name)
        if os.path.isdir(s) and not os.path.islink(s):
            if not os.path.exists(d):
                shutil.copytree(s, d)
        elif not os.path.exists(d):
            shutil.copy2(s, d)


def seed_run(run_dir, game_dir=None):
    """Build <run_dir>/game mirroring the macOS run tree. Returns game dir.

    game_dir defaults to the arm64 build tree (GAME_DIR); main() passes
    the --arch tree so seeding clones that arch's binaries.
    """
    if game_dir is None:
        game_dir = GAME_DIR
    game = os.path.join(run_dir, "game")
    portal2 = os.path.join(game, "portal2")
    os.makedirs(os.path.join(portal2, "cfg"), exist_ok=True)
    os.makedirs(os.path.join(portal2, "SAVE"), exist_ok=True)
    os.makedirs(os.path.join(portal2, "screenshots"), exist_ok=True)
    # Binaries are REAL copies inside the run tree (not symlinks): the
    # engine derives its base dir from argv[0] (and /proc/self/exe resolves
    # symlinks the same way), so a symlink farm whose absolute targets name
    # host paths breaks inside the container where those paths do not
    # exist. cp -c on the host keeps this near-free (APFS clones); the
    # container sees plain files. Retail payload stays symlinked because
    # the /retail mount is read-only and only ever read.
    def clone_tree(src, dst):
        if os.path.lexists(dst):
            shutil.rmtree(dst) if os.path.isdir(dst) and not os.path.islink(dst) else os.unlink(dst)
        r = subprocess.run(["cp", "-cR", src, dst], capture_output=True, text=True)
        if r.returncode != 0:
            shutil.copytree(src, dst)
    clone_tree(game_dir + "/bin", os.path.join(game, "bin"))
    if os.path.exists(os.path.join(RETAIL, "bin", "dxsupport_mac.cfg")):
        link("/retail/bin/dxsupport_mac.cfg", os.path.join(game, "bin", "dxsupport_mac.cfg"))
    os.makedirs(portal2, exist_ok=True)
    clone_tree(game_dir + "/portal2/bin", os.path.join(portal2, "bin"))
    exe_src = game_dir + "/portal2_linux"
    exe_dst = os.path.join(game, "portal2_linux")
    if os.path.exists(exe_src):
        r = subprocess.run(["cp", "-c", exe_src, exe_dst], capture_output=True, text=True)
        if r.returncode != 0:
            shutil.copy2(exe_src, exe_dst)
        os.chmod(exe_dst, 0o755)
    with open(os.path.join(game, "steam_appid.txt"), "w") as fh:
        fh.write("620\n")
    # Read-only top-level trees. Existence is tested on the HOST retail
    # path; the symlink target uses the CONTAINER path (/retail/...),
    # because the game resolves them inside the container.
    for name in ("portal2_dlc1", "portal2_dlc2"):
        if os.path.exists(os.path.join(RETAIL, name)):
            link("/retail/" + name, os.path.join(game, name))
    clone_tree(game_dir + "/platform", os.path.join(game, "platform"))
    for name in os.listdir(os.path.join(RETAIL, "platform")):
        if name != "shaders":
            link("/retail/platform/" + name, os.path.join(game, "platform", name))
    # update/: writable cfg/scripts/save are copies (host read, host write);
    # payload linked to the container retail mount.
    src_up = os.path.join(RETAIL, "update")
    dst_up = os.path.join(game, "update")
    if os.path.isdir(src_up):
        os.makedirs(dst_up, exist_ok=True)
        for name in sorted(os.listdir(src_up)):
            src = os.path.join(src_up, name)
            dst = os.path.join(dst_up, name)
            if name in ("cfg", "scripts", "save"):
                os.makedirs(dst, exist_ok=True)
                for entry in sorted(os.listdir(src)):
                    se, de = os.path.join(src, entry), os.path.join(dst, entry)
                    if name == "scripts" and entry == "vscripts":
                        link("/retail/update/scripts/vscripts", de)
                        continue
                    if os.path.isdir(se) and not os.path.islink(se):
                        if not os.path.exists(de):
                            shutil.copytree(se, de)
                    elif not os.path.exists(de):
                        shutil.copy2(se, de)
                continue
            if name == "glshaders.cfg":
                continue
            link("/retail/update/" + name, dst)
    else:
        os.makedirs(os.path.join(dst_up, "cfg"), exist_ok=True)
    # portal2/scripts: real dir, entries linked (surfaceproperties_manifest.txt is fatal if missing).
    retail_p2 = os.path.join(RETAIL, "portal2")  # host path for copying
    scripts_dst = os.path.join(portal2, "scripts")
    retail_scripts = os.path.join(retail_p2, "scripts")
    if os.path.isdir(retail_scripts):
        os.makedirs(scripts_dst, exist_ok=True)
        for entry in sorted(os.listdir(retail_scripts)):
            if entry == "vscripts":
                continue
            link("/retail/portal2/scripts/" + entry, os.path.join(scripts_dst, entry))
        vdst = os.path.join(scripts_dst, "vscripts")
        os.makedirs(vdst, exist_ok=True)
        retail_v = os.path.join(retail_scripts, "vscripts")
        if os.path.isdir(retail_v):
            for entry in sorted(os.listdir(retail_v)):
                link("/retail/portal2/scripts/vscripts/" + entry, os.path.join(vdst, entry))
    skip = {"bin", "cfg", "SAVE", "save", "screenshots",
            "scripts", "stats.txt", "voice_ban.dt"}
    if os.path.isdir(retail_p2):
        for name in sorted(os.listdir(retail_p2)):
            if name in skip or name.endswith((".tmp", ".cache", ".log")):
                continue
            link("/retail/portal2/" + name, os.path.join(portal2, name))
    copy_tree(os.path.join(retail_p2, "cfg"), os.path.join(portal2, "cfg"))
    # Record links for audit.
    lines = []
    for root, dirs, files in os.walk(run_dir):
        for name in dirs + files:
            p = os.path.join(root, name)
            if os.path.islink(p):
                lines.append(f"{p} -> {os.readlink(p)}")
    with open(os.path.join(run_dir, "runtime-links.txt"), "w") as fh:
        fh.write("\n".join(lines) + "\n")
    return game


class ConsoleTimeout(TimeoutError):
    """One console query did not answer within its own timeout.

    Raised instead of AssertionError so callers polling under a
    longer overall deadline (the map settle) can retry a transient
    timeout while the game is alive instead of aborting on the
    first slow query. Unrelated query failures keep their types.
    """


class Console:
    def __init__(self, port):
        self.port = port

    def query(self, commands, timeout=60):
        if isinstance(commands, str):
            commands = [commands]
        marker = "LINUX_END_" + secrets.token_hex(8)
        payload = f"PASS {PASSWORD}\n" + "\n".join(commands) + f"\necho {marker}\n"
        conn = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        out = b""
        deadline = time.monotonic() + timeout
        try:
            conn.settimeout(timeout)
            conn.sendall(payload.encode())
            conn.settimeout(0.5)
            while marker.encode() not in out:
                if time.monotonic() > deadline:
                    raise ConsoleTimeout(f"console timeout {commands!r}: {out.decode(errors='replace')[-1500:]}")
                try:
                    chunk = conn.recv(65536)
                except socket.timeout:
                    continue
                if not chunk:
                    raise AssertionError("game closed console")
                out += chunk
        finally:
            conn.close()
        return out.decode(errors="replace")


def wait_port(port, container, proc=None, timeout=180):
    """Wait for the console port. Inspects may fail transiently right
    after `docker run` (container not visible yet), so only trust an
    inspect that reports a terminal state; fail fast if our own docker
    client process has already exited."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            return False
        st = subprocess.run(["docker", "inspect", "-f", "{{.State.Status}}", container],
                            capture_output=True, text=True)
        status = st.stdout.strip()
        if status in ("exited", "dead"):
            return False
        if status == "running" or st.returncode != 0:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    return True
            except OSError:
                pass
        time.sleep(0.5)
    return False


def wait_screenshot(path, timeout=30):
    """Wait for the engine jpeg file to appear with a nontrivial size.

    `jpeg` only sets a flag: the frame is written during the next swap,
    after the console has echoed, so poll the file (campaign idiom in
    test_windowshim.py) instead of trusting console text."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if os.path.getsize(path) >= MIN_SCREENSHOT_BYTES:
                return True
        except OSError:
            pass
        time.sleep(0.25)
    return False


def missing_menu_panels(dump):
    """Required main-menu panels absent from `vgui_dump_panels visible`.

    The engine prints one panel per line as dot-indent + exact name +
    " (Visible)"/" (Not Visible)" (engine/vgui_baseui_interface.cpp,
    DumpPanels_r). Match whole names against visible lines only, so a
    hidden BtnQuit or a different panel named BtnQuitX never counts.
    Returns the absent names in MENU_REQUIRED order (empty when ready).
    """
    visible = set()
    for line in dump.splitlines():
        line = line.strip()
        if line.endswith(" (Visible)"):
            visible.add(line[:-len(" (Visible)")].lstrip("."))
    return [name for name in MENU_REQUIRED if name not in visible]


def save_restore_ready(out, linked):
    """True when one post-load probe proves the restored state.

    Requires BOTH the restored parent relation and the asymmetric child
    position in the same probe output, so a stale pre-load entity that
    still happens to answer can never pass a linked load (or vice versa).
    """
    return (f"SAVE_LINKED={linked}" in out
            and "SAVE_CHILD_POSITION=true" in out)


def save_probe_script(x, y, z):
    """One Squirrel command (two console lines) probing the restored save.

    Right after `load`, FindByName can return entities whose script
    instances are not rebuilt yet; calling GetMoveParent()/GetOrigin() on
    them raises "the index '...' does not exist" (AN ERROR HAS OCCURED),
    which the warning gate below rightly treats as fatal. Gate every
    method call behind Squirrel's raw `in` existence test first: `in`
    uses SQVM::Get(..., raw=true), which returns false for a missing
    member without raising, and the ternary then never evaluates the
    method call. A missing/unready entity therefore prints false/false
    and the Python loop retries, emitting no script error at all. Once
    the methods exist the real relation and position are reported, and
    save_restore_ready() still requires both in a single probe.
    """
    child = 'Entities.FindByName(null,"linux_child")'
    parent = 'Entities.FindByName(null,"linux_parent")'
    linked = (f'({child} != null && {parent} != null '
              f'&& "GetMoveParent" in {child} '
              f'? {child}.GetMoveParent() == {parent} : false)')
    position = (f'({child} != null && "GetOrigin" in {child} '
                f'? ({child}.GetOrigin()-Vector({x},{y},{z})).Length() < 0.01 : false)')
    return (f'script printl("SAVE_LINKED="+{linked})\n'
            f'script printl("SAVE_CHILD_POSITION="+{position})')


def parse_game_times(out):
    """Game Time() seconds printed as `LINUX_TIME=<float>` lines."""
    return [float(m.group(1)) for m in
            re.finditer(r"LINUX_TIME=([0-9]+(?:\.[0-9]+)?)", out)]


def settle_game_clock(game_time, alive, *, timeout=MAP_SETTLE_TIMEOUT,
                      required=MAP_SETTLE_GAME_SECONDS, query_timeout=15,
                      monotonic=time.monotonic, sleep=time.sleep):
    """Poll `game_time` until `required` game seconds have elapsed.

    All wall waiting is bounded by one `timeout` deadline that starts
    before the first sample, so a transient per-query ConsoleTimeout
    (one slow llvmpipe query) is retried while the game is alive
    instead of aborting the settle; each query is capped at the
    remaining deadline budget, and time.sleep never overshoots it.
    Only ConsoleTimeout is retried: any other error from `game_time`
    propagates, and a None/unparseable sample never counts as
    progress. Success is only ever returned after at least
    `required` game seconds have elapsed between the first and last
    samples. Raises AssertionError on deadline expiry or game exit.
    `game_time` takes the per-query timeout; `alive` reports whether
    the game process is still running.
    """
    deadline = monotonic() + timeout
    start = None
    last = None
    last_error = ""
    while True:
        if not alive():
            raise AssertionError("game exited during map settle")
        remaining = deadline - monotonic()
        if remaining <= 0:
            if start is None:
                detail = f"no game Time() sample in {timeout}s wall: {last_error}"
            else:
                detail = (f"game time advanced only {last - start:.2f}s in "
                          f"{timeout}s wall")
            raise AssertionError(f"{detail}; not settled for screenshot")
        try:
            now = game_time(timeout=min(query_timeout, remaining))
        except ConsoleTimeout as e:
            last_error = str(e)
            now = None
        if now is not None:
            if start is None:
                start = now
            last = now
            if last - start >= required:
                return last - start
        # Sleep only the smaller of the remaining overall budget and
        # a short poll, so the loop re-checks aliveness promptly and
        # a fake clock in tests can advance by exactly the sleep.
        sleep(min(1, max(0.0, deadline - monotonic())))


def docker_logs(container, tail=200):
    r = subprocess.run(["docker", "logs", "--tail", str(tail), container],
                       capture_output=True, text=True)
    return (r.stdout or "") + (r.stderr or "")


def main():
    args = parse_args()
    game_tree = game_dir_for(args.arch)

    refusal = host_guards()
    if refusal:
        log(f"REFUSED: {refusal}")
        return 2
    refusal = check_ports_free()
    if refusal:
        log(f"REFUSED: {refusal}")
        return 2
    if not os.path.isdir(RETAIL):
        log(f"REFUSED: retail missing at {RETAIL}")
        return 2
    if not os.path.exists(os.path.join(game_tree, "portal2_linux")):
        log(f"REFUSED ({args.arch}): no Linux exe at {game_tree}/portal2_linux (build first)")
        return 2
    if not image_ready():
        log(f"REFUSED: runtime image {IMAGE} not built; build it with:\n  "
            + " ".join(IMAGE_BUILD))
        return 2

    runid = args.runid or time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
    base = os.path.join(REPO, ".amp", "in", "linux-runtime", "runs", runid)
    os.makedirs(base, exist_ok=True)
    results = {"runid": runid, "arch": args.arch, "check": args.check, "map": args.map if args.check != "menu" else "",
               "steps": [], "transcript": "", "verdict": "FAIL", "ok": False}
    transcript = []
    # Unique per-run container: never reuse another run's name or port, and
    # only ever remove this one.
    container = f"portal2-linux-run-{runid}"
    cleanup_state = {"done": False, "cleaning": False, "proc": None,
                     "stdout_handle": None, "held_lock": None}
    interrupted = {"value": False}

    def write_results():
        results["transcript"] = "\n".join(transcript)[-30000:]
        results["ok"] = bool(results.get("verdict") == "PASS")
        with open(os.path.join(base, "results.json"), "w") as fh:
            json.dump(results, fh, indent=2)

    def cleanup():
        """Stop only our container/process, release the lock, write results.
        Idempotent and re-entrancy-safe (signal handler + atexit + finally
        all funnel here; a second signal during cleanup lets it finish)."""
        if cleanup_state["done"] or cleanup_state["cleaning"]:
            return
        cleanup_state["cleaning"] = True
        try:
            try:
                subprocess.run(["docker", "rm", "-f", container], capture_output=True, timeout=30)
            except Exception:
                pass
            proc = cleanup_state["proc"]
            if proc is not None:
                try:
                    if proc.poll() is None:
                        proc.wait(timeout=15)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            handle = cleanup_state["stdout_handle"]
            if handle is not None:
                try:
                    handle.close()
                except Exception:
                    pass
                cleanup_state["stdout_handle"] = None
            if cleanup_state["held_lock"]:
                release_lock(cleanup_state["held_lock"])
                cleanup_state["held_lock"] = None
                log("released game.lock (seeding step done)")
            write_results()
            cleanup_state["done"] = True
        finally:
            cleanup_state["cleaning"] = False

    _signal_state = {"count": 0}

    def _signal_handler(signum, frame):
        _signal_state["count"] += 1
        interrupted["value"] = True
        if _signal_state["count"] == 1:
            raise KeyboardInterrupt
        log("second signal during cleanup; finishing cleanup first")

    old_handlers = {}
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            old_handlers[sig] = signal.signal(sig, _signal_handler)
        except (ValueError, OSError):
            pass
    atexit.register(cleanup)

    try:
        home = os.path.join(base, "home")
        os.makedirs(home, exist_ok=True)
        # game.lock serializes builds/copies across workers: hold it only
        # for seeding (the cp -c tree), then run the game lock-free.
        cleanup_state["held_lock"] = take_lock(thread_id())
        try:
            game_dir = seed_run(base, game_tree)
        finally:
            release_lock(cleanup_state["held_lock"])
            cleanup_state["held_lock"] = None
            log("released game.lock (seeding step done)")
        log(f"run {runid}: game tree {game_dir}")
        log(f"retail (ro): {RETAIL}")

        # Container command: Xvfb + game + windowless run. Game runs from /run/game
        # (the seeded tree) so CWD-relative dlopen("bin/launcher.so") resolves.
        # stdout goes straight to a file in the run dir (never a PIPE: engine
        # spew with -condebug exceeds the pipe buffer and would deadlock the
        # game mid-run). Xvfb readiness is polled with xdpyinfo, and the GL
        # renderer is logged and asserted (must be llvmpipe software).
        game_cmd = (
            "mkdir -p /tmp/runtime-root && chmod 700 /tmp/runtime-root; "
            "Xvfb :99 -screen 0 1024x768x24 > /tmp/xvfb.log 2>&1 & "
            "export DISPLAY=:99 XDG_RUNTIME_DIR=/tmp/runtime-root "
            "LIBGL_ALWAYS_SOFTWARE=1 HOME=/run/home "
            "ALSOFT_DRIVERS=null SDL_AUDIODRIVER=dummy; "
            "for i in $(seq 1 50); do xdpyinfo >/dev/null 2>&1 && break; sleep 0.2; done; "
            "glxinfo 2>/dev/null | grep -E 'OpenGL renderer string|direct rendering'; "
            + game_exec_for(args.arch, args.check, args.map)
        )
        # Re-check guards immediately before launch (seeding took time;
        # the machine may have filled since the first check).
        refusal = host_guards() or check_ports_free()
        if refusal:
            log(f"REFUSED: {refusal}")
            return 2
        if not image_ready():
            log(f"REFUSED: runtime image {IMAGE} not built; build it with:\n  "
                + " ".join(IMAGE_BUILD))
            return 2
        cmd = ["docker", "run", "--rm", "--name", container,
               "--memory=3g", "--cpus=4",
               "-v", f"{base}:/run",
               "-v", f"{RETAIL}:/retail:ro",
               "-p", f"127.0.0.1:{PORT}:{PORT}",
               "-w", "/run/game", IMAGE, "bash", "-c", game_cmd]
        log("starting container (llvmpipe + Xvfb)...")
        stdout_handle = open(os.path.join(base, "game-stdout.log"), "wb", buffering=0)
        cleanup_state["stdout_handle"] = stdout_handle
        proc = subprocess.Popen(cmd, stdout=stdout_handle, stderr=subprocess.STDOUT)
        cleanup_state["proc"] = proc
        console = Console(PORT)
        ok = False
        if not wait_port(PORT, container, proc=proc, timeout=180):
            tail = docker_logs(container)
            transcript.append("CONTAINER EXITED OR PORT TIMEOUT\n" + tail[-6000:])
            results["steps"].append("console-port-timeout")
            if proc.poll() is not None:
                transcript.append(f"proc returncode {proc.returncode}")
            raise SystemExit(1)
        log("console port open")
        # The container greps its own glxinfo renderer into stdout (the
        # game-stdout.log file); require llvmpipe, never a bare-metal GPU.
        try:
            stdout_handle.flush()
        except Exception:
            pass
        renderer = ""
        for _ in range(20):
            try:
                with open(os.path.join(base, "game-stdout.log"), "rb") as fh:
                    fh.seek(0, os.SEEK_END)
                    size = fh.tell()
                    fh.seek(max(0, size - 262144))
                    head = fh.read().decode(errors="replace")
                m = re.search(r"OpenGL renderer string:\s*(.+)", head)
                if m:
                    renderer = m.group(1).strip()
                    break
            except OSError:
                pass
            time.sleep(0.25)
        results["renderer"] = renderer
        assert renderer and "llvmpipe" in renderer.lower(), \
            f"expected llvmpipe renderer, got {renderer!r} (see game-stdout.log)"
        results["steps"].append("llvmpipe-confirmed")
        log(f"renderer: {renderer}")

        def send(c, timeout=60):
            out = console.query(c, timeout=timeout)
            transcript.append(f">>> {c}\n{out}")
            log(f"  console: {c[:80]}")
            return out

        def alive():
            return proc.poll() is None

        def ready(map_name, timeout=180):
            token = "LINUX_READY_" + secrets.token_hex(6)
            deadline = time.monotonic() + timeout
            last = ""
            while time.monotonic() < deadline:
                if not alive():
                    raise AssertionError(f"game exited during load (code {proc.returncode})")
                try:
                    last = send(f'script printl("{token}="+(GetMapName() == "{map_name}"))', timeout=8)
                    if f"{token}=true" in last:
                        return True
                except Exception as e:  # loading drops the console briefly
                    last = str(e)
                time.sleep(0.5)
            raise AssertionError(f"map {map_name} not ready: {last[-1000:]}")

        def player(timeout=None, query_timeout=None):
            # x86_64 under QEMU spawns slowly: run 20261214-202515-17985a
            # logged five completed player=false replies inside the
            # old 90s gate while the game console later printed
            # player=true, so only the emulated gate widens to the
            # 180s map-ready budget with a 30s query window. ARM64
            # keeps 90s/8s. Each query's requested timeout is capped
            # at the remaining outer deadline (Console.query allows
            # connect/recv slack, so this is not a strict deadline);
            # only an actual player=true reply passes, and
            # death/expiry still fail. This read-only poll is the
            # only retry.
            if timeout is None:
                timeout = 180 if args.arch == "x86_64" else 90
            if query_timeout is None:
                query_timeout = 30 if args.arch == "x86_64" else 8
            token = "LINUX_PLAYER_" + secrets.token_hex(6)
            deadline = time.monotonic() + timeout
            last = ""
            while time.monotonic() < deadline:
                if not alive():
                    raise AssertionError(f"game exited awaiting player (code {proc.returncode})")
                try:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    last = send(f'script printl("{token}=" + (Entities.FindByClassname(null, "player") != null))', timeout=min(query_timeout, remaining))
                    if f"{token}=true" in last:
                        return True
                except Exception as e:
                    last = str(e)
                time.sleep(0.5)
            raise AssertionError(f"player never spawned: {last[-1000:]}")

        def game_time(timeout=15):
            """Current server Time() via script, or None if unparseable."""
            out = send('script printl("LINUX_TIME=" + Time())', timeout=timeout)
            times = parse_game_times(out)
            return times[-1] if times else None

        def settle_for_screenshot():
            """Wait until the intro fade is over, on the game clock.

            Anchored at the first Time() after the player spawns: poll
            Time() until at least MAP_SETTLE_GAME_SECONDS of game time
            have elapsed. Wall-clock sleeps are unreliable here because
            llvmpipe runs the game clock well behind wall clock. The
            whole settle, first sample included, is bounded by
            MAP_SETTLE_TIMEOUT wall seconds (330 for x86_64 emulation,
            measured slower under QEMU); a transient per-query
            console timeout is retried under that deadline while the
            game is alive. Fails if the game dies or the game clock
            never advances enough.
            """
            try:
                advanced = settle_game_clock(
                    game_time, alive,
                    timeout=(MAP_SETTLE_TIMEOUT_X86_64
                             if args.arch == "x86_64" else MAP_SETTLE_TIMEOUT))
            except AssertionError as e:
                # Keep the exit code visible in the failure text.
                if "game exited" in str(e) and proc.returncode is not None:
                    raise AssertionError(
                        f"{e} (code {proc.returncode})") from e
                raise
            results["steps"].append(
                f"map-settled:{advanced:.1f}game-s")
            log(f"  settled for screenshot: game time +{advanced:.1f}s")

        def screenshot(name):
            """Issue engine jpeg and require a nontrivial file on disk."""
            path = os.path.join(base, "game", "portal2", "screenshots", f"{name}.jpg")
            send(f"jpeg {name} 90", timeout=30)
            if not wait_screenshot(path, timeout=30):
                raise AssertionError(f"screenshot {path} missing or trivial (<{MIN_SCREENSHOT_BYTES} bytes)")
            results["steps"].append(f"screenshot-{name}")
            return path

        if args.check == "menu":
            # Portal 2 has no background map (CL_ShouldLoadBackgroundLevel
            # hard-returns false), so "no map" alone proves nothing: a
            # loading/black screen also has no map. `script`/GetMapName
            # cannot gate this either: the server and client VMs both start
            # in LevelInitPreEntity, so before the first map `script` is a
            # no-op. Require the real main menu instead: GameUI active, the
            # MainMenu frame, and all five buttons visible (a loading screen
            # already shows "GameUI Panel" with an empty CBaseModPanel).
            time.sleep(3)
            deadline = time.monotonic() + 120
            menu_out = ""
            missing = list(MENU_REQUIRED)
            while missing and time.monotonic() < deadline:
                if not alive():
                    raise AssertionError(f"game exited at menu (code {proc.returncode})")
                try:
                    send("gameui_activate", timeout=15)
                    menu_out = send("vgui_dump_panels visible", timeout=30)
                except Exception:
                    menu_out = ""
                missing = missing_menu_panels(menu_out)
                if missing:
                    time.sleep(0.5)
            assert not missing, (
                f"main menu incomplete after 120s; missing {missing}: {menu_out[-1000:]}")
            results["steps"].append("menu-ui-visible")
            time.sleep(2)  # let the frame settle after the controls appear
            screenshot("linux_menu")
            ok = True
        elif args.check == "map":
            ready(args.map)
            results["steps"].append("map-ready")
            player()
            results["steps"].append("player-spawned")
            out = send(f'script printl("LINUX_MAP="+(GetMapName()))')
            results["steps"].append("map-confirmed" if args.map in out else "map-mismatch")
            # Do not capture the retail intro fade (white cryo hold +
            # fade): wait on the game clock until it has cleared. The
            # jpeg file itself is still only polled for existence/size;
            # pixels remain a human-inspection call, not an auto-pass.
            settle_for_screenshot()
            screenshot("linux_map")
            ok = args.map in out
        else:  # save
            ready(args.map)
            player()
            results["steps"].append("player-spawned")
            # Save-setup mutations (cleanup CreateByClassname through
            # the post-save ClearParent/SetOrigin) get the plain
            # console budget under x86_64 emulation instead of 15s:
            # run save20261214-190944-4602de timed out on the
            # __KeyValueFromString reply while the game console kept
            # progressing (slow QEMU, not a hang), and retrying a
            # mutation could duplicate an entity it had already
            # created. Each setup command is still sent exactly once
            # and still requires its marker reply; native ARM64
            # keeps 15s. save/load keep their 120s budget and the
            # readiness/settle polls are untouched.
            setup_timeout = 60 if args.arch == "x86_64" else 15
            # Minimal save/load: create entity, save, move it, load, verify.
            for ent in ("parent", "child"):
                send(f'script if (Entities.FindByName(null,"linux_{ent}") != null) '
                     f'Entities.FindByName(null,"linux_{ent}").Destroy()', timeout=setup_timeout)
            for c in [
                'script ::linuxParent <- Entities.CreateByClassname("info_target")',
                'script linuxParent.__KeyValueFromString("targetname","linux_parent")',
                'script linuxParent.SetOrigin(Vector(123,456,789))',
                'script ::linuxChild <- Entities.CreateByClassname("info_target")',
                'script linuxChild.__KeyValueFromString("targetname","linux_child")',
                'script linuxChild.SetOrigin(Vector(160,456,789))',
                'ent_fire linux_child SetParent linux_parent',
            ]:
                send(c, timeout=setup_timeout)
                time.sleep(0.25)
            time.sleep(1)
            send("map_wants_save_disable 0", timeout=setup_timeout)
            out = send("save linux_linked", timeout=120)
            results["steps"].append("save-rejected" if "REJECTING" in out else "save-issued")
            assert "REJECTING" not in out, f"save rejected: {out[-800:]}"
            assert "SAVEGAME:" in out, f"save produced no SAVEGAME line: {out[-800:]}"
            time.sleep(2)
            send("ent_fire linux_child ClearParent", timeout=setup_timeout)
            time.sleep(1)
            send('script Entities.FindByName(null,"linux_child").SetOrigin(Vector(-31,77,211))', timeout=setup_timeout)
            out = send("save linux_unlinked", timeout=120)
            assert "REJECTING" not in out and "SAVEGAME:" in out, \
                f"second save failed: {out[-800:]}"
            time.sleep(2)
            for name, linked, x, y, z in (("linked", "true", 160, 456, 789),
                                          ("unlinked", "false", -31, 77, 211)):
                send(f"load linux_{name}", timeout=120)
                # The load itself must complete before any probe is
                # trusted: GetMapName() answering for this map proves the
                # restored server is up (ready() polls it). Only then
                # poll the guarded probe (save_probe_script) up to 30s;
                # its raw `in` existence test keeps an unready restored
                # entity from raising AN ERROR HAS OCCURED, and
                # save_restore_ready() requires the restored parent
                # relation AND the asymmetric position in one probe, so
                # stale pre-load state can never pass a linked load.
                ready(args.map)
                probe = save_probe_script(x, y, z)
                deadline = time.monotonic() + 30
                out = ""
                while True:
                    if not alive():
                        raise AssertionError(f"game exited after load {name} (code {proc.returncode})")
                    try:
                        out = send(probe, timeout=60)
                    except Exception as e:
                        out = str(e)
                    if save_restore_ready(out, linked):
                        break
                    if time.monotonic() > deadline:
                        raise AssertionError(f"{name}: missing SAVE_LINKED={linked} / "
                                             f"SAVE_CHILD_POSITION=true: {out[-1000:]}")
                    time.sleep(1)
                results["steps"].append(f"load-{name}-ok")
            combined = "".join(transcript)
            for warning in ("wrong FIELD_ type", "Bad field type", "SCRIPT ERROR", "AN ERROR HAS OCCURED"):
                assert warning not in combined, f"save/load emitted {warning}"
            # Same intro-fade settle as the map check, anchored here at
            # the first Time() after the loads: the final screenshot
            # must show the settled 3D scene, not a fade. No camera or
            # fade changes; the jpeg is still file-polled only.
            settle_for_screenshot()
            screenshot("linux_save")
            ok = True

        # Clean quit through the console (never SIGKILL a game we started
        # unless it ignores quit).
        try:
            send("quit", timeout=10)
        except Exception:
            pass
        results["verdict"] = "PASS" if ok else "FAIL"
    except KeyboardInterrupt:
        interrupted["value"] = True
        log("interrupted")
        results["verdict"] = "FAIL"
    except SystemExit:
        results["verdict"] = "FAIL"
        raise
    except Exception as e:
        results["verdict"] = "FAIL"
        results["error"] = str(e)[-2000:]
        transcript.append(f"ERROR: {e}")
        ok = False
    finally:
        # Funnel: stop only our container, close stdout, release any lock,
        # write results. Runs on normal exit, error, and Ctrl-C/SIGTERM
        # (signal handler raises KeyboardInterrupt into this same path).
        cleanup()
        log(f"verdict: {results.get('verdict', 'FAIL')}  evidence: {base}/results.json")
        for root, dirs, files in os.walk(base):
            for f in files:
                if f.endswith((".log", ".jpg", ".json", ".txt")):
                    log(f"  {os.path.join(root, f)}")
        for sig, handler in old_handlers.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass
    return 0 if results.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())

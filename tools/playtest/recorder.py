#!/usr/bin/env python3
"""Visible playtest recorder for the native macOS Portal 2 port.

One command starts a normal, playable Portal 2 window (sound on, no hidden or
test flags), and records everything useful for diagnosing a bug afterwards:

  * a Source demo of the whole session (`record`, one .dem per map),
  * the engine console log (`-condebug`),
  * a netconsole snapshot every 0.5 s: map, server time, frame time, the local
    player's origin/angles/velocity, every entity near the player (class, name,
    origin, velocity, parent), and any number of named or class watch entries,
  * a MARK key (F8 by default) whose press is timestamped in the log.

Output goes to .amp/in/playtest/session-<time>/. Nothing is written into the
retail install and no game code is changed: everything goes through console
commands the engine already has (`script`, `record`, `bind`, `ent_dump`).

    python3 tools/playtest/recorder.py                     # play from the menu
    python3 tools/playtest/recorder.py --map sp_a2_bts1    # start on a map
    python3 tools/playtest/recorder.py --watch @sphere --watch class:npc_personality_core

Stop with Ctrl-C in the terminal or by quitting the game. Demos and logs are
copied into the session directory when the recorder exits.
"""
import argparse
import glob
import json
import os
import random
import re
import select
import shutil
import signal
import socket
import string
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APP_LAUNCHER = os.path.join(REPO, "dist", "Portal 2-mac-needs-game-files.app", "Contents", "MacOS", "Portal 2")
RETAIL = (os.path.expanduser("~") + "/Library/Application Support/CrossOver/Bottles/Steam/drive_c/"
          "Program Files (x86)/Steam/steamapps/common/Portal 2")
OUT_ROOT = os.path.join(REPO, ".amp", "in", "playtest")
PORT_RANGE = range(29040, 29050)
SAMPLE_INTERVAL = 0.5

# Squirrel helpers installed in the game's script VM. Each one is sent as a
# separate console line because the netconsole input buffer is 2048 bytes.
# Newlines inside the compiled source are sent as \n escapes (Squirrel accepts
# a newline as a statement terminator), which keeps every command single-line.
SCRIPT_SETUP = [
    # Global configuration.
    "::PT_RADIUS <- __RADIUS__",
    "::PT_MAX <- __MAX__",
    "::PT_WN <- [__NAMES__]",
    "::PT_WC <- [__CLASSES__]",
    # One entity -> class~name~origin~velocity~angles~parent.
    """::PT_E <- function(e)
{
local o=e.GetOrigin()
local v=e.GetVelocity()
local a=e.GetAngles()
local p=e.GetMoveParent()
return e.GetClassname()+"~"+e.GetName()+"~"+o.x+","+o.y+","+o.z+"~"+v.x+","+v.y+","+v.z+"~"+a.x+","+a.y+","+a.z+"~"+(p?p.GetName():"-")
}""",
    # Entities within PT_RADIUS of a point, separated by '^'.
    """::PT_NEAR <- function(c)
{
local e=null
local n=0
local s=""
while(n<PT_MAX)
{
e=Entities.FindInSphere(e,c,PT_RADIUS)
if(e==null)break
s=s+"^"+PT_E(e)
n=n+1
}
return s
}""",
    # Watch list: named entities and whole classes.
    """::PT_WATCH <- function()
{
local s=""
local e=null
foreach(i,n in PT_WN)
{
e=Entities.FindByName(null,n)
s=s+(e?("^W:"+PT_E(e)):("^W:"+n+":null"))
}
foreach(i,c in PT_WC)
{
e=null
while((e=Entities.FindByClassname(e,c))!=null)
{
s=s+"^C:"+PT_E(e)
}
}
return s
}""",
    # One snapshot line. Vector components are printed as x,y,z.
    """::PT_SNAP <- function()
{
local p=Entities.FindByClassname(null,"player")
local t=Time()
local m=GetMapName()
local f=FrameTime()
if(p==null)
{
printl("PTSNAP|"+t+"|"+m+"|"+f+"|noplayer")
return
}
local c=p.GetOrigin()
local a=p.GetAngles()
local v=p.GetVelocity()
printl("PTSNAP|"+t+"|"+m+"|"+f+"|"+c.x+","+c.y+","+c.z+"|"+a.x+","+a.y+","+a.z+"|"+v.x+","+v.y+","+v.z+"|"+PT_NEAR(c)+"|"+PT_WATCH())
}""",
]

INTERESTING = ("SCRIPT ERROR", "AN ERROR HAS OCCURED", "ERROR", "Warning", "Blocked",
               "TRAIN(", "Interpenetrating", "Bad field type", "wrong FIELD_", "Stack",
               "VSCRIPT", "VScript", "Disconnected", "crash")


def log(message):
    print(message, flush=True)


def game_pids():
    try:
        return [int(p) for p in subprocess.run(["pgrep", "-x", "portal2_osx"],
                                               capture_output=True, text=True).stdout.split()]
    except ValueError:
        return []


def port_free(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return False
    except OSError:
        return True


def pick_port(preferred):
    order = [preferred] + [p for p in PORT_RANGE if p != preferred] if preferred else list(PORT_RANGE)
    for port in order:
        if port_free(port):
            return port
    raise SystemExit(f"no free playtest port in {PORT_RANGE.start}-{PORT_RANGE.stop - 1}")


def squirrel_string(source):
    """Encode Squirrel source as a string literal for `script compilestring(...)`."""
    return ('"' + source.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"')


class NetConsole:
    """One long-lived netconsole connection: commands out, console text in."""

    def __init__(self, port, password, on_line):
        self.port = port
        self.password = password
        self.on_line = on_line
        self.sock = None
        self.buf = b""
        self._connect()

    def _connect(self):
        self.close()
        deadline = time.monotonic() + 60
        while True:
            try:
                self.sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
                break
            except OSError as error:
                if time.monotonic() > deadline:
                    raise SystemExit(f"cannot connect to the netconsole on {self.port}: {error}")
                time.sleep(0.5)
        self.sock.setblocking(False)
        self.sock.sendall(f"PASS {self.password}\n".encode())

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def send(self, command):
        if os.environ.get("PLAYTEST_DEBUG"):
            log(f"  >> {command[:80]}")
        if self.sock is None:
            self._connect()
        try:
            self.sock.sendall((command + "\n").encode())
        except OSError:
            self._connect()
            self.sock.sendall((command + "\n").encode())

    def pump(self, timeout=0.0):
        """Read available console output; returns False when the socket closed."""
        if self.sock is None:
            return False
        deadline = time.monotonic() + timeout
        closed = False
        while True:
            try:
                ready, _, _ = select.select([self.sock], [], [], max(0.0, deadline - time.monotonic()))
            except (OSError, ValueError):
                return False
            if not ready:
                break
            if os.environ.get("PLAYTEST_DEBUG"):
                log("  << data ready")
            try:
                chunk = self.sock.recv(65536)
            except BlockingIOError:
                break
            except OSError:
                return False
            if not chunk:
                closed = True
                break
            self.buf += chunk
            while b"\n" in self.buf:
                raw, self.buf = self.buf.split(b"\n", 1)
                self.on_line(raw.decode("utf-8", "replace").rstrip("\r"))
            if time.monotonic() > deadline:
                break
        return not closed


class Session:
    def __init__(self, args):
        self.args = args
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.dir = os.path.join(OUT_ROOT, f"session-{stamp}")
        os.makedirs(self.dir, exist_ok=True)
        self.demo_dir = os.path.join(self.dir, "demo")
        os.makedirs(self.demo_dir, exist_ok=True)
        self.snapshot_path = os.path.join(self.dir, "snapshots.tsv")
        self.console_path = os.path.join(self.dir, "console.log")
        self.mark_path = os.path.join(self.dir, "marks.tsv")
        self.snapshot_handle = open(self.snapshot_path, "w")
        self.console_handle = open(self.console_path, "w")
        self.mark_handle = open(self.mark_path, "w")
        self.snapshot_handle.write("wall\tgame_time\tmap\tframe_time\tplayer\tangles\tvelocity\tentities\twatch\n")
        self.mark_handle.write("wall\tgame_time\tmap\tnote\n")
        self.password = "".join(random.choice(string.ascii_letters + string.digits) for _ in range(12))
        self.port = None
        self.process = None
        self.console = None
        self.started = time.time()
        self.last_map = None
        self.last_snapshot = None
        self.demo_base = "playtest_" + stamp.replace("-", "_")
        self.demo_enabled = not args.no_demo
        self.demo_started = False
        self.old_binding = ""
        self.mark_bound = False
        self.samples = 0
        self._stop = False
        self.recent = []
        self.reinstall = False
        self.last_snapshot_wall = time.monotonic()
        self.last_reinstall = 0.0

    # --- console lines
    def on_line(self, line):
        stamp = time.time()
        self.console_handle.write(f"{stamp:.3f}\t{line}\n")
        self.console_handle.flush()
        self.recent.append(line)
        if len(self.recent) > 400:
            del self.recent[:200]
        if line.startswith("PTSNAP|"):
            self.on_snapshot(stamp, line)
        elif line.startswith("PT_MARK"):
            note = line[len("PT_MARK"):].strip("| ").strip() or "mark"
            self.on_mark(stamp, note)
        elif "PT_SNAP" in line and "does not exist" in line:
            # A map load rebuilt the script VM; the helpers are gone.
            self.reinstall = True
        elif self.args.echo_console:
            log("  console: " + line)

    def on_snapshot(self, stamp, line):
        fields = line.split("|")
        if len(fields) < 5 or any("PTSNAP" in f or "PT_MARK" in f for f in fields[1:]):
            return  # a partial netconsole write glued two lines together
        _, game_time, map_name, frame_time = fields[0:4]
        player = fields[4] if len(fields) > 4 else ""
        angles = fields[5] if len(fields) > 5 else ""
        velocity = fields[6] if len(fields) > 6 else ""
        entities = fields[7] if len(fields) > 7 else ""
        watch = fields[8] if len(fields) > 8 else ""
        self.snapshot_handle.write("\t".join([f"{stamp:.3f}", game_time, map_name, frame_time,
                                              player, angles, velocity, entities, watch]) + "\n")
        self.snapshot_handle.flush()
        self.samples += 1
        self.last_snapshot_wall = time.monotonic()
        self.last_snapshot = dict(wall=stamp, game_time=game_time, map=map_name,
                                  frame_time=frame_time, player=player, angles=angles,
                                  velocity=velocity, entities=entities, watch=watch)
        if map_name != self.last_map:
            if self.last_map is not None:
                log(f"  map is now {map_name}")
            self.last_map = map_name
            pass

    def on_mark(self, stamp, note):
        last = self.last_snapshot or {}
        self.mark_handle.write("\t".join([f"{stamp:.3f}", last.get("game_time", ""),
                                          last.get("map", ""), note]) + "\n")
        self.mark_handle.flush()
        log(f"  MARK at game time {last.get('game_time', '?')} on {last.get('map', '?')}: {note}")

    # --- game control
    def start_demo(self):
        if not self.demo_enabled or not self.console:
            return
        self.demo_started = True
        self.console.send(f"record {self.demo_base}")
        log(f"  recording demo {self.demo_base}")

    def install_scripts(self):
        names = [w for w in self.args.watch if not w.startswith("class:")]
        classes = [w[len("class:"):] for w in self.args.watch if w.startswith("class:")]
        for template in SCRIPT_SETUP:
            source = (template
                      .replace("__RADIUS__", repr(float(self.args.radius)))
                      .replace("__MAX__", str(int(self.args.max_entities)))
                      .replace("__NAMES__", ", ".join(f'"{n}"' for n in names))
                      .replace("__CLASSES__", ", ".join(f'"{c}"' for c in classes)))
            self.console.send("script compilestring(" + squirrel_string(source) + ")()")
        self.console.send('script printl("PT_READY=" + ("PT_SNAP" in ::getroottable()))')
        text = self.wait_for("PT_READY=", 8.0)
        return "PT_READY=true" in text

    def install_mark_bind(self):
        if not self.args.mark_key:
            return
        self.console.send(f"bind {self.args.mark_key}")
        text = self.wait_for(f'"{self.args.mark_key}"', 5.0)
        match = re.search(r'"%s" = "(.*)"' % re.escape(self.args.mark_key), text)
        self.old_binding = match.group(1) if match else ""
        self.console.send(f'bind {self.args.mark_key} "echo PT_MARK"')
        self.mark_bound = True
        log(f"  MARK key: {self.args.mark_key} (previous binding: {self.old_binding or 'none'})")

    def restore_mark_bind(self):
        if not (self.mark_bound and self.console):
            return
        try:
            if self.old_binding:
                self.console.send(f'bind {self.args.mark_key} "{self.old_binding}"')
            else:
                self.console.send(f"unbind {self.args.mark_key}")
            self.console.pump(0.5)
        except (OSError, SystemExit):
            pass
        self.mark_bound = False

    def wait_for(self, needle, timeout):
        """Pump the console until `needle` shows up in the output or time is up."""
        collected = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.console.pump(0.1):
                break
            joined = "\n".join(self.recent)
            if needle in joined:
                return joined
            collected.append(joined)
        return "\n".join(self.recent)

    def launch(self):
        others = game_pids()
        if others:
            log(f"  WARNING: portal2_osx already running (pids {others}); another game will "
                f"compete for CPU and may confuse timing")
        if not os.path.exists(os.path.join(RETAIL, "portal2", "pak01_dir.vpk")):
            raise SystemExit(f"Portal 2 assets not found at {RETAIL}")
        self.port = pick_port(self.args.port)
        command = [APP_LAUNCHER, "-condebug", "-ip", "127.0.0.1",
                   "-netconport", str(self.port), "-netconpassword", self.password,
                   "+developer", str(self.args.developer), "+demo_enabledemos", "1"]
        if self.args.cheats:
            command += ["+sv_cheats", "1", "+demo_recordcommands", "1"]
        if self.args.map:
            command += ["+map", self.args.map]
        command += list(self.args.extra)
        log("  launching: " + " ".join(command[1:]))
        # Own session: Ctrl-C stops the recorder, not the game the player is in.
        self.process = subprocess.Popen(command, cwd=REPO, start_new_session=True)
        log(f"  game pid {self.process.pid}, netconsole port {self.port}")

    def attach(self):
        self.port = self.args.attach
        log(f"  attaching to the netconsole on port {self.port}")

    def run(self):
        log(f"session directory: {self.dir}")
        if self.args.attach:
            self.attach()
        else:
            self.launch()
        self.console = NetConsole(self.port, self.password, self.on_line)
        if not self.install_scripts():
            # The client drops console commands while it loads a map or signon
            # data; the loop retries once snapshots stop arriving.
            log("  snapshot helpers not ready yet; will retry")
            self.reinstall = True
        self.install_mark_bind()
        if not self.args.attach and not self.args.no_demo:
            self.console.send(f"demo_enabledemos 1")
        for command in self.args.command:
            self.console.send(command)
        if self.demo_enabled:
            self.start_demo()
        self.console.send("echo PT_SESSION_READY")
        log("  recording; press %s to mark the moment something goes wrong" % (self.args.mark_key or "-"))
        last_send = 0.0
        while not self._stop:
            if self.process is not None and self.process.poll() is not None:
                log("  game exited")
                break
            if self.reinstall or (time.monotonic() - self.last_snapshot_wall > 6.0
                                  and time.monotonic() - self.last_reinstall > 6.0):
                self.reinstall = False
                self.last_reinstall = time.monotonic()
                log("  (re)installing snapshot helpers")
                self.install_scripts()
                if self.demo_enabled:
                    self.console.send(f"record {self.demo_base}")
            now = time.monotonic()
            if now - last_send >= SAMPLE_INTERVAL:
                self.console.send("script PT_SNAP()")
                last_send = now
            if not self.console.pump(0.1):
                if self.process is not None and self.process.poll() is not None:
                    break
                log("  netconsole closed; reconnecting")
                try:
                    self.console._connect()
                except SystemExit:
                    break
            if self.args.duration and time.time() - self.started > self.args.duration:
                log("  duration reached")
                break
        self.finish()

    def finish(self):
        if getattr(self, "_finished", False):
            return
        self._finished = True
        self.restore_mark_bind()
        try:
            self.console.send("stop")
            self.console.pump(1.0)
        except (AttributeError, OSError, SystemExit):
            pass
        # Give the recorder a moment to close and flush the demo file.
        data = os.path.join(self.args.data_dir, "game", "portal2")
        deadline = time.time() + 8
        last = -1
        while time.time() < deadline:
            sizes = [os.path.getsize(p) for p in glob.glob(os.path.join(data, self.demo_base + "*.dem"))]
            total = sum(sizes)
            if total and total == last:
                break
            last = total
            time.sleep(0.5)
        self.copy_demos()
        self.console_handle.close()
        self.snapshot_handle.close()
        self.mark_handle.close()
        meta = {
            "format": 1,
            "started": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.started)),
            "ended": time.strftime("%Y-%m-%d %H:%M:%S"),
            "seconds": round(time.time() - self.started, 1),
            "samples": self.samples,
            "maps": sorted({s for s in [self.last_map] if s}),
            "port": self.port,
            "map_option": self.args.map,
            "watch": list(self.args.watch),
            "radius": self.args.radius,
            "mark_key": self.args.mark_key,
            "developer": self.args.developer,
            "cheats": self.args.cheats,
            "demo_base": self.demo_base,
            "demo_enabled": self.demo_enabled,
            "command_line": self.args.extra,
        }
        with open(os.path.join(self.dir, "session.json"), "w") as handle:
            json.dump(meta, handle, indent=2)
        with open(os.path.join(self.dir, "NOTES.txt"), "w") as handle:
            handle.write(
                "Playtest session recorded by tools/playtest/recorder.py\n\n"
                "snapshots.tsv  one row per 0.5 s: game time, map, server frame time, player\n"
                "               origin/angles/velocity, nearby entities (class~name~origin~\n"
                "               velocity~angles~parent), watch entries.  Tab separated.\n"
                "console.log    everything the game printed, wall-clock stamped.\n"
                "marks.tsv      every PT_MARK (the MARK key) with the matching game time.\n"
                "demo/          Source demos; replay with tools/playtest/replay.py.\n\n"
                "Analyse with: python3 tools/playtest/analyse.py <this directory>\n")
        log(f"  wrote {self.samples} snapshots to {self.dir}")
        if self.demo_enabled:
            log(f"  demos: {len(os.listdir(self.demo_dir))} file(s) in {self.demo_dir}")

    def copy_demos(self):
        data = os.path.join(self.args.data_dir, "game", "portal2")
        pattern = os.path.join(data, self.demo_base + "*.dem")
        copied = 0
        for path in sorted(glob.glob(pattern)):
            try:
                if os.path.getmtime(path) < self.started - 5:
                    continue  # an older session's file with the same base name
                shutil.copy2(path, os.path.join(self.demo_dir, os.path.basename(path)))
                copied += 1
            except OSError as error:
                log(f"  could not copy {path}: {error}")
        self.demos_copied = copied


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--map", help="map to start on (default: main menu)")
    parser.add_argument("--watch", action="append", default=[],
                        help="entity name or class:<classname> to log every sample "
                             "(repeatable)")
    parser.add_argument("--radius", type=float, default=400.0,
                        help="radius in units for nearby-entity logging (default 400)")
    parser.add_argument("--max-entities", type=int, default=20,
                        help="cap on nearby entities per sample (default 20)")
    parser.add_argument("--mark-key", default="F8",
                        help="key that echoes a MARK line (default F8; '' disables)")
    parser.add_argument("--developer", type=int, default=1,
                        help="developer level (1: warnings, 2: also per-entity DevMsg)")
    parser.add_argument("--cheats", action="store_true", default=True,
                        help="enable sv_cheats so ent_dump and demo_recordcommands work "
                             "(default on; --no-cheats to disable)")
    parser.add_argument("--no-cheats", dest="cheats", action="store_false")
    parser.add_argument("--no-demo", action="store_true", help="do not record a Source demo")
    parser.add_argument("--port", type=int, help="netconsole port (default: first free 29040-29049)")
    parser.add_argument("--attach", type=int, metavar="PORT",
                        help="poll an already running game instead of launching one")
    parser.add_argument("--command", action="append", default=[],
                        help="extra console command to send after setup (repeatable)")
    parser.add_argument("--duration", type=float, help="stop after this many seconds")
    parser.add_argument("--data-dir", default=os.path.join(os.path.expanduser("~"), "Library",
                        "Application Support", "Portal 2"),
                        help="the game's data directory (where demos and logs are written)")
    parser.add_argument("--print-command", action="store_true",
                        help="print the launch command and exit (does not start the game)")
    parser.add_argument("--echo-console", action="store_true",
                        help="also print the game's console output in the terminal")
    parser.add_argument("extra", nargs="*", help="extra launch arguments (+cvars, -flags)")
    args = parser.parse_args()
    if args.attach:
        args.port = args.attach
        import getpass
        args.netcon_password = os.environ.get("PLAYTEST_PASSWORD")
        if not args.netcon_password:
            raise SystemExit("--attach needs PLAYTEST_PASSWORD set to the game's -netconpassword")
    if args.print_command:
        command = [APP_LAUNCHER, "-condebug", "-ip", "127.0.0.1", "-netconport", "<port>",
                   "-netconpassword", "<password>", "+developer", str(args.developer),
                   "+demo_enabledemos", "1"]
        if args.cheats:
            command += ["+sv_cheats", "1", "+demo_recordcommands", "1"]
        if args.map:
            command += ["+map", args.map]
        command += list(args.extra)
        print(" ".join(command))
        return 0
    session = Session(args)
    if args.attach:
        session.password = args.netcon_password

    def stop(signum, frame):
        session._stop = True
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    try:
        session.run()
    except SystemExit as error:
        log(f"error: {error}")
        try:
            session.finish()
        except Exception:
            pass
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

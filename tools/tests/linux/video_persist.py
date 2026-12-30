#!/usr/bin/env python3
"""Video-settings persistence through the real relocated Linux run.sh.

GOAL: prove the settings the in-game Options > Video panel would apply
(the engine commands Video::ApplyChanges issues) persist across a
process restart on Linux ARM64 and Linux x86_64, through the real
packaged run.sh launcher in Colima.

What the panel does (game/client/portal2/gameui/portal2/vvideo.cpp,
Video::ApplyChanges, and vadvancedvideo.cpp, CAdvancedVideo::ApplyChanges):

    mat_setvideomode W H windowed noborder   (engine/matsys_interface.cpp;
                                               videomode->SetMode)
    mat_savechanges                          (UpdateMaterialSystemConfig +
                                               WriteMaterialSystemConfigToRegistry
                                               -> videocfg UpdateCurrentVideoConfig
                                               writes cfg/video.txt)
    host_writeconfig_ss 0                    (Host_WriteConfiguration ->
                                               cfg/config.cfg: archived cvars
                                               only -- of this set that is
                                               just mat_monitorgamma)

, with the panel-selected convars set first (mat_vsync etc. in the
advanced panel; resolution/windowed state carried by mat_setvideomode).

This harness runs that exact engine-command sequence over the network
console (-netconport) in a real relocated run.sh session, quits, relaunches
through run.sh against the SAME isolated HOME/XDG_DATA_HOME, and verifies
independently of the console echo:

  * update/cfg/video.txt on disk (host side) holds the applied values;
  * portal2/cfg/config.cfg on disk holds the archived convars;
  * the relaunched engine re-reads them: mat_configcurrent reports the
    applied width/height/windowed, and the convars read back applied;
  * the read-only package tree takes no writes (the mount is :ro and
    the cfg leaks the harness knows to look for never materialize;
    no full-tree hash on ~12 GB trees).

WHY NOT THE REAL PANEL: the macOS harness drives VGUI through a DYLD shim
(tools/tests/shim/uishim.mm) that hooks NSApplication's event pump and
marshals socket requests onto the main thread. That mechanism is
macOS-only (AppKit + dyld image lookup for *.dylib). On Linux there is no
equivalent injected shim in this harness, and the engine exposes no
console verb that posts a KeyValues "Command" message to a named panel
(vgui_dump_panels only prints; vgui_togglepanel only toggles painting).
Driving the panel through synthetic X11 input under Xvfb (xdotool) would
need pixel-accurate dropdown navigation against llvmpipe rendering and
is not the honest path here. So this harness proves the engine half of
ApplyChanges (the half that writes/reads cfg/video.txt) through the real
launcher on both architectures, and states the panel-driving limit
explicitly. It never claims the panel was clicked.

Driving values (all inside the Xvfb 1024x768 desktop the container
provides, so no mode exceeds the display):

  phase A: mat_setvideomode 852 480 1 0   (windowed, the panel's own
           generated windowed mode; launch itself uses -w 800 -h 600)
           mat_vsync 0, mat_triplebuffered 1, mat_antialias 2,
           mat_aaquality 0, mat_forceaniso 4, mat_queue_mode 2,
           mat_monitorgamma 1.8
           then the ApplyChanges sequence verbatim.
  phase B: relaunch WITHOUT -w/-h (so the startup size can only come
           from cfg/video.txt via ReadMaterialSystemConfigFromRegistry)
           and WITHOUT +mat_vsync etc. (so the convars can only come
           from cfg/video.txt via UpdateVideoConfigConVars, or from
           config.cfg), then read everything back.

Launch flags: PORTAL2_STEAM_DIR unset
(bundled assets only), isolated HOME + XDG_DATA_HOME under the run dir,
Xvfb + llvmpipe asserted, CPU_MHZ=1000 on x86_64, package mounted
read-only at /pkg, menu gate via gameui_activate + vgui_dump_panels.

Usage:
    python3 tools/tests/linux/video_persist.py --arch arm64
    python3 tools/tests/linux/video_persist.py --arch x86_64

Exit 0 iff verdict PASS. Evidence under
.amp/in/video-persist-linux/runs/<runid>/ (results.json, phase logs,
copies of video.txt/config.cfg for both phases, jpegs).
"""
import argparse
import importlib.util
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
HERE = os.path.dirname(os.path.abspath(__file__))
THREAD = os.environ.get("AMP_THREAD_ID") or "video-persist"
_spec = importlib.util.spec_from_file_location(
    "linux_run", os.path.join(REPO, "tools/tests/linux/run.py"))
run = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run)

# Applied values: resolution is a real panel windowed mode (vvideo.cpp
# s_pWindowedModes) inside the 1024x768 Xvfb desktop; the convars are the
# advanced panel's (vadvancedvideo.cpp ApplyChanges) saved set.
APPLY_W, APPLY_H = 852, 480
APPLY_WINDOWED = 1
APPLY_NOBORDER = 0
APPLY_CONVARS = {
    "mat_vsync": "0",
    "mat_triplebuffered": "1",
    "mat_antialias": "2",
    "mat_aaquality": "0",
    "mat_forceaniso": "4",
    "mat_queue_mode": "2",
    "mat_monitorgamma": "1.800000",
}
# Server-side query spellings: mat_monitorgamma echoes as a float; the
# rest are integers. Values are compared numerically where sensible.


def parse_kv_file(path):
    """Parse a Source KeyValues file of "key" "value" pairs (quoted)."""
    out = {}
    if not path or not os.path.exists(path):
        return out
    text = open(path, errors="replace").read()
    for m in re.finditer(r'"([^"]+)"\s+"([^"]*)"', text):
        out[m.group(1)] = m.group(2)
    return out


def parse_config_cfg(path):
    """Archived-convar lines from config.cfg: `name "value"` or setinfo."""
    out = {}
    if not path or not os.path.exists(path):
        return out
    for line in open(path, errors="replace"):
        line = line.strip().strip("\ufeff")
        m = re.match(r'^([A-Za-z0-9_]+)\s+"(.*)"\s*$', line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def query_convar(send, name, timeout=30):
    """Read one convar back over the console: `"<name>" = "<value>"`."""
    out = send(name, timeout=timeout)
    m = re.search(r'"%s"\s*=\s*"([^"]*)"' % re.escape(name), out)
    if not m:
        m = re.search(r'<%s>\s*=\s*"?([^"\s]+)"?' % re.escape(name), out)
    return m.group(1) if m else "", out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--arch", required=True, choices=["arm64", "x86_64"])
    ap.add_argument("--keep-pkg", action="store_true",
                    help="keep the relocated package copy under the run dir")
    args = ap.parse_args()
    ARCH = args.arch
    # The self-contained package needs no Steam install and no retail mount.
    SRC_PKG = os.path.join(REPO, "dist", f"Portal 2-linux-{ARCH}-self-contained")
    RUNID = time.strftime("%Y%m%d-%H%M%S") + f"-vid{ARCH}-" + secrets.token_hex(3)
    BASE = os.path.join(REPO, ".amp", "in", "video-persist-linux", "runs", RUNID)
    PKG = os.path.join(BASE, "pkg-relocated")
    HOME_HOST = os.path.join(BASE, "home")
    RESULTS = os.path.join(BASE, "results.json")
    os.makedirs(HOME_HOST, exist_ok=True)
    PORT = run.PORT
    results = {"runid": RUNID, "arch": ARCH, "mode": "private-relocated-run.sh",
               "src_pkg": SRC_PKG, "pkg": PKG, "route": None,
               "components": {}, "steps": [], "started_utc": datetime.now(timezone.utc).isoformat(),
               "verdict": "FAIL", "ok": False,
               "applied": {"w": APPLY_W, "h": APPLY_H, "windowed": APPLY_WINDOWED,
                           "noborder": APPLY_NOBORDER, "convars": dict(APPLY_CONVARS)}}
    transcript = []

    def log(m):
        print(m, flush=True)
        transcript.append(m)

    def write_results():
        results["transcript"] = "\n".join(transcript)[-60000:]
        results["ok"] = results.get("verdict") == "PASS"
        results["finished_utc"] = datetime.now(timezone.utc).isoformat()
        json.dump(results, open(RESULTS, "w"), indent=2)

    def comp(name, ok, detail=""):
        results["components"][name] = {"ok": bool(ok), "detail": detail}
        log(f"COMPONENT {name}: {'PASS' if ok else 'FAIL'} {detail}")

    # ---- pre-launch guards (same contract as the prior validator) ----
    refusal = run.host_guards() or run.check_ports_free()
    if refusal:
        log(f"REFUSED pre-launch: {refusal}")
        write_results()
        return 2
    if not os.path.isdir(SRC_PKG):
        log(f"REFUSED: package missing: {SRC_PKG} (build first)")
        write_results()
        return 2
    if not run.image_ready():
        log(f"REFUSED: runtime image {run.IMAGE} not built")
        write_results()
        return 2
    for need in ("run.sh", "portal2_linux", "assets/portal2/pak01_dir.vpk"):
        if not os.path.isfile(os.path.join(SRC_PKG, need)):
            log(f"REFUSED: packaged file missing: {need}")
            write_results()
            return 2

    # ---- relocate: APFS-clone the whole package to a fresh path ----
    # Holding game.lock only for the clone mirrors the campaign seeding
    # idiom (protocol: lock serializes builds and clones).
    held = run.take_lock(THREAD)
    try:
        t0 = time.monotonic()
        r = subprocess.run(["cp", "-cR", SRC_PKG, PKG], capture_output=True, text=True)
        if r.returncode != 0:
            shutil.copytree(SRC_PKG, PKG)
        results["relocate_seconds"] = round(time.monotonic() - t0, 1)
        results["steps"].append("relocated-copy")
    finally:
        run.release_lock(held)
    log(f"relocated pkg -> {PKG} ({results['relocate_seconds']}s); game.lock released")

    refusal = run.host_guards() or run.check_ports_free()
    if refusal:
        log(f"REFUSED at launch gate: {refusal}")
        write_results()
        return 2

    DATA_DIR = os.path.join(HOME_HOST, ".local/share/Portal 2")
    RUN_DIR = os.path.join(DATA_DIR, "game")
    VIDEO_TXT = os.path.join(RUN_DIR, "update/cfg/video.txt")
    VIDEO_DEFAULTS = os.path.join(RUN_DIR, "update/cfg/videodefaults.txt")
    CONFIG_CFG = os.path.join(RUN_DIR, "portal2/cfg/config.cfg")

    def game_args(phase):
        base = ("-game portal2 -novid -windowed -nomouse -nomousegrab "
                "-nosound -nojoy -condebug "
                f"-netconport {PORT} -netconpassword {run.PASSWORD} -ip 127.0.0.1 "
                "+sv_lan 1 +sv_cheats 1 +developer 1 +fps_max 60")
        if phase == "A":
            # Launch at a known size so phase A starts from a clean,
            # observable baseline; the applied size differs, which is
            # what makes the phase-B read-back meaningful.
            base += " -w 800 -h 600"
        # Phase B deliberately omits -w/-h (and every +mat_* override):
        # the startup video mode and convars can then only come from
        # cfg/video.txt (+ config.cfg) read by the engine at startup.
        return base

    def container_tail(phase):
        cpu = "CPU_MHZ=1000 " if ARCH == "x86_64" else ""
        return ("mkdir -p /tmp/runtime-root && chmod 700 /tmp/runtime-root; "
                "Xvfb :99 -screen 0 1024x768x24 > /tmp/xvfb.log 2>&1 & "
                "export DISPLAY=:99 XDG_RUNTIME_DIR=/tmp/runtime-root "
                "LIBGL_ALWAYS_SOFTWARE=1 HOME=/run/home "
                "ALSOFT_DRIVERS=null SDL_AUDIODRIVER=dummy; "
                "for i in $(seq 1 50); do xdpyinfo >/dev/null 2>&1 && break; sleep 0.2; done; "
                "glxinfo 2>/dev/null | grep -E 'OpenGL renderer string|direct rendering'; "
                f"cd /pkg && exec env -u PORTAL2_STEAM_DIR {cpu}"
                "XDG_DATA_HOME=/run/home/.local/share "
                f"./run.sh {game_args(phase)}")

    def launch(phase):
        cname = f"portal2-linux-vid-{RUNID}-{phase}"
        cmd = ["docker", "run", "--rm", "--name", cname, "--memory=3g", "--cpus=4",
               "-v", f"{BASE}:/run", "-v", f"{PKG}:/pkg:ro",
               "-p", f"127.0.0.1:{PORT}:{PORT}", "-w", "/pkg",
               run.IMAGE, "bash", "-c", container_tail(phase)]
        slog = os.path.join(BASE, f"phase{phase}-stdout.log")
        fh = open(slog, "ab", buffering=0)
        log(f"phase {phase}: starting container (pkg ro, map=None) ...")
        proc = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT)
        return proc, fh, cname, slog

    def stop(cname, proc, fh):
        try:
            subprocess.run(["docker", "rm", "-f", cname], capture_output=True, timeout=30)
        except Exception:
            pass
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.wait(timeout=15)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if fh:
            try:
                fh.close()
            except Exception:
                pass

    def renderer_of(slog):
        for _ in range(20):
            try:
                data = open(slog, "rb").read()[-262144:].decode(errors="replace")
                m = re.search(r"OpenGL renderer string:\s*(.+)", data)
                if m:
                    return m.group(1).strip()
            except OSError:
                pass
            time.sleep(0.25)
        return ""

    def snapshot_files(phase):
        """Copy the on-disk evidence files for this phase into the run dir."""
        snap = {}
        for label, path in (("video.txt", VIDEO_TXT), ("videodefaults.txt", VIDEO_DEFAULTS),
                            ("config.cfg", CONFIG_CFG)):
            if os.path.exists(path):
                dst = os.path.join(BASE, f"phase{phase}-{label}")
                shutil.copy2(path, dst)
                snap[label] = {"path": dst, "bytes": os.path.getsize(path)}
            else:
                snap[label] = {"path": None, "bytes": 0}
        results.setdefault("snapshots", {})[f"phase{phase}"] = snap
        return snap

    proc = fh = None
    cname = None
    try:
        results["route"] = ("run.sh-transparent-binfmt" if ARCH == "x86_64" else "run.sh-native")
        # ================= PHASE A: apply through the real launcher =================
        proc, fh, cname, slog = launch("A")
        if not run.wait_port(PORT, cname, proc=proc, timeout=240):
            tail = ""
            try:
                tail = subprocess.run(["docker", "logs", "--tail", "40", cname],
                                      capture_output=True, text=True).stdout or ""
            except Exception:
                pass
            slogtxt = ""
            try:
                slogtxt = open(slog, errors="replace").read()[-4000:]
            except OSError:
                pass
            raise AssertionError(
                f"phase A console port never opened. log tail:\n{slogtxt[-2500:]}\n{tail[-1500:]}")
        results["steps"].append("console-port-A")
        # Mount audit: prove NO retail mount in our container.
        insp = subprocess.run(["docker", "inspect", cname], capture_output=True, text=True)
        mounts = []
        try:
            mounts = [(m.get("Source"), m.get("Destination"), m.get("RW"))
                      for m in json.loads(insp.stdout)[0]["Mounts"]]
        except Exception as e:
            log(f"mount inspect failed: {e}")
        results["mounts"] = mounts
        bad = [m for m in mounts if m[1] == "/retail" or (m[0] and "CrossOver" in m[0])]
        assert not bad, f"retail mount present: {bad}"
        log(f"mounts (no retail): {mounts}")

        rend = renderer_of(slog)
        results["renderer"] = rend
        assert rend and "llvmpipe" in rend.lower(), f"expected llvmpipe, got {rend!r}"
        results["steps"].append("llvmpipe-confirmed")
        log(f"renderer: {rend}")

        console = run.Console(PORT)

        def send(c, timeout=60):
            out = console.query(c, timeout=timeout)
            transcript.append(f">>> {c}\n{out}")
            log(f"  console: {c[:100]}")
            return out

        def alive():
            return proc.poll() is None

        # Menu gate: the real main menu must be up before we drive
        # settings (same gate as tools/tests/linux/run.py --check menu).
        # x86_64 emulation is far slower to first menu than native ARM64
        # (prior validator: one 586s session), so it gets the longer
        # budget the phase-B gate already uses. Same panels required.
        time.sleep(3)
        deadline = time.monotonic() + (300 if ARCH == "x86_64" else 180)
        missing = list(run.MENU_REQUIRED)
        menu_out = ""
        while missing and time.monotonic() < deadline:
            if not alive():
                raise AssertionError(f"game exited at menu (code {proc.returncode})")
            try:
                send("gameui_activate", timeout=15)
                menu_out = send("vgui_dump_panels visible", timeout=30)
            except Exception:
                menu_out = ""
            missing = run.missing_menu_panels(menu_out)
            if missing:
                time.sleep(0.5)
        assert not missing, f"main menu incomplete; missing {missing}: {menu_out[-800:]}"
        results["steps"].append("menu-ui-visible")
        comp("menu_phaseA", True)

        # Baseline (pre-apply) read-back: proves the query path works and
        # gives the before picture. mat_configcurrent needs the material
        # system config; query the convars as well.
        base_out = send("mat_configcurrent", timeout=30)
        results["baseline_mat_configcurrent"] = base_out[-2000:]
        base_vals = {}
        for name in APPLY_CONVARS:
            v, _ = query_convar(send, name)
            base_vals[name] = v
        results["baseline_convars"] = base_vals
        log(f"baseline convars: {base_vals}")

        # Withheld baseline video.txt (engine-seeded at startup): record
        # what the engine itself created before any apply.
        pre = parse_kv_file(VIDEO_TXT)
        results["video_txt_before_apply"] = pre
        log(f"video.txt before apply: {pre}")

        # ---- The ApplyChanges sequence, verbatim engine commands ----
        # Advanced-panel convars first (vadvancedvideo.cpp ApplyChanges
        # sets them via CGameUIConVarRef, i.e. plain convar sets), then
        # the basic panel's sequence (vvideo.cpp ApplyChanges):
        #   mat_setvideomode ... ; mat_savechanges ; host_writeconfig_ss 0
        # plus the panel's own UpdateCurrentVideoConfig call, which
        # mat_savechanges already performs engine-side
        # (WriteMaterialSystemConfigToRegistry). Sending the commands in
        # this order is the panel's apply; nothing here is game code.
        for name, val in APPLY_CONVARS.items():
            send(f"{name} {val}", timeout=30)
        send(f"mat_setvideomode {APPLY_W} {APPLY_H} {APPLY_WINDOWED} {APPLY_NOBORDER}",
             timeout=60)
        time.sleep(2)
        send("mat_savechanges", timeout=60)
        time.sleep(1)
        send("host_writeconfig_ss 0", timeout=60)
        time.sleep(2)
        results["steps"].append("apply-sequence-sent")

        post_cfg = send("mat_configcurrent", timeout=30)
        results["postapply_mat_configcurrent"] = post_cfg[-2000:]
        log(f"post-apply mat_configcurrent:\n{post_cfg}")
        # Screenshot of the (still running) session for the record.
        send("jpeg vid_phaseA 90", timeout=30)
        shot = os.path.join(RUN_DIR, "portal2/screenshots/vid_phaseA.jpg")
        if run.wait_screenshot(shot, timeout=60):
            dst = os.path.join(BASE, f"vid_phaseA-{RUNID}.jpg")
            shutil.copy2(shot, dst)
            results.setdefault("screenshots", {})["phaseA"] = {"path": dst, "bytes": os.path.getsize(shot)}
            results["steps"].append("screenshot-phaseA")
        else:
            log("phase A screenshot missing/trivial (non-gating)")

        try:
            send("quit", timeout=10)
        except Exception:
            pass
        stop(cname, proc, fh)
        proc = fh = None
        results["steps"].append("phaseA-quit")
        snapshot_files("A")

        # ---- Phase-A on-disk verdicts ----
        kvA = parse_kv_file(VIDEO_TXT)
        cfgA = parse_config_cfg(CONFIG_CFG)
        results["video_txt_phaseA"] = kvA
        results["config_cfg_phaseA_video_keys"] = {
            k: cfgA[k] for k in APPLY_CONVARS if k in cfgA}
        w_ok = kvA.get("setting.defaultres") == str(APPLY_W)
        h_ok = kvA.get("setting.defaultresheight") == str(APPLY_H)
        fs_ok = kvA.get("setting.fullscreen") == ("0" if APPLY_WINDOWED else "1")
        nb_ok = kvA.get("setting.nowindowborder") == str(APPLY_NOBORDER)
        comp("video_txt_resolution_phaseA", w_ok and h_ok,
             f"defaultres={kvA.get('setting.defaultres')} defaultresheight={kvA.get('setting.defaultresheight')}")
        comp("video_txt_windowed_phaseA", fs_ok and nb_ok,
             f"fullscreen={kvA.get('setting.fullscreen')} nowindowborder={kvA.get('setting.nowindowborder')}")
        convar_ok = True
        detail = []
        for name, val in APPLY_CONVARS.items():
            got = kvA.get(f"setting.{name}")
            # mat_monitorgamma is stored as a float string; compare numerically.
            if name == "mat_monitorgamma":
                ok = got is not None and abs(float(got) - float(val)) < 1e-4
            else:
                ok = got == val
            convar_ok = convar_ok and ok
            detail.append(f"{name}={got!r}(want {val!r})")
        comp("video_txt_convars_phaseA", convar_ok, "; ".join(detail))
        # config.cfg holds only FCVAR_ARCHIVE convars (Host_WriteConfiguration
        # -> WriteVariables): of the panel's saved set only mat_monitorgamma
        # is archived; the rest persist via cfg/video.txt above. Require
        # exactly that archived subset to be present with applied values,
        # and record the full set either way (reported, never hidden).
        archived = [k for k in APPLY_CONVARS if k in cfgA]
        arch_ok = archived == ["mat_monitorgamma"] and cfgA.get("mat_monitorgamma", "") in ("1.800000", "1.8")
        comp("config_cfg_phaseA", arch_ok,
             f"archived keys present: {archived} (only FCVAR_ARCHIVE convars "
             f"are written; the video.txt set above is the persistence path)")

        # Read-only contract for phase A: package tree must be unchanged.
        # (Full-tree hash is expensive on ~12GB private trees; this is the
        # default package, and the check is: no cfg/video.txt or config
        # materialized inside /pkg, and run.sh's own links point at the
        # user-data tree. The mount itself is :ro, asserted above.)
        leak = []
        for rel in ("update/cfg/video.txt", "portal2/cfg/config.cfg"):
            if os.path.exists(os.path.join(PKG, rel)):
                leak.append(rel)
        # Tightened per review: not just "mounts recorded" -- the /pkg
        # mount itself must be present and read-only (docker RW false).
        pkg_ro = [m for m in results.get("mounts", [])
                  if m[1] == "/pkg" and m[2] in (False, "ro", "false")]
        comp("pkg_readonly_phaseA", not leak and bool(pkg_ro),
             f"leaks={leak} pkg_ro={pkg_ro}")

        # ================= PHASE B: restart, re-read =================
        refusal = run.host_guards() or run.check_ports_free()
        if refusal:
            raise AssertionError(f"REFUSED phase B: {refusal}")
        proc, fh, cname, slogB = launch("B")
        if not run.wait_port(PORT, cname, proc=proc, timeout=240):
            raise AssertionError("phase B console port never opened")
        results["steps"].append("console-port-B")
        console = run.Console(PORT)

        def sendB(c, timeout=60):
            out = console.query(c, timeout=timeout)
            transcript.append(f"[B] >>> {c}\n{out}")
            log(f"  [B] console: {c[:100]}")
            return out

        def aliveB():
            return proc.poll() is None

        time.sleep(3)
        # Read the re-applied config FIRST, before the menu gate. Under
        # x86_64 emulation the phase-B menu dump can return empty for
        # minutes while the engine is alive and answering other commands
        # (observed twice: gameui_activate + dump never completed a panel
        # line, yet mat_configcurrent/convar queries would have answered).
        # The restart proof is the read-back; the menu gate below still
        # has to pass, but a slow dump must not mask the read-back.
        cfgB_out = ""
        deadline = time.monotonic() + (180 if ARCH == "x86_64" else 120)
        while time.monotonic() < deadline:
            if not aliveB():
                raise AssertionError(f"game exited at phase-B read-back (code {proc.returncode})")
            try:
                cfgB_out = sendB("mat_configcurrent", timeout=30)
                if "width:" in cfgB_out:
                    break
            except Exception:
                cfgB_out = ""
            time.sleep(0.5)
        assert "width:" in cfgB_out, f"phase B mat_configcurrent never answered: {cfgB_out[-800:]}"
        results["steps"].append("phaseB-config-read")
        # Durable record: the menu gate below may still time out (x86_64
        # emulation); a recorded early read must survive that verdict.
        results["phaseB_mat_configcurrent_early"] = cfgB_out.strip()[:2000]
        log(f"phase B mat_configcurrent (early):\n{cfgB_out}")

        # Menu gate (proves this relaunch really reached the UI).
        deadline = time.monotonic() + (300 if ARCH == "x86_64" else 240)
        missing = list(run.MENU_REQUIRED)
        menu_out = ""
        while missing and time.monotonic() < deadline:
            if not aliveB():
                raise AssertionError(f"game exited at menu B (code {proc.returncode})")
            try:
                sendB("gameui_activate", timeout=15)
                menu_out = sendB("vgui_dump_panels visible", timeout=30)
            except Exception:
                menu_out = ""
            missing = run.missing_menu_panels(menu_out)
            if missing:
                time.sleep(0.5)
        assert not missing, f"phase B menu incomplete; missing {missing}"
        results["steps"].append("menu-ui-visible-B")
        comp("menu_phaseB", True)

        cfgB_out = sendB("mat_configcurrent", timeout=30)
        results["phaseB_mat_configcurrent"] = cfgB_out[-2000:]
        log(f"phase B mat_configcurrent:\n{cfgB_out}")
        mw = re.search(r"width:\s*(-?\d+)", cfgB_out)
        mh = re.search(r"height:\s*(-?\d+)", cfgB_out)
        mwin = re.search(r"MATSYS_VIDCFG_FLAGS_WINDOWED:\s*(\w+)", cfgB_out)
        b_w = int(mw.group(1)) if mw else None
        b_h = int(mh.group(1)) if mh else None
        b_win = (mwin.group(1).lower() == "true") if mwin else None
        comp("restart_mode_reapplied", b_w == APPLY_W and b_h == APPLY_H and b_win == bool(APPLY_WINDOWED),
             f"width={b_w} height={b_h} windowed={b_win}")

        b_vals = {}
        for name in APPLY_CONVARS:
            v, _ = query_convar(sendB, name)
            b_vals[name] = v
        results["phaseB_convars"] = b_vals
        log(f"phase B convars: {b_vals}")
        convar_ok = True
        detail = []
        for name, val in APPLY_CONVARS.items():
            got = b_vals.get(name, "")
            if name == "mat_monitorgamma":
                try:
                    ok = abs(float(got) - float(val)) < 1e-4
                except (TypeError, ValueError):
                    ok = False
            else:
                ok = got == val
            convar_ok = convar_ok and ok
            detail.append(f"{name}={got!r}(want {val!r})")
        comp("restart_convars_reapplied", convar_ok, "; ".join(detail))
        # The applied values must differ from the recorded baseline for
        # at least the discriminating convars, proving phase B read the
        # persisted files rather than engine defaults that coincide.
        changed = [k for k in APPLY_CONVARS
                   if base_vals.get(k) != APPLY_CONVARS[k] and b_vals.get(k) == APPLY_CONVARS[k]]
        results["discriminating_convars"] = changed
        comp("restart_readback_discriminates", len(changed) >= 4,
             f"baseline->applied proven for: {changed}")

        sendB("jpeg vid_phaseB 90", timeout=30)
        shotB = os.path.join(RUN_DIR, "portal2/screenshots/vid_phaseB.jpg")
        if run.wait_screenshot(shotB, timeout=60):
            dst = os.path.join(BASE, f"vid_phaseB-{RUNID}.jpg")
            shutil.copy2(shotB, dst)
            results.setdefault("screenshots", {})["phaseB"] = {"path": dst, "bytes": os.path.getsize(shotB)}
            results["steps"].append("screenshot-phaseB")

        try:
            sendB("quit", timeout=10)
        except Exception:
            pass
        stop(cname, proc, fh)
        proc = fh = None
        results["steps"].append("phaseB-quit")
        snapshot_files("B")

        kvB = parse_kv_file(VIDEO_TXT)
        results["video_txt_phaseB"] = kvB
        comp("video_txt_survives_restart",
             kvB.get("setting.defaultres") == str(APPLY_W)
             and kvB.get("setting.defaultresheight") == str(APPLY_H),
             f"defaultres={kvB.get('setting.defaultres')} defaultresheight={kvB.get('setting.defaultresheight')}")

        # Runtime-links audit: run.sh must record the bundled/default
        # retail source and every link must stay in the user-data tree
        # or the package (container paths /pkg/...).
        links_file = os.path.join(DATA_DIR, "runtime-links.txt")
        links_txt = open(links_file, errors="replace").read() if os.path.exists(links_file) else ""
        results["retail_content_line"] = next(
            (l for l in links_txt.splitlines() if l.startswith("Retail content:")), "")
        host_links = []
        for cur, dirs, names in os.walk(RUN_DIR):
            for n in dirs + names:
                p = os.path.join(cur, n)
                if os.path.islink(p):
                    host_links.append((os.path.relpath(p, RUN_DIR), os.readlink(p)))
        results["runtime_link_count"] = len(host_links)
        outside = [(r, t) for r, t in host_links
                   if not t.startswith("/pkg")
                   # run.sh legitimately links portal2/SAVE into the
                   # user-data tree; that one target is expected.
                   and r != "portal2/SAVE"]
        results["runtime_links_outside_pkg"] = outside[:10]
        comp("runtime_links_contained", not outside,
             f"links={len(host_links)} outside={outside[:3]}")

        leak = []
        for rel in ("update/cfg/video.txt", "portal2/cfg/config.cfg"):
            if os.path.exists(os.path.join(PKG, rel)):
                leak.append(rel)
        comp("pkg_readonly_phaseB", not leak, f"leaks={leak}")

        verdict_ok = all(c["ok"] for c in results["components"].values())
        results["verdict"] = "PASS" if verdict_ok else "FAIL"
    except KeyboardInterrupt:
        log("interrupted")
        results["verdict"] = "FAIL"
    except Exception as e:
        log(f"ERROR: {e}")
        results["error"] = str(e)[-3000:]
        results["verdict"] = "FAIL"
    finally:
        if proc is not None or cname:
            stop(cname, proc, fh)
        write_results()
        log(f"verdict: {results.get('verdict', 'FAIL')}  evidence: {RESULTS}")
        if not args.keep_pkg and os.path.isdir(PKG):
            shutil.rmtree(PKG, ignore_errors=True)
            log(f"removed relocated pkg copy {PKG}")
    return 0 if results.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())

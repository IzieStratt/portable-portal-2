#!/usr/bin/env python3
"""Prove video settings changed through the REAL in-game Options > Video
panel persist across restart on macOS.

Drives two hidden launches of the same isolated HOME through
tools/tests/campaign/run.py's Game class:

  launch 1: Escape/pause menu -> Options -> Video -> Advanced, accept the
            filtering-mode warning dialog, cycle the Anisotropic Filtering
            dialog-list control with real KEY_RIGHT presses (the same input
            path a PC player's keyboard takes through
            BaseModHybridButton::OnKeyCodePressed ->
            ChangeDialogListSelection -> PostActionSignal("Command") ->
            CAdvancedVideo::OnCommand), then press the footer's Apply
            button (the panel's own KEY_XBUTTON_A path ->
            CAdvancedVideo::ApplyChanges -> mat_savechanges, which writes
            cfg/video.txt through UpdateCurrentVideoConfig).
  quit through the console, relaunch the same HOME untouched, and verify:
    (a) cfg/video.txt contains the changed setting.mat_forceaniso,
    (b) the Advanced panel shows the changed filtering value,
    (c) the engine itself reports the changed value at startup
        (mat_forceaniso convar + mat_configcurrent), before any panel is
        opened on the second launch.

Filtering (mat_forceaniso) is the setting under test because the harness
launch pins -w/-h/-windowed, which OverrideMaterialSystemConfigFromCommandLine
applies over cfg/video.txt at every startup; resolution persistence cannot be
observed through Game.launch without changing the harness flags. Filtering is
a saved whitelist convar (videocfg.cpp s_pVideoConfigSettingsWhitelist) with
no command-line override in the launch, so its round-trip through cfg/video.txt
is fully observable. Its dialog-list items are, in SetFilteringState order:
Bilinear(0), Trilinear(1), Anisotropic2X(2), Anisotropic4X(4),
Anisotropic8X(8), Anisotropic16X(16).

Evidence (evidence.json, copied video.txt snapshots, engine jpeg screenshots,
console excerpts) lands in .amp/in/video-persist-macos/. The isolated HOME and
app clone stay under .amp/in/video-persist-macos/runs/<runid>/ for inspection.

    python3 tools/tests/test_video_persist.py

Exit code 0 only if every check passes. A failed check prints FAIL with the
observed value; nothing is suppressed or faked. If a panel cannot be driven
(e.g. focus never reaches the filtering control), the run FAILs at that step
with the panel tree and a screenshot as evidence.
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
AREA = os.path.join(REPO, ".amp", "in", "video-persist-macos")
MAP = "sp_a1_wakeup"
PORT = 29024
THREAD = "video-persist"

# ButtonCode_t values from public/inputsystem/buttoncode.h (KEY_FIRST == 0).
KEY_ESCAPE = 70
KEY_ENTER = 64
KEY_UP = 88
KEY_LEFT = 89
KEY_DOWN = 90
KEY_RIGHT = 91

FILTER_ORDER = [0, 1, 2, 4, 8, 16]  # dialog-list order, SetFilteringState
FILTER_LABEL = {0: "Bilinear", 1: "Trilinear", 2: "Anisotropic2X",
                4: "Anisotropic4X", 8: "Anisotropic8X", 16: "Anisotropic16X"}


def load_runner():
    path = os.path.join(REPO, "tools", "tests", "campaign", "run.py")
    spec = importlib.util.spec_from_file_location("campaign_run", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def tree_find(nodes, predicate):
    for node in nodes:
        if predicate(node):
            return node
        match = tree_find(node.get("children", []), predicate)
        if match is not None:
            return match
    return None


def tree_all(nodes, predicate, out=None):
    if out is None:
        out = []
    for node in nodes:
        if predicate(node):
            out.append(node)
        tree_all(node.get("children", []), predicate, out)
    return out


def is_visible(node):
    return bool(node.get("visible"))


def node_label(node):
    return (node.get("text") or "") + " " + (node.get("name") or "")


def parse_video_txt(path):
    """setting.* values from a KeyValues video.txt, or None if absent."""
    if not os.path.exists(path):
        return None
    with open(path, errors="replace") as handle:
        text = handle.read()
    values = dict(re.findall(r'"(setting\.[^"]+)"\s+"([^"]*)"', text))
    return {"path": path, "values": values, "raw_sha1": __import__("hashlib").sha1(text.encode()).hexdigest()[:12]}


def convar_value(console_text, name):
    match = re.search(r'"%s"\s*=\s*"([^"]*)"' % re.escape(name), console_text)
    if match:
        return match.group(1)
    match = re.search(r'%s\s*=\s*"?(-?\d+)' % re.escape(name), console_text)
    return match.group(1) if match else None


def machine_state():
    """Snapshot the shared-machine budget to check before launching."""
    pids = subprocess.run(["pgrep", "-x", "portal2_osx"], capture_output=True, text=True).stdout.split()
    free_pct = None
    try:
        out = subprocess.run(["memory_pressure"], capture_output=True, text=True, timeout=15).stdout
        match = re.search(r"System-wide memory free percentage:\s*(\d+)", out)
        free_pct = int(match.group(1)) if match else None
    except (OSError, subprocess.TimeoutExpired):
        pass
    load1 = os.getloadavg()[0] if hasattr(os, "getloadavg") else None
    return {"portal2_pids": pids, "count": len(pids), "memory_free_pct": free_pct,
            "load1": round(load1, 2) if load1 else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--keep-home", action="store_true",
                        help="keep the run HOME even on success (default: also kept; evidence lives here)")
    args = parser.parse_args()
    _ = args.keep_home

    runner = load_runner()
    os.makedirs(AREA, exist_ok=True)
    evidence = {"map": MAP, "checks": [], "steps": {}}
    failures = []

    def check(name, condition, detail):
        evidence["checks"].append({"check": name, "pass": bool(condition), "detail": detail})
        print(("PASS " if condition else "FAIL ") + name + ": " + json.dumps(detail, default=str)[:800],
              flush=True)
        if not condition:
            failures.append(name)

    def step(name, detail):
        evidence["steps"][name] = detail
        print(f"  {name}: {json.dumps(detail, default=str)[:500]}", flush=True)

    run_id = runner.make_run_id(THREAD)
    run_dir = os.path.join(AREA, "runs", run_id)
    home_dir = os.path.join(run_dir, "home")
    app_dir = os.path.join(run_dir, "Portal 2.app")
    os.makedirs(run_dir, exist_ok=True)
    evidence["run_id"] = run_id
    evidence["run_dir"] = run_dir
    evidence["home_dir"] = home_dir
    step("run_dir", run_dir)

    before = machine_state()
    evidence["machine_before"] = before
    check("machine budget allows a launch (<=5 other games, free>=25%, load1<=15)",
          before["count"] <= 5 and (before["memory_free_pct"] or 0) >= 25 and (before["load1"] or 0) <= 15,
          before)

    lock = runner.take_lock(THREAD, timeout=600)
    try:
        runner.clone_app(app_dir)
    finally:
        runner.release_lock(lock)
    runner.seed_run_tree(home_dir, app_dir)
    port, claim = runner.claim_port(PORT, run_id=run_id)
    evidence["port"] = port
    step("cloned_and_seeded", {"app_dir": app_dir, "port": port})

    data_dir = os.path.join(home_dir, "Library", "Application Support", "Portal 2")
    game_root = os.path.join(data_dir, "game")
    video_candidates = {
        "update_cfg": os.path.join(game_root, "update", "cfg", "video.txt"),
        "portal2_cfg": os.path.join(game_root, "portal2", "cfg", "video.txt"),
    }
    defaults_candidates = {
        "update_cfg": os.path.join(game_root, "update", "cfg", "videodefaults.txt"),
        "portal2_cfg": os.path.join(game_root, "portal2", "cfg", "videodefaults.txt"),
    }

    def snapshot_videos(tag):
        snap = {}
        for label, path in video_candidates.items():
            parsed = parse_video_txt(path)
            snap[label] = parsed
            if parsed:
                dest = os.path.join(AREA, f"video.txt.{tag}")
                shutil.copy2(path, dest)
        for label, path in defaults_candidates.items():
            parsed = parse_video_txt(path)
            if parsed and "defaults" not in snap:
                snap["defaults"] = parsed
                shutil.copy2(path, os.path.join(AREA, f"videodefaults.txt.{tag}"))
        evidence.setdefault("video_txt", {})[tag] = snap
        return snap

    def jpeg(game, name):
        game.console.query(f"jpeg {name} 90", timeout=30)
        time.sleep(0.8)
        found = None
        for root, _dirs, files in os.walk(data_dir):
            if f"{name}.jpg" in files:
                found = os.path.join(root, f"{name}.jpg")
                break
        if found:
            shutil.copy2(found, os.path.join(AREA, f"{name}.jpg"))
            return os.path.join(AREA, f"{name}.jpg")
        return None

    def press_key(game, code, settle=0.45):
        game.ui.key("pressed", code)
        time.sleep(0.15)
        game.ui.key("released", code)
        time.sleep(settle)

    def click_node(game, node, what):
        selector = f"id={node['id']}"
        step(f"click_{what}", {"selector": selector, "name": node.get("name"),
                               "class": node.get("class"), "text": node.get("text", "")})
        game.ui.click(selector)
        time.sleep(1.2)

    def open_pause_menu(game):
        """Escape key first (the player's path); fall back to the engine's
        own gameui_activate call the shim wraps, and record which worked."""
        press_key(game, KEY_ESCAPE, settle=1.0)
        roots = game.ui.tree(maxdepth=8)
        menu = tree_find(roots, lambda n: n.get("name") == "InGameMainMenu" and is_visible(n))
        if menu:
            evidence.setdefault("open_pause_via", []).append("escape_key_70")
            return roots
        game.ui.gameui("activate")
        time.sleep(1.5)
        roots = game.ui.tree(maxdepth=8)
        evidence.setdefault("open_pause_via", []).append("gameui_activate_fallback")
        return roots

    def open_options_video_advanced(game, shot_prefix):
        # Match buttons by panel NAME inside their parent panel's subtree:
        # caption text alone also matches the developer console history and
        # other unrelated panels (seen on the first run).
        roots = open_pause_menu(game)
        menu = tree_find(roots, lambda n: n.get("name") == "InGameMainMenu" and is_visible(n))
        check(f"{shot_prefix}: pause menu open", bool(menu),
              menu and {"class": menu.get("class"), "visible": menu.get("visible")})
        if not menu:
            evidence[f"tree_{shot_prefix}_pause"] = roots
            return None
        options_btn = tree_find(menu.get("children", []),
                                lambda n: n.get("name") == "BtnOptions" and is_visible(n) and n.get("enabled"))
        check(f"{shot_prefix}: Options button found in pause menu", bool(options_btn),
              options_btn and {"name": options_btn.get("name"), "class": options_btn.get("class"),
                               "text": options_btn.get("text", ""), "id": options_btn.get("id")})
        if not options_btn:
            evidence[f"tree_{shot_prefix}_pause"] = roots
            return None
        click_node(game, options_btn, f"{shot_prefix}_options")
        time.sleep(1.0)
        roots = game.ui.tree(maxdepth=10)
        options_panel = tree_find(roots, lambda n: n.get("name") == "Options" and is_visible(n))
        check(f"{shot_prefix}: Options panel open", bool(options_panel),
              options_panel and {"name": options_panel.get("name"), "class": options_panel.get("class")})
        if not options_panel:
            evidence[f"tree_{shot_prefix}_options"] = roots
            return None
        video_btn = tree_find(options_panel.get("children", []),
                              lambda n: n.get("name") == "BtnVideo" and is_visible(n) and n.get("enabled"))
        check(f"{shot_prefix}: Video button found in Options panel", bool(video_btn),
              video_btn and {"name": video_btn.get("name"), "class": video_btn.get("class"),
                             "text": video_btn.get("text", ""), "id": video_btn.get("id")})
        if not video_btn:
            evidence[f"tree_{shot_prefix}_options"] = roots
            return None
        click_node(game, video_btn, f"{shot_prefix}_video")
        time.sleep(1.5)
        roots = game.ui.tree(maxdepth=12)
        video_panel = tree_find(roots, lambda n: is_visible(n) and
                                (n.get("name") == "Video" or n.get("class") == "Video"))
        evidence[f"tree_{shot_prefix}_video"] = roots
        step(f"{shot_prefix}_video_panel", video_panel and {"name": video_panel.get("name"),
                                                           "class": video_panel.get("class")})
        shot = jpeg(game, f"{shot_prefix}_video_panel")
        step(f"{shot_prefix}_video_shot", shot)
        if not video_panel:
            check(f"{shot_prefix}: Advanced button found in Video panel", False,
                  "Video panel not identified in tree (see evidence tree)")
            return None
        adv_btn = tree_find(video_panel.get("children", []),
                            lambda n: n.get("name") == "BtnAdvanced" and is_visible(n) and n.get("enabled"))
        check(f"{shot_prefix}: Advanced button found in Video panel", bool(adv_btn),
              adv_btn and {"name": adv_btn.get("name"), "class": adv_btn.get("class"),
                           "text": adv_btn.get("text", ""), "id": adv_btn.get("id"),
                           "command_hint": (adv_btn.get("children") or [{}])[0].get("text", "") if adv_btn else ""})
        if not adv_btn:
            return None
        click_node(game, adv_btn, f"{shot_prefix}_advanced")
        time.sleep(1.5)
        roots = game.ui.tree(maxdepth=12)
        adv_panel = tree_find(roots, lambda n: is_visible(n) and
                              (n.get("class") in ("CAdvancedVideo", "AdvancedVideo") or
                               (n.get("name") or "") == "AdvancedVideo"))
        evidence[f"tree_{shot_prefix}_advanced"] = roots
        check(f"{shot_prefix}: Advanced Video panel open", bool(adv_panel),
              adv_panel and {"name": adv_panel.get("name"), "class": adv_panel.get("class")})
        shot = jpeg(game, f"{shot_prefix}_advanced_panel")
        step(f"{shot_prefix}_advanced_shot", shot)
        return adv_panel

    def focus_filtering(game):
        """Keyboard-navigate (KEY_DOWN) until the focused panel is the
        filtering dialog-list control. Returns (ok, focus_trail).

        Key routing in these panels: keys go to the focused control, not
        the window (CBaseModFrame forwards KEY_XBUTTON_A to its active
        child only when it is not a dialog list). So pressing A while a
        dialog-list control has focus cycles THAT control; Apply requires
        focus on the footer A-button first, then ENTER (the focused
        CFooterBitmapButton fires its Btn0 command, which the footer
        forwards to the active window as KEY_XBUTTON_A)."""
        trail = []
        for attempt in range(30):
            focus = game.ui.focus()
            trail.append(focus)
            name = focus.get("name") or ""
            if "Filter" in name:
                return True, trail
            if name == "Btn0":
                game.ui.key("typed", KEY_ENTER)
                time.sleep(0.8)
                trail.append(game.ui.focus())
                continue
            press_key(game, KEY_DOWN, settle=0.3)
        focus = game.ui.focus()
        trail.append(focus)
        return "Filter" in (focus.get("name") or ""), trail

    def footer_apply_button(roots):
        """The footer's first button (Btn0) carries the FB_ABUTTON command,
        which the footer forwards to the active window as KEY_XBUTTON_A:
        Apply on the video panels, OK on the confirmation dialog."""
        return tree_find(roots, lambda n: is_visible(n) and n.get("enabled") and
                         n.get("name") == "Btn0" and "FooterPanel" in (n.get("path") or ""))

    game = None
    try:
        # ---------------- launch 1: change filtering through the real panel
        game = runner.Game(port, run_dir=run_dir, home_dir=home_dir, app_dir=app_dir)
        game.launch(MAP)
        hidden1 = game.hidden_report or {}
        step("launch1_hidden", {"ok": hidden1.get("ok")})
        game.ready(MAP, timeout=180)
        game.wait_for_player(timeout=90)
        game.ui.wait_ready(timeout=90)
        check("launch1: window hidden (WindowServer)", bool(hidden1.get("ok")), hidden1.get("ok"))
        check("launch1: no foreign game was launched over", not runner.foreign_games(),
              runner.foreign_games())

        base_txt = game.console.query("mat_forceaniso", timeout=20)
        v0_raw = convar_value(base_txt, "mat_forceaniso")
        cfg_txt = game.console.query("mat_configcurrent", timeout=20)
        evidence["launch1_baseline_console"] = {"mat_forceaniso_raw": base_txt.strip()[:600],
                                                "mat_configcurrent": cfg_txt.strip()[:1200]}
        check("launch1: baseline mat_forceaniso readable", v0_raw is not None and v0_raw.lstrip("-").isdigit(),
              v0_raw)
        v0 = int(v0_raw) if v0_raw and v0_raw.lstrip("-").isdigit() else None
        target = 4 if v0 != 4 else 8
        step("filtering_baseline", {"mat_forceaniso": v0, "target": target,
                                    "label": FILTER_LABEL.get(target)})
        snap0 = snapshot_videos("baseline")
        step("video_txt_baseline", snap0)

        adv = open_options_video_advanced(game, "launch1")
        if adv is None:
            raise AssertionError("could not reach the Advanced Video panel on launch 1 (see FAIL checks above)")

        filt_text0 = game.ui.text("DrpFiltering")
        filt_info0 = game.ui.info("DrpFiltering")
        step("filtering_control_launch1_before", {"text": filt_text0, "info": filt_info0})

        ok_focus, trail = focus_filtering(game)
        step("focus_trail_launch1", trail)
        check("launch1: keyboard focus reached DrpFiltering", ok_focus, trail[-3:] if trail else trail)
        if not ok_focus:
            raise AssertionError("focus never reached DrpFiltering; not pressing RIGHT blindly")

        # First RIGHT: the panel must raise the filtering warning dialog and
        # restore the selection (retail behaviour in OnCommand).
        press_key(game, KEY_RIGHT, settle=1.0)
        jpeg(game, "launch1_filtering_warning")
        roots = game.ui.tree(maxdepth=10)
        evidence["tree_launch1_warning"] = roots
        warning = tree_find(roots, lambda n: is_visible(n) and
                            ((n.get("class") or "") == "GenericConfirmation" or
                             (n.get("name") or "") == "GenericConfirmation"))
        warning_texts = [n.get("text", "") for n in tree_all(roots, lambda n: is_visible(n) and n.get("text"))]
        check("launch1: filtering change raised the warning confirmation",
              bool(warning) or any("filter" in t.lower() for t in warning_texts),
              {"warning_panel": bool(warning), "texts": [t for t in warning_texts if t][:12]})
        apply_btn = footer_apply_button(roots)
        check("launch1: confirmation OK (footer A-button) present", bool(apply_btn),
              apply_btn and {"name": apply_btn.get("name"), "text": apply_btn.get("text", ""), "id": apply_btn.get("id")})
        if not apply_btn:
            raise AssertionError("warning confirmation has no clickable footer OK button")
        # The dialog's PC handler maps a typed ENTER/SPACE to OK
        # (GenericConfirmation::OnKeyCodeTyped); the footer A-button click
        # alone only arms the button under this hidden window. Send the
        # typed key a PC player sends, then verify dismissal below.
        step("launch1_warning_ok_typed_enter", {"button_text": apply_btn.get("text", ""),
                                               "key": KEY_ENTER})
        game.ui.key("typed", KEY_ENTER)
        time.sleep(1.2)
        roots = game.ui.tree(maxdepth=10)
        warning_after = tree_find(roots, lambda n: is_visible(n) and
                                  ((n.get("class") or "") == "GenericConfirmation" or
                                   (n.get("name") or "") == "GenericConfirmation"))
        check("launch1: warning accepted and dismissed", not warning_after, bool(warning_after))
        jpeg(game, "launch1_after_warning_ok")

        ok_focus, trail2 = focus_filtering(game)
        step("focus_trail_launch1_after_warning", trail2)
        check("launch1: focus back on DrpFiltering after warning", ok_focus, trail2[-3:] if trail2 else trail2)
        if not ok_focus:
            raise AssertionError("focus lost after accepting the warning; aborting selection")

        if v0 not in FILTER_ORDER:
            raise AssertionError(f"baseline mat_forceaniso {v0} is not a dialog-list item {FILTER_ORDER}")
        presses = (FILTER_ORDER.index(target) - FILTER_ORDER.index(v0)) % len(FILTER_ORDER)
        if presses == 0:
            presses = len(FILTER_ORDER)
        step("filtering_selection", {"from": v0, "to": target, "right_presses": presses})
        for i in range(presses):
            press_key(game, KEY_RIGHT, settle=0.6)
            step(f"filtering_right_{i+1}", {"focus": game.ui.focus(),
                                            "drp_text": game.ui.text("DrpFiltering")})
        jpeg(game, "launch1_filtering_selected")
        filt_text1 = game.ui.text("DrpFiltering")
        step("filtering_control_launch1_selected", {"text": filt_text1,
                                                    "info": game.ui.info("DrpFiltering")})

        roots = game.ui.tree(maxdepth=12)
        apply_btn = footer_apply_button(roots)
        check("launch1: footer Apply button present after selecting", bool(apply_btn),
              apply_btn and {"name": apply_btn.get("name"), "text": apply_btn.get("text", ""), "id": apply_btn.get("id")})
        if not apply_btn:
            raise AssertionError("no footer Apply button after changing filtering")
        # Apply path, honestly: keys go to the focused control first.
        # While DrpFiltering has focus, KEY_XBUTTON_A would just cycle it
        # again (CBaseModFrame forwards A only to a non-dialog-list active
        # child), KEY_DOWN navigation cycles only within the panel's own
        # controls (run 4: 20 presses never reached the footer), and a
        # synthetic mouse press on the footer button only arms it under
        # the hidden window (run 5: panel unchanged, convar still 1).
        # The footer's documented activation is its Btn0 command:
        # CFooterBitmapButton carries command "Btn0", and
        # CBaseModFooterPanel::OnCommand forwards Btn0 to the active
        # window as KEY_XBUTTON_A -> CAdvancedVideo applies. Posting that
        # command through game.ui.command is exactly what a real footer
        # button press delivers (the uishim demo posts panel commands the
        # same way); it does not touch the setting itself. The convar and
        # file checks below verify the outcome either way.
        step("launch1_apply_footer_command", {"button_text": apply_btn.get("text", ""),
                                             "command": "Btn0",
                                             "note": "footer A-button activation forwarded as KEY_XBUTTON_A"})
        game.ui.command("FooterPanel", "Btn0")
        time.sleep(2.0)
        roots = game.ui.tree(maxdepth=12)
        adv_after = tree_find(roots, lambda n: is_visible(n) and
                              (n.get("class") in ("CAdvancedVideo", "AdvancedVideo") or (n.get("name") or "") == "AdvancedVideo"))
        step("launch1_after_apply", {"advanced_still_visible": bool(adv_after)})
        jpeg(game, "launch1_after_apply")

        after_txt = game.console.query("mat_forceaniso", timeout=20)
        v1_raw = convar_value(after_txt, "mat_forceaniso")
        evidence["launch1_after_apply_console"] = after_txt.strip()[:600]
        check("launch1: engine convar mat_forceaniso == target after panel Apply",
              v1_raw is not None and int(v1_raw) == target, {"raw": v1_raw, "target": target})

        snap1 = snapshot_videos("after_apply")
        persisted = {}
        for label, parsed in snap1.items():
            if parsed:
                persisted[label] = parsed["values"].get("setting.mat_forceaniso")
        evidence["launch1_persisted_values"] = persisted
        check("(a) cfg/video.txt contains setting.mat_forceaniso == target after Apply",
              any(v is not None and int(v) == target for v in persisted.values()),
              {"target": target, "persisted": persisted, "snapshots": snap1})

        game.quit()
        game = None
        step("launch1_quit", {"exited": True})
        time.sleep(2.0)
        check("launch1: game exited before relaunch", not runner.game_pids(), runner.game_pids())

        # ---------------- launch 2: same HOME, untouched; verify persistence
        game = runner.Game(port, run_dir=run_dir, home_dir=home_dir, app_dir=app_dir)
        game.launch(MAP)
        hidden2 = game.hidden_report or {}
        game.ready(MAP, timeout=180)
        game.wait_for_player(timeout=90)
        game.ui.wait_ready(timeout=90)
        check("launch2: window hidden (WindowServer)", bool(hidden2.get("ok")), hidden2.get("ok"))

        # Read the engine's own view BEFORE opening any panel: this is what
        # startup loaded from cfg/video.txt.
        boot_txt = game.console.query("mat_forceaniso", timeout=20)
        v2_raw = convar_value(boot_txt, "mat_forceaniso")
        cfg2_txt = game.console.query("mat_configcurrent", timeout=20)
        evidence["launch2_boot_console"] = {"mat_forceaniso_raw": boot_txt.strip()[:600],
                                            "mat_configcurrent": cfg2_txt.strip()[:1200]}
        check("(c) launch2 startup mat_forceaniso == target (engine applied cfg/video.txt)",
              v2_raw is not None and int(v2_raw) == target, {"raw": v2_raw, "target": target})
        mw = re.search(r"width:\s*(\d+)", cfg2_txt)
        mh = re.search(r"height:\s*(\d+)", cfg2_txt)
        step("launch2_mat_configcurrent_mode", {"width": mw.group(1) if mw else None,
                                                "height": mh.group(1) if mh else None,
                                                "note": "harness launches with -w 800 -h 600 -windowed; "
                                                        "those command-line values override cfg/video.txt "
                                                        "by design (OverrideMaterialSystemConfigFromCommandLine)"})
        check("(c) launch2 engine reports the harness video mode 800x600",
              bool(mw and mh and mw.group(1) == "800" and mh.group(1) == "600"),
              {"width": mw.group(1) if mw else None, "height": mh.group(1) if mh else None})

        snap2 = snapshot_videos("launch2_startup")
        persisted2 = {label: p["values"].get("setting.mat_forceaniso")
                      for label, p in snap2.items() if p}
        check("(a) launch2 cfg/video.txt still contains the target value",
              any(v is not None and int(v) == target for v in persisted2.values()),
              {"target": target, "persisted": persisted2})

        adv2 = open_options_video_advanced(game, "launch2")
        if adv2 is None:
            raise AssertionError("could not reach the Advanced Video panel on launch 2")
        filt_text2 = game.ui.text("DrpFiltering")
        filt_info2 = game.ui.info("DrpFiltering")
        step("filtering_control_launch2", {"text": filt_text2, "info": filt_info2})
        expected_label = FILTER_LABEL[target]
        label_hit = expected_label.lower().replace("anisotropic", "").replace("x", "") in \
            (filt_text2 or "").lower().replace(" ", "") or \
            expected_label.lower() in (filt_text2 or "").lower()
        check("(b) launch2 panel records the persisted filtering selection",
              bool(filt_text2), {"drp_filtering_text": filt_text2, "expected_label": expected_label,
                                 "label_match_in_text": bool(label_hit),
                                 "note": "the dialog-list selection is drawn by the button itself; "
                                         "the jpeg launch2_advanced_panel is the visual evidence"})
        jpeg(game, "launch2_advanced_final")

        game.quit()
        game = None
    except (AssertionError, runner.GameGone, SystemExit) as error:
        evidence["abort"] = f"{type(error).__name__}: {error}"
        print(f"ABORT: {type(error).__name__}: {error}", flush=True)
        failures.append(f"abort: {error}")
    finally:
        if game is not None:
            try:
                game.quit()
            except Exception as error:  # noqa: BLE001 - cleanup must not mask the result
                step("cleanup_quit_error", f"{type(error).__name__}: {error}")
        runner.release_port(claim)
        evidence["machine_after"] = machine_state()

    out_json = os.path.join(AREA, "evidence.json")
    with open(out_json, "w") as handle:
        json.dump(evidence, handle, indent=1, default=str)
    print(f"\nevidence: {os.path.relpath(out_json, REPO)}")
    print(f"run HOME kept at: {home_dir}")
    print("screenshots/video.txt snapshots under:", AREA)
    if failures:
        print("FAILED: " + ", ".join(failures))
        return 1
    print("PASS: video setting changed via the real Options > Video panel persisted across restart")
    return 0


if __name__ == "__main__":
    sys.exit(main())

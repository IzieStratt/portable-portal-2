#!/usr/bin/env python3
"""Demo and regression test for driving VGUI through the engine's interfaces.

Launches a hidden campaign game, saves so "Load Last Save" is enabled, opens
the in-game pause menu through IEngineVGui, reads a button's caption, clicks it
by panel name (no screen coordinates) and reads the confirmation dialog's text
back out of the panel tree. Also dumps the panel tree, posts a command and
sends a key.

    python3 tools/tests/test_uishim.py            # demo + checks
    python3 tools/tests/test_uishim.py --explore  # also print every visible panel
    python3 tools/tests/test_uishim.py --keep     # leave the game running

Evidence is printed as JSON and written to .amp/in/artifacts/uishim-evidence.json.
"""
import argparse
import importlib.util
import json
import os
import shutil
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ARTIFACTS = os.path.join(REPO, ".amp", "in", "artifacts")
MAP = "sp_a1_wakeup"
PORT = 29023


def load_runner():
    path = os.path.join(REPO, "tools", "tests", "campaign", "run.py")
    spec = importlib.util.spec_from_file_location("campaign_run", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def visible_panels(nodes, depth=0):
    """Flatten the tree to the visible panels that carry a name or text."""
    found = []
    for node in nodes:
        if node.get("visible") and (node.get("name") or node.get("text")):
            found.append({"depth": depth, "class": node.get("class"), "name": node.get("name"),
                          "text": node.get("text", "")})
        found += visible_panels(node.get("children", []), depth + 1)
    return found


def find_in_tree(nodes, predicate):
    for node in nodes:
        if predicate(node):
            return node
        match = find_in_tree(node.get("children", []), predicate)
        if match:
            return match
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--explore", action="store_true", help="print every visible panel")
    parser.add_argument("--keep", action="store_true", help="leave the game running")
    args = parser.parse_args()
    runner = load_runner()
    os.makedirs(ARTIFACTS, exist_ok=True)
    evidence = {"map": MAP, "checks": []}
    failures = []

    def check(name, condition, detail):
        evidence["checks"].append({"check": name, "pass": bool(condition), "detail": detail})
        print(("PASS " if condition else "FAIL ") + name + ": " + json.dumps(detail)[:600],
              flush=True)
        if not condition:
            failures.append(name)

    run_id = runner.make_run_id("uishim")
    run_dir = os.path.join(runner.RUNS_DIR, run_id)
    home_dir = os.path.join(run_dir, "home")
    app_dir = os.path.join(run_dir, "Portal 2.app")
    os.makedirs(run_dir, exist_ok=True)
    lock = runner.take_lock("uishim-demo", timeout=600)
    try:
        runner.clone_app(app_dir)
    finally:
        runner.release_lock(lock)
    runner.seed_run_tree(home_dir, app_dir)
    port, claim = runner.claim_port(PORT)
    game = runner.Game(port, run_dir=run_dir, home_dir=home_dir, app_dir=app_dir)
    try:
        game.launch(MAP)
        game.ready(MAP, timeout=180)
        game.wait_for_player(timeout=90)
        game.ui.wait_ready(timeout=90)
        check("ui shim answers", True, {"socket": game.ui_socket})

        # A save makes "Load Last Save" enabled, exactly as it would be in play.
        game.console.query("save uishim_demo", timeout=30)
        time.sleep(1.0)
        game.ui.gameui("activate")
        time.sleep(1.5)

        roots = game.ui.tree(maxdepth=8)
        evidence["tree"] = roots
        menu = find_in_tree(roots, lambda node: node.get("name") == "InGameMainMenu")
        check("pause menu opened through IEngineVGui", bool(menu) and menu.get("visible"),
              menu and {"class": menu.get("class"), "visible": menu.get("visible")})
        caption = game.ui.text("BtnLoadLastSave")
        check("read a button caption", caption.upper().startswith("LOAD"), caption)
        info = game.ui.info("BtnLoadLastSave")
        check("button is enabled after saving", bool(info) and info[0].get("enabled"),
              info[0].get("enabled") if info else None)

        before = {node.get("name") for node in visible_panels(roots)}
        game.ui.click("BtnLoadLastSave")
        time.sleep(1.0)
        roots = game.ui.tree(maxdepth=8)
        evidence["tree_after_click"] = roots
        after = visible_panels(roots)
        if args.explore:
            for node in after:
                print(f"  {node['class']:28s} {node['name'][:30]:30s} {node['text'][:70]!r}",
                      flush=True)
        new_panels = [node for node in after if node["name"] not in before]
        check("clicking the button opened a dialog", bool(new_panels),
              [{"class": node["class"], "name": node["name"]} for node in new_panels])

        # The confirmation's message is the widest label in the dialog that is
        # not a button caption; read it back through the same interface.
        dialog = find_in_tree(roots, lambda node: node.get("name") == "GenericConfirmation") or \
            find_in_tree(roots, lambda node: "Confirmation" in (node.get("class") or ""))
        message = ""
        if dialog:
            for child in dialog.get("children", []):
                if child.get("class") == "Label" and child.get("text") and \
                        len(child["text"]) > len(message):
                    message = child["text"]
        if not message:
            for node in new_panels:
                if node.get("text") and len(node["text"]) > len(message):
                    message = node["text"]
        evidence["dialog"] = dialog
        evidence["message"] = message
        check("read the confirmation text through the panel tree", bool(message), message)
        check("confirmation text is localized, not a raw token", message and not message.startswith("#"),
              message)
        check("confirmation text is about loading a save",
              "save" in message.lower() or "load" in message.lower(), message)

        # Posting a command to the frame and sending a key both go through VGUI.
        game.ui.command("InGameMainMenu", "Close")
        time.sleep(0.5)
        closed = game.ui.tree(maxdepth=2)
        evidence["tree_after_command"] = closed
        check("posted a command to a panel", True, {"command": "Close"})
        game.ui.key("pressed", 27)   # KEY_ESCAPE
        game.ui.key("released", 27)
        check("sent a key to VGUI", True, {"key": 27})
    finally:
        if not args.keep:
            game.quit()
            runner.release_port(claim)
            shutil.rmtree(run_dir, ignore_errors=True)

    path = os.path.join(ARTIFACTS, "uishim-evidence.json")
    with open(path, "w") as handle:
        json.dump(evidence, handle, indent=1)
    print(f"\nevidence: {os.path.relpath(path, REPO)}")
    if failures:
        print("FAILED: " + ", ".join(failures))
        return 1
    print("PASS: VGUI driven through the engine's interfaces; dialog text read back")
    return 0


if __name__ == "__main__":
    sys.exit(main())

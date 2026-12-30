# Tests

## Start here: end-to-end tests on Linux

`e2e/` plays the real Linux and Windows builds, with their real renderer, on a hidden screen. It needs no Portal 2
files, because it makes its own small maps. Run it on a disposable Debian 13 machine:

```bash
sudo tools/linux/install-deps.sh && sudo tools/tests/e2e/install-deps.sh   # once
python3 build_macos.py --platform linux --arch x86_64 all map_tools
python3 tools/windows/build.py                                             # 32-bit Windows, optional
python3 tools/windows/build.py --arch x64                                  # 64-bit Windows, optional
tools/test-targets.sh quick                                                # 2 to 3 minutes a build
```

`quick` plays Linux x86-64, and each Windows build that exists. `tools/test-targets.sh all` is for the
last check before a merge. It adds ARM64 and 32-bit ARM under an emulator, and more when these are set:

- `OLD_BUILD`, a Linux build of `main`: loads a save made by it, and compares the frame rate.
- `PORTAL2_DIR`, a folder with the [retail files](../../docs/build.md#retail-files), by default `~/portal2`: plays the campaign scenarios below on Linux x86-64 and both Windows builds, and makes a puzzle in every build.

Both start with `tools/gaps.py`, which fails when something is left out and [known-gaps.txt](../../known-gaps.txt) does not say so. Both end
with the names of the checks that did not run. To skip a check, call `skip()` from `skips.py`.

| Path | What it is |
| --- | --- |
| `e2e/run.py` | The checks. `--list` describes each one, and `--only a,b` runs some of them. |
| `e2e/package.py` | Plays a finished Linux or Windows [package](../../docs/build.md#make-a-copy-to-play): the startup movie, a new game from the menu, a save and a load. It logs every file the package opens, and a self-contained one fails if it opens a file from anywhere else. |
| `e2e/content.py` | Makes the maps, models, sounds, movie and menus. |
| `e2e/game.py` | Starts, drives and stops one game. |
| `e2e/speed.py` | Compares the frame rate of two builds on the same recorded walk. |
| `e2e/movement.py` | Plays fixed moves in a build and compares the player's path in every tick with another build's. |
| `e2e/retail.py` | Plays the campaign scenarios on Linux or Windows. It only reads the Portal 2 folder. |
| `e2e/chambers.py` | Plays whole retail chambers from the entrance to the next level. `pilot.nut` is the player. |

To add a check, write a function in `run.py` under `@check(HALL)`, `@check(CHAMBER)`,
`@check(LEVEL)`, `@check(COOP)` or `@check(DESKTOP)`. Drive the game the way a player or a map would, then compare what happened with
a number worked out without the game, such as how long a fall takes. Before trusting a new check,
break the thing it guards and see it fail. The controller check needs `sudo` and `/dev/uinput`.

**Whole chambers are not part of `tools/test-targets.sh`,** to keep it short. Run `python3 tools/tests/e2e/chambers.py`
before a release, and after a change to player movement, portals or physics. It needs the retail files.

**To add a chamber,** add its list of steps to `CHAMBERS` in `e2e/chambers.py`. Each step is a call to a function in
`e2e/pilot.nut`, such as `Walk(x, y)` or `Blue(x, y, z)`, and runs once per tick of the game. The keys are a player's
own, and only the view is set directly, by at most 10 degrees a tick. When a step fails, the message says which one, why, and
where he stood. He slides about 28 units after a walk, so put a `Wait(0.5)` before a step that depends on where he stands.
Run a new chamber with `--repeat 3`, which also names the first step where two plays differ. The game seeds its random
numbers from the clock, so turret fire and the bounce of a thrown cube change from play to play. Wait for what happens,
not for a fixed time, and leave room for bad luck.

**Windows builds run under Wine,** or [Hangover](https://github.com/AndreRH/hangover) on ARM64. Each game
gets a copy of the Wine folder that `tools/windows/build.py` made, so nothing needs setting up. Two checks
are left out, `fullscreen_changes` and `fullscreen_menu`. The Linux and Mac builds draw a smaller
fullscreen size scaled up to the screen, which these two check. Windows switches the monitor to that
size, as Valve wrote it, and the hidden screen has only one size.

These tests draw with the shaders we build, but on simple maps, so they say little about how real
levels look. They also miss the Mac's own window, sound and controller code, and faults that only a real map or a real
graphics driver brings out.

## Shared code against Visual C++

`compilers/run.py` runs one file of sorting, formatting and number parsing in a Mac or Linux build, and checks that it prints what
the 32-bit Windows build printed. When you find another result that depends on the compiler, add it to `compilers/results.cpp` and
record the Windows side again with `--record`.

## Physics against retail

`physics/run.py` plays 34 fixed scenes in one `vphysics` library, without the game, and prints where everything is. The 32-bit
Windows library must print exactly what retail's prints, because the same compiler makes both. Other platforms round a little
differently, so for those, compare how far objects drift.

Run this where the [Windows build](../../docs/build.md#building-for-windows) runs, after building it. First copy `vphysics.dll`,
`tier0.dll` and `vstdlib.dll` from `bin` in the Portal 2 Steam install to a folder outside the repository, such as `~/retail-physics`:

```bash
python3 tools/tests/physics/run.py --dll ~/retail-physics/vphysics.dll > ~/retail-physics/retail.txt   # record retail
python3 tools/tests/physics/run.py --dll build_windows/game/bin/vphysics.dll > ours.txt
cmp ~/retail-physics/retail.txt ours.txt                                                              # must be equal

python3 tools/tests/physics/run.py > native.txt                                                       # a Mac or Linux build
python3 tools/tests/physics/run.py --compare ~/retail-physics/retail.txt native.txt --table
```

`--compare` fails when any line differs. `--table` only prints the gaps, for builds that are not meant to be exact.

While matching functions, `python3 tools/matching/compile.py --link` makes the same library faster, as
`build_windows/matching/vphysics.dll`. Copy retail's `tier0.dll` and `vstdlib.dll` beside it before playing it.

Add scene names to play only those. Record retail again whenever the scenes change. **Never commit retail's libraries or its
recorded output.** The `flags` scene prints nothing outside 32-bit Windows.

## Lighting against retail

`lighting/run.py` takes the same pictures of 13 places in the retail levels with any build, and compares two sets. They show lit
walls and floors, water, characters, shadows, particles, ropes, laser beams, a glow sprite and a light bridge. It takes each place
twice: with the game's own exposure, and with a fixed one, which leaves only the drawing.

Retail's own game needs Steam, so it never runs here. The reference is our 32-bit Windows build with retail's four drawing libraries
in place of ours, which do not use Steam. That covers materials, shaders, textures and exposure. It leaves out what `engine.dll`
and `client.dll` do, such as choosing the lights near a model. For those, `lighting/code.py` searches retail's libraries for our
machine code.

Copy `materialsystem.dll`, `shaderapidx9.dll`, `stdshader_dx9.dll` and `studiorender.dll` from `bin` in the Portal 2 Steam install to
a folder outside the repository, such as `~/retail-drawing`. Take the reference where the Windows build runs:

```bash
cd tools/tests/lighting
python3 run.py capture ~/pictures/retail --build-dir ../../../build_windows --drawing ~/retail-drawing   # the reference
python3 run.py capture ~/pictures/again --build-dir ../../../build_windows --drawing ~/retail-drawing    # how much it varies
python3 run.py capture ~/pictures/windows --build-dir ../../../build_windows
python3 run.py capture ~/pictures/linux --build-dir ../../../build_linux
python3 run.py capture ~/pictures/mac                                                                    # on a Mac, hidden
python3 run.py compare ~/pictures/retail ~/pictures/mac --table --save ~/pictures/differences
python3 code.py "PORTAL 2 STEAM INSTALL" ../../../build_windows --differs
```

Read each number next to the one from `again`, because fire, sparks and moving beams never repeat exactly. Without `--table`,
`compare` fails when any picture differs or is missing from one folder. The Windows and Linux
games are drawn in software here, so a graphics card may differ. **Never commit retail's libraries or pictures of its levels.**

## Tests on a Mac

These play the real levels in the Mac build, so they need the [retail files](../../docs/build.md#retail-files)
in `~/portal2` or `$PORTAL2_DIR`. They are only read. Without them nothing is played, and the last line says so.

```bash
python3 build_macos.py all app
tools/test-targets.sh quick   # about 6 minutes: puzzles, saves, cutscenes, sound and frame rate
tools/test-targets.sh all     # also loads, saves and loads again in every level
```

Everything below drives a real Portal 2 process and needs the retail game. Test-only behaviour lives in
this directory (Python plus DYLD shims under `shim/`), never in the game's own
code, and a test run never shows a window: the game gets an invisible window and
an isolated `HOME`, and is quit through its console. If macOS cannot confirm that a game is hidden, the
harness kills it and stops. Nothing is heard either, because sound goes to a file or to SDL's silent device.

| Path | What it is |
| --- | --- |
| `campaign/run.py` | The harness: one hidden, isolated game per run, plus the campaign scenario runner. |
| `campaign/play_all.py` | Runs the scenarios and the movie checks in up to four games at once, fewer while the Mac is busy. |
| `campaign/playback.py` | Movies, elevator screens and cutscenes against their own sound, holes in a projected light, and the frame rate of a recorded walk. |
| `campaign/window_menu.py` | The window opens centered, and the main, Options and Video menus work from the keyboard. |
| `campaign/puzzle_maker.py` | Makes, saves, builds and plays a puzzle with the mouse and keyboard, on every version. |
| `puzzlemaker/functions.py` | Compares 39 translated functions of the Puzzle Maker with Valve's machine code. It needs no game. |
| `puzzlemaker/maps.py` | Compares the maps that the Puzzle Maker exports with those of Valve's library, on every version. |
| `campaign/test_harness.py` | Offline regression tests for the harness itself (reap, crash reports, error scan, save/load proof); no game launched. |
| `campaign/scenarios_*.py` | Gameplay scenarios: map, setup, wait, checks, optional save/load. |
| `shim/windowshim.m` | Makes the test window invisible (alpha 0, off every display, out of Mission Control/Dock/Cmd-Tab, never key). It also blocks the Mac's alert sound, and stops a game that tries to go fullscreen. |
| `shim/soundshim.c` | Records the game's sound to files on a real device's clock, so nothing is heard. |
| `shim/uishim*.mm/.cpp` | Drives VGUI through the engine's own interfaces (`game.ui`). |
| `cgwin.c` | Prints the WindowServer's view of a process's windows (`CGWindowListCopyWindowInfo`). |
| `replay.py` + `demo_usercmds.py` | Replays a `tools/playtest/` recording into a hidden game; see `REPLAY.md`. |
| `test_windowshim.py`, `test_uishim.py`, `test_replay.py` | Demos/regression tests for the window shim, the VGUI shim and input replay. |
| `netconsole.py`, `save_roundtrip.py`, `coop_console.py`, `localize/`, `media/`, `responserules/` | Focused tests for one engine feature each. |

## Run something

```bash
python3 tools/tests/campaign/run.py --list                  # scenarios
python3 tools/tests/campaign/run.py --only props_cube_on_button_opens_door
python3 tools/tests/campaign/run.py                         # all of them
python3 tools/tests/test_windowshim.py                      # invisible-window demo
python3 tools/tests/test_uishim.py                          # VGUI demo
python3 tools/tests/campaign/window_menu.py                 # window and menus, hidden
python3 tools/tests/campaign/window_menu.py --fullscreen    # takes over the screen for two minutes
```

Each run gets its own APFS-cloned copy of the app, `HOME`, console port
(29020-29029), results file under `.amp/in/milestone/campaign/`, and quits only
the process it started.

## Write a bug test

Pick the smallest of these that can fail for the bug you are fixing.

**1. A scenario, when the bug is game state.** Add a dict to a
`campaign/scenarios_*.py` list. The runner loads the map, waits for the local
player, runs `setup`, waits, then evaluates `checks` against the server's own
VScript; `save_load: True` repeats the checks after a save and load.

```python
SCENARIOS = [{
    "id": "props_cube_presses_button",
    "map": "sp_a1_intro1",
    "risk": "the cube's weight must fire the button's OnPressed",
    "setup": [
        'script EntFire("prop_weighted_cube", "Kill")',
        'script EntCreate("prop_weighted_cube", Vector(-544, -288, 32))',
    ],
    "wait": 2.0,
    "checks": [
        {"name": "door_open", "expr": 'Entities.FindByName(null, "door_1").GetInternalVariable("m_bOpen")',
         "op": "==", "value": 1},
        {"name": "pressed", "expr": 'Entities.FindByName(null, "button_1").GetInternalVariable("m_bPressed")',
         "op": "==", "value": 1},
    ],
    "save_load": True,
}]
```

Add `"steady": 3.0` when the player only has to come to rest. The wait then ends as soon as every
check has held for 3 seconds in a row, and `wait` becomes the limit.

Waits count game time on Linux and Windows, which runs slower than the clock while the processor draws. Add
`"clock": True` when only the clock matters. A setup entry such as `"sleep 75 Done()"` ends early, once that script
expression is true.

Rules that keep a scenario honest: assert what a player or another entity can
observe (position, state, outputs), not an implementation detail; use the retail
map's own entities where possible; if the bug needs two things to happen in
order, put both in the scenario rather than trusting one check; and never make
the check read the same value the fix writes.

**2. A standalone test, when you need the harness itself or a multi-step UI
flow.** `test_uishim.py` is the template: load `run.py` as a module, clone and
seed a run directory, `Game(...)`, `launch`, `ready`, then drive the game. Print
`PASS`/`FAIL` per check, write an evidence JSON under `.amp/in/artifacts/`, and
quit the game in a `finally`.

## Driving the game

```python
game.console.query("map sp_a2_bts1")        # netconsole, one command per line
game.load_map("sp_a2_bts1")                 # map + wait for the script system
game.ready("sp_a2_bts1")                    # wait for GetMapName() == the map
game.wait_for_player()                      # wait for the local client to spawn
game.ui.tree()                              # the VGUI panel tree (roots, children)
game.ui.find("InGameMainMenu")              # panels by name, class or path
game.ui.text("BtnLoadLastSave")             # a caption, without a screen coordinate
game.ui.click("BtnLoadLastSave")            # press+release that panel
game.ui.gameui("activate")                  # open the pause/main menu
game.ui.viewangles(0, 90)                   # set the client's view angles
game.ui.clientcmd("+forward")               # a client command, in-process
game.windows()                              # CGWindowListCopyWindowInfo view
game.verify_hidden()                        # is the window really invisible?
```

Take pictures with the engine's own command (`jpeg <name> 90` writes
`screenshots/<name>.jpg` under the run's data directory). Never `screencapture`.

## Rules

- Never fullscreen in an automated run. It creates a visible Space that hiding
  cannot remove.
- One `HOME` per run; never link writable game paths (SAVE, cfg, screenshots)
  into the retail install.
- Never kill a `portal2_osx` you did not start. `run.py` only quits its own
  process, and refuses to launch when the owner's game is running.
- At most 6 test games at once, and check `memory_pressure` before launching.
- Builds hold `.amp/in/milestone/game.lock`; games do not.
- A test that passes by suppressing an error is not a passing test.

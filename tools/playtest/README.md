# Playtest recorder

Records a normal, playable Portal 2 session well enough to diagnose a bug
afterwards. Nothing in the game is modified: the recorder drives console
commands the engine already has, and writes only under
`.amp/in/playtest/session-<time>/` and the game's own data directory.

This is the human-facing launcher. Automated or test games must go through
`tools/tests/campaign/run.py` (its `Game` class), which runs them with the
invisible-window shim; `--attach PORT` lets this recorder poll such a game
without launching anything.

## What a session captures

| File | Contents |
| --- | --- |
| `snapshots.tsv` | One row every 0.5 s: game time, map, server frame time, the local player's origin/angles/velocity, every entity within `--radius` units (class, name, origin, velocity, angles, parent), and the watch list. |
| `console.log` | Everything the game printed, wall-clock stamped: warnings, VScript errors, entity I/O debug output, the MARK lines. |
| `marks.tsv` | Each press of the MARK key with its wall clock and the matching game time. |
| `demo/*.dem` | A Source demo of the whole session, one file per map (`record`). Demos contain the full networked entity state and every user command (view angles and buttons), so they are the authoritative record. |
| `session.json`, `NOTES.txt` | Launch options and a copy of the file list. |

The snapshot is a correlate that is easy to scan; the demo is the ground
truth. Entity *flags*, move type and think state are not exposed to VScript, so
they are not in the snapshot — the demo has the networked part of that state,
and `ent_dump <name>` output (in `console.log`) has the entity's key fields.

## Running a session

Build the app first if needed (`python3 build_macos.py app`), then:

```bash
python3 tools/playtest/recorder.py                    # start at the main menu
python3 tools/playtest/recorder.py --map sp_a2_bts1   # start on a map
python3 tools/playtest/recorder.py --watch @sphere --watch class:npc_personality_core
```

The game starts as a normal window: sound on, normal video settings, no hidden
or test flags. Play. When something goes wrong press **F8** — that echoes
`PT_MARK` and the recorder timestamps it with the current game time. Press it
again after a second symptom, and keep playing; there is no need to stop.

Stop with Ctrl-C in the terminal or by quitting the game. The recorder then
stops the demo, restores the previous F8 binding, copies the demos into the
session directory and writes `session.json`. The game runs in its own session,
so Ctrl-C stops the recorder and leaves the game window open.

Options:

- `--watch NAME` / `--watch class:CLASS` — entities to log every sample, on top
  of everything near the player. Repeatable.
- `--radius N`, `--max-entities N` — nearby-entity logging (default 400 units,
  20 entities).
- `--mark-key KEY` — MARK key (default `F8`; `--mark-key ''` disables it).
- `--developer 2` — also log per-entity developer messages such as
  `TRAIN(...): Blocked by ...`.
- `--no-cheats` — leave `sv_cheats` off (it is on by default so `ent_dump` and
  `demo_recordcommands` work; it does not change gameplay).
- `--no-demo` — skip the demo recording.
- `--command "..."` — extra console command to send after setup (repeatable).
- `--port N` — netconsole port (default: first free in 29040-29049).
- `--attach PORT` — only poll an already running game (needs
  `PLAYTEST_PASSWORD` set to its `-netconpassword`).
- `--data-dir DIR` — the game's data directory, where demos and logs live
  (default `~/Library/Application Support/Portal 2`).
- `--print-command` — print the launch command and exit, without starting
  anything.
- `--duration SECS` — stop automatically.

The recorder refuses to write into the retail install: demos go to
`~/Library/Application Support/Portal 2/game/portal2/`, logs to
`~/Library/Application Support/Portal 2/`.

The demo is started at the beginning of the session. Starting a recording makes
the client ask the server for a full update, so the first seconds can hitch and
the snapshot stream pauses for a few seconds; the same happens at each level
transition, where the demo recorder closes one file and starts the next
(`<name>_2.dem`, ...). A map load rebuilds the script VM, so the recorder
watches for snapshots to stop arriving and reinstalls its Squirrel helpers
(and re-issues `record`) when that happens; `console.log` records the gap.

## Analysing a session

```bash
python3 tools/playtest/analyse.py .amp/in/playtest/session-20261214-101500
python3 tools/playtest/analyse.py <session> --entity @sphere --window 15
python3 tools/playtest/analyse.py <session> --entity class:npc_personality_core
```

`analyse.py` prints the duration, maps, server frame-time distribution, how far
the player moved, the state around every MARK (player position and the watch
entities), interesting console lines in the same window, and — with
`--entity` — every interval where that entity's origin stopped changing while
the player kept moving.

## Files as an interface (format 1)

Other tools may read a session directory. `session.json` has `"format": 1`; the
fields below are stable and are only renamed with a format bump.

`session.json`: `format`, `started`, `ended` (local time strings), `seconds`,
`samples`, `maps` (last map only), `port`, `map_option`, `watch`, `radius`,
`mark_key`, `developer`, `cheats`, `demo_base`, `demo_enabled`, `command_line`.

`snapshots.tsv` (tab separated, one row per sample, header line first):
`wall` (unix time, seconds), `game_time` (server curtime), `map`,
`frame_time` (server frame time, seconds), `player` and `angles` and `velocity`
(`x,y,z`), `entities`, `watch`. Entity lists are `^` separated chunks of
`class~name~origin~velocity~angles~parent`; watch chunks start with `W:` (a
named watch entry) or `C:` (a class watch entry). A vector is `x,y,z` with no
spaces; a missing name is empty and a missing parent is `-`.

`marks.tsv`: `wall`, `game_time`, `map`, `note`.
`console.log`: `wall<TAB>line`, every line the game printed.
`demo/*.dem`: Source demos named after `demo_base`, with `_2`, `_3`, ... after
each level transition. See "Replaying the demo" for playback.

The session does not log raw input: buttons and mouse deltas live in the demo's
`dem_usercmd` records (see `engine/cl_demo.cpp:RecordUserInput`, which encodes
through `WriteUsercmd` in `game/shared/usercmd.cpp`), and the snapshot only
carries the view angles every 0.5 s.

## Replaying the demo

```bash
python3 tools/playtest/replay.py .amp/in/playtest/session-20261214-101500 --list
python3 tools/playtest/replay.py .amp/in/playtest/session-20261214-101500
```

This copies the demo into the game data directory and launches a normal window
playing it. In the console, `demo_pause`, `demo_resume`, `demo_gototick <n>`
and `demo_timescale <x>` step through it. Demo playback is client-only, so the
netconsole used by the recorder is gone during playback.

## Notes and limits

- Demo recording (`record`, `playdemo`, `demo_ui`) works in this port: a
  4.6 s test recording produced a 232 KB `HL2DEMO` file with 276 ticks and
  63 frames, and played back with `playdemo`.
- Demo files land in `~/Library/Application Support/Portal 2/game/portal2/`
  (`<name>.dem`, then `<name>_2.dem` after each level transition).
- The snapshot costs one short netconsole command per 0.5 s plus a Squirrel
  pass over nearby entities; it does not change simulation behavior.
- `sv_cheats 1` is set by default. It enables `ent_dump` and
  `demo_recordcommands`; it does not alter physics, AI or level logic. Use
  `--no-cheats` if the bug under test could depend on cheat state.
- A session is meant to be shared as the whole directory: `analyse.py` needs
  `snapshots.tsv`, `marks.tsv`, `console.log` and `session.json`; `replay.py`
  needs `demo/`.

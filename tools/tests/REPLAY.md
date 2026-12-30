# Replaying a recorded session

`tools/tests/replay.py` turns a `tools/playtest/recorder.py` session into a
replay inside a hidden, harness-managed game. There are two modes, and they
answer different questions.

## `--mode demo`: the faithful one

```
python3 tools/tests/replay.py .amp/in/playtest/session-20261214-002054
python3 tools/tests/replay.py <session> --pause-at 400 --screenshot
```

The session's `demo/*.dem` is copied into a hidden campaign-run game and played
with `playdemo`. A Source demo is a complete record of the session as the
recording client saw it: every server snapshot (entities, positions, animation)
and every user command the client sent. Playback feeds those recorded usercmds
back through the client and renders the recorded server state, so what you see
is what the recorder saw, frame for frame.

What that means for a bug:

- **Deterministic.** Playing the same demo twice shows the same frames at the
  same ticks. Nothing is re-simulated: the server state comes from the file.
- **The right tool for "I saw X happen".** Pause with `--pause-at <tick>`,
  step with `demo_gototick`/`demo_resume` through `game.ui.clientcmd(...)`,
  and capture with `--screenshot`.
- **It does not exercise the game's simulation.** If the bug is in physics, AI
  or entity logic, demo playback will show the recorded outcome, not a fresh
  run of the code under test. Use `keys` mode, or a campaign scenario, for that.
- Playback is client-only: the map comes from the demo, so no `--map` is used.
  The netconsole stays available during playback in this port, so stepping and
  quitting work (the recorder's README says otherwise; measured here with
  `curtime`/`playdemo` traffic after playback started).
- The engine ignores `jpeg`/`screenshot` while a demo plays unless
  `cl_playback_screenshots` is on; `replay.py --screenshot` sets it. The test
  proves frames advance by taking two jpegs two seconds apart and comparing
  them.

## `--mode keys`: the re-simulation one

```
python3 tools/tests/replay.py <session> --mode keys --verify-move
python3 tools/tests/replay.py <session> --mode keys --seconds 10 --screenshot
```

This starts the session's map in a hidden game and replays the demo's own
usercmd stream through the game's own client path at the recorded times: view
angles through `IVEngineClient::SetViewAngles`, button edges through
`IVEngineClient::ExecuteClientCmd` (`+forward`, `-jump`, ...). The live server
simulates the result again.

The usercmds are decoded by `tools/tests/demo_usercmds.py`, which reads
`dem_usercmd` packets (framing from `engine/demobuffer.h`, field order and delta
coding from `game/shared/usercmd.cpp`). The recorder writes no text input log
(the playtest recorder's format-1 interface confirms buttons and mouse deltas
exist only in the demo), so the demo is the input source. `--log` still accepts
a hand-written event list, one event per line:

```
0       forward +
0       angle 0 90        # pitch yaw
5000    jump +
5150    jump -
10000   forward -
```

Fidelity is lower, and the differences are the interesting part:

- **Same code, new run.** This is the only mode that re-runs the physics, AI
  and entity logic you are debugging. A bug that reproduces here is a bug in
  the code, not in the recording.
- **Movement can diverge.** The replay carries buttons and view angles, not the
  original usercmd's `random_seed`, `forwardmove`/`sidemove` analog scale or
  sub-frame mouse deltas, and it is applied at wall-clock times rather than the
  recorded ticks. A walk that started at the same spot in the same direction
  will end up nearby, not at the same coordinate. Compare distances and
  directions, not exact positions.
- **Timing-sensitive behaviour will drift.** NPC schedules, physics settle
  order and anything driven by frame time depend on when the commands land;
  a 60 Hz replay on a loaded machine lands them later than the recording did.
- **Server-side state starts fresh.** The map begins at its spawn state, not at
  the state the recorder had reached. To replay a later moment, start from the
  recorder's save (`snapshots.tsv` has the map and position) or replay a demo.
- **Client-only visuals may differ.** A replay does not reproduce the exact
  rendering path (window size, GPU state, prediction history).

## What was measured

`tools/tests/test_replay.py` records an 8 s walk (forward, one jump, yaw 90) in
a hidden game, decodes the demo (484 usercmds, 3 distinct button masks, 2
distinct yaws, framing consumed exactly to `dem_stop`), replays it in demo mode
(playback starts, frames differ 2 s apart, jpeg captured) and replays it in keys
mode. The re-simulation moved the player 218 units from the recorded spawn in
the recorded direction; the recorded distance was not compared because the
recorder's snapshot is a 0.5 s correlate. That gap is the fidelity caveat
above, not a bug in the replay.

## Which one to use

| Question | Mode |
| --- | --- |
| "Show me again exactly what I saw." | `demo` |
| "Does the bug still happen when the game simulates this input?" | `keys` |
| "Which entity/console message appeared at that moment?" | `demo` (the demo's console output is in the session's `console.log`) |
| "Is the physics/AI/entity fix correct?" | a campaign scenario, not a replay |

## Limits of the capture itself

- A demo records what the client received. Entities that never entered the
  client's PVS during the session are not in it.
- The recorder's `snapshots.tsv` is a 0.5 s correlate; the demo is the record.
- Recording starts a full update, so the first seconds can hitch (the recorder
  README documents this).
- Demo files are per map: a session that changed level has `<name>.dem`,
  `<name>_2.dem`, ... `--demo <base>` picks one.

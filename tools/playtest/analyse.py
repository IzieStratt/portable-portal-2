#!/usr/bin/env python3
"""Summarise a playtest session recorded by tools/playtest/recorder.py.

    python3 tools/playtest/analyse.py .amp/in/playtest/session-20261214-101500
    python3 tools/playtest/analyse.py <session> --entity @sphere --window 15
    python3 tools/playtest/analyse.py <session> --entity class:npc_personality_core

Prints how long the session ran, the maps and frame times, every MARK with the
state around it, and any entity in the watch list whose origin stops changing
while the player keeps moving (the shape of a "stuck" bug).
"""
import argparse
import json
import math
import os
import sys


def read_rows(path):
    rows = []
    with open(path) as handle:
        header = handle.readline().rstrip("\n").split("\t")
        for line in handle:
            parts = line.rstrip("\n").split("\t")
            rows.append(dict(zip(header, parts)))
    return rows


def parse_vec(text):
    if not text:
        return None
    try:
        return tuple(float(v) for v in text.split(","))
    except ValueError:
        return None


def parse_entities(text):
    """class~name~origin~velocity~angles~parent, separated by '^'."""
    out = []
    for chunk in (text or "").split("^"):
        if not chunk:
            continue
        kind = ""
        if chunk.startswith("W:"):
            kind, chunk = "watch", chunk[2:]
        elif chunk.startswith("C:"):
            kind, chunk = "class-watch", chunk[2:]
        fields = chunk.split("~")
        if len(fields) < 6 or "PTSNAP" in chunk or "PT_MARK" in chunk:
            continue
        out.append(dict(kind=kind, cls=fields[0], name=fields[1],
                        origin=parse_vec(fields[2]), velocity=parse_vec(fields[3]),
                        angles=parse_vec(fields[4]), parent=fields[5]))
    return out


def dist(a, b):
    if not a or not b:
        return None
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def fmt_entity(ent):
    name = ent["name"] or "-"
    parent = f" parent={ent['parent']}" if ent["parent"] not in ("-", "") else ""
    vel = ent["velocity"] or (0, 0, 0)
    return (f"{ent['cls']} [{name}] at {ent['origin'][0]:.0f},{ent['origin'][1]:.0f},"
            f"{ent['origin'][2]:.0f} vel {math.sqrt(sum(v * v for v in vel)):.1f}{parent}")


def matches(ent, wanted):
    if not wanted:
        return ent["kind"] in ("watch", "class-watch")
    if wanted.startswith("class:"):
        return ent["cls"] == wanted[len("class:"):]
    return ent["name"] == wanted or ent["cls"] == wanted


def summarise(rows, meta):
    if not rows:
        print("no snapshots")
        return
    print(f"session  {meta.get('started')} .. {meta.get('ended')} "
          f"({meta.get('seconds', 0) / 60:.1f} min, {len(rows)} samples)")
    maps = []
    for row in rows:
        if not maps or maps[-1][0] != row["map"]:
            maps.append([row["map"], 1])
        else:
            maps[-1][1] += 1
    print("maps     " + ", ".join(f"{name} ({count * 0.5:.0f}s)" for name, count in maps))
    frames = sorted(float(r["frame_time"]) for r in rows if r.get("frame_time"))
    if frames:
        p90 = frames[int(len(frames) * 0.9)]
        print(f"frame    server frame time: min {frames[0] * 1000:.1f} ms, "
              f"median {frames[len(frames) // 2] * 1000:.1f} ms, "
              f"p90 {p90 * 1000:.1f} ms, max {frames[-1] * 1000:.1f} ms")
    travel = 0.0
    for a, b in zip(rows, rows[1:]):
        if a["map"] == b["map"]:
            step = dist(parse_vec(a["player"]), parse_vec(b["player"]))
            if step and step < 1000:
                travel += step
    print(f"player   moved {travel:.0f} units")
    watch = meta.get("watch") or []
    if watch:
        print("watching " + ", ".join(watch))


def window(rows, index, seconds):
    centre = float(rows[index]["game_time"] or 0)
    lo = max(0, index - int(seconds * 2))
    hi = min(len(rows), index + int(seconds * 2) + 1)
    return [r for r in rows[lo:hi] if abs(float(r["game_time"] or 0) - centre) <= seconds]


def print_window(rows, wanted):
    previous_player = None
    for row in rows:
        player = parse_vec(row["player"])
        moved = dist(previous_player, player) if previous_player else None
        previous_player = player
        line = (f"  t={float(row['game_time'] or 0):8.2f} {row['map']:<22} "
                f"player {player[0]:8.1f},{player[1]:8.1f},{player[2]:8.1f}"
                if player else f"  t={row['game_time']} {row['map']} noplayer")
        if moved is not None:
            line += f" (+{moved:.0f}u)"
        print(line)
        for ent in parse_entities(row["entities"]) + parse_entities(row["watch"]):
            if matches(ent, wanted):
                print("      " + fmt_entity(ent))


def print_marks(rows, marks, wanted, seconds):
    if not marks:
        print("\nno marks")
        return
    for mark in marks:
        print(f"\nMARK {mark['note']} at game time {mark['game_time']} on {mark['map']} "
              f"(wall {mark['wall']})")
        index = min(range(len(rows)),
                    key=lambda i: abs(float(rows[i]["game_time"] or 0) - float(mark["game_time"] or 0)))
        print_window(window(rows, index, seconds), wanted)


def print_console(console_path, marks, seconds):
    if not os.path.exists(console_path):
        return
    lines = []
    with open(console_path, errors="replace") as handle:
        for line in handle:
            parts = line.rstrip("\n").split("\t", 1)
            if len(parts) == 2:
                try:
                    lines.append((float(parts[0]), parts[1]))
                except ValueError:
                    continue
    interesting = ("SCRIPT ERROR", "ERROR", "Warning", "Blocked", "TRAIN(", "Interpenetrat",
                   "Bad field", "wrong FIELD_", "Stack", "crash", "Disconnect")
    for mark in marks:
        stamp = float(mark["wall"])
        print(f"\nconsole around MARK {mark['note']} (game time {mark['game_time']}):")
        shown = 0
        for when, text in lines:
            if abs(when - stamp) <= seconds and any(word in text for word in interesting):
                print(f"  {when - stamp:+7.1f}s {text}")
                shown += 1
                if shown >= 40:
                    break
        if not shown:
            print("  (nothing interesting in that window)")


def find_stalls(rows, wanted, min_seconds=3.0, min_player_move=100.0):
    """Watch entities whose origin freezes while the player keeps moving."""
    stalls = []
    current = {}
    for row in rows:
        entities = parse_entities(row["entities"]) + parse_entities(row["watch"])
        seen = {}
        for ent in entities:
            if matches(ent, wanted) and ent["origin"]:
                seen[ent["name"] or ent["cls"]] = ent
        for key, ent in seen.items():
            state = current.get(key)
            if state is None:
                current[key] = dict(ent=ent, since=row, player=parse_vec(row["player"]))
                continue
            moved = dist(state["ent"]["origin"], ent["origin"]) or 0.0
            player_moved = dist(state["player"], parse_vec(row["player"])) or 0.0
            if moved > 5.0:
                state.update(ent=ent, since=row, player=parse_vec(row["player"]))
                continue
            elapsed = float(row["game_time"] or 0) - float(state["since"]["game_time"] or 0)
            if elapsed >= min_seconds and player_moved >= min_player_move:
                stalls.append(dict(name=key, start=state["since"], end=row,
                                   seconds=elapsed, player_moved=player_moved))
                state.update(ent=ent, since=row, player=parse_vec(row["player"]))
    return stalls


def print_watch_summary(rows, wanted):
    """Track every watched entity over the session, including NaN and stalls."""
    tracks = {}
    nan_hits = []
    for row in rows:
        for ent in parse_entities(row["entities"]) + parse_entities(row["watch"]):
            if not matches(ent, wanted):
                continue
            key = ent["name"] or ent["cls"]
            raw = " ".join(str(ent[f]) for f in ("origin", "velocity", "angles"))
            if "nan" in raw.lower() or "inf" in raw.lower():
                nan_hits.append((row["game_time"], key, raw))
            track = tracks.setdefault(key, dict(cls=ent["cls"], samples=0, first=None, last=None,
                                               distance=0.0, frozen=0, max_speed=0.0))
            track["samples"] += 1
            if track["last"] is not None and ent["origin"]:
                track["distance"] += dist(track["last"], ent["origin"]) or 0.0
            if track["last"] is not None and ent["origin"] == track["last"]:
                track["frozen"] += 1
            if ent["velocity"]:
                track["max_speed"] = max(track["max_speed"], math.sqrt(sum(v * v for v in ent["velocity"])))
            track["first"] = track["first"] or row["game_time"]
            track["last_origin"] = ent["origin"]
            track["last"] = ent["origin"]
            track["parent"] = ent["parent"]
            track["last_time"] = row["game_time"]
    print("\nwatch summary:")
    for key, track in tracks.items():
        origin = track.get("last_origin") or (0, 0, 0)
        print(f"  {key} ({track['cls']}): {track['samples']} samples, moved {track['distance']:.0f}u, "
              f"frozen in {track['frozen']} samples, max reported speed {track['max_speed']:.0f}, "
              f"ends at {origin[0]:.0f},{origin[1]:.0f},{origin[2]:.0f} "
              f"parent={track['parent']}")
    if nan_hits:
        print(f"  NaN/Inf values: {len(nan_hits)}")
        for when, key, raw in nan_hits[:10]:
            print(f"    t={when} {key}: {raw}")
    else:
        print("  no NaN/Inf in watched origins, velocities or angles")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("session", help="session directory from recorder.py")
    parser.add_argument("--entity", default="", help="name or class:<name> to show")
    parser.add_argument("--window", type=float, default=10.0,
                        help="seconds of state to print around each mark (default 10)")
    parser.add_argument("--stall-seconds", type=float, default=3.0,
                        help="report a watch entity as stuck after this long (default 3)")
    args = parser.parse_args()
    meta_path = os.path.join(args.session, "session.json")
    meta = json.load(open(meta_path)) if os.path.exists(meta_path) else {}
    rows = read_rows(os.path.join(args.session, "snapshots.tsv"))
    marks = read_rows(os.path.join(args.session, "marks.tsv"))
    summarise(rows, meta)
    print_marks(rows, marks, args.entity, args.window)
    print_console(os.path.join(args.session, "console.log"), marks, args.window)
    if args.entity:
        print_watch_summary(rows, args.entity)
        stalls = find_stalls(rows, args.entity, args.stall_seconds)
        print(f"\nstalls for {args.entity}: {len(stalls)}")
        for stall in stalls:
            print(f"  stuck {stall['seconds']:.1f}s from t={stall['start']['game_time']} "
                  f"to t={stall['end']['game_time']} on {stall['start']['map']} "
                  f"(player moved {stall['player_moved']:.0f}u meanwhile)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

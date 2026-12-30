#!/usr/bin/env python3
"""Read the user commands out of a Source (HL2DEMO) demo.

The playtest recorder's only record of buttons and mouse deltas is the demo
(tools/playtest/README.md, "Files as an interface"): view angles appear in
snapshots.tsv every 0.5 s, but the usercmd stream lives in dem_usercmd packets.
This module decodes them so a replay can re-simulate the recorded input.

Layout (engine/demobuffer.h, engine/demofile.cpp, game/shared/usercmd.cpp):

    demo file  = 1072-byte header, then packets
    packet     = 1 byte cmd, int32 tick, 1 byte player slot, payload
    dem_usercmd payload = int32 command number, int32 byte count, then the
                          bit-packed CUserCmd from WriteUsercmd, delta-coded
                          against the previous command (a null command first)
    dem_signon/dem_packet payload = democmdinfo_t, two int32 sequence numbers,
                          int32-sized raw data
    dem_consolecmd/dem_datatables/dem_stringtables payload = int32-sized data
    dem_customdata payload = int32 callback, int32-sized data
    dem_synctick payload = empty; dem_stop ends the file

    CUserCmd fields, in order, each preceded by a "changed" bit:
      command_number (32), tick_count (32), viewangles[3] (float32),
      forwardmove/sidemove/upmove (float32), buttons (32), impulse (8),
      weaponselect (11, and weaponsubtype (6) when it changed),
      mousedx/mousedy (int16), entitygroundcontact (count + entries),
      player_held_entity (int16), held_entity_was_grabbed_through_portal
      (int16), command_acknowledgements_pending (int16),
      predictedPortalTeleportations (byte).
    Head angles are absent: IsHeadTrackingEnabled() is false in this port.

Command line:
    python3 tools/tests/demo_usercmds.py <demo.dem>            # summary
    python3 tools/tests/demo_usercmds.py <demo.dem> --json     # every command
    python3 tools/tests/demo_usercmds.py <demo.dem> --check    # validate only
"""
import argparse
import json
import struct
import sys

DEMO_HEADER_SIZE = 1072
DEM_SIGNON, DEM_PACKET, DEM_SYNCTICK, DEM_CONSOLE, DEM_USERCMD = 1, 2, 3, 4, 5
DEM_DATATABLES, DEM_STOP, DEM_CUSTOMDATA, DEM_STRINGTABLES = 6, 7, 8, 9
CMD_NAMES = {DEM_SIGNON: "signon", DEM_PACKET: "packet", DEM_SYNCTICK: "synctick",
             DEM_CONSOLE: "console", DEM_USERCMD: "usercmd", DEM_DATATABLES: "datatables",
             DEM_STOP: "stop", DEM_CUSTOMDATA: "customdata", DEM_STRINGTABLES: "stringtables"}
# democmdinfo_t is two Split_t records of flags + six vectors.
DEMOCMDINFO_SIZE = 2 * (4 + 6 * 12)
MAX_EDICT_BITS = 11
WEAPON_SUBTYPE_BITS = 6


class BitReader:
    """LSB-first bit reader, matching bf_read."""

    def __init__(self, data, bit=0):
        self.data = data
        self.bit = bit

    def read(self, count):
        value = 0
        for index in range(count):
            byte = self.data[(self.bit + index) >> 3] if (self.bit + index) >> 3 < len(self.data) else 0
            value |= ((byte >> ((self.bit + index) & 7)) & 1) << index
        self.bit += count
        return value

    def signed(self, count):
        value = self.read(count)
        if value & (1 << (count - 1)):
            value -= 1 << count
        return value

    def float(self):
        return struct.unpack("<f", struct.pack("<I", self.read(32)))[0]

    def coord(self):
        value = 0.0
        if self.read(1):
            sign = self.read(1)
            integer = self.read(14)
            value = -integer if sign else integer
        if self.read(1):
            sign = self.read(1)
            fraction = self.read(5) * (1.0 / 32.0)
            value += -fraction if sign else fraction
        return value


def decode_usercmd(reader, previous):
    """Decode one CUserCmd, delta-coded against `previous` (ReadUsercmd's twin)."""
    command = dict(previous)
    command["command_number"] = reader.read(32) if reader.read(1) else previous["command_number"] + 1
    command["tick_count"] = reader.read(32) if reader.read(1) else previous["tick_count"] + 1
    angles = list(previous["viewangles"])
    for index in range(3):
        if reader.read(1):
            angles[index] = reader.float()
    command["viewangles"] = angles
    for name in ("forwardmove", "sidemove", "upmove"):
        if reader.read(1):
            command[name] = reader.float()
    if reader.read(1):
        command["buttons"] = reader.read(32)
    if reader.read(1):
        command["impulse"] = reader.read(8)
    if reader.read(1):
        command["weaponselect"] = reader.read(MAX_EDICT_BITS)
        if reader.read(1):
            command["weaponsubtype"] = reader.read(WEAPON_SUBTYPE_BITS)
    if reader.read(1):
        command["mousedx"] = reader.signed(16)
    if reader.read(1):
        command["mousedy"] = reader.signed(16)
    # entitygroundcontact: the client build always writes the flag.
    if reader.read(1):
        count = reader.signed(16)
        contacts = []
        for _ in range(max(0, min(count, 64))):
            contacts.append({"entindex": reader.read(MAX_EDICT_BITS),
                             "minheight": reader.coord(), "maxheight": reader.coord()})
        command["groundcontact"] = contacts
    if reader.read(1):
        command["player_held_entity"] = reader.signed(16)
    if reader.read(1):
        command["held_entity_grabbed_through_portal"] = reader.signed(16)
    if reader.read(1):
        command["command_acknowledgements_pending"] = reader.signed(16)
    if reader.read(1):
        command["predicted_portal_teleportations"] = reader.read(8)
    return command


def null_command():
    return {"command_number": -1, "tick_count": -1,
            "viewangles": [0.0, 0.0, 0.0], "forwardmove": 0.0, "sidemove": 0.0,
            "upmove": 0.0, "buttons": 0, "impulse": 0, "weaponselect": 0,
            "weaponsubtype": 0, "mousedx": 0, "mousedy": 0, "groundcontact": [],
            "player_held_entity": -1, "held_entity_grabbed_through_portal": -1,
            "command_acknowledgements_pending": -1, "predicted_portal_teleportations": 0}


def read_demo(path, check_only=False):
    """Parse a demo; return (header, commands, packet counts).

    Only dem_usercmd payloads are decoded; every other packet is skipped by its
    own framing so the file position stays exact.
    """
    data = open(path, "rb").read()
    if data[:8] != b"HL2DEMO\x00":
        raise SystemExit(f"{path} is not a Source demo")

    def string_at(offset):
        return data[offset:offset + 260].split(b"\x00")[0].decode(errors="replace")

    header = {"path": path, "protocol": struct.unpack("<i", data[8:12])[0],
              "server": string_at(16), "client": string_at(276), "map": string_at(536),
              "game": string_at(796),
              "playback_seconds": round(struct.unpack("<f", data[1056:1060])[0], 3),
              "ticks": struct.unpack("<i", data[1060:1064])[0],
              "frames": struct.unpack("<i", data[1064:1068])[0]}

    position = DEMO_HEADER_SIZE
    counts = {}
    commands = []
    previous = null_command()
    size = len(data)
    while position < size:
        cmd = data[position]
        if cmd < DEM_SIGNON or cmd > DEM_STRINGTABLES:
            raise SystemExit(f"{path}: invalid packet {cmd} at offset {position}")
        tick = struct.unpack("<i", data[position + 1:position + 5])[0]
        position += 6
        counts[CMD_NAMES[cmd]] = counts.get(CMD_NAMES[cmd], 0) + 1
        if cmd == DEM_STOP:
            break
        if cmd == DEM_SYNCTICK:
            continue
        if cmd in (DEM_SIGNON, DEM_PACKET):
            position += DEMOCMDINFO_SIZE + 8
            length = struct.unpack("<i", data[position:position + 4])[0]
            position += 4 + max(0, length)
            continue
        if cmd == DEM_USERCMD:
            sequence = struct.unpack("<i", data[position:position + 4])[0]
            length = struct.unpack("<i", data[position + 4:position + 8])[0]
            payload = data[position + 8:position + 8 + max(0, length)]
            position += 8 + max(0, length)
            if not check_only:
                command = decode_usercmd(BitReader(payload), previous)
                command["sequence"] = sequence
                command["tick"] = tick
                commands.append(command)
                previous = command
            continue
        if cmd in (DEM_CONSOLE, DEM_DATATABLES, DEM_STRINGTABLES):
            length = struct.unpack("<i", data[position:position + 4])[0]
            position += 4 + max(0, length)
            continue
        if cmd == DEM_CUSTOMDATA:
            length = struct.unpack("<i", data[position + 4:position + 8])[0]
            position += 8 + max(0, length)
            continue
        raise SystemExit(f"{path}: unhandled packet {cmd} at offset {position}")
    return header, commands, counts


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("demo")
    parser.add_argument("--json", action="store_true", help="print every command")
    parser.add_argument("--check", action="store_true", help="validate framing only")
    args = parser.parse_args()
    header, commands, counts = read_demo(args.demo, check_only=args.check)
    print(json.dumps({"header": header, "packets": counts, "commands": len(commands)}))
    if args.check:
        return 0
    if args.json:
        print(json.dumps(commands))
        return 0
    if not commands:
        return 0
    buttons = set()
    for command in commands:
        buttons.add(command["buttons"])
    print(f"ticks {commands[0]['tick']}..{commands[-1]['tick']}, "
          f"command numbers {commands[0]['command_number']}..{commands[-1]['command_number']}, "
          f"{len(buttons)} distinct button masks")
    for command in commands[:3] + commands[-2:]:
        print(json.dumps({key: command[key] for key in
                          ("tick", "sequence", "command_number", "tick_count", "viewangles",
                           "forwardmove", "sidemove", "buttons", "mousedx", "mousedy")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())

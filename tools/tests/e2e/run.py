#!/usr/bin/env python3
"""Play a Linux or Windows build in a small home-made map and check what happens. Needs no Portal 2 files.

    python3 tools/tests/e2e/run.py
    python3 tools/tests/e2e/run.py --only physics_fall,save_load
    python3 tools/tests/e2e/run.py --build-dir build_windows_x64 --keep /tmp/run

The game runs under Xvfb with software OpenGL and is driven through its network console. Its sound
goes to a file. A build for another processor runs under QEMU, without the checks that need full
speed: the movie, fullscreen, menus, mouse and controller. A Windows build runs under Wine, without
the two checks of fullscreen sizes that only the Linux and Mac builds follow. Exit status is 1 when
any check fails.
"""
import argparse
import concurrent.futures
import json
import math
import os
import pathlib
import re
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import time

sys.path[:0] = [str(folder) for folder in pathlib.Path(__file__).resolve().parents[:2]]
import content
from game import SAMPLE_RATE, WINDOW, Game, emulator, expect, program
from skips import skip

GRAVITY = 600.0
HALL, CHAMBER, LEVEL, COOP = content.MAPS
# a wide screen, a 4:3 fullscreen size that does not fit its shape, a mouse and a controller
DESKTOP = "desktop"
SCREEN = (1920, 1080)
FULLSCREEN = ("-w", "1024", "-h", "768", "-fullscreen")
CHECKS = {HALL: [], CHAMBER: [], LEVEL: [], COOP: [], DESKTOP: []}


def check(group):
    def add(function):
        CHECKS[group].append(function)
        return function
    return add


def start(game, group):
    if group == DESKTOP:
        game.start(*content.ARGS, "+map", HALL, window=FULLSCREEN, screen=SCREEN)
    elif group == COOP:
        # otherwise the host goes back to the menu when its partner takes over 10 seconds
        game.start(*content.ARGS, "+mp_wait_for_other_player_notconnecting_timeout", "9999",
                   "+mp_wait_for_other_player_timeout", "9999", "+map", group)
    else:
        game.start(*content.ARGS, "+map", group)
    game.wait_for_player()
    game.wait(1)


def distance(a, b):
    return math.dist(a, b)


@check(HALL)
def steam_stays_out(game):
    """The only Steam library the game loads is our stand-in, which never looks for the real one."""
    maps = pathlib.Path(f"/proc/{game.process.pid}/maps").read_text()
    loaded = {path for path in map(pathlib.Path, re.findall(r"/.*", maps))
              if re.search(r"steam.*\.(so|dll)", path.name, re.IGNORECASE)}
    expect(sorted(path.name for path in loaded) in (["libsteam_api.so"], ["steam_api.dll"]),
           f"loaded {sorted(map(str, loaded))}")
    # Valve's steam_api names the client library that it goes on to load
    expect(not re.search(rb"steamclient(64|_linux)?\.(so|dll)", loaded.pop().read_bytes()),
           "steam_api is Valve's, not the stand-in")


@check(HALL)
def physics_fall(game):
    """A box falls as fast as gravity says, then comes to rest on the floor."""
    # a level box can land balanced on one edge, so turn it a little
    game.place("fall_box", (0, 0, 600), (12, 25, 7))
    samples = []
    while len(samples) < 200:
        samples.append(game.state("fall_box"))
        if samples[-1][1][2] < 60:
            break
    falling = [(t, p[2]) for t, p in samples if 100 < p[2] < 590]
    expect(len(falling) >= 4, f"saw only {len(falling)} positions during the fall")
    (t0, z0), (t1, z1) = falling[0], falling[-1]
    predicted = math.sqrt(2 * (600 - z1) / GRAVITY) - math.sqrt(2 * (600 - z0) / GRAVITY)
    expect(abs((t1 - t0) - predicted) < 0.1,
           f"fell from {z0:.0f} to {z1:.0f} in {t1 - t0:.2f} s, expected {predicted:.2f} s")
    game.wait(4)
    first = game.state("fall_box")[1]
    game.wait(1)
    second = game.state("fall_box")[1]
    expect(abs(second[2] - content.CUBE) < 1, f"rests at height {second[2]:.1f}, expected 20")
    expect(distance(first, second) < 0.5, f"still moving: {first} then {second}")


@check(HALL)
def physics_wakes(game):
    """A resting box falls when the shelf under it goes away, and a trigger notices it."""
    game.console("ent_fire shelf Enable")
    game.place("shelf_box", (240, 0, 140))
    game.wait(3)
    height = game.state("shelf_box")[1][2]
    expect(abs(height - 136) < 2, f"box is at {height:.1f}, not on the shelf at 136")
    game.console("ent_fire shelf Disable")
    game.wait(3)
    height = game.state("shelf_box")[1][2]
    expect(height < 40, f"box stayed at {height:.1f} after its shelf went away")
    expect(game.fired("under_shelf"), "the trigger under the shelf did not notice the box")


@check(HALL)
def lift_carries_box(game):
    """A lift moves at its set speed and carries the box on it up and down."""
    game.console("ent_fire lift Close")
    game.wait(3)
    game.place("lift_box", (520, 0, 40))
    game.wait(2)
    game.console("ent_fire lift Open")
    game.wait(1)
    t0, low = game.state("lift")
    game.wait(0.5)
    t1, high = game.state("lift")
    speed = (high[2] - low[2]) / (t1 - t0)
    expect(abs(speed - 80) < 8, f"lift moves at {speed:.0f} units/s, expected 80")
    game.wait(2)
    gap = game.state("lift_box")[1][2] - game.state("lift")[1][2]
    expect(abs(game.state("lift")[1][2] - 168) < 1, "lift did not reach the top")
    expect(abs(gap - 28) < 2, f"box is {gap:.1f} above the lift, expected 28")
    game.console("ent_fire lift Close")
    game.wait(3)
    height = game.state("lift_box")[1][2]
    expect(abs(height - 36) < 2, f"box is at {height:.1f} after the lift came down, expected 36")


@check(HALL)
def train_follows_path(game):
    """A train visits every corner of its path in order and carries a personality core along."""
    corners = [(900, -200), (1300, -200), (1300, 200), (900, 200)]
    visits = []
    end = game.state("train")[0] + 17
    while True:
        now, (x, y, z) = game.state("train")
        gap = distance(game.state("rail_core")[1], (x, y, z))
        expect(abs(gap - 66) < 25, f"the core riding the train is {gap:.0f} units away from it")
        off = min(abs(x - 900), abs(x - 1300), abs(y - 200), abs(y + 200))
        expect(off < 30 and abs(z - 64) < 2, f"train left its path at {x:.0f} {y:.0f} {z:.0f}")
        for index, corner in enumerate(corners):
            if math.dist((x, y), corner) < 60 and visits[-1:] != [index]:
                visits.append(index)
        if now > end:
            break
    expect(len(visits) >= 8, f"train passed only these corners in 17 s: {visits}")
    expect(all((b - a) % 4 == 1 for a, b in zip(visits, visits[1:])), f"wrong order: {visits}")


@check(HALL)
def button_opens_door(game):
    """Pressing a button opens the door it is wired to."""
    before = game.state("door")[1][2]
    expect(abs(before - 64) < 1, f"door starts at {before:.0f}, expected 64")
    game.console("ent_fire button Press")
    game.wait(3)
    after = game.state("door")[1][2]
    expect(abs(after - 192) < 1, f"door is at {after:.0f}, expected 192")


@check(HALL)
def player_walks(game):
    """Holding forward walks the player along the floor, and letting go stops him."""
    start = game.state("player")[1]
    game.console("+forward")
    game.wait(1.5)
    game.console("-forward")
    game.wait(1)
    first = game.state("player")[1]
    game.wait(0.5)
    second = game.state("player")[1]
    expect(first[0] - start[0] > 100, f"walked only {first[0] - start[0]:.0f} units")
    expect(abs(first[2] - start[2]) < 2, f"height changed from {start[2]:.1f} to {first[2]:.1f}")
    expect(distance(first, second) < 1, "kept moving after the key was released")


def save_then_load(game, *between):
    """Save, run the commands in between, and load the save again."""
    game.console("save e2e", timeout=60)
    game.wait(1)
    expect(any(path.stat().st_size > 1000 for path in game.portal2.rglob("e2e.sav")),
           "no save file was written")
    game.console(*between)
    game.wait(3)
    before = float(game.value("Time()"))
    game.console("load e2e", timeout=60)
    deadline = time.monotonic() + 60
    while True:
        try:
            if float(game.value("Time()")) < before:
                break
        except AssertionError:
            pass
        expect(time.monotonic() < deadline, "the clock never went back, so nothing was loaded")
        time.sleep(0.25)
    game.wait_for_player()
    game.wait(1)


@check(HALL)
def save_load(game):
    """A load restores positions, and things that moved before the save move again."""
    game.console("ent_fire lift Open")
    game.wait(4)
    game.place("fall_box", (0, 300, 24))
    game.wait(3)
    saved = {name: game.state(name)[1] for name in ("player", "lift", "lift_box", "fall_box")}
    save_then_load(game, "ent_fire lift Close", "ent_fire fall_box Kill")
    for name, position in saved.items():
        moved = distance(game.state(name)[1], position)
        expect(moved < 3, f"{name} is {moved:.1f} units from where it was saved")
    train = game.state("train")[1]
    game.wait(1)
    expect(distance(game.state("train")[1], train) > 50, "the train stopped after the load")
    game.console("ent_fire lift Close")
    game.wait(3)
    height = game.state("lift_box")[1][2]
    expect(abs(height - 36) < 2, f"box is at {height:.1f} after riding down, expected 36")


@check(HALL)
def title_message(game):
    """The game keeps running after a map shows a message from titles.txt."""
    game.console("ent_fire title ShowMessage")
    game.wait(1)
    game.state("player")


@check(HALL)
def command_order(game):
    """Commands after exec wait for every line of the file."""
    token = "ORDER_" + secrets.token_hex(4)
    (game.portal2 / "cfg/e2e_order.cfg").write_text(
        "".join(f"echo {token}_{word}\n" for word in "abc"))
    game.console(f"exec e2e_order; echo {token}_later")
    game.wait(0.5)
    log = (game.portal2 / "console.log").read_text(errors="replace")
    words = re.findall(token + r"_(\w+)", log)
    expect(words == ["a", "b", "c", "later"], f"ran in the order {words}")


def heard(data):
    """Length in seconds and pitch in Hz of the one tone in raw 16-bit stereo sound."""
    left = struct.unpack_from(f"<{len(data) // 4 * 2}h", data)[::2]
    loud = [i for i, sample in enumerate(left) if abs(sample) > 500]
    expect(loud, "nothing was heard")
    tone = left[loud[0]:loud[-1] + 1]
    seconds = len(tone) / SAMPLE_RATE
    return seconds, sum(1 for a, b in zip(tone, tone[1:]) if a < 0 <= b) / seconds


@check(HALL)
def sound_plays(game):
    """A 440 Hz tone comes out of the mixer at the right pitch and length."""
    start = game.recorded()
    game.console("volume 1", "play e2e/tone.wav")
    time.sleep(3)
    seconds, pitch = heard(game.recording(start, 3))
    expect(abs(seconds - 1) < 0.1, f"the tone lasted {seconds:.2f} s, expected 1")
    expect(abs(pitch - 440) < 5, f"heard {pitch:.0f} Hz, expected 440")


@check(HALL)
def mp3_plays(game):
    """An MP3, and one named .wav like retail's speech, play at the right pitch and length."""
    for name, hertz in (("song.mp3", 550), ("speech.wav", 660)):
        start = game.recorded()
        game.console("volume 1", f"play e2e/{name}")
        time.sleep(3)
        seconds, pitch = heard(game.recording(start, 3))
        expect(abs(seconds - 1) < 0.1, f"{name} lasted {seconds:.2f} s, expected 1")
        expect(abs(pitch - hertz) < 5, f"{name}: heard {pitch:.0f} Hz, expected {hertz}")


@check(HALL)
def movie_in_step(game):
    """A 6 second movie's picture and sound both take 6 seconds at 45 frames per second."""
    game.console("fps_max 45")
    begun = time.monotonic()
    game.console("playvideo_exitcommand_nointerrupt e2e echo MOVIE_OVER")
    game.wait_for_log("MOVIE_OVER", 30)
    picture = time.monotonic() - begun
    game.console("fps_max 0")
    expect(abs(picture - 6) < 1, f"the picture took {picture:.2f} s, expected 6")
    # the movie opens the sound file again and writes from its start
    seconds, pitch = heard(game.sound.read_bytes()[:12 * 4 * SAMPLE_RATE])
    expect(abs(seconds - 6) < 0.4, f"the sound lasted {seconds:.2f} s, expected 6")
    expect(abs(pitch - 440) < 5, f"heard {pitch:.0f} Hz, expected 440")


def take_picture(game, name):
    """The JPEG file of what the game draws."""
    game.console(f"jpeg {name} 90")
    shot = game.portal2 / f"screenshots/{name}.jpg"
    deadline = time.monotonic() + 20
    while not shot.exists() or shot.read_bytes()[-2:] != b"\xff\xd9":
        expect(time.monotonic() < deadline, "no screenshot was written")
        time.sleep(0.2)
    return shot


def brightness(game, name):
    """The mean of the picture's pixels, from 0 to 255."""
    pixels = subprocess.run(["ffmpeg", "-v", "error", "-i", take_picture(game, name), "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                            stdout=subprocess.PIPE, check=True).stdout
    return sum(pixels) / len(pixels)


def expect_sizes(game, name, window, picture):
    time.sleep(1)
    # an emulated game takes a few seconds
    deadline = time.monotonic() + 5
    while game.window_size() != window and time.monotonic() < deadline:
        time.sleep(0.2)
    seen = game.window_size(), jpeg_size(take_picture(game, name).read_bytes())
    expect(seen == (window, picture),
           f"{name}: the window is {seen[0]} and the picture {seen[1]}, "
           f"expected {window} and {picture}")


@check(HALL)
def video_settings(game):
    """Changing resolution and quality in a map resizes the window and the picture."""
    for wide, tall in ((1024, 768), (800, 600)):
        game.console(f"mat_setvideomode {wide} {tall} 1", "mat_picmip 1", "mat_antialias 0",
                     timeout=60)
        expect_sizes(game, f"windowed_{wide}", (wide, tall), (wide, tall))


@check(HALL)
def small_window(game):
    """A map loads in a 320x240 window."""
    game.stop()
    # the engine takes the first size it finds
    game.start(*content.ARGS, "+map", HALL, window=("-w", "320", "-h", "240", *WINDOW))
    game.wait_for_player()
    game.wait(1)
    expect_sizes(game, "small", (320, 240), (320, 240))


@check(HALL)
def draws_on_second_thread(game):
    """The game counts more than one processor core where there is one, and draws on a second thread."""
    cores = pathlib.Path("/sys/devices/system/cpu").glob("cpu[0-9]*/topology/thread_siblings_list")
    if len({core.read_text() for core in cores}) > 1:
        game.wait_for_log("Queued Material System: ENABLED", 5)


@check(HALL)
def exposure_brightens(game):
    """Automatic exposure brightens a dark view, even when drawing changes threads while it first counts pixels."""
    game.stop()
    game.start(*content.ARGS, "+mat_dynamic_tonemapping", "0", "+map", HALL)
    game.wait_for_player()
    game.console("setpos_exact 2980 500 1", "setang 0 0 0", "mat_hdr_manual_tonemap_rate 0", "mat_force_tonemap_scale 1")
    game.wait(1)
    fixed = brightness(game, "exposure_fixed")
    # it starts one count a frame and reads it three frames later, so a change in every frame comes between
    game.console("fps_max 10", "mat_dynamic_tonemapping 1")
    for number in range(20):
        game.console(f"mat_queue_mode {number % 2 * 2}")
        time.sleep(0.1)
    game.console("fps_max 0", "mat_queue_mode -1", "mat_force_tonemap_scale 0")
    game.wait(5)
    automatic = brightness(game, "exposure_automatic")
    expect(automatic > 1.3 * fixed, f"the picture's brightness went from {fixed:.1f} to {automatic:.1f}")


def quit_game(game):
    game.console("echo quitting")
    game.link.sendall(b"quit\n")
    try:
        code = game.process.wait(60)
    except subprocess.TimeoutExpired:
        raise AssertionError("the game still runs 60 s after quit") from None
    expect(code == 0, game.died())


@check(HALL)
def quit_exits(game):
    """The quit command ends the game without a crash."""
    quit_game(game)


@check(CHAMBER)
def core_follows_player(game):
    """A held personality core stays in front of the player while he walks, as Wheatley must."""
    game.wait(1)
    game.console("ent_fire core ForcePickup")
    game.wait(2)
    start = game.state("core")[1]
    hold = distance(start, game.state("player")[1])
    game.console("+forward")
    game.wait(3)
    game.console("-forward")
    game.wait(1)
    end = game.state("core")[1]
    gap = distance(end, game.state("player")[1])
    expect(distance(start, end) > 300, f"the core moved only {distance(start, end):.0f} units")
    expect(abs(gap - hold) < 15, f"the core was {hold:.0f} units away and is now {gap:.0f}")


@check(CHAMBER)
def player_carries_cube(game):
    """The use key picks a cube up, turning swings it around, and the key drops it again."""
    game.console("+use")
    game.wait(0.2)
    game.console("-use")
    game.wait(1)
    game.place("carry_cube", (-740, 300, 20))
    game.console("setpos_exact -800 300 1", "setang 45 0 0")
    game.wait(1)
    game.console("+use")
    game.wait(0.2)
    game.console("-use", "setang 0 0 0")
    game.wait(1)
    held = game.state("carry_cube")[1]
    expect(held[2] > 40, f"the cube is at height {held[2]:.0f}, so it was not picked up")
    game.console("setang 0 90 0")
    game.wait(1.5)
    turned = game.state("carry_cube")[1]
    expect(turned[1] - 300 > 40 and abs(turned[0] + 800) < 20, f"after a turn it is at {turned}")
    game.console("+use")
    game.wait(0.2)
    game.console("-use")
    game.wait(2)
    height = game.state("carry_cube")[1][2]
    expect(abs(height - content.CUBE) < 1, f"the dropped cube is at height {height:.0f}")


@check(CHAMBER)
def cube_presses_floor_button(game):
    """A cube presses a floor button, and taking it off releases the button."""
    expect(not game.fired("floor_pressed"), "the button was pressed before anything touched it")
    game.place("button_cube", (0, 500, 60))
    game.wait(2)
    expect(game.fired("floor_pressed"), "the cube did not press the button")
    expect(not game.fired("floor_released"), "the button came up under the cube")
    game.place("button_cube", (0, 640, 20))
    game.wait(2)
    expect(game.fired("floor_released"), "the button stayed down without the cube")


@check(CHAMBER)
def light_bridge(game):
    """A light bridge holds a cube up, and the cube falls when the bridge goes out."""
    game.place("bridge_cube", (400, -600, 260))
    game.wait(4)
    height = game.state("bridge_cube")[1][2]
    expect(abs(height - 220) < 2, f"the cube is at {height:.0f}, not on the bridge at 220")
    game.console("ent_fire bridge Disable")
    game.wait(2)
    height = game.state("bridge_cube")[1][2]
    expect(height < 40, f"the cube stayed at {height:.0f} after the bridge went out")


@check(CHAMBER)
def funnel_carries_cube(game):
    """An excursion funnel floats a cube along its middle at a steady speed."""
    game.place("funnel_cube", (700, -900, 190))
    game.wait(2)
    t0, a = game.state("funnel_cube")
    game.wait(1.5)
    t1, b = game.state("funnel_cube")
    speed = (b[1] - a[1]) / (t1 - t0)
    expect(110 < speed < 160, f"the cube floats at {speed:.0f} units/s, expected about 135")
    expect(abs(b[2] - 160) < 10 and abs(b[0] - 700) < 10, f"it is off the middle at {b}")


@check(CHAMBER)
def faith_plate(game):
    """A faith plate throws a cube up and lands it on its target."""
    game.place("flung_cube", (-320, 624, 60))
    top, start = 0, game.state("flung_cube")[0]
    while True:
        now, (x, y, z) = game.state("flung_cube")
        top = max(top, z)
        if y < -300 and z < 60:
            break
        expect(now < start + 6, f"the cube never came down near its target, it is at {x, y, z}")
    expect(game.fired("flung"), "the faith plate did not report a throw")
    expect(top > 300, f"the cube rose only to {top:.0f}")
    expect(distance((x, y), (-320, -400)) < 110, f"the cube landed at {x:.0f} {y:.0f}")


@check(CHAMBER)
def laser_powers_catcher(game):
    """A laser powers its catcher until a cube blocks the beam."""
    expect(game.fired("laser_on"), "the catcher has no power")
    expect(not game.fired("laser_off"), "the catcher lost power with nothing in the beam")
    game.place("laser_cube", (-600, -760, 20))
    game.wait(2)
    expect(game.fired("laser_off"), "the cube did not block the beam")


@check(CHAMBER)
def cube_through_portals(game):
    """A cube that falls into a floor portal flies out of a wall portal just as fast."""
    game.place("portal_cube", (0, -500, 300))
    out, start = [], game.state("portal_cube")[0]
    while not out or out[-1][0] < out[0][0] + 0.4:
        now, position = game.state("portal_cube")
        if position[0] > 500:
            out.append((now, position))
        expect(now < start + 5, f"the cube is at {position}")
    (t0, a), (t1, b) = out[0], out[-1]
    expect(abs(a[1] - 500) < 20 and a[2] > 250, f"it came out at {a}, not at the wall portal")
    speed = (a[0] - b[0]) / (t1 - t0)
    fall = math.sqrt(2 * GRAVITY * 300)
    # the air slows it a little
    expect(0.75 < speed / fall < 1.1, f"it left at {speed:.0f} units/s, fell at {fall:.0f}")


@check(CHAMBER)
def player_through_portals(game):
    """A player who walks into one portal comes out of the other and keeps walking."""
    game.console("setpos_exact 850 0 1", "setang 0 0 0")
    game.wait(0.5)
    game.console("+forward")
    game.wait(2.5)
    game.console("-forward")
    game.wait(0.5)
    x, y, z = game.state("player")[1]
    expect(abs(x) < 40 and 600 < y < 1000, f"the player is at {x:.0f} {y:.0f} {z:.0f}")
    expect(abs(z) < 5, f"the player is {z:.0f} units off the floor")


def highest_bounce(game):
    """How high the player gets after falling onto the floor under the gel sprayer."""
    game.console("setpos_exact -750 800 200", "setang 0 0 0")
    top, low, landed, start = 0, math.inf, False, game.state("player")[0]
    while True:
        now, (_, _, z) = game.state("player")
        landed = landed or z < 40 or z > low
        low = min(low, z) if z < 100 else math.inf
        if landed:
            top = max(top, z)
        if now > start + 2.5:
            expect(landed, "the player never came down")
            return top


@check(CHAMBER)
def gel_bounces(game):
    """A player bounces on blue gel and not on the bare floor."""
    height = highest_bounce(game)
    expect(height < 41, f"the player bounced to {height:.0f} on the bare floor")
    # the gel must land on the floor and not on the player
    game.console("setpos_exact -896 0 1", "ent_fire sprayer Start")
    game.wait(2)
    game.console("ent_fire sprayer Stop")
    game.wait(1)
    height = highest_bounce(game)
    expect(height > 150, f"the player rose only to {height:.0f} from the gel")


def set_up_puzzle(game):
    """Hold a core and rest a cube on the light bridge, and return where things are."""
    game.console("ent_fire bridge Enable", "setpos_exact -896 0 1", "setang 0 0 0")
    game.place("bridge_cube", (400, -600, 260))
    game.console("ent_fire core ForcePickup")
    game.wait(3)
    return {name: game.state(name)[1] for name in ("player", "core", "bridge_cube")}


def expect_puzzle(game, saved):
    for name, position in saved.items():
        moved = distance(game.state(name)[1], position)
        expect(moved < 8, f"{name} is {moved:.1f} units from where it was saved")
    cube_through_portals(game)
    light_bridge(game)


@check(CHAMBER)
def puzzle_save_load(game):
    """Portals, a light bridge, a held core and gel still work after a load."""
    if highest_bounce(game) < 150:
        gel_bounces(game)
    saved = set_up_puzzle(game)
    save_then_load(game, "ent_fire bridge Disable", "removeallpaint")
    expect_puzzle(game, saved)
    height = highest_bounce(game)
    expect(height > 150, f"the player rose only to {height:.0f} from the gel")


def wait_for_map(game, name):
    deadline = time.monotonic() + 60
    while True:
        try:
            if game.value("GetMapName()") == name:
                break
        except AssertionError:
            pass
        expect(time.monotonic() < deadline, f"{name} did not load")
        time.sleep(0.25)
    game.wait_for_player()
    game.wait(1)


@check(CHAMBER)
def change_map(game):
    """Another map loads in the same game and runs."""
    game.console(f"map {HALL}", timeout=60)
    wait_for_map(game, HALL)
    button_opens_door(game)


def health(game):
    return int(game.value('Entities.FindByClassname(null, "player").GetHealth()'))


def tap(game, key):
    game.console(f"+{key}")
    game.wait(0.2)
    game.console(f"-{key}")
    game.wait(1)


@check(LEVEL)
def script_thinks(game):
    """A map script's think function runs as often as it asks to, twice a second."""
    thoughts = 'Entities.FindByName(null, "counter").GetScriptScope().thoughts'
    before = int(game.value(thoughts))
    game.wait(5)
    count = int(game.value(thoughts)) - before
    expect(9 <= count <= 11, f"it ran {count} times in 5 seconds, expected 10")


@check(LEVEL)
def scene_plays(game):
    """A scene makes its actor speak, fires its trigger and ends, each at the right second."""
    start = game.recorded()
    game.console("volume 1", "ent_fire scene Start")
    game.wait(3)
    expect(game.fired("scene_end"), "the scene did not end")
    begin, middle, end = (float(game.value(f"::scene_{part}")) for part in
                          ("start", "middle", "end"))
    expect(abs(middle - begin - 1) < 0.15, f"the trigger fired after {middle - begin:.2f} s")
    expect(abs(end - begin - 2) < 0.15, f"the scene took {end - begin:.2f} s, expected 2")
    seconds, pitch = heard(game.recording(start, 3))
    expect(abs(seconds - 1) < 0.1 and abs(pitch - 440) < 5,
           f"the line was {seconds:.2f} s at {pitch:.0f} Hz, expected 1 s at 440")


@check(LEVEL)
def portal_gun(game):
    """The player shoots a portal onto two walls, and walks into one and out of the other."""
    game.console("give_portalgun", "upgrade_portalgun", "setpos_exact 600 0 1", "setang 0 0 0")
    game.wait(1)
    tap(game, "attack")
    game.console("setang 0 90 0")
    game.wait(0.5)
    tap(game, "attack2")
    game.console("setang 0 0 0")
    game.wait(0.5)
    game.console("+forward")
    game.wait(3)
    game.console("-forward")
    game.wait(0.5)
    x, y, _ = game.state("player")[1]
    expect(abs(x - 600) < 40 and y > 700, f"the player is at {x:.0f} {y:.0f}")


@check(LEVEL)
def fizzler(game):
    """A fizzler dissolves a cube, and closes the portals of a player who walks through it."""
    game.place("fizzle_cube", (-592, 700, 40))
    game.wait(3)
    expect(game.fired("dissolved"), "the fizzler did not notice the cube")
    expect(game.value('Entities.FindByName(null, "fizzle_cube") == null') == "true",
           "the cube is still there")
    game.console("give_portalgun", "upgrade_portalgun", "setpos_exact -700 800 1",
                 "setang 0 90 0")
    game.wait(1)
    tap(game, "attack")
    expect(not game.fired("fizzled"), "a portal closed before the player touched the fizzler")
    game.console("setang 0 0 0")
    game.wait(0.5)
    game.console("+forward")
    game.wait(1.5)
    game.console("-forward")
    expect(game.fired("fizzled"), "the portal stayed open")


def top_speed(game):
    """The fastest the player gets while he walks over the floor under the gel sprayers."""
    game.console("setpos_exact -400 300 1", "setang 0 0 0")
    game.wait(0.5)
    game.console("+forward")
    best, (before, a) = 0, game.state("player")
    end = before + 1.5
    while before < end:
        now, b = game.state("player")
        if now - before > 0.4:
            best = max(best, distance(a, b) / (now - before))
            before, a = now, b
    game.console("-forward")
    game.wait(0.5)
    return best


@check(LEVEL)
def speed_gel(game):
    """Orange gel makes the player run several times faster than the bare floor."""
    bare = top_speed(game)
    expect(abs(bare - 175) < 15, f"he walks at {bare:.0f} units/s on the bare floor, expected 175")
    game.console("setpos_exact -896 0 1", "ent_fire sprayer Start")
    game.wait(3)
    game.console("ent_fire sprayer Stop")
    game.wait(1)
    fast = top_speed(game)
    expect(fast > 400, f"he reaches only {fast:.0f} units/s on the gel")


@check(LEVEL)
def turret_kills_player(game):
    """A turret sees the player and shoots him dead, and the last save loads by itself."""
    game.console("setpos_exact 200 -800 1", "setang 0 180 0")
    game.wait(1)
    game.console("save e2e_turret", timeout=60)
    game.wait(1)
    full = health(game)
    game.console("ent_fire turret Enable")
    saved, lowest = game.state("player")[0], full
    deadline = time.monotonic() + 300
    while lowest > 0:
        expect(time.monotonic() < deadline, f"the player still has {lowest} health")
        lowest = min(lowest, health(game))
    expect(game.fired("turret_saw"), "the turret did not report the player")
    while True:
        try:
            game.console("+attack", "-attack")
            if health(game) == full and game.state("player")[0] < saved + 2:
                break
        except AssertionError:
            expect(game.process.poll() is None, game.died())
        expect(time.monotonic() < deadline, "no save loaded after the player died")
        time.sleep(0.25)


@check(LEVEL)
def level_exit(game):
    """The exit of a level leads to the entry of the next, and the player keeps his gun."""
    game.console("give_portalgun", "setpos_exact 50 100 1")
    game.wait(1)
    game.console(f"ent_fire exit ChangeLevel {HALL}")
    wait_for_map(game, HALL)
    # 50 and 100 units from the exit's landmark, as he was before
    position = game.state("player")[1]
    expect(distance(position, (-550, -200, 0)) < 5, f"the player arrived at {position}")
    expect(game.value('Entities.FindByClassname(null, "weapon_portalgun") != null') == "true",
           "the player lost his gun")


def jpeg_size(data):
    at = 2
    while at < len(data):
        marker, length = struct.unpack_from(">HH", data, at)
        if 0xFFC0 <= marker <= 0xFFC2:
            tall, wide = struct.unpack_from(">HH", data, at + 5)
            return wide, tall
        at += 2 + length
    raise AssertionError("not a JPEG")


@check(COOP)
def second_player_joins(game):
    """A second game joins over the network, draws its HUD, and both games see its player walk."""
    partner = Game(game.build_dir, game.run.parent / "content", game.run.parent / "partner")
    player = 'Entities.FindByClassname(Entities.FindByClassname(null, "player"), "player")'
    deadline = time.monotonic() + 240

    def wait_until(condition, problem):
        while game.value(condition) != "true":
            died = partner.died()
            expect(not died and time.monotonic() < deadline, died or problem)

    try:
        partner.start(*content.ARGS, "+connect", f"{game.address}:27015")
        wait_until(f"{player} != null", "no second player")
        # the server lets the robots go once both games have loaded
        partner.console("+forward", timeout=60)
        wait_until(f"{player}.GetOrigin().x > -200", "the second player did not walk")
        partner.console("-forward")
        game.wait(1)
        seen = float(game.value(f"{player}.GetOrigin().x"))
        # scripts run only in the server
        own = float(re.search(r"setpos (\S+)", partner.console("getpos"))[1])
        expect(abs(seen - own) < 1, f"he is at {seen:.1f} in one game and {own:.1f} in the other")
        expect('"cl_drawhud" = "1"' in partner.console("cl_drawhud"), "the joined game drew no HUD")
    finally:
        partner.stop()


@check(DESKTOP)
def fullscreen_fallback(game):
    """A 4:3 fullscreen size on a wide screen, asked for or saved, becomes the screen's own size."""
    expect_sizes(game, "asked_for", SCREEN, SCREEN)
    game.stop()
    (game.portal2 / "cfg/video.txt").write_text(
        '"VideoConfig" { "setting.fullscreen" "1" "setting.nowindowborder" "0" '
        '"setting.defaultres" "1024" "setting.defaultresheight" "768" }\n')
    game.start(*content.ARGS, "+map", HALL, window=(), screen=SCREEN)
    game.wait_for_player()
    expect_sizes(game, "saved", SCREEN, SCREEN)


@check(DESKTOP)
def fullscreen_changes(game):
    """Changing the resolution works in fullscreen, going to a window, and going back."""
    for name, size, windowed in (("smaller", (1280, 720), 0), ("windowed", (1024, 768), 1),
                                 ("wider", (1280, 800), 1), ("full_again", SCREEN, 0)):
        game.console("mat_setvideomode {} {} {}".format(*size, windowed), timeout=60)
        expect_sizes(game, name, size if windowed else SCREEN, size)


def view_yaw(game):
    return float(re.search(r"setang \S+ (\S+)", game.console("getpos"))[1])


@check(DESKTOP)
def mouse_turns_view(game):
    """Moving the mouse turns the view by the angle its sensitivity says."""
    # by default Windows reads the cursor and then centers it, which loses movement between slow frames
    game.console("m_rawinput 1", "sensitivity 3", "m_yaw 0.022", "m_customaccel 0", "setang 0 0 0")
    game.wait(0.5)
    for _ in range(20):
        game.desktop_tool("mousemove_relative", "--", 10, 0)
        time.sleep(0.05)
    game.wait(0.5)
    turned = -view_yaw(game)
    expect(abs(turned - 200 * 3 * 0.022) < 0.7, f"turned {turned:.1f} degrees, expected 13.2")


@check(DESKTOP)
def controller_hotplug(game):
    """A controller plugged in during the game moves and turns the player until it is unplugged, twice."""
    # the check before leaves a large picture, which slows game time down
    game.console("mat_setvideomode 800 600 1", timeout=60)
    pad = subprocess.Popen(["sudo", "-n", sys.executable, str(content.HERE / "gamepad.py")],
                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def tell(command):
        pad.stdin.write(command + "\n")
        pad.stdin.flush()
        expect(pad.stdout.readline() == "ok\n", "the virtual controller does not work here")
        game.wait(1)

    def speed():
        (t0, a), _, (t1, b) = game.state("player"), game.wait(0.5), game.state("player")
        return distance(a, b) / (t1 - t0)

    try:
        for turn in ("first", "second"):
            game.console("setpos_exact -896 0 1", "setang 0 0 0")
            before = game.log_size()
            tell("plug")
            if game.wine:
                game.wait(5)
            else:
                game.wait_for_log("Initializing joystick", 10, before)
            # a real stick is never quite still, and SDL takes the first value it sees for the rest
            # position
            tell("stick 0.05 0.05 0 0.05")
            expect(speed() < 1, "the player moves with the stick at rest")
            tell("stick 0 -1")
            expect(speed() > 50, f"the stick does not move the player, {turn} time plugged in")
            # Valve's code sets the sticks up for the controller's type only at the first level and on this command
            game.console("joyadvancedupdate")
            tell("stick 0 0 0 0")
            before = view_yaw(game)
            tell("stick 0 0 0 1")
            expect(abs(view_yaw(game) - before) > 5, f"the right stick does not turn the view, {turn} time plugged in")
            tell("unplug")
            expect(speed() < 1, "the player keeps moving after the controller is unplugged")
    finally:
        pad.stdin.close()
        pad.wait()


def press_on(game, row, key):
    """Point at a row of the menu and press a key, which goes to the row under the mouse."""
    scale = game.window_size()[1] / 480
    game.desktop_tool("mousemove", "--window", game.window(), round(300 * scale),
                      round((content.MENU_TOP + content.MENU_STEP * (row + 0.3)) * scale))
    time.sleep(0.4)
    game.desktop_tool("key", key)
    time.sleep(0.4)


def pick_video(game, *presses):
    """Open the video menu, press keys on its rows, apply, and return the size and mode it saved."""
    config = game.portal2 / "cfg/video.txt"
    config.unlink(missing_ok=True)
    press_on(game, 1, "Return")
    # the menu flips in for about a second, and ignores the mouse and keys until it is done
    time.sleep(1.5)
    for row, key in presses:
        press_on(game, row, key)
    press_on(game, APPLY, "space")
    deadline = time.monotonic() + 10
    while not config.exists():
        expect(time.monotonic() < deadline, "the video menu saved nothing")
        time.sleep(0.1)
    time.sleep(1)
    saved = dict(re.findall(r'"setting\.(\w+)"\s+"(\d+)"', config.read_text()))
    return (int(saved["defaultres"]), int(saved["defaultresheight"])), saved["fullscreen"] == "1"


DISPLAY_MODE, ASPECT, RESOLUTION, APPLY = range(4)


def window_place(game):
    place = game.desktop_tool("getwindowgeometry", "--shell", game.window())
    return [int(re.search(rf"^{key}=(-?\d+)", place, re.M)[1]) for key in ("X", "Y", "WIDTH", "HEIGHT")]


def expect_centered(game):
    """The middle of the window is the middle of the screen, give or take its title bar."""
    x, y, wide, tall = window_place(game)
    middle = x + wide / 2, y + tall / 2
    expect(math.dist(middle, (SCREEN[0] / 2, SCREEN[1] / 2)) < 45,
           f"the middle of the {wide}x{tall} window is at {middle} on a {SCREEN} screen")


@check(DESKTOP)
def fullscreen_menu(game):
    """With fullscreen on, the video menu offers only sizes of the screen's shape."""
    game.console("mat_setvideomode {} {} 0".format(*SCREEN), "disconnect", timeout=60)
    time.sleep(3)
    sizes = set()
    for presses in (((RESOLUTION, "Left"),),) * 4 + (((ASPECT, "Left"), (RESOLUTION, "Left")),):
        size, fullscreen = pick_video(game, *presses)
        expect(fullscreen, f"{size} was saved as a window")
        sizes.add(size)
    wrong = [(w, h) for w, h in sizes if abs(w / h - SCREEN[0] / SCREEN[1]) > 0.02]
    expect(not wrong, f"offered {wrong} on a {SCREEN} screen")
    expect(len(sizes) > 2, f"offered only {sizes}")
    expect_sizes(game, "menu_full", SCREEN, size)


def drag_corner(game):
    """Try to make the window smaller, with the desktop's own shortcut for its nearest corner."""
    x, y, wide, tall = window_place(game)
    game.desktop_tool("mousemove", x + wide - 20, y + tall - 20, "keydown", "alt", "mousedown", 3)
    for _ in range(10):
        game.desktop_tool("mousemove_relative", "--", -20, -10)
        time.sleep(0.05)
    game.desktop_tool("mouseup", 3, "keyup", "alt")
    time.sleep(1)


@check(DESKTOP)
def windowed_menu(game):
    """The video menu offers windows of all three shapes, and the window and mouse follow. Nobody can drag its edges."""
    game.console("mat_setvideomode 1280 720 0", "disconnect", timeout=60)
    time.sleep(3)
    shapes = set()
    for number, presses in enumerate((((DISPLAY_MODE, "Right"), (RESOLUTION, "Left")),
                                      ((ASPECT, "Right"),), ((ASPECT, "Right"),))):
        size, fullscreen = pick_video(game, *presses)
        expect(not fullscreen, f"{size} was saved as fullscreen")
        expect_sizes(game, f"menu_window_{number}", size, size)
        if not game.wine:
            expect_centered(game)
        shapes.add(round(size[0] / size[1], 1))
    drag_corner(game)
    expect(game.window_size() == size, f"dragging a corner made the window {game.window_size()}, not {size}")
    # Windows gets 16:10 only from the monitor's own modes, and Xvfb has just the one it starts in
    expect(len(shapes) == (2 if game.wine else 3), f"offered only windows of these shapes: {shapes}")


@check(DESKTOP)
def chapter_stays_unlocked(game):
    """New Game starts chapter 3 after the game quits, also when chapter 1 was played last."""
    game.console("mat_setvideomode 1280 720 0", "disconnect", timeout=60)
    time.sleep(3)
    # progress counts only in a game that the menu started
    press_on(game, 0, "Return")
    first, _, third = content.CHAPTERS
    wait_for_map(game, first)
    for name in (third, first):
        game.console(f"changelevel {name}", timeout=60)
        wait_for_map(game, name)
    quit_game(game)
    game.stop()
    game.start(*content.ARGS, window=WINDOW, screen=SCREEN)
    time.sleep(5)
    game.console("echo started", timeout=60)
    # each menu ignores keys while it flips in
    for _ in ("main menu", "single player"):
        time.sleep(1.5)
        press_on(game, 0, "Return")
    time.sleep(1.5)
    for key in ("Down", "Down", "Return"):
        game.desktop_tool("key", key)
        time.sleep(0.4)
    wait_for_map(game, third)


def old_save(args, run):
    """A save made by --old-build loads, and its portals, bridge and held core still work."""
    old = Game(args.old_build, run / "content", run / "old")
    try:
        start(old, CHAMBER)
        saved = set_up_puzzle(old)
        old.console("save e2e", timeout=60)
        old.wait(1)
    finally:
        old.stop()
    new = Game(args.build_dir, run / "content", run / "new")
    save = next(old.portal2.rglob("e2e.sav"))
    shutil.copytree(save.parent, new.portal2 / save.parent.relative_to(old.portal2))
    try:
        start(new, HALL)
        new.console("load e2e", timeout=60)
        wait_for_map(new, CHAMBER)
        expect_puzzle(new, saved)
    finally:
        new.stop()


def play_old_save(args, run, results):
    try:
        old_save(args, run)
        results["old_save"] = "PASS"
    except AssertionError as error:
        results["old_save"] = f"FAIL {error}"
    print(f"{'old_save':<26}          {results['old_save']}", flush=True)


def play(args, run, group, names, results):
    """Run the wanted checks of one group in a game of its own."""
    wanted = [function for function in CHECKS[group] if function.__name__ in names]
    if not wanted:
        return
    game = Game(args.build_dir, run / "content", run / group)
    try:
        start(game, group)
        for function in wanted:
            if game.process.poll() is not None:
                game.stop()
                start(game, group)
            begun = time.monotonic()
            try:
                function(game)
                result = "PASS"
            except AssertionError as error:
                result = f"FAIL {error}"
            results[function.__name__] = result
            print(f"{function.__name__:<26} {time.monotonic() - begun:5.1f} s  {result}",
                  flush=True)
    except AssertionError as error:
        results[group] = f"FAIL {error}"
        print(f"{group:<26}          {results[group]}", flush=True)
    finally:
        game.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--build-dir", default=content.REPO / "build_linux_x86_64")
    parser.add_argument("--tools-dir", default=content.REPO / "build_linux_x86_64",
                        help="build whose map tools compile the maps")
    parser.add_argument("--old-build", help="also load a save made by this build, such as main")
    parser.add_argument("--only", help="comma-separated check names")
    parser.add_argument("--list", action="store_true", help="list the checks and exit")
    parser.add_argument("--keep", help="run in this new folder and leave it there. Without it, only the logs of a failed run stay")
    args = parser.parse_args()
    known = {function.__name__: function for checks in CHECKS.values() for function in checks}
    if args.list:
        for name, function in known.items():
            print(f"{name:<26} {function.__doc__}")
        return 0
    names = args.only.split(",") if args.only else list(known)
    built = program(args.build_dir)
    if not args.only:
        skipped = ()
        if built.suffix == ".exe":
            # the SDL builds scale fullscreen to the screen. Windows switches the monitor's mode, and
            # Xvfb has only one
            skipped = (fullscreen_changes, fullscreen_menu)
            skip("fullscreen on Windows", f"{len(skipped)} checks")
        elif emulator(built):
            # these are timed by the clock, and an emulated game is too slow for that
            skipped = (*CHECKS[DESKTOP], movie_in_step)
            skip("timed checks on emulated ARM", f"{len(skipped)} checks")
        names = [name for name in names if known[name] not in skipped]
    if args.keep and os.path.exists(args.keep):
        parser.error(f"{args.keep} already exists")
    unknown = set(names) - set(known)
    if unknown:
        parser.error(f"unknown checks: {sorted(unknown)}")

    run = pathlib.Path(args.keep or tempfile.mkdtemp(prefix="portal2-e2e-"))
    results = {}
    started = time.monotonic()
    try:
        content.build(args.tools_dir, run / "content")
        # a Wine game takes several processors, and more than two at once slow each other down
        with concurrent.futures.ThreadPoolExecutor(2 if built.suffix == ".exe" else None) as pool:
            games = [pool.submit(play, args, run, group, names, results)
                     for group in CHECKS if group != COOP]
            if args.old_build:
                games.append(pool.submit(play_old_save, args, run, results))
        for game in games:
            game.result()
        # it plays two games, which would slow the others down
        play(args, run, COOP, names, results)
    finally:
        if not args.keep:
            if set(results.values()) != {"PASS"} or sys.exc_info()[0]:
                logs = pathlib.Path(tempfile.mkdtemp(prefix="portal2-e2e-logs-"))
                for log in (*run.glob("*/stdout.log"), *run.glob("*/portal2/console.log")):
                    shutil.copy2(log, logs / f"{log.relative_to(run).parts[0]}-{log.name}")
                print(f"The games' logs are in {logs}", flush=True)
            shutil.rmtree(run)
    if args.keep:
        (run / "results.json").write_text(json.dumps(results, indent=1))
    failed = [name for name, result in results.items() if result != "PASS"]
    print(f"{len(results) - len(failed)} passed, {len(failed)} failed "
          f"in {time.monotonic() - started:.0f} s")
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())

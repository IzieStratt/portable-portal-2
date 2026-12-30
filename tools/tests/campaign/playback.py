#!/usr/bin/env python3
"""Check that retail movies and cutscenes keep in step with their sound,
that a projected light has no holes, and that a level is fast.

    python3 tools/tests/campaign/playback.py
    python3 tools/tests/campaign/playback.py --only movie_in_step

Plays the Mac build with the same hidden window as run.py. The game's sound goes to files through
tools/tests/shim/soundshim.c, so nothing is heard. FFmpeg decodes the retail files to compare with.
Exit status is 1 when a check fails, and 0 with a note when there are no retail files.
"""
import argparse
import array
import importlib.util
import math
import os
import pathlib
import re
import shutil
import signal
import statistics
import struct
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("campaign_run", HERE / "run.py")
campaign = importlib.util.module_from_spec(spec)
spec.loader.exec_module(campaign)

RETAIL = pathlib.Path(campaign.RETAIL_ROOT)
# loudness is measured this many times a second
STEP = 200
# how far apart picture and sound may be before a person notices
IN_STEP = 0.12
CHECKS = {}


def check(function):
    CHECKS[function.__name__] = function
    return function


def expect(condition, message):
    if not condition:
        raise AssertionError(message)


# --------------------------------------------------------------------------- sound

def loudness(*source, data=None):
    """How loud a sound is, STEP times a second. The source is a list of FFmpeg input options."""
    rate = STEP * 40
    raw = subprocess.run(["ffmpeg", "-v", "error", *map(str, source), "-map", "0:a:0", "-ac", "1",
                          "-ar", str(rate), "-f", "s16le", "-"],
                         input=data, stdout=subprocess.PIPE, check=True).stdout
    samples = array.array("h", raw[:len(raw) // 2 * 2])
    return [sum(map(abs, samples[i:i + 40])) for i in range(0, len(samples) - 39, 40)]


def similarity(a, b):
    """1 when two stretches of loudness rise and fall together, and about 0 when unrelated."""
    mean_a, mean_b = statistics.fmean(a), statistics.fmean(b)
    a, b = [x - mean_a for x in a], [x - mean_b for x in b]
    size = math.sqrt(sum(x * x for x in a) * sum(x * x for x in b))
    return sum(map(lambda x, y: x * y, a, b)) / size if size else 0


def find(part, whole, around, slack):
    """Where in whole, in seconds, part starts, looking near a time, and how well it matches."""
    first = max(0, int((around - slack) * STEP))
    last = min(len(whole) - len(part), int((around + slack) * STEP))
    expect(last >= first, "the recording is too short")
    score, place = max((similarity(part, whole[i:i + len(part)]), i)
                       for i in range(first, last + 1))
    return place / STEP, score


class Recording:
    """One sound device's file. Times are in seconds since 1970."""

    def __init__(self, path):
        _, start, rate, channels, kind = path.stem.split("_")
        self.start = int(start) / 1e6
        self.loud = loudness("-f", kind + "le", "-ar", rate, "-ac", channels, "-i", path)


def recordings(game):
    return sorted(pathlib.Path(game.sound_dir).glob("*.raw"),
                  key=lambda path: int(path.name.split("_")[0]))


# --------------------------------------------------------------------------- retail files

def packed_file(name):
    """A file from Portal 2's main archive."""
    archive = RETAIL / "portal2/pak01_dir.vpk"
    data = archive.read_bytes()
    folder, _, base = name.rpartition("/")
    base, _, extension = base.rpartition(".")
    at = {1: 12, 2: 28}[struct.unpack_from("<I", data, 4)[0]]

    def text():
        nonlocal at
        end = data.index(b"\0", at)
        value, at = data[at:end].decode("latin1"), end + 1
        return value

    while kind := text():
        while path := text():
            while entry := text():
                _, preload, number, offset, size, _ = struct.unpack_from("<IHHIIH", data, at)
                at += 18 + preload
                if (path, entry, kind) == (folder, base, extension):
                    with open(archive.with_name(f"pak01_{number:03d}.vpk"), "rb") as file:
                        file.seek(offset)
                        return data[at - preload:at] + file.read(size)
    raise AssertionError(f"{name} is not in {archive}")


# --------------------------------------------------------------------------- pictures

SMALL = (64, 36)


def small_pictures(path, filters=""):
    """Every frame of a movie or picture as a small picture."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-an", "-vf",
         f"{filters}scale={SMALL[0]}:{SMALL[1]}:flags=area,format=rgb24", "-fps_mode",
         "passthrough", "-f", "rawvideo", "-"], stdout=subprocess.PIPE, check=True).stdout
    size = SMALL[0] * SMALL[1] * 3
    return [raw[i:i + size] for i in range(0, len(raw) - size + 1, size)]


def closest(picture, frames, rate, first=0, last=None):
    """The number of the frame most like a picture, or None in a scene too still to tell."""
    scores = {i: similarity(picture, frames[i])
              for i in range(max(0, first), min(len(frames), last or len(frames)))}
    best = max(scores, key=scores.get, default=None)
    if best is None or scores[best] < 0.93:
        return None
    others = [score for i, score in scores.items() if abs(i - best) > IN_STEP * rate]
    return best if max(others, default=0) < scores[best] - 0.02 else None


def take_picture(game, name):
    """Save what the game shows, and return the file and when it was drawn."""
    game.console.query(f"jpeg {name} 90")
    shot = pathlib.Path(game.data_dir) / f"game/portal2/screenshots/{name}.jpg"
    deadline = time.monotonic() + 10
    while not shot.exists() or shot.read_bytes()[-2:] != b"\xff\xd9":
        expect(time.monotonic() < deadline, "no screenshot was written")
        time.sleep(0.02)
    return shot, shot.stat().st_birthtime


# --------------------------------------------------------------------------- the game

def start_game(**options):
    """A hidden game at the main menu, in a folder of its own, that records its sound."""
    run_id = campaign.make_run_id("playback")
    run_dir = os.path.join(campaign.RUNS_DIR, run_id)
    home, app = os.path.join(run_dir, "home"), os.path.join(run_dir, "Portal 2.app")
    os.makedirs(run_dir)
    pathlib.Path(run_dir, "owner").write_text(f"{os.getpid()} {time.ctime()}\n")
    lock = campaign.take_lock("playback", run_id=run_id)
    try:
        campaign.clone_app(app)
    finally:
        campaign.release_lock(lock)
    campaign.seed_run_tree(home, app)
    port, claim = campaign.claim_port(29020, run_id=run_id)
    game = campaign.Game(port, run_dir=run_dir, home_dir=home, app_dir=app,
                         **{"sound_dir": os.path.join(run_dir, "sound"), **options})
    game.claim = claim
    try:
        game.launch(None)
        expect(campaign.wait_port(port, game.process, 180), "the game's console never came up")
    except BaseException:
        stop_game(game)
        raise
    return game


def stop_game(game):
    game.quit()
    campaign.release_port(game.claim)
    shots = pathlib.Path(game.data_dir) / "game/portal2/screenshots"
    if shots.exists():
        shutil.copytree(shots, pathlib.Path(campaign.CAMPAIGN) / "screenshots", dirs_exist_ok=True)
    shutil.rmtree(game.run_dir, ignore_errors=True)


# --------------------------------------------------------------------------- checks

def log_since(game, start):
    return game.console_log_since(start).decode(errors="replace")


def wait_for_log(game, text, timeout, start):
    """Wait for a regular expression in the log after start, and return the match."""
    deadline = time.monotonic() + timeout
    while not (found := re.search(text, log_since(game, start))):
        expect(game.alive(), "the game quit")
        expect(time.monotonic() < deadline, f"no {text!r} in the log after {timeout} s")
        time.sleep(0.05)
    return found


def movie_facts(path):
    """Frames per second and length in seconds."""
    rate, length = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=avg_frame_rate,duration", "-of", "csv=p=0", str(path)],
        stdout=subprocess.PIPE, text=True, check=True).stdout.strip().split(",")
    top, bottom = rate.split("/")
    return int(top) / int(bottom), float(length)


@check
def movie_in_step(game):
    """The ending movie, started by its own map, shows each picture with its own sound."""
    movie = RETAIL / "portal2/media/sp_30_a4_finale5.bik"
    rate, length = movie_facts(movie)
    game.load_map("sp_a4_finale4")
    game.wait_for_player()
    time.sleep(3)
    before, mark = len(recordings(game)), game.console_log_size()
    game.console.query("ent_fire ending_playmovie PlayMovie")
    wait_for_log(game, "Bink video", 20, mark)
    shots = []
    for number in range(int(length / 4.5)):
        time.sleep(4)
        shots.append(take_picture(game, f"movie_{number}"))
    played = float(wait_for_log(game, r"played video for ([\d.]+) seconds", 30, mark)[1])
    expect(abs(played - length) < 0.5, f"it took {played:.1f} s, expected {length:.1f}")

    heard = Recording(recordings(game)[before])
    sound, frames = loudness("-i", movie), small_pictures(movie)
    offsets = []
    for shot, drawn in shots:
        # what was heard around the time of this picture, and where that is in the movie
        at = drawn - heard.start
        first = max(0, int((at - 2) * STEP))
        piece = heard.loud[first:first + 4 * STEP]
        place, score = find(piece, sound, first / STEP, 1.5)
        if score < 0.8:
            continue
        sound_time = place + at - first / STEP
        # the window is 4:3, so the movie has black bars above and below
        picture = small_pictures(shot, "crop=800:450:0:76,")[0]
        frame = closest(picture, frames, rate, int((sound_time - 1.5) * rate),
                        int((sound_time + 1.5) * rate))
        if frame is not None:
            offsets.append((round(at), round(frame / rate - sound_time, 3)))
    print("  seconds in, picture ahead of sound:", offsets)
    # in frame 1855 only some of the sound tracks have their packet
    drift = find(sound[-20 * STEP:-15 * STEP], heard.loud, length - 20, 0.5)[0] \
        - find(sound[5 * STEP:10 * STEP], heard.loud, 5, 0.5)[0] - (len(sound) / STEP - 25)
    print(f"  sound falls behind by {drift:.3f} s")
    expect(len(offsets) >= 5, f"only {len(offsets)} of {len(shots)} pictures could be placed")
    expect(abs(drift) < 0.02, f"the sound falls {drift:.3f} s behind on the way")
    late = [pair for pair in offsets if abs(pair[1]) > IN_STEP]
    expect(not late, f"picture and sound are apart: {late}")


@check
def elevator_video_in_step(game):
    """The screens around an arriving elevator show their movie, and it keeps time."""
    movie = RETAIL / "portal2/media/turret_colours_type.bik"
    rate, length = movie_facts(movie)
    mark = game.console_log_size()
    game.load_map("sp_a2_laser_vs_turret")
    game.wait_for_player()
    # a trigger in the elevator starts the movie, so the player may not leave it sooner
    wait_for_log(game, "Setting arrival movie", 20, mark)
    # right in front of @arrival_sign_35
    game.console.query(["noclip", "cl_drawhud 0",
                        "r_drawviewmodel 0", "con_notifytime 0", "setpos_exact -160 -1397 128",
                        "setang 0 270 0"])
    time.sleep(1)
    # he left with the speed of the elevator and slid down, so put him back
    game.console.query("setpos_exact -160 -1397 128")
    shots = []
    for number in range(20):
        shots.append(take_picture(game, f"elevator_{number}"))
        time.sleep(1.1)
    game.console.query(["cl_drawhud 1", "r_drawviewmodel 1"])
    # retail's video_splitter.nut gives this screen the fourth eighth of the lower half, less 1/64 of the movie at each edge
    frames = small_pictures(movie, "crop=58:136:252:229,")
    # the same part of the screen, away from its dark edges
    seen = [(drawn, closest(small_pictures(shot, "crop=212:398:294:101,")[0], frames, rate))
            for shot, drawn in shots]
    print("  seconds, seconds into the movie:",
          [(round(drawn - seen[0][0], 2), frame and round(frame / rate, 2))
           for drawn, frame in seen])
    seen = [(drawn, frame / rate) for drawn, frame in seen if frame is not None]
    expect(len(seen) >= 5, "the screen does not show its movie")
    (start, first), *rest = seen
    # it plays again from the start when it ends
    late = [((place - first) - (drawn - start) + length / 2) % length - length / 2
            for drawn, place in rest]
    expect(max(map(abs, late)) < IN_STEP, f"the movie drifts from the clock by {late} s")


def voice_files():
    """The sound file behind each voice line's name, from the retail sound scripts."""
    files = {}
    for script in (RETAIL / "portal2/scripts").glob("game_sounds_*.txt"):
        for name, wave in re.findall(r'^"([^"]+)"\s*\{[^{}]*?"wave"\s+"([^"]+)"',
                                     script.read_text("latin1"), re.M):
            files[name.lower()] = "sound/" + wave.lstrip("*#@>)^").lower().replace("\\", "/")
    return files


def watch_log(game, pattern, seconds):
    """Every match of a pattern in the log for some time, with when it was printed."""
    seen, start, pending = [], game.console_log_size(), ""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        now, text = time.time(), log_since(game, start)
        start += len(text.encode(errors="replace"))
        *lines, pending = (pending + text).split("\n")
        seen += [(now, found) for line in lines if (found := re.search(pattern, line))]
        time.sleep(0.005)
    expect(game.alive(), "the game quit")
    return seen


@check
def cutscene_in_step(game):
    """In the opening cutscene each voice line is heard when its scene starts it, to its end."""
    game.console.query("scene_print 2")
    game.load_map("sp_a1_intro1")
    lines = watch_log(game, r'start .* -- (?i:speak) "([^"]+)"', 100)
    game.console.query("scene_print 0")
    expect(len(lines) >= 2, f"only {len(lines)} voice lines were started")
    heard, files = Recording(recordings(game)[0]), voice_files()
    delays = []
    for when, line in lines:
        name = line[1].lower()
        voice = loudness("-i", "-", data=packed_file(files[name]))
        at = when - heard.start
        for part, offset in (("start", 0), ("end", max(0, len(voice) - 2 * STEP))):
            place, score = find(voice[offset:offset + 2 * STEP], heard.loud, at + offset / STEP, 1)
            expect(score > 0.6, f"the {part} of {name} is not heard")
            delays.append(round(place - at - offset / STEP, 3))
    print("  seconds from each line's start and end to its sound:", delays)
    # the sound buffers hold about a quarter of a second
    expect(0 <= min(delays) and max(delays) < 0.4, f"voice lines are late by {delays} s")
    expect(max(delays) - min(delays) < IN_STEP, f"voice lines drift: {delays}")


@check
def projected_light_is_whole(game):
    """The light through the first door covers the wall, with no checkered holes."""
    game.load_map("sp_a1_intro1")
    game.wait_for_player()
    time.sleep(22)
    game.console.query("ent_fire @debug_skip_to_second_stasis Trigger")
    time.sleep(13)
    game.console.query(["cl_drawhud 0", "r_drawviewmodel 0", "con_notifytime 0", "setang 12 175 0",
                        "ent_fire container_entry_door Unlock", "ent_fire container_entry_door Open"])
    time.sleep(2)
    shot, _ = take_picture(game, "projected_light")
    game.console.query(["cl_drawhud 1", "r_drawviewmodel 1"])
    # the part of the wall in the light, away from its edge and the furniture
    wide, tall = 180, 200
    wall = subprocess.run(["ffmpeg", "-v", "error", "-i", str(shot), "-vf", f"crop={wide}:{tall}:510:70",
                           "-f", "rawvideo", "-pix_fmt", "gray", "-"], stdout=subprocess.PIPE, check=True).stdout
    brightness = sum(wall) / len(wall)
    holes = sum(min(wall[i - 1], wall[i + 1]) >= wall[i] + 8 or min(wall[i - wide], wall[i + wide]) >= wall[i] + 8
                for i in range(wide, len(wall) - wide))
    print(f"  brightness {brightness:.0f}, dots darker than their neighbors: {holes}")
    expect(brightness > 40, "the light is not on the wall")
    expect(holes < 50, f"{holes} dots of the wall miss the light")


@check
def frame_rate(game):
    """A recorded walk through a level plays back at 60 frames per second or better."""
    game.load_map("sp_a2_laser_stairs")
    game.wait_for_player()
    time.sleep(5)
    game.console.query(["record walk", "+forward", "+left"])
    time.sleep(20)
    game.console.query(["stop", "-forward", "-left", "fps_max 0", "mat_vsync 0"])
    speeds = []
    for _ in range(3):
        mark = game.console_log_size()
        game.console.query("timedemo walk")
        speeds.append(float(wait_for_log(game, r"seconds +([\d.]+) fps", 120, mark)[1]))
        time.sleep(1)
    game.console.query("fps_max 60")
    print("  frames per second:", speeds)
    expect(statistics.median(speeds) > 60, f"{speeds} frames per second, expected over 60")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", help="comma-separated check names")
    parser.add_argument("--list", action="store_true", help="list the checks and exit")
    args = parser.parse_args()
    names = args.only.split(",") if args.only else list(CHECKS)
    if unknown := set(names) - set(CHECKS):
        parser.error(f"unknown checks: {sorted(unknown)}")
    if args.list:
        for name, function in CHECKS.items():
            print(f"{name:<20} {function.__doc__}")
        return 0
    if campaign.retail_missing():
        return 0

    # end through the code below, so that no hidden game is left running
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    failed, game = [], None
    try:
        for name in names:
            begun = time.monotonic()
            try:
                game = game or start_game()
                CHECKS[name](game)
                result = "PASS"
            except (AssertionError, campaign.GameGone) as error:
                result = f"FAIL {error}"
                failed.append(name)
            print(f"{name:<20} {time.monotonic() - begun:5.1f} s  {result}", flush=True)
            if game and not game.alive():
                stop_game(game)
                game = None
    finally:
        if game:
            stop_game(game)
    print(f"{len(names) - len(failed)} passed, {len(failed)} failed")
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())

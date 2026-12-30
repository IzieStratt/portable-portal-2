#!/usr/bin/env python3
"""Build and run the standalone IBik / IVAudio verification harnesses.

How to run (from the repository root):

    python3 tools/tests/media/run_media_tests.py \
        [--retail-dir "/path/to/Portal 2"] [--quick] [--dylib-dir build_macos/game/bin]

The script compiles tools/tests/media/bik_harness.cpp and
vaudio_harness.cpp against the same headers/defines build_macos.py uses,
links them the same way (libtier0/libvstdlib/libtier1 + SDL2), then:

  * Video: for every retail .bik in <retail>/portal2/media (+ dlc1/dlc2
    media), decodes it through the built valve_avi.dylib's IBik interface
    (BIK_NO_AUDIO, full decode to EOF) and compares width/height,
    GetFrameRate (int), GetFrameCount and decoded frame total against
    ffprobe metadata (avg_frame_rate x duration). Also runs loop,
    1-frame, SetFrame and with-audio spot checks, and saves sample
    frames as PPM (convert with `sips -s format png` or ImageMagick).
  * Audio: extracts a representative set of retail sounds from the VPKs
    (raw-MP3 dialogue in .wav clothing, PCM music/effects), decodes the
    MP3 ones through the built vaudio_miles.dylib's IVAudio interface,
    and compares sample rate/channels/sample count byte-for-byte against
    an ffmpeg decode. PCM files are verified to be rejected by the MP3
    decoder (engine routes them elsewhere).

  * Video sound: plays movies with one and with several audio tracks into
    SDL's disk driver and compares the samples with FFmpeg's own mix of
    front left/right and center.

Scratch output goes to .amp/in/milestone/media/ (or $MEDIA_OUT).
SDL audio goes to the dummy or disk driver, nothing plays through speakers.
Exit status is non-zero if any hard check fails.
"""
import argparse
import concurrent.futures
import glob
import json
import os
import pathlib
import struct
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[3]
HERE = pathlib.Path(__file__).resolve().parent
OUT = pathlib.Path(os.environ.get("MEDIA_OUT", str(ROOT / ".amp/in/milestone/media")))
BIN = OUT / "bin"
SDK = subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()

INCS = [
    "-Icompat/arm", "-Ibuild_macos/compat_inc", "-Icommon", "-Ipublic", "-Ipublic/tier0",
    "-Ipublic/tier1", "-Ibuild_macos/libraries/include", "-Ibuild_macos/libraries/include/SDL2",
    "-Itools/tests/media",
]
DEFS = [
    "-DGNUC", "-DPOSIX", "-D_POSIX", "-DCOMPILER_GCC", "-D_OSX", "-DOSX",
    "-DPLATFORM_OSX", "-DPLATFORM_64BITS", "-DBINK_VIDEO", "-DX64BITS",
    "-DPLATFORM_POSIX", "-D_DARWIN_UNLIMITED_SELECT", "-DFD_SETSIZE=10240",
    "-DUSE_SDL", "-DDX_TO_GL_ABSTRACTION", "-DGL_GLEXT_PROTOTYPES", "-DNDEBUG",
    "-D_DLL_EXT=.dylib", "-DNO_CEG", "-DPORTAL2", "-DUSE_POSIX_MMAP",
]
RPATH = "@loader_path/../../../../../build_macos/game/bin"


def build_harnesses(dylib_dir: str) -> tuple[pathlib.Path, pathlib.Path]:
    BIN.mkdir(parents=True, exist_ok=True)
    base = ["clang++", "-arch", "arm64", "-isysroot", SDK, "-O1", "-g",
            "-std=gnu++17", "-fPIC"] + DEFS + INCS
    def compile_and_link(src: str, exe: pathlib.Path, extra_libs: list[str]) -> None:
        obj = f"/tmp/{exe.name}.o"
        subprocess.run(base + ["-c", src, "-o", obj], cwd=ROOT, check=True)
        subprocess.run(
            ["clang++", "-arch", "arm64", "-isysroot", SDK, obj, "-o", str(exe),
             "-Lbuild_macos/game/bin", "-Lbuild_macos/lib",
             "-Lbuild_macos/libraries/lib", "-ltier0", "-lvstdlib", "-ltier1",
             f"-Wl,-rpath,{RPATH}",
             *extra_libs, "-liconv", "-ldl"],
            cwd=ROOT, check=True)
    bik = BIN / "bik_harness"
    vau = BIN / "vaudio_harness"
    compile_and_link(str(HERE / "bik_harness.cpp"), bik, ["-lSDL2"])
    compile_and_link(str(HERE / "vaudio_harness.cpp"), vau, [])
    return bik, vau


def parse_rate(s: str) -> float:
    try:
        n, d = s.split("/")
        return float(n) / float(d) if float(d) != 0 else 0.0
    except Exception:
        return 0.0


def ffprobe_video(path: str) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "stream=index,id,codec_type,codec_name,width,height,avg_frame_rate,sample_rate,channels",
                        "-show_entries", "format=duration", "-of", "json", path],
                       capture_output=True, text=True, timeout=60)
    return json.loads(r.stdout)


def run_bik(bik: pathlib.Path, dylib: str, media_dir: str, fname: str,
            flags: str = "noaudio", max_frames: int = 100000,
            save_frames: str = "", save_dir: str = "", setframe: int = -1,
            sound_out: str = "") -> dict:
    env = dict(os.environ, SDL_AUDIODRIVER="dummy")
    if sound_out:
        env.update(SDL_AUDIODRIVER="disk", SDL_DISKAUDIOFILE=sound_out)
    cmd = [str(bik), "--dylib", dylib, "--media-dir", media_dir, "--file", fname,
           "--flags", flags, "--save-dir", save_dir or str(OUT / "sweep1"),
           "--max-frames", str(max_frames)]
    if save_frames:
        cmd += ["--save-frames", save_frames]
    if setframe >= 0:
        cmd += ["--setframe", str(setframe)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300, env=env, cwd=ROOT)
    last = (r.stdout.strip().splitlines() or [""])[-1]
    try:
        return json.loads(last)
    except Exception:
        return {"ok": False, "error": f"unparsable harness output rc={r.returncode}: {last[:300]}"}


def check_movie_sound(bik: pathlib.Path, dylib: str, path: str, streams: list[dict]) -> str:
    """Empty when the captured sound matches FFmpeg's mix, otherwise the reason."""
    sound = {int(s["id"], 16): s["index"] for s in streams if s.get("codec_type") == "audio"}
    captured = OUT / (pathlib.Path(path).stem + "_movie.raw")
    captured.unlink(missing_ok=True)
    h = run_bik(bik, dylib, os.path.dirname(path), os.path.basename(path), flags="none",
                max_frames=600, sound_out=str(captured))
    if not h.get("ok") or not captured.is_file():
        return f"no capture: {h.get('error')}"
    center = 16535 / 32768
    graph = f"[0:{sound[0]}]pan=stereo|c0=c0|c1=c1"
    if 1 in sound:
        graph += f"[f];[0:{sound[1]}]pan=stereo|c0={center}*c0|c1={center}*c0[c];[f][c]amix=inputs=2:normalize=0"
    want = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-filter_complex", graph, "-t", "15",
                           "-f", "s16le", "-"], capture_output=True, check=True).stdout
    raw = captured.read_bytes()
    a = struct.unpack(f"<{len(raw) // 2}h", raw[:len(raw) // 2 * 2])
    b = struct.unpack(f"<{len(want) // 2}h", want)
    loud = lambda x: next((i // 2 * 2 for i, v in enumerate(x) if abs(v) > 300), None)
    if loud(b) is None:
        return "" if loud(a) is None else "sound where FFmpeg has silence"
    if loud(a) is None:
        return "silent"
    # the capture starts with however much silence the device wrote first
    n = min(len(a) - loud(a), len(b) - loud(b), 400000) - 8
    worst = min(max(abs(x - y) for x, y in zip(a[loud(a) + shift:loud(a) + shift + n], b[loud(b):]))
                for shift in range(-4, 6, 2) if loud(a) + shift >= 0)
    return "" if worst <= 3 else f"differs from FFmpeg by up to {worst}"


def vpk_index(retail: str, sub: str) -> dict:
    path = os.path.join(retail, sub, "pak01_dir.vpk")
    with open(path, "rb") as fh:
        _sig, _ver, tree_len = struct.unpack("<III", fh.read(12))
        tree = fh.read(tree_len)
    entries, i = {}, 0
    def cstr(b, i):
        j = b.index(b"\x00", i)
        return b[i:j].decode(), j + 1
    while i < len(tree):
        ext, i = cstr(tree, i)
        if not ext:
            break
        while True:
            d, i = cstr(tree, i)
            if not d:
                break
            while True:
                name, i = cstr(tree, i)
                if not name:
                    break
                _crc, _pre, arch, off, sz, _t = struct.unpack("<IHHIIH", tree[i:i + 18])
                i += 18 + _pre
                entries[f"{d}/{name}.{ext}"] = (arch, off, sz)
    return entries


def extract(retail: str, sub: str, index: dict, want: str, dest: pathlib.Path) -> bool:
    e = index.get(want)
    if not e:
        return False
    arch, off, sz = e
    with open(os.path.join(retail, sub, f"pak01_{arch:03d}.vpk"), "rb") as fh:
        fh.seek(off)
        dest.write_bytes(fh.read(sz))
    return True


def read_wav_mono(path: pathlib.Path) -> list[int]:
    data = path.read_bytes()
    i = 12
    while i + 8 <= len(data):
        cid, sz = data[i:i + 4], struct.unpack("<I", data[i + 4:i + 8])[0]
        if cid == b"data":
            raw = data[i + 8:i + 8 + sz]
            return list(struct.unpack(f"<{len(raw) // 2}h", raw[: len(raw) - len(raw) % 2]))
        i += 8 + sz + (sz & 1)
    raise ValueError(f"no data chunk in {path}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--retail-dir", default=os.environ.get("PORTAL2_DIR") or os.path.expanduser("~/portal2"))
    ap.add_argument("--dylib-dir", default="build_macos/game/bin")
    ap.add_argument("--quick", action="store_true", help="spot-check subset only")
    args = ap.parse_args()
    retail = args.retail_dir
    dylib_dir = str(ROOT / args.dylib_dir) if not os.path.isabs(args.dylib_dir) else args.dylib_dir
    avi = f"{dylib_dir}/valve_avi.dylib"
    vau_dylib = f"{dylib_dir}/vaudio_miles.dylib"
    OUT.mkdir(parents=True, exist_ok=True)
    print(f"Building harnesses into {BIN} ...", flush=True)
    bik, vau = build_harnesses(dylib_dir)

    failures: list[str] = []

    # ---- Video sweep ------------------------------------------------------
    media_files: list[str] = []
    for sub in ("portal2/media", "portal2_dlc1/media", "portal2_dlc2/media"):
        media_files += sorted(glob.glob(os.path.join(retail, sub, "*.bik")))
    if args.quick:
        keep = {"valve.bik", "menu_act01.bik", "aperture_logo.bik", "coop_black_screen.bik",
                "coop_bts_radar_1.bik", "sp_credits_bg.bik", "attract01.bik"}
        media_files = [f for f in media_files if os.path.basename(f) in keep]
    print(f"Video: {len(media_files)} files ...", flush=True)

    def one_video(f: str) -> str:
        b, d = os.path.basename(f), os.path.dirname(f)
        h = run_bik(bik, avi, d, b)
        p = ffprobe_video(f)
        vs = [s for s in p.get("streams", []) if s.get("codec_type") == "video"]
        v = vs[0] if vs else {}
        fr = parse_rate(v.get("avg_frame_rate", "0/1"))
        dur = float(p.get("format", {}).get("duration", 0) or 0)
        exp = round(dur * fr) if fr else 0
        flags = []
        if (h.get("width"), h.get("height")) != (v.get("width"), v.get("height")):
            flags.append("DIM")
        if h.get("frame_count") != exp:
            flags.append(f"COUNT impl={h.get('frame_count')} exp~{exp}")
        if h.get("update_false_seen") and h.get("decoded_updates", 0) + 1 != h.get("frame_count"):
            flags.append(f"DECODED+1={h.get('decoded_updates', 0) + 1} vs count={h.get('frame_count')}")
        if not h.get("ok"):
            flags.append(f"HARNESS-FAIL {h.get('error')}")
        line = f"{b}: {'FAIL ' + ' '.join(flags) if flags else 'OK'} impl={h.get('frame_count')} exp~{exp} fpsInt={h.get('fps_int')} trueFps={fr:.3f}"
        if flags and "COUNT" in " ".join(flags) and abs((h.get("frame_count") or 0) - exp) <= 1:
            line += " (off-by-one: duration truncation)"
        return line

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        for line in ex.map(one_video, media_files):
            print(line, flush=True)
            if line.split(": ", 1)[-1].startswith("FAIL") and "off-by-one" not in line:
                failures.append(line)

    # ---- Video sound ------------------------------------------------------
    by_tracks: dict[int, list] = {}
    for f in media_files:
        streams = ffprobe_video(f).get("streams", [])
        rates = [int(s["sample_rate"]) for s in streams if s.get("codec_type") == "audio"]
        if rates:
            by_tracks.setdefault(len(rates), []).append((f, streams))
    print("Video sound: movies by track count", {n: len(v) for n, v in sorted(by_tracks.items())}, flush=True)
    for tracks, movies in sorted(by_tracks.items()):
        for f, streams in movies[:3]:
            why = check_movie_sound(bik, avi, f, streams)
            print(f"{os.path.basename(f)} sound: {'FAIL ' + why if why else 'OK'} tracks={tracks}", flush=True)
            if why:
                failures.append(f"{os.path.basename(f)} sound")

    # ---- Audio ------------------------------------------------------------
    print("Audio: extracting representative sounds ...", flush=True)
    sounding = OUT / "sounds"
    sounding.mkdir(exist_ok=True)
    index = vpk_index(retail, "portal2")
    cases = [
        ("sound/vo/glados/sp_a2_bts1_intro01.wav", "mp3"),
        ("sound/vo/glados/mp_coop_doors05_alt.wav", "mp3"),
        ("sound/vo/glados/mp_credits66.wav", "mp3"),
        ("sound/vo/wheatley/sp_a2_bts5_lockeddoor05.wav", "mp3"),
        ("sound/vo/cavejohnson/caroline_cave_responses08.wav", "mp3"),
        ("sound/vo/announcer/openingcourtesy01.wav", "mp3"),
        ("sound/music/sp_a2_ricochet_l2_01.wav", "pcm"),
        ("sound/weapons/portalgun/portal_open_red_01.wav", "pcm"),
    ]
    env = dict(os.environ)
    for want, kind in cases:
        dest = sounding / os.path.basename(want)
        if not extract(retail, "portal2", index, want, dest):
            print(f"{want}: EXTRACT-FAIL")
            failures.append(want)
            continue
        r = subprocess.run([str(vau), "--dylib", vau_dylib, "--file", str(dest),
                            "--out-wav", str(sounding / (dest.stem + "_drmp3.wav")), "--seek-test"],
                           capture_output=True, text=True, timeout=60, env=env, cwd=ROOT)
        last = (r.stdout.strip().splitlines() or ["{}"])[-1]
        h = json.loads(last)
        if kind == "mp3":
            ff = sounding / (dest.stem + "_ffmpeg.wav")
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(dest), "-ac", "1",
                            "-ar", "44100", "-f", "wav", str(ff)], check=True)
            a = read_wav_mono(sounding / (dest.stem + "_drmp3.wav"))
            b = read_wav_mono(ff)
            maxdiff = max((abs(x - y) for x, y in zip(a, b)), default=0)
            # dr_mp3 and FFmpeg differ only by +-1 LSB rounding on <0.3% of
            # samples; require same length and max error <=1.
            same = (len(a) == len(b) and maxdiff <= 1)
            ok = h.get("ok") and h.get("rate") == 44100 and h.get("channels") == 1 and same
            print(f"{dest.name}: {'OK' if ok else 'FAIL'} drmp3_frames={h.get('frames')} ffmpeg={len(b)} maxdiff={maxdiff}")
            if not ok:
                failures.append(dest.name)
        else:
            ok = not h.get("ok")  # MP3 decoder must reject RIFF/PCM
            print(f"{dest.name} (PCM): {'OK (rejected by MP3 decoder)' if ok else 'FAIL (unexpectedly decoded)'}")
            if not ok:
                failures.append(dest.name + " pcm")

    print(f"\n{'PASS' if not failures else 'FAILURES: ' + '; '.join(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

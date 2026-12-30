#!/usr/bin/env python3
"""Copy a Portal 2 crash report into the game log folder, with a readable backtrace.

The packaged launcher (see APP_LAUNCHER_SH in build_macos.py) writes its log to
<DATA_DIR>/portal2.log and runs the game as a child. When the game dies on a
signal, the OS crash daemon (ReportCrash/logd) writes a report to
~/Library/Logs/DiagnosticReports/portal2_osx-<timestamp>.ips a few seconds
later. That folder is outside the log folder a tester sends us, so crashes
left nothing to debug with. This helper closes the gap without any game-side
crash handling:

* wait (briefly) for the report whose pid matches the crashed game, copy it
  next to the log as crashes/<report>.ips, and
* append the faulting thread's frames, in readable form, to portal2.log and
  every thread's frames to crashes/*.txt.

Reports are matched by pid (the process name is portal2_osx, or a test-renamed
portal2_osx_*). The OS keeps at most 25 crash reports per app per day; past
that ReportCrash drops the report silently and this helper can only say so in
the log. A tester's Mac will not normally be anywhere near that limit.

The .ips already carries symbol names (and file:line) for our dylibs because
the shipped Mach-Os are built with -g and left unstripped. A frame without a
usable symbol is re-symbolicated with atos against the matching binary in
the .app bundle, so the text stays readable even if a future macOS stops
embedding symbols. Frames for system images (no file in the bundle) keep
whatever the .ips has.

    crashcapture.py --pid PID --bundle BUNDLE_GAME --data-dir DATA_DIR

If no report for the pid appears within the wait window, appends one line
saying so to portal2.log and exits 0: capturing a crash must never fail a run.
Like the launcher, this uses only the system python3 and /usr/bin/atos.
"""

import argparse
import json
import os
import pwd
import shutil
import subprocess
import sys
import time

WAIT_SECONDS = 60.0  # ReportCrash usually lands within a few seconds, but
# under machine load it can take ~25s (measured 2026-12-15); bound it.
# The window only delays the launcher's exit after a crash death.
POLL_SECONDS = 0.5


def parse_ips(path):
    """Return (header, body) for an .ips file: a JSON header line, then JSON."""
    with open(path, encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    header_line, _, rest = text.partition("\n")
    return json.loads(header_line), json.loads(rest)


def report_pid(body):
    pid = body.get("pid")
    return pid if isinstance(pid, int) else None


def report_time(body):
    """captureTime epoch, or None; used to tell reports apart when pids repeat."""
    from datetime import datetime

    stamp = body.get("captureTime", "")
    for fmt in ("%Y-%m-%d %H:%M:%S.%f %z", "%Y-%m-%d %H:%M:%S %z"):
        try:
            return datetime.strptime(stamp, fmt).timestamp()
        except ValueError:
            continue
    return None


def candidate_dirs():
    """DiagnosticReports dirs: $HOME's (overridden in test runs) and the passwd home's."""
    dirs = []
    for home in (os.environ.get("HOME"), pwd.getpwuid(os.getuid()).pw_dir):
        if home and home not in dirs:
            dirs.append(os.path.join(home, "Library", "Logs", "DiagnosticReports"))
    return dirs


def find_report(pid, since):
    """Newest portal2_osx report for pid captured at/after `since`, or None.

    The report name follows the executable name, so a test-renamed binary
    (e.g. portal2_osx_test, used to sidestep this machine's exhausted
    25-per-day quota) matches too; pid is the disambiguator.
    """
    best = None  # (capture epoch, path)
    for directory in candidate_dirs():
        try:
            names = os.listdir(directory)
        except OSError:
            continue
        for name in names:
            if not (name.startswith("portal2_osx") and name.endswith(".ips")):
                continue
            path = os.path.join(directory, name)
            try:
                _, body = parse_ips(path)
            except (OSError, ValueError):
                continue  # still being written, or not ours to parse
            if report_pid(body) != pid:
                continue
            captured = report_time(body)
            if captured is not None and captured < since - 2:
                continue  # same pid, earlier crash (pids repeat across runs)
            key = captured or os.path.getmtime(path)
            if best is None or key > best[0]:
                best = (key, path)
    return best[1] if best else None


def bundle_binary(bundle_game, image_name, image_path):
    """Locate the bundle file `atos` should symbolicate against for an image.

    The .ips path is redacted ("/Users/USER/*/Portal 2.app/..."), so resolve
    by image name inside the bundle instead: portal2_osx at the top, game
    dylibs in bin/ and portal2/bin/, bundled third-party libs in lib/.
    """
    if not image_name:
        return None
    candidates = (
        os.path.join(bundle_game, image_name),
        os.path.join(bundle_game, "bin", image_name),
        os.path.join(bundle_game, "portal2", "bin", image_name),
        os.path.join(bundle_game, "lib", image_name),
    )
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    marker = ".app/Contents/Resources/game/"
    if image_path and marker in image_path:
        candidate = os.path.join(bundle_game, image_path.rsplit(marker, 1)[-1])
        if os.path.isfile(candidate):
            return candidate
    return None


def atos_lookup(binary, offsets):
    """Symbolicate file offsets in `binary` with one batched atos call."""
    if not offsets or not shutil.which("atos"):
        return {}
    argv = ["atos", "-o", binary, "-arch", "arm64"] + [hex(o) for o in offsets]
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    lines = result.stdout.splitlines()
    if len(lines) != len(offsets):
        return {}
    return dict(zip(offsets, lines))


def frame_text(frame, images, atos_by_image):
    image = images[frame["imageIndex"]] if isinstance(frame.get("imageIndex"), int) \
        and 0 <= frame["imageIndex"] < len(images) else {}
    name = image.get("name") or "?"
    offset = frame.get("imageOffset")
    symbol = frame.get("symbol")
    location = frame.get("sourceFile")
    if location and frame.get("sourceLine"):
        location = f"{location}:{frame['sourceLine']}"
    atos_line = atos_by_image.get(frame["imageIndex"], {}).get(offset) \
        if isinstance(offset, int) else None
    # Prefer the .ips symbol (it carries file:line); use atos only when the
    # .ips has none, or has a bare "<image> + <offset>" placeholder.
    if symbol and not symbol.startswith(name + " +"):
        text = symbol
        if location:
            text = f"{symbol} ({location})"
        if frame.get("symbolLocation") is not None:
            text = f"{text} + {frame['symbolLocation']}"
        return f"{name}: {text}"
    if atos_line and atos_line != hex(offset or 0):
        return f"{name}: {atos_line}"
    if symbol:
        return f"{name}: {symbol}"
    return f"{name} + {offset:#x}" if isinstance(offset, int) else name


def render(header, body, bundle_game):
    """Readable backtrace text for every thread; first is the faulting thread."""
    images = body.get("usedImages") or []
    threads = body.get("threads") or []
    faulting = body.get("faultingThread")
    # Batch-symbolicate every frame of every bundle image in one atos call each.
    offsets_by_image = {}
    for thread in threads:
        for frame in thread.get("frames") or []:
            index = frame.get("imageIndex")
            offset = frame.get("imageOffset")
            if isinstance(index, int) and isinstance(offset, int) \
                    and 0 <= index < len(images):
                offsets_by_image.setdefault(index, set()).add(offset)
    atos_by_image = {}
    for index, offsets in offsets_by_image.items():
        image = images[index]
        binary = bundle_binary(bundle_game, image.get("name"), image.get("path"))
        if binary:
            atos_by_image[index] = atos_lookup(binary, sorted(offsets))

    exception = body.get("exception") or {}
    termination = body.get("termination") or {}
    lines = [
        "Portal 2 crash backtrace",
        f"Process: {body.get('procName', header.get('name', '?'))} pid {body.get('pid', '?')}",
        f"Exception: {exception.get('type', '?')} {exception.get('signal', '')}".strip(),
        f"Termination: {termination.get('indicator', '')}".strip(),
        f"Capture time: {body.get('captureTime', header.get('timestamp', '?'))}",
        f"Report: {header.get('incident_id', '?')}",
        "",
    ]
    ordered = list(range(len(threads)))
    if isinstance(faulting, int) and 0 <= faulting < len(threads):
        ordered.remove(faulting)
        ordered.insert(0, faulting)
    for position, index in enumerate(ordered):
        thread = threads[index]
        label = f"Thread {index}"
        if index == faulting or thread.get("triggered"):
            label += " (faulting)"
        if thread.get("name"):
            label += f" {thread['name']}"
        if thread.get("queue"):
            label += f" [{thread['queue']}]"
        lines.append(label + ":")
        frames = thread.get("frames") or []
        if not frames:
            lines.append("    (no frames)")
        for number, frame in enumerate(frames):
            lines.append(f"    {number}: {frame_text(frame, images, atos_by_image)}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pid", type=int, required=True, help="crashed game pid")
    parser.add_argument("--bundle", required=True, help="bundle game dir (binaries for atos)")
    parser.add_argument("--data-dir", required=True, help="log folder next to portal2.log")
    parser.add_argument("--since", type=float, default=None,
                        help="epoch the game launched; older reports for this pid are ignored")
    parser.add_argument("--wait", type=float, default=WAIT_SECONDS,
                        help="seconds to wait for ReportCrash (default %(default)s)")
    args = parser.parse_args()

    log_path = os.path.join(args.data_dir, "portal2.log")
    since = args.since if args.since is not None else time.time() - args.wait - 60
    deadline = time.monotonic() + args.wait
    source = None
    while True:
        source = find_report(args.pid, since)
        if source or time.monotonic() >= deadline:
            break
        time.sleep(POLL_SECONDS)

    def note(message):
        with open(log_path, "a", encoding="utf-8", errors="replace") as handle:
            handle.write(message + "\n")

    if not source:
        note(f"Portal 2 crashed (pid {args.pid}); no DiagnosticReports report "
             f"appeared within {args.wait:g}s, so no backtrace was captured. "
             f"On a machine that has already hit the OS 25-reports-per-day "
             f"limit for this app, ReportCrash silently drops the report; "
             f"check ~/Library/Logs/DiagnosticReports/ after clearing old "
             f"portal2_osx-*.ips files for today.")
        return 0
    try:
        header, body = parse_ips(source)
    except (OSError, ValueError) as error:
        note(f"Portal 2 crashed (pid {args.pid}); report {source} could not be read: {error}")
        return 0

    crashes_dir = os.path.join(args.data_dir, "crashes")
    os.makedirs(crashes_dir, exist_ok=True)
    copied = os.path.join(crashes_dir, os.path.basename(source))
    shutil.copy2(source, copied)
    text = render(header, body, args.bundle)
    text_name = os.path.basename(source)[:-4] + ".txt"
    with open(os.path.join(crashes_dir, text_name), "w", encoding="utf-8") as handle:
        handle.write(text)
    # The log tail gets the faulting thread only; the file above has them all.
    faulting_lines = []
    lines = text.splitlines()
    for position, line in enumerate(lines):
        if line.startswith("Thread ") and "(faulting)" in line:
            for follow in lines[position + 1:]:
                if follow.startswith("Thread ") or follow == "":
                    break
                faulting_lines.append(follow)
            break
    with open(log_path, "a", encoding="utf-8", errors="replace") as handle:
        handle.write(f"\nPortal 2 crashed (pid {args.pid}); backtrace saved to "
                     f"crashes/{os.path.basename(copied)} and crashes/{text_name} "
                     f"next to this log. Faulting thread:\n")
        handle.write("\n".join(faulting_lines) + ("\n" if faulting_lines else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())

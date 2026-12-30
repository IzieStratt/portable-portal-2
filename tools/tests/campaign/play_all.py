#!/usr/bin/env python3
"""Play the campaign scenarios and the movie checks in several games at once.

    python3 tools/tests/campaign/play_all.py --quick
    python3 tools/tests/campaign/play_all.py --games 2

One game always runs. Another starts only while the Mac has processor time and memory to spare,
and a game stops early when the Mac gets busy. Exit status is 1 when a check fails.
"""
import argparse
import json
import pathlib
import signal
import subprocess
import sys
import tempfile
import time

import run as campaign

HERE = pathlib.Path(__file__).resolve().parent
PLAYBACK = ("movie_in_step,elevator_video_in_step", "cutscene_in_step,projected_light_is_whole,frame_rate")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--quick", action="store_true", help="the same as for run.py")
    parser.add_argument("--games", type=int, default=4, help="most games at once (default 4)")
    args = parser.parse_args()
    if campaign.retail_missing():
        return 0
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))

    begun = time.monotonic()
    wanted = [s["id"] for s in campaign.pick(campaign.load_scenarios(), args.quick)]
    share = pathlib.Path(tempfile.mkdtemp(prefix="share-", dir=campaign.TEST_ROOT))
    playback = [[HERE / "playback.py", "--only", names] for names in PLAYBACK]
    runner = [HERE / "run.py", "--share", share] + (["--quick"] if args.quick else [])
    running, failed, launches, last_start, most = [], [], 0, 0, 0

    def unclaimed():
        return [name for name in wanted if not (share / name).exists()]

    try:
        while running or playback or unclaimed():
            for job in [job for job in running if job[0].poll() is not None]:
                running.remove(job)
                process, output, is_playback = job
                text = output.read_text(errors="replace")
                if campaign.NOT_HIDDEN in text:
                    sys.exit(f"{campaign.NOT_HIDDEN}. No more games were started. See {output}")
                if is_playback:
                    print("\n".join(line for line in text.splitlines()
                                    if " PASS" in line or " FAIL" in line or line[:3] == "  s"),
                          flush=True)
                    if process.returncode:
                        failed.append(output)
                elif process.returncode == 130:
                    failed.append(output)
            # a new game takes a while to show in the load
            room = len(running) < args.games and time.monotonic() - last_start > 10 \
                and not campaign.mac_is_busy()
            if (playback or unclaimed()) and len(failed) < 5 and (not running or room):
                command = playback.pop(0) if playback else runner
                output = share / f"game-{launches}.log"
                with open(output, "w") as file:
                    process = subprocess.Popen([sys.executable, "-u", *map(str, command)],
                                               stdout=file, stderr=subprocess.STDOUT)
                running.append((process, output, command is not runner))
                launches, last_start = launches + 1, time.monotonic()
                most = max(most, len(running))
            elif not running:
                break
            time.sleep(1)
    finally:
        for process, _, _ in running:
            process.terminate()
        for process, _, _ in running:
            process.wait()

    records = [json.loads(path.read_text()) for name in wanted
               if (path := share / name / "result.json").exists()]
    missing = sorted(set(wanted) - {record["id"] for record in records})
    unexpected = campaign.summarize(records, share)
    if missing:
        print("not run:", ", ".join(missing))
    for output in failed:
        print("failed, see", output)
    print(f"{(time.monotonic() - begun) / 60:.1f} minutes, up to {most} games at once")
    return 1 if unexpected or missing or failed else 0


if __name__ == "__main__":
    sys.exit(main())

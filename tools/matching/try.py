#!/usr/bin/env python3
"""
Compile one attempt at matching a function, show what still differs, and log it.

  try.py RETAIL_DLL ADDRESS NOTE SOURCE...

NOTE says what you changed. SOURCE names the files to compile, as for compile.py. The log is
build_windows/matching/tries.tsv: time, address, try number, lines that differ, functions that
match in all, a hash of the compiled code, NOTE. A change that does not compile is not logged.
"""

import hashlib
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import compile as compiler
import match

LIMIT, HOURS = 15, 2


def main():
    if len(sys.argv) < 5:
        sys.exit(__doc__)
    dll, address, note, sources = Path(sys.argv[1]), sys.argv[2].lower(), " ".join(sys.argv[3].split()), sys.argv[4:]
    if subprocess.run([sys.executable, str(HERE / "compile.py"), *sources]).returncode:
        sys.exit("does not compile, so this is not logged as a try")
    m = match.Matcher(match.Retail(dll), compiler.OBJ)
    a = int(address, 16) - m.retail.base
    if a in m.matched:
        lines, f = "EXACT", m.functions[m.matched[a]]
    elif a in (pairs := m.pairs()):
        f = pairs[a][1]
        rows = list(match.compare(*m.lines(f, a)))
        lines = sum(not equal for equal, _, _ in rows)
        for equal, ours, theirs in rows:
            left, right = (" ".join(x).strip()[:58] if x else "" for x in (ours, theirs))
            print(f"  {' ' if equal else '*'} {left:58} | {right}")
    else:
        lines, f = "UNPAIRED", None
    code = hashlib.sha1(f.code).hexdigest()[:8] if f else "-"

    log = compiler.WORK / "tries.tsv"
    old = [line.split("\t") for line in log.read_text().splitlines()] if log.exists() else []
    mine, now = [r for r in old if r[1] == address], datetime.now(timezone.utc)
    row = [now.strftime("%Y-%m-%dT%H:%M:%SZ"), address, str(len(mine) + 1), str(lines), str(len(m.matched)), code, note]
    with log.open("a") as out:
        out.write("\t".join(row) + "\n")
    print(f"try {row[2]} of {LIMIT} at {address}: {lines}{'' if a in m.matched else ' lines differ'}. {row[4]} functions match in all")
    if same := [r[2] for r in mine if r[5] == code != "-"]:
        print(f"the compiler made the same code as in try {same[0]}")
    if len(mine) + 1 >= LIMIT and a not in m.matched:
        print("that was the last try for this function. Undo your edits and go on to the next")
    start = datetime.strptime((old or [row])[0][0], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if (now - start).total_seconds() > HOURS * 3600:
        print(f"{HOURS} hours have passed since the first try. Stop and report")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Play fixed scenes in a vphysics build and print where everything is, or compare two such traces.

    run.py [scene...] > ours.txt                 the Mac build. --platform linux --arch x86_64 works too
    run.py --dll bin/vphysics.dll > retail.txt   a Windows build, with tier0.dll and vstdlib.dll beside it
    run.py --compare retail.txt ours.txt         how far apart each object gets, in units. fails on any difference
    run.py --compare retail.txt ours.txt --table the same, but only fails when it cannot compare

--dll needs a Windows build of this repository and Wine, set up as for tools/windows/build.py.
"""

import collections
import math
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SOURCE = Path(__file__).resolve().parent / "physics_trace.cpp"
sys.path[:0] = [str(ROOT), str(ROOT / "tools/windows"), str(ROOT / "tools/tests/e2e")]

from game import emulator


def trace_native(scenes):
    import build_macos as build
    driver = build.OBJ_DIR / "physics_trace"
    driver.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [build.CXX, *build.COMMON_CFLAGS, *build.COMMON_CXXFLAGS, "-w",
         *(f"-D{d}" for d in build.BASE_DEFINES), *(f"-I{i}" for i in build.BASE_INCLUDES),
         f"-I{ROOT / 'public/mathlib'}", str(SOURCE), *(str(build.LIB_DIR / f"lib{n}.a") for n in ("tier1", "mathlib")),
         f"-L{build.BIN_DIR}", "-ltier0", "-lvstdlib", f"-Wl,-rpath,{build.BIN_DIR}",
         *(["-ldl", "-lpthread", "-lm"] if build.IS_LINUX else []), "-o", str(driver)], check=True)
    return subprocess.run([*emulator(driver), str(driver), str(build.BIN_DIR / f"vphysics{build.DLL_EXT}"), *scenes],
                          check=True, capture_output=True).stdout.decode(errors="replace")


def trace_windows(dll, scenes):
    import build
    with tempfile.TemporaryDirectory() as tmp:
        for name in ("vphysics.dll", "tier0.dll", "vstdlib.dll"):
            shutil.copy2(dll if name == "vphysics.dll" else dll.with_name(name), Path(tmp, name))
        libs = [next(build.SRC.glob(f"lib/**/{n}.lib")) for n in ("tier0", "vstdlib", "tier1", "mathlib")]
        defines = ("WIN32", "_WIN32", "NDEBUG", "PORTAL2", "COMPILER_MSVC", "COMPILER_MSVC32", "_DLL_EXT=.dll",
                   "VERSION_SAFE_STEAM_API_INTERFACES")
        includes = ("public", "common", "public/tier0", "public/tier1", "public/mathlib")
        compiled = subprocess.run(
            ["wine", "cl.exe", "/nologo", "/W0", "/O2", "/arch:SSE2", "/fp:fast", "/MT", "/GR",
             *(f"/D{d}" for d in defines), *(f"/I{build.winpath(build.SRC / i)}" for i in includes),
             build.winpath(SOURCE), "/Fetrace.exe", "/link", "/LARGEADDRESSAWARE", "/NODEFAULTLIB:libcmtd",
             *map(build.winpath, libs), "user32.lib", "advapi32.lib", "shell32.lib", "ws2_32.lib"],
            cwd=tmp, env=build.wine_env(), capture_output=True)
        if compiled.returncode:
            sys.exit(compiled.stdout.decode("cp1252"))
        return subprocess.run(["wine", "trace.exe", "vphysics.dll", *scenes], cwd=tmp, env=build.wine_env(),
                              check=True, capture_output=True).stdout.decode(errors="replace").replace("\r", "")


def load(path):
    lines, seen = {}, collections.Counter()
    for line in Path(path).read_text(errors="replace").splitlines():
        words = line.split()
        split = next((i for i, w in enumerate(words) if re.match(r"-?(\d|nan|inf)", w)), len(words))
        if words[1:2] == ["at"]:
            split += 2
        label = " ".join(words[:split])
        seen[label] += 1
        lines[label, seen[label]] = words[split:]
    return lines


def compare(reference, other):
    a, b = load(reference), load(other)
    objects, rest = {}, []
    for key, values in a.items():
        label = key[0].split()
        found = b.get(key)
        try:
            x, y = [float(v) for v in values], [float(v) for v in found]
        except (TypeError, ValueError):
            if values != found:
                rest.append(f"{key[0]} #{key[1]}: {' '.join(values)[:60]} | {' '.join(found or ['missing'])[:60]}")
            continue
        if label[1:2] == ["at"]:
            objects.setdefault((label[0], label[3]), []).append((int(label[2]), math.dist(x[:3], y[:3]), x[15] != y[15]))
        elif len(x) != len(y) or any(abs(p - q) > 1e-4 * max(1, abs(p), abs(q)) for p, q in zip(x, y)):
            rest.append(f"{key[0]} #{key[1]}: {' '.join(values)[:60]} | {' '.join(found)[:60]}")
    print(f"{'scene':16}{'object':14}{'largest gap':>12}{'final gap':>12}  first tick over 0.01, over 1, asleep in only one")
    for (scene, name), steps in objects.items():
        first = [next((t for t, gap, asleep in steps if test(gap, asleep)), "-") for test in (
            lambda gap, _: gap > 0.01, lambda gap, _: gap > 1, lambda _, asleep: asleep)]
        print(f"{scene:16}{name:14}{max(s[1] for s in steps):12.4g}{steps[-1][1]:12.4g}  {first[0]}, {first[1]}, {first[2]}")
    rest += [f"{label} #{n}: missing | {' '.join(values)[:60]}" for (label, n), values in b.items() if (label, n) not in a]
    print(f"\n{len(rest)} other lines differ", *rest, sep="\n")
    different = sum(a.get(key) != b.get(key) for key in a.keys() | b.keys())
    print(f"{different} lines are not exactly the same, of {len(a)}")
    if not a or not b:
        sys.exit("a trace is empty")
    return not different


def main():
    args = sys.argv[1:]
    if args[:1] == ["--compare"]:
        same = compare(*(a for a in args[1:] if a != "--table"))
        sys.exit(not same and "--table" not in args)
    elif args[:1] == ["--dll"]:
        print(trace_windows(Path(args[1]).resolve(), args[2:]), end="")
    else:
        platform = {i for n in ("--platform", "--arch") if n in args for i in (args.index(n), args.index(n) + 1)}
        print(trace_native([a for i, a in enumerate(args) if i not in platform]), end="")


if __name__ == "__main__":
    main()

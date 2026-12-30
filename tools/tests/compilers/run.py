#!/usr/bin/env python3
"""Run results.cpp in a Mac or Linux build and check that it prints what Visual C++ 2010 prints.

    run.py [--platform linux --arch arm64]   compare with windows.txt
    run.py --record                          write windows.txt, with the 32-bit Windows build and Wine

Both need tier0, vstdlib, tier1 and interfaces to be built. For --record, run
tools/windows/build.py tier0 vstdlib tier1 interfaces.
"""

import difflib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SOURCE = HERE / "results.cpp"
EXPECTED = HERE / "windows.txt"
sys.path[:0] = [str(ROOT), str(ROOT / "tools/windows"), str(ROOT / "tools/tests/e2e")]

from game import emulator


def run_native():
    import build_macos as build
    program = build.OBJ_DIR / "compiler_results"
    program.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [build.CXX, *build.COMMON_CFLAGS, *build.COMMON_CXXFLAGS, "-w",
         *(f"-D{d}" for d in build.BASE_DEFINES), *(f"-I{i}" for i in build.BASE_INCLUDES),
         str(SOURCE), *(str(build.LIB_DIR / f"lib{n}.a") for n in ("tier1", "interfaces")),
         f"-L{build.BIN_DIR}", "-ltier0", "-lvstdlib", f"-Wl,-rpath,{build.BIN_DIR}",
         *(["-ldl", "-lpthread", "-lm"] if build.IS_LINUX else ["-liconv"]), "-o", str(program)], check=True)
    return subprocess.run([*emulator(program), str(program)], check=True, capture_output=True, text=True).stdout


def run_windows():
    import build
    with tempfile.TemporaryDirectory() as tmp:
        for name in ("tier0.dll", "vstdlib.dll"):
            shutil.copy2(ROOT / "build_windows/game/bin" / name, tmp)
        libs = [next(build.SRC.glob(f"lib/**/{n}.lib")) for n in ("tier0", "vstdlib", "tier1", "interfaces")]
        defines = ("WIN32", "_WIN32", "NDEBUG", "PORTAL2", "COMPILER_MSVC", "COMPILER_MSVC32", "_DLL_EXT=.dll")
        includes = ("public", "common", "public/tier0", "public/tier1")
        compiled = subprocess.run(
            ["wine", "cl.exe", "/nologo", "/W0", "/O2", "/arch:SSE2", "/fp:fast", "/MT", "/GR",
             *(f"/D{d}" for d in defines), *(f"/I{build.winpath(build.SRC / i)}" for i in includes),
             build.winpath(SOURCE), "/Feresults.exe", "/link", "/NODEFAULTLIB:libcmtd",
             *map(build.winpath, libs), "user32.lib", "advapi32.lib", "shell32.lib", "ws2_32.lib"],
            cwd=tmp, env=build.wine_env(), capture_output=True)
        if compiled.returncode:
            sys.exit(compiled.stdout.decode("cp1252"))
        output = subprocess.run(["wine", "results.exe"], cwd=tmp, env=build.wine_env(), check=True,
                                capture_output=True, text=True).stdout
        # tier0 logs its own library loading
        return "".join(f"{line}\n" for line in output.splitlines() if not line.startswith("CDynamicFunction"))


if "--record" in sys.argv:
    EXPECTED.write_text(run_windows())
    sys.exit()

expected, actual = EXPECTED.read_text().splitlines(), run_native().splitlines()
print(*difflib.unified_diff(expected, actual, "Visual C++", "this build", lineterm="", n=0), sep="\n")
print("FAIL" if actual != expected else f"PASS, {len(expected)} results")
sys.exit(actual != expected)

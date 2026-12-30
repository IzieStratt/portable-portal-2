#!/usr/bin/env python3
"""
Compile ivp/ and vphysics/ the way Valve compiled retail Portal 2's vphysics.dll.

Runs where tools/windows/build.py runs, after tools/windows/setup-toolchain.sh. Objects land in
build_windows/matching/obj, one per source file. Then run tools/matching/match.py.
--link also makes build_windows/matching/vphysics.dll from them, for tools/tests/physics/run.py. It
needs the libraries that tools/windows/build.py makes.
"""

import argparse
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "windows"))
import build

WORK = ROOT / "build_windows" / "matching"
SRC = WORK / "src"
OBJ = WORK / "obj"

FLAGS = """/nologo /c /W0 /Zm500 /D_MBCS /O2 /Oy- /Oi /Ot /GF /MT /GS- /Gy /arch:SSE2 /fp:fast
/Zc:forScope /GR- /TP""".split()
DEFINES = """WIN32 _WIN32 NDEBUG _WINDOWS _CRT_SECURE_NO_DEPRECATE _CRT_NONSTDC_NO_DEPRECATE
COMPILER_MSVC32 COMPILER_MSVC VPHYSICS_EXPORTS HAVANA_CONSTRAINTS HAVOK_MOPP IVP_VERSION_SDK
VPCGAMECAPS=PORTAL2 VPCGAME=portal2 SOURCE1=1 _DLL_EXT=.dll _EXTERNAL_DLL_EXT=.dll""".split()
INCLUDES = """common public public/tier0 public/tier1 public/tier2 public/mathlib ivp/ivp_intern
ivp/ivp_collision ivp/ivp_physics ivp/ivp_surface_manager ivp/ivp_utility ivp/ivp_controller
ivp/ivp_compact_builder ivp/havana/havok ivp/havana""".split()

# where Valve's build machine kept the source, which assertions in headers compile in
VALVE = r"C:\buildworker\portal2_rel_pc_win32\build\src"

# project file and inlining level
PROJECTS = {
    "vphysics": ("vphysics/vphysics.vpc", "/Ob2"),
    "ivp_physics": ("ivp/ivp_physics/ivp_physics.vpc", "/Ob2"),
    "ivp_compactbuilder": ("ivp/ivp_compact_builder/ivp_compactbuilder.vpc", "/Ob1"),
    "havana_constraints": ("ivp/havana/havana_constraints.vpc", "/Ob1"),
    "hk_base": ("ivp/havana/havok/hk_base/hk_base.vpc", "/Ob1"),
    "hk_math": ("ivp/havana/havok/hk_math/hk_math.vpc", "/Ob1"),
}
LIBRARIES = {
    "tier1": """bitbuf byteswap characterset checksum_crc convar datamanager generichash interface
        keyvalues mempool memstack splitstring stringpool strtools tier1 utlbuffer utlstring utlsymbol""",
    "mathlib": """almostequal anorms color_conversion mathlib_base polygon polyhedron powsse
        randsse sparse_convolution_noise sse sseconst ssenoise vmatrix""",
    "tier2": "tier2",
    "interfaces": "interfaces",
    "public/tier0": "memoverride",
}


def jobs():
    for name, (vpc, inline) in PROJECTS.items():
        folder = (SRC / vpc).parent
        for path in re.findall(r'^\s*\$File\s+"([^"]+\.c\w+)"', (SRC / vpc).read_text(errors="replace"), re.M | re.I):
            path = path.replace("\\", "/").replace("$SRCDIR", str(SRC))
            source = Path(build.real_case(os.path.normpath(folder / path)))
            if source.is_file():
                yield name, folder, source, inline
    for name, files in LIBRARIES.items():
        for file in files.split():
            yield name, SRC / name, SRC / name / f"{file}.cpp", "/Ob2"


def valve_path(path):
    return "\\".join([VALVE, *path.relative_to(SRC).parts])


def link_source():
    """Make SRC appear to the compiler where Valve had it."""
    prefix = WORK.parent / "wine"
    if not (prefix / "system.reg").exists():
        subprocess.run(["wineboot", "-i"], env=build.wine_env(), check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    link = prefix / "drive_c" / VALVE[3:].replace("\\", "/")
    link.parent.mkdir(parents=True, exist_ok=True)
    link.unlink(missing_ok=True)
    link.symlink_to(SRC)


def run(job, response, extra):
    """Run the compiler on one source with retail's flags."""
    name, folder, source, inline = job
    # retail keeps this relative path in the messages of its assertions
    if name == "ivp_physics":
        given = str(Path("..") / source.relative_to(folder.parent)).replace("/", "\\")
    elif name == "ivp_compactbuilder":
        given = source.name
    else:
        given = valve_path(source)
    args = FLAGS + [inline]
    args += [f'/I"{valve_path(i)}"' for i in [*(SRC / i for i in INCLUDES), folder]]
    args += [f'/D"{d}"' for d in DEFINES + [f"LIBNAME={name}", f"MEMOVERRIDE_MODULE={name}",
                                             f"PROJECTDIR={valve_path(folder)}"]]
    response.write_text("\n".join(args + extra + [f'"{given}"']))
    return subprocess.run(["wine", "cl.exe", "@" + build.winpath(response)], cwd=folder, env=build.wine_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT).stdout.decode("cp1252")


def compile_one(job):
    obj = OBJ / job[0] / f"{job[2].name}.obj"
    obj.unlink(missing_ok=True)
    output = run(job, obj.with_suffix(".rsp"), [f'/Fo"{build.winpath(obj)}"'])
    errors = [line for line in output.splitlines() if "error" in line]
    return obj, [] if obj.exists() else errors[:4]


def link():
    whole = ("vphysics", "interfaces", "public")
    objects = sorted(OBJ.glob("**/*.obj"))

    def run(tool, out, args):
        response = WORK / f"{tool}.rsp"
        response.write_text("\n".join(["/nologo", f'/OUT:"{build.winpath(out)}"', *args]))
        out.unlink(missing_ok=True)
        proc = subprocess.run(["wine", f"{tool}.exe", "@" + build.winpath(response)], cwd=WORK,
                              env=build.wine_env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if proc.returncode or not out.exists():
            sys.exit(proc.stdout.decode("cp1252"))

    shared = WORK / "shared.lib"
    run("lib", shared, [f'"{build.winpath(o)}"' for o in objects if o.relative_to(OBJ).parts[0] not in whole])
    libs = [shared] + [next(build.SRC.glob(f"lib/**/{n}.lib")) for n in ("tier0", "vstdlib", "tier1", "mathlib", "tier2")]
    run("link", WORK / "vphysics.dll",
        ["/DLL", "/OPT:REF", "/OPT:ICF", "/NODEFAULTLIB:libcmtd", "/MACHINE:X86", "/IGNORE:4217,4049",
         *(f'"{build.winpath(o)}"' for o in objects if o.relative_to(OBJ).parts[0] in whole),
         *(f'"{build.winpath(o)}"' for o in libs), "user32.lib", "advapi32.lib", "shell32.lib", "ws2_32.lib"])
    print("linked", WORK / "vphysics.dll")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", help="compile only sources whose path contains one of these")
    parser.add_argument("-j", type=int, default=os.cpu_count())
    parser.add_argument("--link", action="store_true", help="link vphysics.dll when everything compiled")
    args = parser.parse_args()

    if not (build.WORK / "toolchain" / "ready").exists():
        sys.exit("run tools/windows/setup-toolchain.sh first")
    for folder in "ivp vphysics common public tier0 tier1 tier2 mathlib vstdlib interfaces".split():
        (SRC / folder).mkdir(parents=True, exist_ok=True)
        subprocess.run(["rsync", "-a", "--delete", f"{ROOT / folder}/", f"{SRC / folder}/"], check=True)

    link_source()
    todo = [j for j in jobs() if not args.files or any(f in str(j[2]) for f in args.files)]
    if not todo:
        sys.exit("no source matches")
    for name in {j[0] for j in todo}:
        (OBJ / name).mkdir(parents=True, exist_ok=True)
    failed = 0
    with ThreadPoolExecutor(args.j) as pool:
        for obj, errors in pool.map(compile_one, todo):
            if errors:
                failed += 1
                print(f"FAILED {obj.relative_to(OBJ)}", *errors, sep="\n  ")
    print(f"compiled {len(todo) - failed} of {len(todo)}")
    if args.link and not failed:
        link()
    return failed > 0


if __name__ == "__main__":
    sys.exit(main())

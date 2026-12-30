#!/usr/bin/env python3
"""
Build the Windows targets on Linux.

The original 32-bit target uses Visual C++ 2010 SP1, the compiler that built retail, under Wine.
--arch x64 builds 64-bit Windows with clang-cl and lld-link, which run on Linux, and Microsoft's
current headers and libraries.

Valve's vpc.exe generates the Visual Studio projects from the .vpc files, under Wine for both.
This script turns them into a ninja file and runs the compiler and linker. Everything happens
in a copy of the tree, build_windows/src or build_windows_x64/src, because the generated
projects land next to their .vpc files and publish to ../game.

Run tools/windows/setup-toolchain.sh or setup-toolchain-x64.sh once first.
"""

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import build_macos
import translate
import libraries
import package
import prebuilt

ARCH_PARSER = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
ARCH_PARSER.add_argument("--arch", choices=["x86", "x64"], default="x86")
ARCH_PARSER.add_argument("--polished", action="store_true", help="define PORTAL2_POLISHED, which adds to what retail does")
OPTIONS, ARGV = ARCH_PARSER.parse_known_args()
X64 = OPTIONS.arch == "x64"
WORK = ROOT / ("build_windows_x64" if X64 else "build_windows")
SRC = WORK / "src"
OBJ = WORK / "obj"
VC = WORK / "toolchain" / "vc"
# the compiler from before SP1, which only protobuf is built with
VC_RTM = WORK / "toolchain" / "vc-rtm"
SDK = WORK / "toolchain" / "sdk"
SYSROOT = WORK / "toolchain" / "winsysroot"
# optional, see "Compiler cache" in docs/build.md
CCACHE_EXE = WORK / "toolchain" / "ccache" / "ccache.exe"
COMPAT = ROOT / "tools" / "windows" / "compat"
TARGET = "win64" if X64 else "win32"
ORIGINS = [(folder, origin, "path") for folder, origin in
           ((SRC, "repo"), (VC, "vc"), (SDK, "sdk"), (SYSROOT, "winsysroot"), (WORK / "toolchain", "toolchain"))]
# retail's vphysics.dll has no type information for these, and their project files are not Valve's
NO_TYPE_INFO = {"ivp_physics", "ivp_compactbuilder", "havana_constraints", "hk_base", "hk_math"}

# Projects vpc.exe is told to leave out, by the reason they cannot or need not be built.
EXCLUDED = [
    # project files or sources missing from the leak
    "vjobs", "missionchooser", "engine_xlsp", "p2map_publish", "puzzlemaker", "puzzlemaker_lib",
    "puzzlemaker_dll", "simdtest",
    # needs the Bink SDK, and tools/windows/replacements has another
    "valve_avi",
    # Valve's project file is missing, and tools/windows/replacements has another
    "responserules_runtime",
    # Valve's game coordinator server, not part of the game
    "gc", "gcsdk_gc",
    # vpc.exe itself
    "vpc",
]
if X64:
    # the game coordinator library, which game code without Steam does not use
    EXCLUDED.append("gcsdk")
# prebuilt libraries that 32-bit project files name and no link takes anything from. a link that
# starts to need one fails with unresolved symbols
UNUSED_LIBRARIES = {"algo32.lib", "binkw32.lib", "ddraw.lib", "dinput8.lib", "dk2win32.lib", "dsound.lib",
                    "libcef.lib", "libcef_dll_wrapper.lib", "libmad.lib", "nvapi.lib"}
# 32-bit libraries with no 64-bit version here
X64_NO_LIBRARY = {"algo32", "binkw32", "dk2win32", "gcsdk", "libcef", "libcef_dll_wrapper", "libmad", "nvapi",
                  "puzzlemaker_lib"}
MAP_TOOLS = ["vbsp", "vmpi", "vvis_dll", "vvis_launcher", "vrad_dll", "vrad_launcher"]

NS = "{http://schemas.microsoft.com/developer/msbuild/2003}"
RELEASE = f"'$(Configuration)|$(Platform)'=='Release|{'x64' if X64 else 'Win32'}'"


def winpath(path):
    return "Z:" + str(path).replace("/", "\\")


def tool_path(path):
    """A path as the compiler and linker want it: they are Windows programs only for the 32-bit target."""
    return str(path) if X64 else winpath(path)


def wine_env(vc=VC):
    env = dict(os.environ, WINEPREFIX=str(WORK / "wine"), WINEDEBUG="-all", VALVE_NO_AUTO_P4="1")
    if platform.machine() == "x86_64":
        env["WINEARCH"] = "win64" if X64 else "win32"
    else:
        # hangover's default translator, box64, hangs on some files
        env["HODLL"] = "libwow64fex.dll"
    env["INCLUDE"] = ";".join(winpath(p) for p in (vc / "include", SDK / "Include", COMPAT))
    env["LIB"] = ";".join(winpath(p) for p in (vc / "lib", SDK / "Lib"))
    env["WINEPATH"] = ";".join(winpath(p) for p in (vc / "bin", SDK / "Bin"))
    return env


@lru_cache(maxsize=None)
def listing(directory):
    try:
        return {n.lower(): n for n in os.listdir(directory)}
    except OSError:
        return {}


@lru_cache(maxsize=None)
def real_case(path):
    """Match a Windows path to the file name case on disk. Missing parts keep their case."""
    head, tail = os.path.split(path)
    if not tail:
        return path
    head = real_case(head)
    return os.path.join(head, listing(head).get(tail.lower(), tail))


def linux_path(text, cwd):
    text = text.strip().strip('"').replace("\\", "/")
    if text[:2].lower() == "z:":
        text = text[2:]
    return real_case(os.path.normpath(os.path.join(cwd, text)))


def sync():
    names = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z", "-co", "--exclude-standard"],
        check=True, capture_output=True).stdout
    names = [n for n in names.split(b"\0") if n and (ROOT / os.fsdecode(n)).is_file()]
    # the work tree gets no binary that the list does not allow, so no step can link or run one
    withheld = {n for n in names if prebuilt.is_binary(ROOT / os.fsdecode(n))
                and not prebuilt.allowed(TARGET, f"repo:{os.fsdecode(n)}")}
    names = [n for n in names if n not in withheld]
    SRC.mkdir(parents=True, exist_ok=True)
    record = WORK / "synced.txt"
    if record.exists():
        for gone in set(record.read_bytes().split(b"\0")) - set(names):
            (SRC / os.fsdecode(gone)).unlink(missing_ok=True)
    # --update keeps the import libraries that the build writes over Valve's in lib/public
    subprocess.run(["rsync", "-a", "--update", "--from0", "--files-from=-", f"{ROOT}/", f"{SRC}/"],
                   input=b"\0".join(names), check=True)
    record.write_bytes(b"\0".join(names))

    if X64:
        # the project files say $WIN32 where they mean any Windows, except in the base scripts that set COMPILER_MSVC32
        for path in [*SRC.rglob("*.v[pg]c"), *SRC.rglob("*.inc")]:
            text = path.read_bytes()
            fixed = re.sub(rb"\$WIN32\b", b"$WINDOWS", text)
            if fixed != text and b"COMPILER_MSVC32" not in text:
                path.write_bytes(fixed)
    return [SRC / os.fsdecode(n) for n in withheld]


def generate_projects(map_tools, withheld):
    # vpc.exe silently leaves out a $File library it cannot find, including ones the build has yet to make
    placeholders = [path for path in withheld if not path.exists()]
    try:
        for path in placeholders:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        run_vpc(map_tools)
    finally:
        for path in placeholders:
            path.unlink(missing_ok=True)


def run_vpc(map_tools):
    for old in SRC.rglob("*.vcxproj"):
        old.unlink()
    runs = [["+game", "+shaderapiempty"] + [f"-{p}" for p in EXCLUDED]]
    # everything links a stand-in for Steam, and matchmaking crashes on it unless built without Steam
    steamless = ["matchmaking", "matchmakingbase", "matchmaking_ds", "matchmakingbase_ds"]
    if X64:
        # as in build_macos.py. the 32-bit game code stays as Valve built it
        steamless += ["client", "server"]
    runs[0] += [f"-{p}" for p in steamless]
    runs.append(["/no_steam"] + [f"+{p}" for p in steamless])
    if map_tools:
        runs.append([f"+{p}" for p in MAP_TOOLS])
    runs.append(["tools/windows/replacements/replacements.vgc", "+replacements"])
    platform_options = ["/win64", "/no_ceg"] if X64 else []
    for run in runs:
        proc = subprocess.run(["wine", "devtools/bin/vpc.exe", "/2010", "/portal2", "/f", *platform_options, *run],
                              cwd=SRC, env=wine_env(), text=True, errors="replace",
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        # vpc.exe also returns an error for source files the leak lacks, after writing every project
        for line in proc.stdout.splitlines():
            if line.startswith("WARNING"):
                print(line)
        if "ERROR: Cannot open" in proc.stdout or "Saving..." not in proc.stdout:
            sys.exit("\n".join(proc.stdout.splitlines()[-20:]))
    listing.cache_clear()
    real_case.cache_clear()


CL_FLAGS = {
    "Optimization": {"MaxSpeed": "/O2", "MinSpace": "/O1", "Disabled": "/Od", "Full": "/Ox"},
    "InlineFunctionExpansion": {"AnySuitable": "/Ob2", "OnlyExplicitInline": "/Ob1"},
    "IntrinsicFunctions": {"true": "/Oi"},
    "FavorSizeOrSpeed": {"Speed": "/Ot", "Size": "/Os"},
    "StringPooling": {"true": "/GF"},
    "ExceptionHandling": {"Sync": "/EHsc", "Async": "/EHa"},
    "RuntimeLibrary": {"MultiThreaded": "/MT", "MultiThreadedDLL": "/MD"},
    "BufferSecurityCheck": {"true": "/GS", "false": "/GS-"},
    "FunctionLevelLinking": {"true": "/Gy"},
    "EnableEnhancedInstructionSet": {"StreamingSIMDExtensions": "/arch:SSE",
                                     "StreamingSIMDExtensions2": "/arch:SSE2"},
    "FloatingPointModel": {"Fast": "/fp:fast", "Precise": "/fp:precise", "Strict": "/fp:strict"},
    "ForceConformanceInForLoopScope": {"true": "/Zc:forScope", "false": "/Zc:forScope-"},
    "RuntimeTypeInfo": {"true": "/GR", "false": "/GR-"},
    "TreatWChar_tAsBuiltInType": {"true": "/Zc:wchar_t", "false": "/Zc:wchar_t-"},
    "CompileAs": {"CompileAsCpp": "/TP", "CompileAsC": "/TC"},
}


def split_list(text):
    return [t.strip() for t in (text or "").split(";") if t.strip()]


def merged(base, item):
    """Project settings with the Release overrides of one file on top."""
    out = dict(base)
    for child in item:
        if child.get("Condition", RELEASE) != RELEASE:
            continue
        name = child.tag[len(NS):]
        out[name] = (child.text or "").replace(f"%({name})", base.get(name, ""))
    return out


class Project:
    def __init__(self, path):
        self.path = path
        self.dir = str(path.parent)
        self.name = path.stem.replace("_win64", "")
        self.obj = OBJ / self.name
        root = ET.parse(path).getroot()
        group = next(g for g in root.iter(NS + "PropertyGroup")
                     if g.get("Label") == "Configuration" and g.get("Condition") == RELEASE)
        self.kind = group.find(NS + "ConfigurationType").text
        self.target = group.find(NS + "TargetName").text
        definitions = next(g for g in root.iter(NS + "ItemDefinitionGroup")
                           if g.get("Condition") == RELEASE)
        self.settings = {tool.tag[len(NS):]: {o.tag[len(NS):]: self.expand(o.text or "") for o in tool}
                         for tool in definitions}
        self.items = {}
        for g in root.iter(NS + "ItemGroup"):
            for item in g:
                self.items.setdefault(item.tag[len(NS):], []).append(item)

    def expand(self, text):
        return (text.replace("$(IntDir)", winpath(self.obj)).replace("$(OutDir)", winpath(self.obj))
                .replace("$(TargetName)", self.target))

    def file(self, text):
        # some libraries that go to lib/common add the 64-bit folder twice
        return linux_path(self.expand(text), self.dir).replace("/x64/x64/", "/x64/")

    def output(self):
        tool = self.settings["Lib" if self.kind == "StaticLibrary" else "Link"]
        return self.file(tool["OutputFile"])

    def published(self):
        """Where Valve's post-build step copies a DLL or program."""
        message = self.settings["PostBuildEvent"]["Message"]
        folder = self.file(message.replace("Publishing to ", "").removesuffix("\\x64"))
        return os.path.join(folder, os.path.basename(self.output()))


# keeps the builder's folders out of __FILE__. cl spells a header's folder in lower case, and a source as it is given
TRIM = f'/d1trimfile:"{winpath(WORK).lower()}"'


def cl_args(s, source, obj, directory):
    args = ["/nologo", "/c", "/W0", "/showIncludes", "/Zm500", "/D_MBCS", TRIM]
    for name, values in CL_FLAGS.items():
        flag = values.get(s.get(name, "").strip())
        if flag:
            args.append(flag)
    # visual studio keeps frame pointers by default, as retail does, and /O2 drops them if it comes later
    args.append("/Oy-")
    args += [o for o in s.get("AdditionalOptions", "").split() if o not in ("/MP", "/d2Zi+")]
    # a trailing backslash would escape the quote
    args += [f'/I"{i.rstrip(chr(92))}"' for i in split_list(s.get("AdditionalIncludeDirectories"))]
    args += [f'/D"{d}"' for d in split_list(s.get("PreprocessorDefinitions"))]
    args += [f'/U"{d}"' for d in split_list(s.get("UndefinePreprocessorDefinitions"))]
    args += [f'/FI"{f}"' for f in split_list(s.get("ForcedIncludeFiles"))]
    return args + [f'/Fo"{winpath(obj)}"', f'"{os.path.relpath(source, directory)}"'.replace("/", "\\")]


def clang_args(s, source, obj, directory):
    args = ["--driver-mode=cl", "--target=x86_64-pc-windows-msvc", "/winsysroot", str(SYSROOT), "-fmsc-version=1944",
            "/nologo", "/c", "-Wno-everything", "/std:c++14", "/EHsc", "/D_MBCS", "/D_HAS_AUTO_PTR_ETC=1",
            # keeps the builder's folders out of __FILE__
            f"/clang:-ffile-prefix-map={WORK}=.",
            # match the POSIX builds, see build_macos.py
            "-mcx16", "-ffp-contract=off", "-Wno-c++11-narrowing", "-Wshorten-64-to-32",
            # valve's code calls methods on null pointers and checks this inside them
            "/clang:-fno-delete-null-pointer-checks",
            *(f"-Werror={w}" for w in ("int-to-pointer-cast", "int-to-void-pointer-cast", "pointer-to-int-cast",
                                      "void-pointer-to-int-cast")),
            "-Xclang", "-ivfsoverlay", "-Xclang", str(WORK / "headers.json"),
            # ccache does not restore a depfile for this driver
            "/showIncludes"]
    for name, values in CL_FLAGS.items():
        flag = values.get(s.get(name, "").strip())
        if flag and name not in ("EnableEnhancedInstructionSet", "ExceptionHandling", "FloatingPointModel"):
            args.append(flag)
    for include in split_list(s.get("AdditionalIncludeDirectories")):
        path = linux_path(include, directory)
        # these headers go with the 64-bit d3dx9.lib
        args.append("/I" + (str(WORK / "toolchain/include/d3dx") if path == str(SRC / "dx9sdk/include") else path))
    args += [f"/D{d}" for d in split_list(s.get("PreprocessorDefinitions"))]
    args += [f"/U{d}" for d in split_list(s.get("UndefinePreprocessorDefinitions"))]
    args += ["/FI" + f.replace("\\", "/") for f in split_list(s.get("ForcedIncludeFiles"))] + ["-imsvc", str(COMPAT)]
    return [f'"{a}"' for a in args + [f"/Fo{obj}", "--", str(source)]]


def write_header_map():
    """Let clang find headers whatever the case of their names, as Windows does."""
    roots = []
    for top in (SRC, WORK / "toolchain" / "include", SYSROOT):
        for directory, _, files in os.walk(top):
            files = [f for f in files if not f.lower().endswith((".lib", ".obj", ".vcxproj", ".filters", ".pdb"))]
            if files:
                roots.append({"name": directory, "type": "directory", "contents": [
                    {"name": f, "type": "file", "external-contents": os.path.join(directory, f)} for f in files]})
    (WORK / "headers.json").write_text(json.dumps({"version": 0, "case-sensitive": False, "roots": roots}))


def x64_library(path, built):
    """The 64-bit library to link for one that a project names, or None if there is none."""
    name = os.path.basename(path.replace("\\", "/"))
    if os.path.splitext(name)[0].lower() in X64_NO_LIBRARY:
        return None
    # some projects name another's library in the 32-bit folder
    for moved in (os.path.join(os.path.dirname(path), "x64", name), str(SRC / "lib/public/x64" / name)):
        if moved in built:
            return moved
    folders = [WORK / "toolchain/lib", *SYSROOT.glob("Windows Kits/10/Lib/*/um/x64")]
    found = [f for f in (real_case(str(d / name)) for d in folders) if os.path.exists(f)]
    return found[0] if found else path


def ninja_escape(path):
    return str(path).replace("$", "$$").replace(" ", "$ ").replace(":", "$:")


class Ninja:
    def __init__(self):
        me = f"{sys.executable} {ninja_escape(Path(__file__).resolve())} --arch {OPTIONS.arch}"
        self.lines = [
            f"builddir = {WORK}",
            f"rule cl\n  command = {me} --cl $dir $rsp $out.d $out\n  depfile = $out.d\n  deps = gcc\n"
            "  description = CL $out",
            f"rule tool\n  command = {me} --tool $dir $rsp\n  description = $tool $out\n  restat = 1",
            f"rule link\n  command = {me} --link $dir $rsp\n  description = $tool $out\n  restat = 1",
            f"rule custom\n  command = {me} --custom $dir $rsp\n  description = GEN $out",
            "rule copy\n  command = cp $in $out\n  description = COPY $out",
        ]

    def response(self, path, text):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or path.read_bytes() != text.encode():
            path.write_bytes(text.encode())
        return path

    def build(self, outputs, rule, inputs=(), implicit=(), order_only=(), **variables):
        esc = lambda paths: " ".join(ninja_escape(p) for p in paths)
        line = f"build {esc(outputs)}: {rule} {esc(inputs)}"
        if implicit:
            line += f" | {esc(implicit)}"
        if order_only:
            line += f" || {esc(order_only)}"
        self.lines.append(line + "".join(f"\n  {k} = {v}" for k, v in variables.items()))


def puzzle_maker_sources(project, base):
    """What takes the place of puzzlemaker_lib.lib, which is 32-bit, as in build_macos.py."""
    folders = [winpath(SRC / folder) for folder in build_macos.TARGETS["puzzlemaker"]["includes"]]
    defines = base["PreprocessorDefinitions"] + (";PORTAL2_POLISHED" if OPTIONS.polished else "")
    settings = dict(base, PreprocessorDefinitions=defines, AdditionalIncludeDirectories=";".join(
        [base["AdditionalIncludeDirectories"], *folders, winpath(SRC / "compat/puzzlemaker/gcsdk"), winpath(translate.OUTPUT)]))
    files = [SRC / name for target in ("client", "puzzlemaker") for name in build_macos.TARGETS[target]["extra_files"]]
    # the header that the project adds to every file is C++
    c_settings = dict(settings, CompileAs="CompileAsC", ForcedIncludeFiles="")
    return [(str(source), project.obj / f"puzzlemaker/{source.name}.obj", c_settings if source.suffix == ".c" else settings)
            for source in [*files, *translate.sources()]]


def emit(project, ninja, made, built, imports):
    p = project
    base = p.settings["ClCompile"]
    generated = []
    for item in p.items.get("CustomBuild", []):
        source = p.file(item.get("Include"))
        rule = merged({}, item)
        # shader includes and projects are already in the tree
        if not source.endswith((".nut", ".proto", ".man")):
            continue
        # the code includes the results by the name in the project, whose case can differ from the file's
        name, ext = os.path.splitext(item.get("Include").split("\\")[-1])
        fill = lambda t: (p.expand(t).replace("%(FullPath)", winpath(source)).replace("%(Filename)", name)
                          .replace("%(Extension)", ext)
                          .replace("%(RootDir)%(Directory)", winpath(os.path.dirname(source)) + "\\"))
        outputs = [p.file(fill(o)) for o in split_list(rule["Outputs"])]
        rsp = ninja.response(p.obj / f"{name}{ext}.bat", fill(rule["Command"]))
        ninja.build(outputs, "custom", [source], [rsp], dir=ninja_escape(p.dir), rsp=ninja_escape(rsp))
        generated += outputs

    objects, users, pch_objects, sources = [], [], {}, []
    for item in p.items.get("ClCompile", []):
        s = merged(base, item)
        if s.get("ExcludedFromBuild", "").strip() == "true":
            continue
        if OPTIONS.polished:
            s["PreprocessorDefinitions"] += ";PORTAL2_POLISHED"
        source = p.file(item.get("Include"))
        rel = os.path.relpath(source, SRC).replace("../", "")
        obj = p.obj / f"{rel}.obj"
        if X64:
            # the Workshop files that build_macos.py leaves out of the server too
            if p.name != "server_portal2" or os.path.basename(source) not in build_macos.TARGETS["server"]["exclude_basenames"]:
                sources.append((source, obj, s))
            continue
        objects.append(obj)
        args = cl_args(s, source, obj, p.dir)
        if p.name in NO_TYPE_INFO:
            args.append("/GR-")
        mode, header = s.get("PrecompiledHeader"), s.get("PrecompiledHeaderFile") or "stdafx.h"
        pch = re.split(r"[\\/]", header)[-1].lower()
        if mode == "Create":
            args += [f'/Yc"{header}"', f'/Fp"{winpath(p.obj / pch)}.pch"']
            pch_objects[pch] = obj
        elif mode == "Use":
            args += [f'/Yu"{header}"', f'/Fp"{winpath(p.obj / pch)}.pch"']
        rsp = ninja.response(f"{obj}.rsp", "\n".join(args))
        users.append((obj, source, rsp, pch if mode == "Use" else None))
    if X64 and p.name == "client_portal2":
        sources += puzzle_maker_sources(p, base)
    for source, obj, s in sources:
        rsp = ninja.response(f"{obj}.rsp", "\n".join(clang_args(s, source, obj, p.dir)))
        objects.append(obj)
        users.append((obj, source, rsp, None))
    for obj, source, rsp, pch in users:
        ninja.build([obj], "cl", [source], [rsp] + ([pch_objects[pch]] if pch else []), generated,
                    dir=ninja_escape(p.dir), rsp=ninja_escape(rsp))

    for item in p.items.get("ResourceCompile", []):
        source = p.file(item.get("Include"))
        res = p.obj / (os.path.basename(source) + ".res")
        defines = split_list(p.settings["ResourceCompile"].get("PreprocessorDefinitions"))
        includes = [SRC / "public"]
        if X64:
            includes += [COMPAT, *SYSROOT.glob("Windows Kits/10/Include/*/um"), *SYSROOT.glob("Windows Kits/10/Include/*/shared")]
        rsp = ninja.response(f"{res}.rsp", "\n".join(
            ["rc.exe", "/nologo", *(f"/d{d}" for d in defines), *(f"/i{tool_path(i)}" for i in includes),
             f"/fo{tool_path(res)}", tool_path(source)]))
        ninja.build([res], "tool", [source], [rsp], generated, dir=ninja_escape(p.dir),
                    rsp=ninja_escape(rsp), tool="RC")
        objects.append(res)

    libraries = [p.file(i.get("Include")) for i in p.items.get("Library", [])
                 if merged({}, i).get("ExcludedFromBuild", "").strip() != "true"]
    if X64 and p.name == "client_portal2":
        # the Puzzle Maker's Workshop code registers callbacks, and a client without Steam does not name the library
        libraries.append(str(SRC / "lib/public/x64/steam_api.lib"))
    output = p.output()
    link = p.settings["Lib" if p.kind == "StaticLibrary" else "Link"]
    if p.kind == "StaticLibrary":
        args = ["lib.exe", "/nologo", "/ignore:4006,4221"]
        outputs = [output]
    else:
        args = ["link.exe", "/nologo", f"/MACHINE:{OPTIONS.arch.upper()}", "/OPT:REF", "/OPT:ICF",
                f"/SUBSYSTEM:{link['SubSystem'].upper()}"]
        args += ["/DLL"] if p.kind == "DynamicLibrary" else []
        args += [f"/NODEFAULTLIB:{l}" for l in split_list(link.get("IgnoreSpecificDefaultLibraries"))]
        args += [f"/LIBPATH:{d}" for d in split_list(link.get("AdditionalLibraryDirectories"))]
        args += link.get("AdditionalOptions", "").split()
        args += ["/LARGEADDRESSAWARE"] if link.get("LargeAddressAware") == "true" else []
        outputs = [output]
        # another project's Library item finds this one through its import library
        if link.get("ImportLibrary"):
            outputs.append(p.file(link["ImportLibrary"]))
            args.append(f"/IMPLIB:{tool_path(outputs[1])}")
    dependencies = [d for d in re.split(r"[;\s]+", link.get("AdditionalDependencies", "")) if d]
    if not X64:
        unused = lambda l: l.replace("\\", "/").rsplit("/", 1)[-1].lower() in UNUSED_LIBRARIES
        dependencies = [d for d in dependencies if not unused(d)]
        libraries = [l for l in libraries if not unused(l)]
    if X64:
        if p.kind == "StaticLibrary":
            # lld cannot merge Microsoft's import libraries into another, so each program links tier1's one itself
            dependencies = []
        else:
            dependencies.append("rpcrt4.lib")
        dependencies = [l for l in (x64_library(d, built) for d in dependencies) if l]
        libraries = [l for l in (x64_library(d, built) for d in libraries) if l]
    args += dependencies + [f"/OUT:{tool_path(output)}"] + [tool_path(o) for o in objects + libraries]
    rsp = ninja.response(p.obj / "link.rsp", "\n".join(args))
    # ninja stops on a missing input before run_link can say that the list does not allow it
    needed = [l for l in libraries if l in built or l in imports or os.path.exists(l)]
    ninja.build(outputs, "link", objects, [rsp, prebuilt.LIST] + needed, dir=ninja_escape(p.dir),
                rsp=ninja_escape(rsp), tool=args[0].split(".")[0].upper())
    final = [output]
    if p.kind != "StaticLibrary":
        final = [p.published()]
        ninja.build(final, "copy", [output])
    ninja.build([p.name], "phony", final)
    made.append(p.name)


def emit_library(ninja, made, output, cwd, sources, flags, lib_flags=()):
    """A static library that no Valve project file builds. sources are as the compiler gets them, from cwd."""
    name = output.stem
    objects = []
    for source in sources:
        obj = OBJ / name / (Path(source.replace("\\", "/")).stem + ".obj")
        args = ["/nologo", "/c", "/W0", "/showIncludes", TRIM, *flags, f'/Fo"{winpath(obj)}"', f'"{source}"']
        rsp = ninja.response(f"{obj}.rsp", "\n".join(args))
        ninja.build([obj], "cl", [linux_path(source, str(cwd))], [rsp], dir=ninja_escape(cwd), rsp=ninja_escape(rsp))
        objects.append(obj)
    args = ["lib.exe", "/nologo", *lib_flags, f"/OUT:{winpath(output)}", *map(winpath, objects)]
    rsp = ninja.response(OBJ / name / "link.rsp", "\n".join(args))
    ninja.build([output], "link", objects, [rsp, prebuilt.LIST], dir=ninja_escape(cwd), rsp=ninja_escape(rsp), tool="LIB")
    ninja.build([name], "phony", [output])
    made.append(name)
    return str(output)


def emit_libraries(ninja, made):
    """The 32-bit libraries that Valve committed only as binaries, though their source is public."""
    # retail's protobuf was compiled before SP1, from paths relative to its project folder. without debug
    # information, link.exe lays out client.dll and server.dll differently
    project = SRC / "thirdparty/protobuf-2.3.0/vsprojects/libprotobuf.vcproj"
    sources = [f.get("RelativePath") for f in ET.parse(project).getroot().iter("File")]
    protobuf = emit_library(
        ninja, made, SRC / "lib/public/libprotobuf.lib", project.parent, [f for f in sources if f.endswith(".cc")],
        ["/O2", "/Oi", "/Oy-", "/MT", "/EHsc", "/Z7", "/DWIN32", "/DNDEBUG", "/D_WINDOWS", "/D_USRDLL",
         "/DLIBPROTOBUF_EXPORTS", "/I../src", "/I."])
    # the files and options of the zlib.lib that Valve built, which leaves link.exe to generate the code
    zlib = emit_library(
        ninja, made, SRC / "lib/win32/release/zlib.lib", WORK / "toolchain/zlib-1.2.5",
        [f"{n}.c" for n in ("adler32 compress crc32 deflate gzclose gzlib gzread gzwrite infback inffast inflate "
                            "inftrees trees uncompr zutil").split()]
        + [f"contrib/minizip/{n}.c" for n in ("ioapi", "iowin32", "unzip", "zip")],
        ["/GL", "/O2", "/Ob1", "/GF", "/Gy", "/GS-", "/MT", "/I.", "/DWIN32", "/DNDEBUG",
         "/D_CRT_NONSTDC_NO_DEPRECATE", "/D_CRT_SECURE_NO_DEPRECATE", "/D_CRT_NONSTDC_NO_WARNINGS"],
        ["/LTCG"])
    # the options that bring the code closest to Valve's libpng.lib, which Visual C++ 2005 built
    libpng = emit_library(
        ninja, made, SRC / "lib/win32/release/libpng.lib", WORK / "toolchain/libpng-1.5.2",
        [f"png{n}.c" for n in ("", "error", "get", "mem", "pread", "read", "rio", "rtran", "rutil", "set", "trans",
                               "wio", "write", "wtran", "wutil")],
        ["/O2", "/Ob1", "/GS-", "/MT", "/DWIN32", "/DNDEBUG",
         # pnglibconf.h is in the tree with the headers that the client compiles against
         f'/I"{winpath(SRC / "thirdparty/libpng-1.5.2")}"', f'/I"{winpath(WORK / "toolchain/zlib-1.2.5")}"'])
    return [protobuf, zlib, libpng]


def toolchain_digests():
    lines = (ROOT / f"tools/windows/toolchain-{OPTIONS.arch}.sha256").read_text().splitlines()
    return {name: digest for digest, name in (l.split("  ") for l in lines if l and not l.startswith("#"))}


def check_toolchain():
    """Fail unless what the setup script unpacked from its checksummed downloads is unchanged."""
    changed = []
    for name, expected in toolchain_digests().items():
        path = WORK / "toolchain" / name
        if (path != CCACHE_EXE or path.exists()) and prebuilt.digest(path) != expected:
            changed.append(name)
    if changed:
        print(f"  [PREBUILT] these in {WORK.name}/toolchain are not what the setup script unpacks from its downloads:")
        for name in changed:
            print(f"    {name}")
        print(f"  Delete {WORK.name}/toolchain and run tools/windows/setup-toolchain{'-x64' if X64 else ''}.sh again.")
    return not changed


# --- commands that ninja runs ---

def read_args(rsp):
    return Path(rsp).read_text().split("\n")


def run_cl(directory, rsp, depfile, obj):
    args = read_args(rsp)
    vc = VC_RTM if Path(obj).parent == OBJ / "libprotobuf" else VC
    if any(a.startswith("/Yc") for a in args):
        # cl does not list the headers in a precompiled header that is already up to date
        for a in args:
            if a.startswith("/Fp"):
                Path(linux_path(a[3:], directory)).unlink(missing_ok=True)
    if X64:
        command, env = [*build_macos.CCACHE, "clang", f"@{rsp}"], dict(os.environ, CCACHE_COMPILERTYPE="clang-cl")
    else:
        cache = [winpath(CCACHE_EXE)] if CCACHE_EXE.exists() else []
        command, env = ["wine", *cache, "cl.exe", "@" + winpath(rsp)], wine_env(vc)
        env["CCACHE_DIR"] = winpath(Path(env.get("CCACHE_DIR") or Path.home() / ".cache/ccache") / "wine")
        # cl.exe only starts the real compiler, and its date is when the setup script unpacked it
        env["CCACHE_COMPILERCHECK"] = f"string:{toolchain_digests()[vc.name]}"
    env["CCACHE_DEPEND"] = "1"
    source = linux_path([a for a in args if a.startswith('"')][-1], directory)
    if not re.search(rb"__(DATE|TIME)__", Path(source).read_bytes()):
        # ccache needs this for precompiled headers, and for steam_api.h, which names __TIME__ in a comment
        env["CCACHE_SLOPPINESS"] = "pch_defines,time_macros"
    proc = subprocess.run(command, cwd=directory, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    prefix = "Note: including file:"
    deps, output = set(), []
    for line in proc.stdout.decode("utf-8" if X64 else "cp1252", errors="replace").splitlines():
        if line.startswith(prefix):
            path = linux_path(line[len(prefix):], directory)
            if path.startswith(str(SRC)):
                deps.add(path)
        else:
            output.append(line)
    cut = build_macos.CUT_POINTER_RE.findall("\n".join(output)) if X64 else []
    if proc.returncode or cut:
        errors = [l for l in output if "-Wshorten-64-to-32" not in l]
        print("\n".join(cut + (errors[:60] if proc.returncode else [])))
        Path(obj).unlink(missing_ok=True)
        return 1
    Path(depfile).write_text(f"{obj}: " + " ".join(d.replace(" ", "\\ ") for d in sorted(deps)))
    return 0


def link_search(args, directory):
    """Where the linker looks for a library that is named without its folder."""
    named = [linux_path(a[9:], directory) for a in args if a.startswith("/LIBPATH:")]
    if X64:
        return [directory, *named, str(WORK / "toolchain/lib"),
                *map(str, SYSROOT.glob("Windows Kits/10/Lib/*/um/x64"))]
    return [directory, *named, str(VC / "lib"), str(SDK / "Lib")]


def command_inputs(args, directory):
    """The files a link line names, and those it names that are not in the work tree."""
    found, missing = [], []
    search = link_search(args, directory)
    for arg in args:
        if re.match(r"/[A-Za-z]+(:|$)", arg) or not arg.lower().endswith((".lib", ".obj", ".res", ".a")):
            continue
        paths = [linux_path(arg, folder) for folder in search]
        path = next((p for p in paths if os.path.isfile(p)), None)
        if path:
            found.append(path)
        else:
            missing.append(paths)
    return found, missing


def built_files():
    return set((WORK / "built.txt").read_text().split("\n"))


def is_built(path):
    return path.lower().startswith(str(OBJ).lower() + os.sep) or path.lower() in built_files()


def run_link(directory, rsp):
    """Run link.exe or lib.exe and fail if it opened a prebuilt file that the list does not allow."""
    tool, *args = read_args(rsp)
    user = f"{Path(rsp).parent.name} ({tool})"
    output = next(linux_path(a[5:], directory) for a in args if a.startswith("/OUT:"))
    named, missing = command_inputs(args, directory)
    # a file that the work tree did not get because the list does not allow it
    withheld = []
    for paths in missing:
        for path in paths:
            if path.startswith(str(SRC) + os.sep):
                original = ROOT / os.path.relpath(path, SRC)
                if original.is_file() and prebuilt.is_binary(original):
                    withheld.append(prebuilt.name(path, ORIGINS))
                    break
    if not prebuilt.complain(TARGET, user, withheld):
        return 1

    code, text = run_native(directory, rsp, tool, args, ["/VERBOSE"] if tool == "link.exe" else [])
    opened, loaded = list(named), set()
    for line in text.splitlines():
        match = re.match(r"\s+Searching (.+):$|lld-link: Reading (.+)$", line.rstrip())
        if match:
            path = linux_path(match[1] or match[2], directory)
            if os.path.isfile(path):
                opened.append(path)
        match = re.match(r"(?:lld-link: |\s+)Loaded (.+?)\(", line)
        if match:
            loaded.add(match[1].replace("\\", "/").rsplit("/", 1)[-1].lower())
    inputs = {prebuilt.name(p, ORIGINS): os.path.basename(p).lower() in loaded
              for p in opened if not is_built(p)}
    Path(f"{rsp}.inputs.json").write_text(json.dumps(inputs, indent=1, sort_keys=True))
    if code:
        errors = [l for l in text.splitlines() if re.search(r"(error|warning)( [A-Z]+\d+)?:|^>>>", l)]
        print("\n".join(errors[:60]))
    if not prebuilt.complain(TARGET, user, inputs):
        Path(output).unlink(missing_ok=True)
        return 1
    return code


def run_native(directory, rsp, tool, args, extra=()):
    if X64:
        native = {"rc.exe": ["llvm-rc"], "lib.exe": ["lld-link", "/lib"], "link.exe": ["lld-link", f"/winsysroot:{SYSROOT}"]}
        command = [*native[tool], *(["/verbose"] if tool == "link.exe" else []), *args]
    elif tool == "rc.exe":
        command = ["wine", tool, *args]
    else:
        list_file = rsp + ".args"
        Path(list_file).write_text("\n".join(f'"{a}"' if " " in a else a for a in [*extra, *args]))
        command = ["wine", tool, "@" + winpath(list_file)]
    proc = subprocess.run(command, cwd=directory, env=wine_env(), stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT)
    return proc.returncode, proc.stdout.decode("cp1252", errors="replace")


def run_tool(directory, rsp):
    tool, *args = read_args(rsp)
    code, text = run_native(directory, rsp, tool, args)
    if code:
        print("\n".join(text.splitlines()[:60]))
    return code


def check_game_folder(projects):
    """Fail if the finished game folder holds a binary that was neither built nor allowed."""
    built = built_files()
    copied = {f.name for f in (WORK / "toolchain" / "bin").iterdir()}
    names = [f"toolchain:bin/{p.name}" if p.name in copied else prebuilt.name(p, [(WORK / "game", "game", "path")])
             for p in (WORK / "game").rglob("*")
             if p.is_file() and str(p).lower() not in built and prebuilt.is_binary(p)]
    return prebuilt.complain(TARGET, "the game folder", names)


def stub_event_tracing(directory, manifest):
    """mc.exe rejects every event type under Wine's XML parser, so tracing events do nothing."""
    text = Path(linux_path(manifest, directory)).read_text(encoding="utf-8-sig")
    lines = ["#include <evntprov.h>"]
    for provider in re.findall(r"<provider\b[^>]*>", text):
        name, symbol = (re.search(rf'\b{a}="([^"]+)"', provider).group(1) for a in ("name", "symbol"))
        macro = name.replace("-", "_")
        lines += [f"#define EventRegister{macro}() 0", f"#define EventUnregister{macro}() 0",
                  f"static struct {{ ULONG IsEnabled; }} {symbol}_Context;"]
    for event in re.findall(r"<event\b[^>]*>", text):
        symbol = re.search(r'\bsymbol="([^"]+)"', event).group(1)
        lines.append(f"#define EventWrite{symbol}(...) 0")
    base = os.path.splitext(manifest)[0]
    Path(directory, f"{base}Events.h").write_text("\n".join(lines) + "\n")
    Path(directory, f"{base}Events.rc").write_text("")
    return 0


def run_custom(directory, rsp):
    text = Path(rsp).read_text()
    # wine has no perl, and these scripts only read one file and print
    perl = re.fullmatch(r"perl (\S+) (\S+) (\S+?)\s*> (\S+)\s*", text)
    if perl:
        script, source, symbol, output = perl.groups()
        with open(linux_path(output, directory), "w") as out:
            return subprocess.run(["perl", linux_path(script, directory), linux_path(source, directory), symbol],
                                  cwd=directory, stdout=out).returncode
    if text.startswith("mc.exe"):
        return stub_event_tracing(directory, text.split()[2])
    return subprocess.run(["wine", "cmd", "/c", winpath(rsp)], cwd=directory, env=wine_env()).returncode


# starts the package without game files, with retail's gameinfo.txt plus the installed copy's folders
PLAY = r"""@echo off
setlocal
set "GAME=%PORTAL2_STEAM_DIR%"
if defined GAME goto found
for %%V in (64 32) do for /f "tokens=2,*" %%A in ('reg query "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Steam App 620" /v InstallLocation /reg:%%V 2^>nul') do if %%A==REG_SZ set "GAME=%%B"
if defined GAME goto found
for /f "tokens=2,*" %%A in ('reg query "HKCU\Software\Valve\Steam" /v SteamPath 2^>nul') do if %%A==REG_SZ set "GAME=%%B/steamapps/common/Portal 2"
:found
set "GAME=%GAME:\=/%"
if exist "%GAME%/portal2/pak01_dir.vpk" goto play
echo This package holds no game files, and Portal 2 was not found on this computer.
echo Install it through Steam, or set PORTAL2_STEAM_DIR to the folder of an installed copy.
pause
exit /b 1
:play
cd /d "%~dp0"
copy /y "%GAME:/=\%\bin\dxsupport.cfg" bin >nul
rem the Puzzle Maker's map tools look for these only here
copy /y "%GAME:/=\%\bin\*.fgd" bin >nul
xcopy /e /i /q /y "%GAME:/=\%\sdk_content\maps\instances" sdk_content\maps\instances >nul
rem the engine looks for its sound index only here, and takes minutes to make a new one
if not exist portal2\maps\soundcache md portal2\maps\soundcache
copy /y "%GAME:/=\%\portal2_dlc2\maps\soundcache\*.cache" portal2\maps\soundcache >nul
> portal2\gameinfo.txt echo GameInfo { game "PORTAL 2" title "PORTAL 2" GameData portal2.fgd gamelogo 1
>> portal2\gameinfo.txt echo SupportsDX8 0 SupportsXbox360 1
>> portal2\gameinfo.txt echo FileSystem { SteamAppId 620 ToolsAppId 211 SearchPaths {
>> portal2\gameinfo.txt echo Game "|gameinfo_path|."
>> portal2\gameinfo.txt echo Game "%GAME%/portal2"
>> portal2\gameinfo.txt echo Game "platform"
>> portal2\gameinfo.txt echo Game "%GAME%/platform"
>> portal2\gameinfo.txt echo Platform "%GAME%/platform"
>> portal2\gameinfo.txt echo } } }
start "" portal2.exe %*
"""


def make_package(game_files):
    """Copy the finished game out of the build folder, with these game files or without any."""
    version = f"windows-{OPTIONS.arch}"
    folder = package.folder(version, game_files)
    shutil.rmtree(folder, ignore_errors=True)
    if game_files:
        package.add_game_files(game_files, folder)
    # the build folder can also hold what a development run left there
    names = ["portal2.exe", "platform/shaders", "bin/vbsp.exe", "bin/vvis.exe", "bin/vrad.exe", *(f.relative_to(WORK / "game") for f in (WORK / "game").glob("**/bin/*.dll"))]
    for name in names:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        copy = shutil.copytree if (WORK / "game" / name).is_dir() else shutil.copy2
        copy(WORK / "game" / name, folder / name)
    if not game_files:
        (folder / "Play Portal 2.cmd").write_text(PLAY, newline="\r\n")
        # the game saves its settings in this folder only if it exists
        (folder / "update/cfg").mkdir(parents=True)
    (folder / "steam_appid.txt").write_text("620\n")
    # the game files are Valve's and large
    ours = [path for name in names for path in (folder / name, *(folder / name).rglob("*"))]
    if not package.check_builder(folder, ours):
        return False
    package.report(version, game_files)
    return True


def main():
    if ARGV[:1] == ["--cl"]:
        return run_cl(*ARGV[1:])
    if ARGV[:1] == ["--tool"]:
        return run_tool(*ARGV[1:])
    if ARGV[:1] == ["--link"]:
        return run_link(*ARGV[1:])
    if ARGV[:1] == ["--custom"]:
        return run_custom(*ARGV[1:])

    parser = argparse.ArgumentParser(description=__doc__, parents=[ARCH_PARSER], formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("projects", nargs="*", help="project names, such as tier0 or client_portal2 (default: all)")
    parser.add_argument("--map-tools", action="store_true", help="also build vbsp, vvis and vrad")
    parser.add_argument("--app", action="store_true", help="also make a package in dist/, without game files")
    parser.add_argument("--self-contained", metavar="ASSETS", type=Path,
                        help="with --app: put the game files into the package, from tools/assets.py's archive or folder")
    parser.add_argument("-k", "--keep-going", action="store_true", help="build everything that does not depend on a failure")
    parser.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 8)
    args = parser.parse_args()
    if args.self_contained:
        if not args.app:
            parser.error("--self-contained needs --app")
        package.check_source(args.self_contained, package.folder(f"windows-{OPTIONS.arch}", args.self_contained))

    if not (WORK / "toolchain" / "ready").exists():
        sys.exit(f"Missing the toolchain. Run tools/windows/setup-toolchain{'-x64' if X64 else ''}.sh first.")
    if not check_toolchain():
        return 1
    libraries.build(TARGET, WORK / "toolchain", args.jobs)
    withheld = sync()
    if not (WORK / "wine").exists():
        subprocess.run(["wineboot", "-i"], env=wine_env(), check=True, capture_output=True)
    if not X64:
        # a ninja job that starts wine's background processes lasts until they exit, when this cmd's input ends
        quiet = {"env": wine_env(), "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        keep_wine = subprocess.Popen(["wine", "cmd"], stdin=subprocess.PIPE, **quiet)
        subprocess.run(["wine", "cmd", "/c", "exit"], stdin=subprocess.DEVNULL, check=True, **quiet)
    generate_projects(args.map_tools or args.app, withheld)
    if X64:
        write_header_map()

    ninja, made = Ninja(), []
    projects = [Project(path) for path in sorted(SRC.rglob("*.vcxproj"))]
    built = {p.output() for p in projects if p.kind == "StaticLibrary"}
    imports = {p.file(i) for p in projects if (i := p.settings.get("Link", {}).get("ImportLibrary"))}
    sourced = [] if X64 else emit_libraries(ninja, made)
    built |= set(sourced)
    for project in projects:
        emit(project, ninja, made, built, imports)
    copies = [WORK / "game" / "bin" / dll.name for dll in (WORK / "toolchain" / "bin").iterdir()]
    for library in copies:
        ninja.build([library], "copy", [WORK / "toolchain" / "bin" / library.name])
    ninja.build(["outside_libraries"], "phony", copies)
    made.append("outside_libraries")
    (WORK / "build.ninja").write_text("\n".join(ninja.lines) + f"\ndefault {' '.join(made)}\n")
    # everything this build makes from source. outside_libraries are copies, so not among them
    outputs = [*sourced]
    for p in projects:
        outputs.append(p.output())
        imported = p.settings.get("Link", {}).get("ImportLibrary")
        outputs += [p.file(imported)] if imported else []
        outputs += [] if p.kind == "StaticLibrary" else [p.published()]
    (WORK / "built.txt").write_text("\n".join(o.lower() for o in outputs))
    unknown = set(args.projects) - set(made)
    if unknown:
        sys.exit(f"Unknown projects: {', '.join(sorted(unknown))}. Known: {', '.join(sorted(made))}")
    if not args.projects and not build_macos.install_shaders(WORK / "game", args.jobs):
        return 1
    code = subprocess.run(["ninja", "-C", str(WORK), f"-j{args.jobs}", *(["-k0"] if args.keep_going else []),
                           *args.projects]).returncode
    if code or not check_game_folder(projects):
        return 1
    if args.app and not make_package(args.self_contained):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

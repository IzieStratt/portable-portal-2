#!/usr/bin/env python3
"""Compile the game to WebAssembly with Emscripten: python3 browser/build.py [-j N] [-k] [--polished] [--link-only] [--quick] [TARGET...]

Every module compiles from the same lists as build_macos.py. A web page has no loadable libraries that can share
threads and memory cheaply, so each module becomes one object with its private names hidden, and all of them link
into one program.
"""
import argparse
import collections
import concurrent.futures
import os
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT), str(HERE)]
arguments = sys.argv[1:]
# armhf is the existing 32-bit target without intel assembly
sys.argv = [sys.argv[0], "--platform=linux", "--arch=armhf"]
import build_macos as bm  # noqa: E402
import libraries  # noqa: E402
import localize  # noqa: E402

OUT = ROOT / "build_browser"
TOOLCHAIN = OUT / "toolchain/install"
TOOLS = TOOLCHAIN / "emscripten"
OBJ, LIB, MODULES = OUT / "obj", OUT / "lib", OUT / "modules"

# library calls that browser/platform answers
WRAPPED = ["SDL_PollEvent", "SDL_SetWindowGrab", "SDL_SetClipboardText", "SDL_HasClipboardText", "SDL_GetClipboardText",
           "emscripten_get_screen_size", "_exit", "exit", "fopen", "open",
           "unlink", "rename", "opendir", "access", "stat", "lstat", "dlopen", "dlsym", "dlclose", "dlerror", "emscripten_futex_wait",
           *[f"__wasi_fd_{name}" for name in ("read", "pread", "write", "close")],
           *[f"SDL_{name}AudioDevice" for name in ("Open", "Pause", "Close")], "SDL_QueueAudio", "SDL_ClearQueuedAudio",
           *[f"SDL_GL_{name}" for name in ("GetProcAddress", "CreateContext", "MakeCurrent", "DeleteContext",
                                           "SwapWindow", "SetSwapInterval")]]
SOCKETS = ["socket", "bind", "setsockopt", "ioctl", "sendto", "recvfrom", "close"]
PORTS = ["sdl2", "freetype", "zlib", "libjpeg", "libpng", "bzip2"]
# one matches file names of any case, the other switches stacks. both need what a browser lacks
# processes.cpp stands in for the last one
SKIPPED_FILES = {"pathmatch.cpp", "coroutine.cpp", "processutils_posix.cpp"}
# emscripten 7.0.5 for the mac crashes on this file at -O2
O1_FILES = {"sheetsimulator.cpp"}
LIBRARIES = OUT / "libraries"
bm.TARGETS["valve_avi"]["includes"] = [LIBRARIES / "include"]
bm.TARGETS["client"].setdefault("extra_files", []).extend(["browser/client/vvideo.cpp", "browser/client/coop.cpp", "browser/client/puzzles.cpp"])
bm.TARGETS["vstdlib"].setdefault("extra_files", []).append("browser/maptools/processes.cpp")
# the other c libraries include this from another header
bm.TARGETS["vvis_launcher"]["cflags"] = ["-include", "stdio.h"]
# a second program, because each map tool expects to start fresh and to end by exiting
TOOL_MODULES = ["tier0", "vstdlib", "togl", "filesystem_stdio", "materialsystem", "shaderapiempty",
                "stdshader_dx9", "vphysics",
                *bm.MAP_TOOL_TARGETS]
TOOL_LIBS = ["tier1_static", "lzma", "fgdlib"]
COMMON = ["-pthread", "-fwasm-exceptions", "-sSUPPORT_LONGJMP=wasm", "-msimd128", "-msse4.1",
          *[f"--use-port={port}" for port in PORTS]]


def flags():
    drop = ("--target=", "-march=", "-mfpu=", "-marm", "-g", "-fPIC", "-O1", "-D_FILE_OFFSET", "-D_TIME_BITS")
    kept = [flag for flag in bm.COMMON_CFLAGS if not flag.startswith(drop)]
    return ["-O2", *COMMON, *kept, "-Dpthread_yield=sched_yield", "-include", "sys/select.h",
            "-Dsyscall(...)=abort()", "-Dgetwd(path)=getcwd(path, 1024)", "-Wno-shorten-64-to-32", "-Wno-unused-command-line-argument",
            "-Wno-limited-postlink-optimizations"]


def includes():
    skip = ("/usr/", str(ROOT / "compat/arm"), str(ROOT / "thirdparty/SDL2"))
    return [str(HERE / "include"), *[path for path in bm.BASE_INCLUDES if not path.startswith(skip)]]


def sources(name, target):
    data = {"files": [], "defines": [], "includes": []}
    if target.get("vpc"):
        conditions = dict(target.get("vpc_conds", {}))
        if target["type"] == "static":
            conditions["IS_LIB_PROJECT"] = True
        data = bm.parse_vpc(ROOT / target["vpc"], conditions)
    if target.get("wscript"):
        data = {**data, **bm.parse_wscript(ROOT / target["wscript"])}
    files = [*data["files"], *[ROOT / path for path in target.get("extra_files", [])],
             *(target["make_files"]() if "make_files" in target else [])]
    if target["type"] == "dylib" and not target.get("no_memoverride"):
        files.append(ROOT / "public/tier0/memoverride.cpp")
    skipped = SKIPPED_FILES | set(target.get("exclude_basenames", []))
    files = [path for path in files if path.name not in skipped and path.exists()]
    return list(dict.fromkeys(path.resolve() for path in files)), data


def compile_target(name, target, jobs, keep_going):
    files, data = sources(name, target)
    for nut, symbol in target.get("generate_nut", []):
        header = OUT / "generated" / f"{pathlib.Path(nut).stem}_nut.h"
        header.parent.mkdir(parents=True, exist_ok=True)
        text = subprocess.check_output(["perl", "devtools/bin/texttoarray.pl", str(ROOT / nut), symbol], cwd=ROOT)
        if not header.exists() or header.read_bytes() != text:
            header.write_bytes(text)
    defines = [*bm.BASE_DEFINES, f"MEMOVERRIDE_MODULE={name}", *data["defines"], *target.get("defines", [])]
    paths = [*includes(), *map(str, data["includes"]), *[str(ROOT / path) for path in target.get("includes", [])],
             str(OUT / "generated")]
    if target.get("vpc"):
        paths.insert(0, str((ROOT / target["vpc"]).parent))
    objects, tasks = [], []
    for source in files:
        base = OBJ / name / source.relative_to(ROOT)
        obj, dep = pathlib.Path(f"{base}.o"), pathlib.Path(f"{base}.d")
        objects.append(obj)
        if not bm.needs_rebuild(source, obj, dep):
            continue
        plain = source.suffix == ".c" and not target.get("compile_c_as_cpp")
        command = [str(TOOLS / ("emcc" if plain else "em++")), *flags(), *([] if plain else bm.COMMON_CXXFLAGS),
                   *(["-x", "c++"] if source.suffix == ".c" and not plain else []),
                   *[f"-D{define}" for define in defines], *[f"-I{path}" for path in paths],
                   *target.get("cflags", []), *(["-O1"] if source.name in O1_FILES else []),
                   "-MMD", "-MF", str(dep), "-c", str(source), "-o", str(obj)]
        tasks.append((source, obj, dep, command))
    print(f"{name}: compiling {len(tasks)} of {len(files)}", flush=True)
    failed, reasons = 0, collections.Counter()
    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        for source, _, code, _, errors in pool.map(bm.compile_one, tasks):
            if code:
                failed += 1
                lines = dict.fromkeys(line.replace(f"{ROOT}/", "") for line in errors.splitlines() if "error" in line)
                reasons.update(list(lines))
                print(f"  failed: {source.relative_to(ROOT)}", flush=True)
    for line, count in reasons.most_common(40):
        print(f"  {count} x {line}", flush=True)
    if failed and not keep_going:
        sys.exit(f"{name}: {failed} files failed")
    return [obj for obj in objects if obj.exists()]


def run(command):
    done = subprocess.run([str(part) for part in command], capture_output=True, text=True)
    if "signature mismatch" in done.stderr:
        print(done.stderr[:6000])
    if done.returncode:
        sys.exit("\n".join([" ".join(map(str, command))[:300], done.stderr[-6000:]]))


def newer(output, inputs):
    return not output.exists() or any(path.stat().st_mtime > output.stat().st_mtime for path in inputs)


def bundle(name, target, objects):
    if target["type"] == "static":
        output = LIB / f"lib{name}.a"
        if newer(output, objects):
            output.unlink(missing_ok=True)
            run([TOOLS / "emar", "rcs", output, *objects])
        return
    output = MODULES / f"{name}.o"
    libraries = [LIB / f"lib{lib}.a" for lib in target["libs"] if bm.TARGETS.get(lib, {}).get("type") == "static"] \
        if "libs" in target else []
    if not newer(output, [*objects, *libraries, HERE / "localize.py"]):
        return
    merged = MODULES / f"{name}.merged.o"
    interfaces = [lib for lib in libraries if lib.name == "libinterfaces.a"]
    run([TOOLCHAIN / "bin/wasm-ld", "-r", "-o", merged, *objects,
         *(["--whole-archive", *interfaces, "--no-whole-archive"] if interfaces else []), *libraries])
    print(f"{name}: {localize.localize(merged, output, name)}", flush=True)
    merged.unlink()


def compile_platform(source, *defines):
    obj = OBJ / f"{source.parent.name}-{source.name}{''.join(defines)}.o"
    run([TOOLS / "em++", "-O2", *COMMON, *[f"-I{path}" for path in includes() if "compat_inc" not in path],
         *[f"-D{define}" for define in [*bm.BASE_DEFINES, *defines]],
         "-fvisibility=hidden", "-Wno-everything", "-c", source, "-o", obj])
    return obj


def link_tools(quick):
    folder = HERE / "maptools"
    objects = [compile_platform(folder / "main.cpp"), compile_platform(HERE / "platform/modules.cpp", "MAP_TOOLS"),
               compile_platform(HERE / "platform/mount.cpp"), compile_platform(HERE / "platform/paths.cpp")]
    output = OUT / "web/maptools.js"
    run([TOOLS / "em++", "-O1" if quick else "-O2", *COMMON, "-o", output,
         *[MODULES / f"{name}.o" for name in TOOL_MODULES], *objects, f"--pre-js={folder / 'worker.js'}",
         *[f"--js-library={HERE / path}" for path in ("maptools/processes.js", "platform/files.js")],
         "-Wl,--error-limit=0", *[f"-Wl,--wrap={name}" for name in WRAPPED if "SDL" not in name and "screen" not in name],
         "--profiling-funcs", "-sASSERTIONS=1", "-sWASMFS", "-sPROXY_TO_PTHREAD",
         "-sPTHREAD_POOL_SIZE=navigator.hardwareConcurrency+4", "-sSTACK_SIZE=4MB", "-sDEFAULT_PTHREAD_STACK_SIZE=1MB",
         "-sALLOW_MEMORY_GROWTH", "-sINITIAL_MEMORY=512MB", "-sMAXIMUM_MEMORY=4GB", "-sJSPI", "-sENVIRONMENT=worker",
         "-sEXPORTED_RUNTIME_METHODS=FS,stringToNewUTF8,addRunDependency,removeRunDependency", "-sFORCE_FILESYSTEM"])
    print(f"linked {output.with_suffix('.wasm')}: {output.with_suffix('.wasm').stat().st_size >> 20} MB")


def link(quick):
    order = ["tier0", "vstdlib", "steam_api", "togl"]
    modules = [name for name, target in bm.TARGETS.items() if target["type"] == "dylib" and not target.get("not_in_all")]
    platform = [compile_platform(source) for source in sorted((HERE / "platform").glob("*.cpp"))]
    output = OUT / "web/portal2.js"
    run([TOOLS / "em++", "-O1" if quick else "-O2", *COMMON, "-o", output,
         *[MODULES / f"{name}.o" for name in [*order, *[name for name in modules if name not in order]]], *platform,
         *[LIBRARIES / f"lib/lib{name}.a" for name in ("avformat", "avcodec", "swresample", "avutil")],
         "-Wl,--error-limit=0", *[f"-Wl,--wrap={name}" for name in [*WRAPPED, *SOCKETS]],
         *[f"--js-library={path}" for path in [HERE / "maptools/processes.js", *sorted((HERE / "platform").glob("*.js"))]],
         "--profiling-funcs", "-sASSERTIONS=1",
         "-sWASMFS", "-sPROXY_TO_PTHREAD",
         "-sPTHREAD_POOL_SIZE=12", "-sSTACK_SIZE=4MB", "-sDEFAULT_PTHREAD_STACK_SIZE=1MB", "-sALLOW_MEMORY_GROWTH",
         "-sINITIAL_MEMORY=512MB", "-sMAXIMUM_MEMORY=4GB", "-sMIN_WEBGL_VERSION=2", "-sMAX_WEBGL_VERSION=2", "-sJSPI",
         "-sEXIT_RUNTIME", "-sEXPORTED_RUNTIME_METHODS=ccall,FS,stringToNewUTF8,addRunDependency,removeRunDependency",
         "-sENVIRONMENT=web,worker", "-sFORCE_FILESYSTEM", "-sOFFSCREENCANVAS_SUPPORT"])
    print(f"linked {output.with_suffix('.wasm')}: {output.with_suffix('.wasm').stat().st_size >> 20} MB")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("targets", nargs="*")
    parser.add_argument("-j", "--jobs", type=int, default=os.cpu_count())
    parser.add_argument("-k", "--keep-going", action="store_true")
    parser.add_argument("--link-only", action="store_true")
    parser.add_argument("--quick", action="store_true", help="link without optimizing the whole program")
    parser.add_argument("--polished", action="store_true",
                        help="define PORTAL2_POLISHED, as in build_macos.py. Delete build_browser/obj after switching")
    options = parser.parse_args(arguments)
    if options.polished:
        bm.BASE_DEFINES.append("PORTAL2_POLISHED")
    for folder in (OBJ, LIB, MODULES, OUT / "web"):
        folder.mkdir(parents=True, exist_ok=True)
    libraries.build("browser", LIBRARIES, options.jobs)
    everything = [name for name, target in bm.TARGETS.items()
                  if name in TOOL_MODULES or name in TOOL_LIBS or not target.get("not_in_all") and target["type"] != "exe"]
    everything.sort(key=lambda name: bm.TARGETS[name]["type"] != "static")
    for name in [] if options.link_only else options.targets or everything:
        target = bm.TARGETS[name]
        objects = compile_target(name, target, options.jobs, options.keep_going)
        bundle(name, target, objects)
    if options.link_only or not options.targets:
        link(options.quick)
        link_tools(options.quick)


if __name__ == "__main__":
    main()

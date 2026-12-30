#!/usr/bin/env python3
"""
Parallel build system for Portal 2 Source Engine (macOS ARM64 and Linux ARM64, x86_64 and 32-bit ARM).

Parses Valve .vpc project files and compiles static libs, shared modules, and
executables with incremental dependency tracking. The host platform is
auto-detected (Darwin -> macos, Linux -> linux) or picked with --platform;
macOS output stays in build_macos/, Linux ARM64 in build_linux/, Linux x86_64
in build_linux_x86_64/, and 32-bit ARM Linux in build_linux_armhf/.
"""

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import build_provenance
import prebuilt

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "compat/puzzlemaker"))
import libraries
import package
import translate


def detect_platform():
    """Host platform: --platform wins, else the OS this driver runs on."""
    import platform as _platform
    for arg in sys.argv[1:]:
        if arg.startswith("--platform="):
            return arg.split("=", 1)[1]
        if arg == "--platform":
            i = sys.argv.index(arg)
            if i + 1 < len(sys.argv):
                return sys.argv[i + 1]
    system = _platform.system()
    if system == "Darwin":
        return "macos"
    if system == "Linux":
        return "linux"
    return "macos"


def _host_machine():
    import platform as _platform
    return _platform.machine()


def _norm_arch(value):
    value = (value or "").strip().lower()
    if value in ("arm64", "aarch64"):
        return "arm64"
    if value in ("x86_64", "amd64"):
        return "x86_64"
    if value in ("armhf", "armv7l", "armv7"):
        return "armhf"
    return value


def detect_arch(argv=None):
    """Target arch: --arch wins, else the build host's machine."""
    args = list(sys.argv[1:] if argv is None else argv)
    value = None
    for i, arg in enumerate(args):
        if arg.startswith("--arch="):
            value = arg.split("=", 1)[1]
        if arg == "--arch" and i + 1 < len(args):
            value = args[i + 1]
    return _norm_arch(value if value is not None else _host_machine())


PLATFORM = detect_platform()
ARCH = detect_arch()
HOST_ARCH = _norm_arch(_host_machine())
IS_LINUX = PLATFORM == "linux"
IS_MACOS = not IS_LINUX
IS_64BIT = ARCH != "armhf"
if IS_LINUX and ARCH != "arm64":
    BUILD_DIR = ROOT / f"build_linux_{ARCH}"
else:
    BUILD_DIR = ROOT / ("build_linux" if IS_LINUX else "build_macos")
OBJ_DIR = BUILD_DIR / "obj"
LIB_DIR = BUILD_DIR / "lib"
# what tools/libraries.py compiles
LIBRARIES_DIR = BUILD_DIR / "libraries"
GAME_DIR = BUILD_DIR / "game"
BIN_DIR = GAME_DIR / "bin"
PORTAL2_BIN_DIR = GAME_DIR / "portal2" / "bin"
build_provenance.bind_build_dir(BUILD_DIR)
DLL_EXT = ".so" if IS_LINUX else ".dylib"
EXE_NAME = "portal2_linux" if IS_LINUX else "portal2_osx"

if IS_MACOS:
    # the oldest macOS the app runs on. clang, configure and cmake all read this
    os.environ["MACOSX_DEPLOYMENT_TARGET"] = "12.0"
    SDK_PATH = "/Applications/Xcode.app/Contents/Developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk"
    if not os.path.isdir(SDK_PATH):
        if os.path.isdir("/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk"):
            os.environ["DEVELOPER_DIR"] = "/Library/Developer/CommandLineTools"
            SDK_PATH = "/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk"
        else:
            SDK_PATH = subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
else:
    SDK_PATH = ""

CC = os.environ.get("CC", "/usr/bin/clang")
CXX = os.environ.get("CXX", "/usr/bin/clang++")
AR = os.environ.get("AR", "/usr/bin/ar")
RANLIB = os.environ.get("RANLIB", "/usr/bin/ranlib")
# optional, see "Compiler cache" in docs/build.md
CCACHE = [path] if (path := shutil.which("ccache")) else []

# Default VPC condition variables for the target platform. The leak's VPCs
# already carry [$LINUX]/[$LINUXALL]/[$POSIX] branches (source_posix_base.vpc
# defines _LINUX/LINUX for them); the macOS ARM64 port flips them off.
VPC_CONDS = {
    "OSX64": not IS_LINUX,
    "OSXALL": not IS_LINUX,
    "OSX": not IS_LINUX,
    "POSIX": True,
    "GL": True,
    "PORTAL2": True,
    "USE_SDL": True,
    "SDL": True,
    "NO_STEAM": False,
    "NO_CEG": True,
    "OSX32": False,
    "LINUX": IS_LINUX,
    "LINUX32": IS_LINUX and not IS_64BIT,
    "LINUX64": IS_LINUX and IS_64BIT,
    "LINUXALL": IS_LINUX,
    "WIN32": False,
    "WIN64": False,
    "WINDOWS": False,
    "X360": False,
    "PS3": False,
    "DEDICATED": False,
    "CYGWIN": False,
    "QT": False,
    "SOB": False,
    "INFESTED": False,
    "SWARM": False,
    "DOTA": False,
    "CSTRIKE": False,
    "CSTRIKE15": False,
    "TF": False,
    "HL2": False,
    "EPISODIC": False,
    "L4D": False,
    "TERROR": False,
    "NOFPO": False,
    "IS_LIB_PROJECT": False,
    "STATIC_TIER0": False,
    "BINK_VIDEO": True,
    "QUICKTIME_VIDEO": False,
    "AVI_VIDEO": False,
    "THEORA_VIDEO": False,
    "WEBM_VIDEO": False,
    "NO_X360": True,
    "GAMECONSOLE": False,
    "STAGING_ONLY": False,
    "CERT": False,
    "RETAIL": False,
    "DEBUG": False,
    "RELEASE": True,
}

BASE_DEFINES = (
    [
        "GNUC",
        "POSIX",
        "_POSIX",
        "COMPILER_GCC",
        "BINK_VIDEO",
        "PLATFORM_POSIX",
        "USE_SDL",
        "DX_TO_GL_ABSTRACTION",
        "GL_GLEXT_PROTOTYPES",
        "NDEBUG",
        f"_DLL_EXT={DLL_EXT}",
        "NO_CEG",
        "PORTAL2",
        "USE_POSIX_MMAP",
    ]
    + (["PLATFORM_64BITS", "X64BITS"] if IS_64BIT else [])
    + (
        ["_LINUX", "LINUX"]
        if IS_LINUX
        else ["_OSX", "OSX", "PLATFORM_OSX", "_DARWIN_UNLIMITED_SELECT", "FD_SETSIZE=10240"]
    )
)

BASE_INCLUDES = [
    str(ROOT / "build_linux/compat_inc" if IS_LINUX else BUILD_DIR / "compat_inc"),
    str(ROOT / "common"),
    str(ROOT / "public"),
    str(ROOT / "public" / "tier0"),
    str(ROOT / "public" / "tier1"),
    str(LIBRARIES_DIR / "include"),
]
if ARCH.startswith("arm"):
    BASE_INCLUDES.insert(0, str(ROOT / "compat" / "arm"))
if IS_MACOS:
    BASE_INCLUDES += [
        str(LIBRARIES_DIR / "include" / "SDL2"),
        str(LIBRARIES_DIR / "include" / "freetype2"),
    ]
else:
    # Debian/Ubuntu *-dev packages: multiarch include dirs only, /usr/include
    # is the compiler default once the dev packages are installed.
    BASE_INCLUDES += [
        str(LIBRARIES_DIR / "include" / "SDL2"),
        "/usr/include/freetype2",
    ]

# x86_64 uses the leak's linux64 baseline from devtools/makefile_base_posix.mak
LINUX_ARCH_FLAGS = {
    "arm64": [],
    "x86_64": ["-march=nocona", "-mtune=core2"],
    # -marm: vscript bindings use bit 0 of a code address, which Thumb sets
    # -fmax-type-align=1: valve's code reads misaligned ints and floats, and ldrd and vldr fault on those
    "armhf": ["-march=armv7-a", "-mfpu=neon", "-marm", "-fmax-type-align=1", "-Wno-sync-alignment",
              # debian builds its 32-bit arm libraries with these, and only its gcc sets them by itself
              "-D_FILE_OFFSET_BITS=64", "-D_TIME_BITS=64"],
}
LINUX_TRIPLETS = {
    "arm64": "aarch64-linux-gnu",
    "x86_64": "x86_64-linux-gnu",
    "armhf": "arm-linux-gnueabihf",
}
LINUX_TRIPLET = LINUX_TRIPLETS.get(ARCH) if IS_LINUX else None
if LINUX_TRIPLET is not None:
    # ftconfig.h is arch-specific and lives under the triplet lib dir.
    BASE_INCLUDES += [
        f"/usr/lib/{LINUX_TRIPLET}/freetype2",
        f"/usr/include/{LINUX_TRIPLET}",
    ]

COMMON_CFLAGS = (
    [f"--target={LINUX_TRIPLET}", *LINUX_ARCH_FLAGS.get(ARCH, [])]
    if IS_LINUX
    else ["-arch", "arm64", "-isysroot", SDK_PATH]
) + [
    "-O1",
    # Retail MSVC/SSE has no FMA; arm64 clang otherwise contracts a*b+c and
    # perturbs portal clipping/IVP predicates at the bit level.
    "-ffp-contract=off",
    "-g",
    "-fPIC",
    "-fvisibility=hidden",
    "-fno-strict-aliasing",
    # valve calls methods on null pointers and tests this, which clang otherwise assumes is never null
    "-fno-delete-null-pointer-checks",
    # char is signed in msvc and unsigned by default on linux arm
    "-fsigned-char",
    # glibc's inline atoi and atof would bypass compat/msvcrt.cpp
    *(["-D__NO_INLINE__"] if IS_LINUX else []),
    # keeps the builder's folders out of the binaries. on a mac the linker and Fontconfig add them too, see _hide_builder
    *([f"-ffile-prefix-map={ROOT}=."] if IS_LINUX else []),
    "-Wno-deprecated-declarations",
    "-Wno-writable-strings",
    "-Wno-switch",
    "-Wno-unused-value",
    "-Wno-tautological-compare",
    "-Wno-format-security",
    "-Wno-format",
    "-Wno-strncat-size",
    "-Werror=nonportable-include-path",
    "-Wno-bitfield-constant-conversion",
    "-Werror=return-type",
    "-Wno-return-type-c-linkage",
    "-Wno-parentheses",
    "-Wno-logical-op-parentheses",
    "-Wno-bitwise-op-parentheses",
    "-Wno-dangling-else",
    "-Wno-macro-redefined",
    "-Wno-unknown-pragmas",
    "-Wno-pragma-pack",
    "-Wno-ignored-attributes",
    "-Wno-null-dereference",
    "-Wno-char-subscripts",
    "-Wno-sign-compare",
    "-Wno-missing-braces",
    "-Wno-reorder",
    "-Wno-unused-variable",
    "-Wno-unused-function",
    "-Wno-unused-private-field",
    "-Wno-undefined-bool-conversion",
    "-Wno-null-conversion",
    "-Wno-pointer-bool-conversion",
    "-Wno-tautological-undefined-compare",
    "-Wno-constant-logical-operand",
    "-Werror=int-to-void-pointer-cast",
    "-Werror=int-to-pointer-cast",
    "-Wshorten-64-to-32",
]

COMMON_CXXFLAGS = [
    "-std=gnu++11",
    "-Wno-expansion-to-defined",
    "-Wno-nontrivial-memcall",
    "-Wno-c++11-narrowing",
    "-Wno-register",
    "-Wno-invalid-offsetof",
    "-Wno-non-pod-varargs",
    "-Wno-overloaded-virtual",
    "-Wno-delete-non-virtual-dtor",
    "-Wno-inconsistent-missing-override",
    "-Wno-vexing-parse",
    "-Wno-enum-compare",
    "-Wno-dynamic-class-memaccess",
    "-Wno-reinterpret-base-class",
    "-Wno-invalid-source-encoding",
    "-Werror=unsequenced",
    "-Wno-varargs",
    "-Wno-for-loop-analysis",
    "-Wno-shift-negative-value",
    "-Wno-absolute-value",
]


PATHWRAP_FLAGS = (
    [
        "-Wl,--wrap=fopen",
        "-Wl,--wrap=freopen",
        "-Wl,--wrap=open",
        "-Wl,--wrap=creat",
        "-Wl,--wrap=access",
        "-Wl,--wrap=__xstat",
        "-Wl,--wrap=stat",
        "-Wl,--wrap=lstat",
        "-Wl,--wrap=fopen64",
        "-Wl,--wrap=open64",
        "-Wl,--wrap=opendir",
        "-Wl,--wrap=__lxstat",
        "-Wl,--wrap=chmod",
        "-Wl,--wrap=chown",
        "-Wl,--wrap=lchown",
        "-Wl,--wrap=symlink",
        "-Wl,--wrap=link",
        "-Wl,--wrap=__lxstat64",
        "-Wl,--wrap=mknod",
        "-Wl,--wrap=utimes",
        "-Wl,--wrap=unlink",
        "-Wl,--wrap=rename",
        "-Wl,--wrap=utime",
        "-Wl,--wrap=__xstat64",
        "-Wl,--wrap=mount",
        "-Wl,--wrap=mkfifo",
        "-Wl,--wrap=mkdir",
        "-Wl,--wrap=rmdir",
        "-Wl,--wrap=scandir",
        "-Wl,--wrap=realpath",
    ]
    if IS_LINUX
    else []
) + (
    ["-Wl,--wrap=freopen64", "-Wl,--wrap=__stat64_time64", "-Wl,--wrap=scandir64"]
    if IS_LINUX and not IS_64BIT
    else []
)


def eval_vpc_cond(expr: str, conds: dict) -> bool:
    if not expr or not expr.strip():
        return True
    s = expr.strip()
    if s.startswith("[") and s.endswith("]"):
        s = s[1:-1].strip()
    if not s:
        return True

    def repl(m):
        name = m.group(1)
        return "True" if conds.get(name, False) else "False"

    s = re.sub(r"\$([A-Za-z0-9_]+)", repl, s)
    s = s.replace("&&", " and ").replace("||", " or ").replace("!", " not ")
    try:
        return bool(eval(s, {"__builtins__": {}}, {}))
    except Exception:
        return False


def strip_comments(text: str) -> str:
    # Remove /* ... */ and // ... comments while preserving strings
    out = []
    i = 0
    n = len(text)
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
        else:
            if c == '"':
                in_str = True
                out.append(c)
                i += 1
            elif c == "/" and i + 1 < n and text[i + 1] == "/":
                while i < n and text[i] != "\n":
                    i += 1
            elif c == "/" and i + 1 < n and text[i + 1] == "*":
                i += 2
                while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                    i += 1
                i += 2
            else:
                out.append(c)
                i += 1
    return "".join(out)


def parse_vpc(vpc_path: Path, extra_conds=None):
    """Parse a .vpc file and return dict of files, defines, includes, libs, frameworks."""
    conds = dict(VPC_CONDS)
    if extra_conds:
        conds.update(extra_conds)

    macros = {
        "SRCDIR": str(ROOT),
        "OUTBINDIR": str(BIN_DIR),
        "LIBPUBLIC": str(LIB_DIR),
        "LIBCOMMON": str(LIB_DIR),
        "_DLL_EXT": DLL_EXT,
        "_IMPLIB_EXT": DLL_EXT,
        "_IMPLIB_PREFIX": "lib",
        "_STATICLIB_EXT": ".a",
        "_STATICLIB_PREFIX": "lib",
    }

    files = []
    excluded = set()
    defines = []
    includes = []
    libs = []
    sys_libs = []
    frameworks = []

    def expand_macros(val: str) -> str:
        for _ in range(5):
            def repl(m):
                k = m.group(1)
                return macros.get(k, m.group(0))
            new_val = re.sub(r"\$([A-Za-z0-9_]+)", repl, val)
            if new_val == val:
                break
            val = new_val
        return val

    def resolve_path(p: str, cur_dir: Path) -> Path:
        p = expand_macros(p).replace("\\", "/")
        # Some VPCs write "$ESRCDIR\$SRCDIR\..."; with an absolute $SRCDIR
        # that becomes "./Users/...", which would otherwise resolve under cur_dir.
        root = str(ROOT)
        idx = p.find(root)
        if not os.path.isabs(p) and idx > 0 and p[idx - 1] in "./":
            p = p[idx:]
        if os.path.isabs(p):
            return Path(os.path.normpath(p))
        return Path(os.path.normpath(str(cur_dir / p)))

    visited = set()

    def process_file(fpath: Path):
        fpath = fpath.resolve()
        if fpath in visited or not fpath.exists():
            return
        visited.add(fpath)
        cur_dir = fpath.parent
        raw = strip_comments(fpath.read_text(encoding="utf-8", errors="ignore"))
        # Join backslash-continued lines
        raw = re.sub(r"\\\s*\r?\n", " ", raw)

        lines = raw.splitlines()
        # Stack of (active_bool, block_type, file_ref)
        active_stack = [(True, "root", None)]
        pending_cond = None
        pending_type = None
        pending_file = None

        for line in lines:
            s = line.strip()
            if not s:
                continue

            # Extract trailing condition [...] if present
            cond_expr = None
            m_cond = re.search(r"(\[[^\]]+\])\s*$", s)
            if m_cond:
                cond_expr = m_cond.group(1)
                s_no_cond = s[:m_cond.start()].strip()
            else:
                s_no_cond = s

            if s_no_cond == "{":
                parent_active = active_stack[-1][0]
                this_active = parent_active and (pending_cond if pending_cond is not None else True)
                active_stack.append((this_active, pending_type or "block", pending_file))
                pending_cond = None
                pending_type = None
                pending_file = None
                continue
            elif s_no_cond == "}":
                if len(active_stack) > 1:
                    active_stack.pop()
                pending_cond = None
                pending_type = None
                pending_file = None
                continue

            cur_active = active_stack[-1][0]
            cond_ok = eval_vpc_cond(cond_expr, conds) if cond_expr else True

            # Block headers
            if re.match(r"^\$(Configuration|Project|Folder|Compiler|Linker|General|PreBuildEvent|PreLinkEvent|PostBuildEvent|SNCCompiler|Librarian)\b", s_no_cond, re.I):
                m_cfg = re.match(r'^\$Configuration\s+"([^"]+)"', s_no_cond, re.I)
                if m_cfg:
                    cfg_name = m_cfg.group(1).lower()
                    if cfg_name == "debug":
                        cond_ok = False
                pending_cond = cond_ok
                pending_type = "cfg"
                pending_file = None
                continue

            if not (cur_active and cond_ok):
                pending_cond = False
                pending_type = None
                pending_file = None
                continue

            # $ExcludedFromBuild "Yes"
            m = re.match(r'^\$ExcludedFromBuild\s+"([^"]+)"', s_no_cond, re.I)
            if m and m.group(1).lower() == "yes":
                for _, _, fref in reversed(active_stack):
                    if fref is not None:
                        for fp in (fref if isinstance(fref, list) else [fref]):
                            excluded.add(fp)
                        break
                continue

            # $Macro
            m = re.match(r'^\$Macro\s+([A-Za-z0-9_]+)\s+"([^"]*)"', s_no_cond, re.I)
            if m:
                k, v = m.group(1), m.group(2)
                if k == "SRCDIR":
                    macros[k] = str((cur_dir / v.replace("\\", "/")).resolve())
                else:
                    macros[k] = expand_macros(v)
                continue

            # $Include
            m = re.match(r'^\$Include\s+"([^"]+)"', s_no_cond, re.I)
            if m:
                inc_path = resolve_path(m.group(1), cur_dir)
                # Skip base vpc boilerplate that just sets up MSVC/GCC defaults
                if inc_path.parent.name == "vpc_scripts" and inc_path.name.startswith("source_"):
                    continue
                process_file(inc_path)
                continue

            # -$File (exclude)
            if re.match(r'^-\$File\b', s_no_cond, re.I):
                for q in re.findall(r'"([^"]+)"', s_no_cond):
                    p = resolve_path(q, cur_dir)
                    excluded.add(p)
                continue

            # $File (supports multiple quoted paths on one logical line)
            if re.match(r'^\$File\b', s_no_cond, re.I):
                fpaths = []
                for q in re.findall(r'"([^"]+)"', s_no_cond):
                    p = resolve_path(q, cur_dir)
                    fpaths.append(p)
                    ext = p.suffix.lower()
                    if ext in (".cpp", ".c", ".cc", ".cxx", ".mm", ".m"):
                        files.append(p)
                pending_cond = True
                pending_type = "file"
                pending_file = fpaths
                continue

            # $PreprocessorDefinitions
            m = re.match(r'^\$PreprocessorDefinitions\s+"([^"]+)"', s_no_cond, re.I)
            if m:
                val = expand_macros(m.group(1))
                for tok in val.split(";"):
                    tok = tok.strip()
                    if tok and tok != "$BASE" and not tok.startswith("$"):
                        defines.append(tok)
                continue

            # $AdditionalIncludeDirectories
            m = re.match(r'^\$AdditionalIncludeDirectories\s+"([^"]+)"', s_no_cond, re.I)
            if m:
                val = expand_macros(m.group(1))
                for tok in val.split(";"):
                    tok = tok.strip().strip('"')
                    if tok and tok != "$BASE" and not tok.startswith("$"):
                        includes.append(str(resolve_path(tok, cur_dir)))
                continue

            # $Lib / $ImpLib
            m = re.match(r'^\$(Lib|ImpLib)\s+"?([^"\s]+)"?', s_no_cond, re.I)
            if m:
                lib_name = expand_macros(m.group(2)).replace("\\", "/")
                lib_name = os.path.basename(lib_name)
                if lib_name.startswith("lib"):
                    lib_name = lib_name[3:]
                for suf in (".lib", ".a", ".dylib", ".so"):
                    if lib_name.endswith(suf):
                        lib_name = lib_name[:-len(suf)]
                libs.append(lib_name)
                continue

            # $SystemLibraries
            m = re.match(r'^\$SystemLibraries\s+"([^"]+)"', s_no_cond, re.I)
            if m:
                for tok in re.split(r"[;\s]+", m.group(1)):
                    tok = tok.strip()
                    if tok:
                        sys_libs.append(tok)
                continue

            # $SystemFrameworks
            m = re.match(r'^\$SystemFrameworks\s+"([^"]+)"', s_no_cond, re.I)
            if m:
                for tok in re.split(r"[;\s]+", m.group(1)):
                    tok = tok.strip()
                    if tok:
                        frameworks.append(tok)
                continue

    process_file(vpc_path)

    # Deduplicate preserving order and removing excluded
    final_files = []
    seen_f = set()
    for f in files:
        rf = f.resolve() if f.exists() else f
        if f in excluded or rf in excluded:
            continue
        if rf not in seen_f:
            seen_f.add(rf)
            final_files.append(f)

    return {
        "files": final_files,
        "defines": list(dict.fromkeys(defines)),
        "includes": list(dict.fromkeys(includes)),
        "libs": list(dict.fromkeys(libs)),
        "sys_libs": list(dict.fromkeys(sys_libs)),
        "frameworks": list(dict.fromkeys(frameworks)),
    }


def parse_wscript(wscript_path: Path):
    """Parse the `source`/`includes` lists of a Waf wscript (used by ivp/)."""
    text = strip_comments(wscript_path.read_text(encoding="utf-8", errors="ignore"))

    def list_block(name):
        m = re.search(r"^\s*%s\s*=\s*\[" % name, text, re.M)
        if not m:
            return []
        start = m.end()
        depth = 1
        i = start
        while i < len(text) and depth:
            if text[i] == "[":
                depth += 1
            elif text[i] == "]":
                depth -= 1
            i += 1
        return re.findall(r"['\"]([^'\"]+)['\"]", text[start:i - 1])

    base = wscript_path.parent
    return {
        "files": [(base / s).resolve() for s in list_block("source")],
        "includes": [(base / s).resolve() for s in list_block("includes")],
    }


def needs_rebuild(src: Path, obj: Path, dep: Path) -> bool:
    if not obj.exists():
        return True
    obj_mtime = obj.stat().st_mtime
    if src.stat().st_mtime > obj_mtime:
        return True
    if not dep.exists():
        return True
    try:
        text = dep.read_text(encoding="utf-8", errors="ignore")
        text = text.replace("\\\n", " ")
        parts = text.split(":", 1)
        if len(parts) != 2:
            return True
        deps = shlex.split(parts[1])
        if not deps:
            return True
        for tok in deps:
            p = Path(tok)
            if not p.exists() or p.stat().st_mtime > obj_mtime:
                return True
    except Exception:
        return True
    return False


# clang cannot limit -Wshorten-64-to-32 to pointer-sized types, and most of its other hits are harmless
CUT_POINTER_RE = re.compile(
    r"^.*loses integer precision: '(?:const )?(?:vgui::)?(?:u?intp|u?intptr_t|VPANEL)'.*$", re.M
)


def compile_one(args):
    src, obj, dep, cmd = args
    obj.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(CCACHE + cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    cut = [] if "thirdparty" in src.parts else CUT_POINTER_RE.findall(proc.stderr)
    if proc.returncode == 0 and cut:
        obj.unlink()
        return src, obj, 1, proc.stdout, "\n".join(l.replace("warning:", "error:") for l in cut)
    return src, obj, proc.returncode, proc.stdout, proc.stderr


def prebuilt_target():
    return f"linux-{ARCH}" if IS_LINUX else "mac"


def link_inputs(report: Path) -> list:
    """The files the linker says it opened."""
    if IS_LINUX:
        # a make rule, one input per line, then an empty rule for each input
        rule = report.read_text().split("\n\n")[0]
        return [line.removesuffix("\\").strip() for line in rule.split("\n")[1:]]
    # apple's format: a byte for the kind of record, then a string. 0x10 is an input
    return [record[1:].decode() for record in report.read_bytes().split(b"\0") if record[:1] == b"\x10"]


def library_name(path: str) -> str:
    """Name a file from outside the tree as prebuilt-allowed.txt does."""
    path = os.path.normpath(os.path.abspath(path))
    base = os.path.basename(path)
    origins = [(LIBRARIES_DIR / "lib", "libraries", "name"), (ROOT, "repo", "path")]
    if IS_LINUX:
        system = [(folder, "system", "name") for folder in
                  ("/usr/lib", "/lib", "/lib64", *(f"/usr/{t}/lib" for t in LINUX_TRIPLETS.values()))]
        return prebuilt.name(path, [*origins, *system])
    if re.search(r"/SDKs/MacOSX[^/]*\.sdk/", path):
        return f"sdk:{base}"
    if re.search(r"^/(Applications/Xcode[^/]*\.app|Library/Developer/CommandLineTools)/.*/usr/lib/clang/", path):
        return f"xcode:{base}"
    return prebuilt.name(path, origins)


def build_outputs() -> set:
    return {os.path.normpath(str(cfg["output"])) for cfg in TARGETS.values()}


def check_link(name: str, report: Path, objs: list) -> bool:
    built = build_outputs() | {os.path.normpath(str(o)) for o in objs}
    used = [library_name(p) for p in link_inputs(report) if os.path.normpath(os.path.abspath(p)) not in built]
    return prebuilt.complain(prebuilt_target(), name, used)


def check_game_folder() -> bool:
    """Fail if a binary that no target builds is where the game would load it."""
    built = build_outputs()
    found = [p for folder in (GAME_DIR, BIN_DIR, PORTAL2_BIN_DIR) if folder.is_dir() for p in folder.iterdir()]
    names = [prebuilt.name(p, [(GAME_DIR, "game", "path")]) for p in found
             if p.is_file() and os.path.normpath(str(p)) not in built and prebuilt.is_binary(p)]
    return prebuilt.complain(prebuilt_target(), "the game folder", names)


def build_target(name: str, cfg: dict, jobs: int, force: bool = False):
    print(f"\n=== Building target: {name} ({cfg['type']}) ===")
    vpc_data = {"files": [], "defines": [], "includes": [], "libs": [], "sys_libs": [], "frameworks": []}
    if cfg.get("vpc"):
        extra_conds = dict(cfg.get("vpc_conds", {}))
        if cfg["type"] == "static":
            extra_conds["IS_LIB_PROJECT"] = True
        vpc_data = parse_vpc(ROOT / cfg["vpc"], extra_conds)
    if cfg.get("wscript"):
        ws = parse_wscript(ROOT / cfg["wscript"])
        vpc_data["files"] = ws["files"]
        vpc_data["includes"] += [str(p) for p in ws["includes"]]

    files = list(vpc_data["files"])
    for f in [*cfg.get("extra_files", []), *(cfg["make_files"]() if "make_files" in cfg else [])]:
        p = (ROOT / f).resolve()
        if p not in files:
            files.append(p)

    excl = set((ROOT / f).resolve() for f in cfg.get("exclude_files", []))
    excl_names = set(cfg.get("exclude_basenames", []))
    excluded = sorted(
        {str(f.relative_to(ROOT)) for f in excl if f.is_relative_to(ROOT)}
        | {f"basename:{name}" for name in excl_names}
    )
    files = [
        f for f in files
        if f.resolve() not in excl and f.name not in excl_names
    ]

    # Add memoverride.cpp for non-tier0 dylib/exe targets unless opted out
    if cfg["type"] in ("dylib", "exe") and not cfg.get("no_memoverride", False):
        mo = (ROOT / "public" / "tier0" / "memoverride.cpp").resolve()
        if mo not in [f.resolve() for f in files]:
            files.append(mo)

    missing = [f for f in files if not f.exists()]
    if missing:
        print(f"  [WARN] Missing {len(missing)} source files:")
        for m in missing[:10]:
            print(f"    - {m}")
        files = [f for f in files if f.exists()]

    defines = list(BASE_DEFINES) + [f"MEMOVERRIDE_MODULE={name}"] + vpc_data["defines"] + cfg.get("defines", [])
    includes = list(BASE_INCLUDES) + vpc_data["includes"] + [str(ROOT / i) for i in cfg.get("includes", [])] + [str(BUILD_DIR / "generated")]
    if cfg.get("vpc"):
        includes.insert(0, str((ROOT / cfg["vpc"]).parent))

    target_obj_dir = OBJ_DIR / name
    # Generated Squirrel script headers (VPC custom build steps in the leak).
    # The leak never committed these; generate them from the .nut sources so
    # the tracked tree carries no generated files.
    for nut_rel, sym in cfg.get("generate_nut", []):
        gen_header = BUILD_DIR / "generated" / (Path(nut_rel).stem + "_nut.h")
        gen_header.parent.mkdir(parents=True, exist_ok=True)
        nut_src = ROOT / nut_rel
        if force or not gen_header.exists() or gen_header.stat().st_mtime < nut_src.stat().st_mtime:
            gen_cmd = ["perl", str(ROOT / "devtools/bin/texttoarray.pl"), str(nut_src), sym]
            print(f"  [GEN] {gen_header.relative_to(ROOT)} from {nut_rel}")
            with open(gen_header, "w") as fh:
                subprocess.check_call(gen_cmd, stdout=fh, cwd=ROOT)
    tasks = []
    objs = []

    for src in files:
        try:
            rel = src.resolve().relative_to(ROOT)
        except ValueError:
            rel = Path(src.name)
        obj = target_obj_dir / (str(rel) + ".o")
        dep = target_obj_dir / (str(rel) + ".d")
        objs.append(obj)

        if not force and not needs_rebuild(src, obj, dep):
            continue

        ext = src.suffix.lower()
        is_c = (ext in (".c", ".m")) and not (ext == ".c" and cfg.get("compile_c_as_cpp", False))
        is_objcpp = ext == ".mm" and not IS_LINUX
        is_objc = ext == ".m" and not IS_LINUX
        compiler = CC if is_c else CXX

        cmd = [compiler] + COMMON_CFLAGS
        if not is_c:
            cmd += COMMON_CXXFLAGS
        if ext == ".c" and cfg.get("compile_c_as_cpp", False):
            cmd += ["-x", "c++"]
        if is_objcpp:
            cmd += ["-x", "objective-c++"]
        elif is_objc:
            cmd += ["-x", "objective-c"]

        for d in defines:
            cmd.append(f"-D{d}")
        for inc in includes:
            cmd.append(f"-I{inc}")
        cmd += cfg.get("cflags", [])
        cmd += cfg.get("extra_cflags", [])
        cmd += ["-MMD", "-MF", str(dep), "-c", str(src), "-o", str(obj)]
        tasks.append((src, obj, dep, cmd))

    if tasks:
        print(f"  Compiling {len(tasks)}/{len(files)} files with {jobs} jobs...")
        errors = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as ex:
            for src, obj, rc, out, err in ex.map(compile_one, tasks):
                if rc != 0:
                    errors.append((src, out, err))
                    if len(errors) <= 5:
                        print(f"\n  [FAIL] {src}")
                        if err:
                            print("\n".join(err.splitlines()[:40]))
        if errors:
            print(f"\n  [ERROR] {len(errors)} file(s) failed to compile in target '{name}':")
            for src, out, err in errors[5:]:
                first_err = next((l for l in err.splitlines() if "error:" in l), err.splitlines()[0] if err else "")
                print(f"    - {src.relative_to(ROOT)}: {first_err}")
            return False
    else:
        print(f"  All {len(files)} object files up to date.")

    # Link / archive
    out_path = Path(cfg["output"])
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Relink when an input changed even though no source needed recompiling: an archive that was
    # just rebuilt, or an object rebuilt with different flags (e.g. a static tier0 alongside the
    # dylib). Without this, a dependent binary silently keeps linking the old inputs.
    if not tasks and out_path.exists():
        out_mtime = out_path.stat().st_mtime
        linked = [LIB_DIR / f"lib{lib}.a" for lib in cfg.get("libs", []) if lib in TARGETS]
        # Interface globals are force-loaded into the image, not pulled on demand.
        linked += [LIB_DIR / "libinterfaces.a"]
        inputs = [p for p in linked + objs if p.exists() and p.stat().st_mtime > out_mtime]
        if inputs:
            print(f"  Relinking: {len(inputs)} newer input(s) than {out_path.name}")

    if cfg["type"] == "static":
        if out_path.exists():
            out_path.unlink()
        cmd = [AR, "rcs", str(out_path)] + [str(o) for o in objs]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if proc.returncode != 0:
            print(proc.stderr)
            return False
        build_provenance.record(name, out_path, files, missing, tasks, cmd, excluded, cfg.get("provider"))
        print(f"  [OK] Static lib -> {out_path}")
        return True

    if IS_LINUX:
        link_cmd = [
            CXX,
            "-L" + str(LIB_DIR),
            "-L" + str(BIN_DIR),
            f"-L{LIBRARIES_DIR}/lib",
        ]
        link_cmd += [
            f"--target={LINUX_TRIPLET}",
            *LINUX_ARCH_FLAGS[ARCH],
            f"-L/usr/lib/{LINUX_TRIPLET}",
            f"-Wl,-rpath,{LIBRARIES_DIR}/lib",
        ]
        if cfg["type"] == "dylib":
            link_cmd += [
                "-shared",
                "-Wl,-rpath,$ORIGIN",
                "-Wl,-rpath,$ORIGIN/../../bin",
                "-Wl,-rpath,$ORIGIN/../bin",
                "-Wl,-soname," + out_path.name,
            ]
        else:
            link_cmd += [
                "-pie",
                "-Wl,-rpath,$ORIGIN/bin",
                "-Wl,-rpath,$ORIGIN",
            ]
    else:
        link_cmd = [
            CXX, "-arch", "arm64", "-isysroot", SDK_PATH,
            "-L" + str(LIB_DIR),
            "-L" + str(BIN_DIR),
            f"-L{LIBRARIES_DIR}/lib",
        ]

        if cfg["type"] == "dylib":
            install_name = f"@rpath/{out_path.name}"
            link_cmd += [
                "-dynamiclib",
                "-install_name", install_name,
                "-Wl,-rpath,@loader_path",
                "-Wl,-rpath,@loader_path/../../bin",
            ]
        else:
            link_cmd += [
                "-Wl,-rpath,@executable_path/bin",
                "-Wl,-rpath,@executable_path",
            ]

    link_cmd += [str(o) for o in objs]
    if IS_LINUX and cfg["type"] != "static":
        # Leak parity: --start-group wraps objects and static libs
        # (makefile_base_posix.mak LIB_START_SHLIB/LIB_START_EXE). Closed
        # after the libs loop below, before the sys_libs; see --end-group there.
        link_cmd.append("-Wl,--start-group")

    # Static + dynamic libs. cfg["libs"] is authoritative when present: the VPCs carry $Lib entries
    # (fgdlib, lzma) only on Windows, and also name modules that are not loaded on macOS (vmpi).
    all_libs = cfg.get("libs") or list(dict.fromkeys(vpc_data["libs"]))
    for lib in all_libs:
        static_cand = LIB_DIR / f"lib{lib}.a"
        dylib_cand = BIN_DIR / f"lib{lib}{DLL_EXT}"
        dylib_cand2 = BIN_DIR / f"{lib}{DLL_EXT}"
        built = TARGETS.get(lib, {}).get("output")
        is_module = TARGETS.get(lib, {}).get("type") == "dylib"
        if lib == "interfaces":
            # Force the interface globals (g_pFullFileSystem, g_pMaterialSystem, g_pCVar,
            # g_pPhysics2) into tools that reference them only through a library archive.
            if IS_LINUX:
                link_cmd += ["-Wl,--whole-archive", str(static_cand), "-Wl,--no-whole-archive"]
            else:
                link_cmd += ["-Wl,-force_load", str(static_cand)]
        elif is_module and built:
            # Link the module by path so the tool shares the game's instance (one set of globals,
            # e.g. g_pFullFileSystem) instead of absorbing a private copy from the archive.
            link_cmd.append(str(built))
        elif static_cand.exists():
            link_cmd.append(str(static_cand))
        elif built and Path(built).exists():
            link_cmd.append(str(built))
        elif dylib_cand.exists():
            link_cmd.append(str(dylib_cand))
        elif dylib_cand2.exists():
            link_cmd.append(str(dylib_cand2))
        else:
            link_cmd.append(f"-l{lib}")

    if IS_LINUX and cfg["type"] != "static":
        # Close the static group before the system libs (leak LIB_END_*
        # ends the group, then -lm/-ldl/... follow outside it). GNU ld scans
        # archives left-to-right in one pass, so a provider listed before its
        # consumer is missed (dmxloader's utlbufferutil data reference vs
        # tier1 earlier in engine's libs). The group rescans until no member
        # is extracted.
        link_cmd.append("-Wl,--end-group")
        # Leak contract (devtools/makefile_base_posix.mak:135,203,206):
        # UUID_LIB=-luuid is appended globally by LIB_END_EXE/LIB_END_SHLIB
        # on Linux (tier1/uniqueid.cpp uuid_generate). Not system-allowlisted;
        # libuuid.so.1 bundles via the ordinary packaging closure.
        link_cmd.append("-luuid")

    for sl in dict.fromkeys(vpc_data["sys_libs"] + cfg.get("sys_libs", [])):
        if IS_LINUX and sl == "iconv":
            continue  # iconv lives in glibc on Linux
        link_cmd.append(f"-l{sl}")
    if not IS_LINUX:
        link_cmd.append("-liconv")

    for fw in dict.fromkeys(vpc_data["frameworks"] + cfg.get("frameworks", [])):
        if IS_LINUX or fw.lower() in ("quicktime", "qtkit"):
            continue
        link_cmd += ["-framework", fw]

    if IS_LINUX:
        # tier1/pathmatch.cpp implements Valve's case-insensitive filesystem
        # shim with --wrap (devtools/makefile_base_posix.mak:119-123,202-205).
        # Every ELF link needs the wrap list or __real_* stays undefined.
        link_cmd += PATHWRAP_FLAGS
    link_cmd += cfg.get("ldflags", [])
    link_report = target_obj_dir / "link.inputs"
    link_report.parent.mkdir(parents=True, exist_ok=True)
    link_cmd.append(f"-Wl,--dependency-file={link_report}" if IS_LINUX else f"-Wl,-dependency_info,{link_report}")
    link_cmd += ["-o", str(out_path)]

    proc = subprocess.run(link_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0:
        print(f"  [LINK FAIL] {name}:")
        print("\n".join(proc.stderr.splitlines()[:80]))
        return False
    if not check_link(name, link_report, objs):
        out_path.unlink()
        return False

    build_provenance.record(name, out_path, files, missing, tasks, link_cmd, excluded, cfg.get("provider"))
    print(f"  [OK] Built -> {out_path}")
    return True


IVP_DEFINES = ["VPHYSICS_EXPORTS", "HAVANA_CONSTRAINTS", "HAVOK_MOPP", "IVP_VERSION_SDK"]
IVP_PREREQS = ["hk_base", "hk_math", "havana_constraints", "ivp_compactbuilder", "ivp_physics"]
TARGET_PREREQS = {
    "vphysics": IVP_PREREQS,
    "vphysics_jolt": ["joltphysics"],
    # A dylib's link libraries are built first; these modules load other modules at run time.
    "togl": [],
    "materialsystem": ["togl", "shaderlib"],
    "shaderapidx9": ["togl", "videocfg"],
    "stdshader_dx9": ["shaderlib"],
}
# The tools build under their own bin (not the game's), so they cannot be run from a game install.
TOOLS_BIN_DIR = BUILD_DIR / "tools" / "bin"
# Map-compile tools. Their link libraries are listed here rather than taken from the VPCs: the
# VPCs link fgdlib/lzma only on Windows, and depend on materialsystem and vphysics modules that
# the game and the tools share.
TOOL_LIBS = {
    "vbsp": ["lzma", "fgdlib", "bitmap", "vtf", "raytrace", "tier2", "mathlib", "interfaces",
             "filesystem_stdio", "tier1_static", "tier0", "vstdlib"],
    "vvis_dll": ["tier2", "mathlib", "interfaces", "filesystem_stdio", "tier1_static", "tier0", "vstdlib"],
    "vrad_dll": ["bitmap", "vtf", "raytrace", "tier2", "mathlib", "interfaces", "filesystem_stdio",
                 "tier1_static", "tier0", "vstdlib"],
    "vvis_launcher": ["tier2", "mathlib", "interfaces", "filesystem_stdio", "tier1_static", "tier0", "vstdlib"],
    "vrad_launcher": ["tier2", "mathlib", "interfaces", "filesystem_stdio", "tier1_static", "tier0", "vstdlib"],
}
# tier0/vstdlib are linked shared (as "tier0"/"vstdlib" in TOOL_LIBS) so the tools share the
# game's single allocator/g_pMemAlloc instance via libtier0.dylib; a static tier0 copy has its
# own never-initialized s_StdMemAlloc and crashes on first allocation. tier1/tier2 stay static
# archives (their interface globals / mangled C API do not cross the dylib boundary).
TOOL_STATIC_LIBS = {
    # tier1's POSIX build compiles strtools/checksum_crc as C++, which mangles the C API
    # (V_strncpy etc.). The tools' sources call those as C, so they link a static tier1 built with
    # compile_c_as_cpp for every .c file, the same source mix the game links directly.
    # tier1_static is a tools-only variant; the game build already links libtier1.a.
    "tier1_static": {"type": "static", "vpc": "tier1/tier1.vpc", "output": LIB_DIR / "libtier1_tools.a",
                     "defines": ["TIER1_STATIC_LIB"], "compile_c_as_cpp": True,
                     "extra_files": ["compat/msvcrt.cpp"],
                     "not_in_all": IS_LINUX},
}
TOOL_PREREQS = ["interfaces", "filesystem_stdio"] + list(TOOL_STATIC_LIBS)
for _tool, _libs in TOOL_LIBS.items():
    TARGET_PREREQS[_tool] = _libs + TOOL_PREREQS
# Modules the tools load at run time (by name, from their own bin). Building a tool also builds
# these from source; they are not static inputs of the tool link.
TOOL_RUNTIME_MODULES = ["materialsystem", "shaderapiempty", "vphysics"]
for _tool in TOOL_LIBS:
    TARGET_PREREQS[_tool] += TOOL_RUNTIME_MODULES
# `map_tools` builds the whole tool set (and its runtime modules) without the game targets.
MAP_TOOL_TARGETS = ["vbsp", "vvis_dll", "vvis_launcher", "vrad_dll", "vrad_launcher"]
TARGET_PREREQS["map_tools"] = MAP_TOOL_TARGETS
GROUP_TARGETS = {"map_tools"}
# Source list from vphysics/wscript, minus memoverride.cpp (added automatically).
IVP_VPHYSICS_SOURCES = [
    "convert",
    "ledgewriter",
    "main",
    "physics_airboat",
    "physics_collide",
    "physics_constraint",
    "physics_controller_raycast_vehicle",
    "physics_environment",
    "physics_fluid",
    "physics_friction",
    "physics_material",
    "physics_motioncontroller",
    "physics_object",
    "physics_shadow",
    "physics_spring",
    "physics_vehicle",
    "physics_virtualmesh",
    "trace",
    "vcollide_parse",
    "vphysics_saverestore",
]

TARGETS = {
    "tier0": {
        "type": "dylib",
        "vpc": "tier0/tier0.vpc",
        "output": BIN_DIR / f"libtier0{DLL_EXT}",
        "no_memoverride": True,
        "defines": ["TIER0_DLL_EXPORT", "CROSS_PLATFORM_VERSION=1"],
        "exclude_basenames": ["memoverride.cpp"],
        "sys_libs": ["pthread", "dl"] if IS_LINUX else ["pthread", "iconv"],
        "frameworks": [] if IS_LINUX else ["CoreFoundation", "Carbon", "AppKit"],
    },
    "tier1": {
        "type": "static",
        "vpc": "tier1/tier1.vpc",
        "output": LIB_DIR / "libtier1.a",
        "defines": ["TIER1_STATIC_LIB"],
        "extra_files": ["compat/msvcrt.cpp", "compat/msvcrt_rand.cpp"],
    },
    "responserules": {
        "type": "static",
        "output": LIB_DIR / "libresponserules.a",
        "extra_files": [
            "common/responserules/runtime/criteriaset.cpp",
            "common/responserules/runtime/response_system.cpp",
            "common/responserules/runtime/response_types.cpp",
            "common/responserules/runtime/response_types_internal.cpp",
            "common/responserules/runtime/rr_convars.cpp",
            "common/responserules/runtime/rr_response.cpp",
            "common/responserules/runtime/rr_speechconcept.cpp",
            "common/responserules/runtime/rrrlib.cpp",
        ],
        "libs": ["tier0", "tier1", "tier2"],
    },
    "interfaces": {
        "type": "static",
        "vpc": "interfaces/interfaces.vpc",
        "output": LIB_DIR / "libinterfaces.a",
    },
    "vstdlib": {
        "type": "dylib",
        "vpc": "vstdlib/vstdlib.vpc",
        "output": BIN_DIR / f"libvstdlib{DLL_EXT}",
        "defines": ["VSTDLIB_DLL_EXPORT"],
        "libs": ["tier0", "tier1", "interfaces"],
        "sys_libs": ["pthread", "dl"] if IS_LINUX else ["pthread", "iconv"],
    },
    "tier2": {
        "type": "static",
        "vpc": "tier2/tier2.vpc",
        "output": LIB_DIR / "libtier2.a",
    },
    "tier3": {
        "type": "static",
        "vpc": "tier3/tier3.vpc",
        "output": LIB_DIR / "libtier3.a",
    },
    "mathlib": {
        "type": "static",
        "vpc": "mathlib/mathlib.vpc",
        "output": LIB_DIR / "libmathlib.a",
        "defines": ["MATHLIB_LIB"],
        # sse.cpp carries the original POSIX SSE FastCos that engine
        # links against (math_pfns.h); it cannot compile on ARM64,
        # where mathlib_base.cpp's aarch64 cosf fallback provides
        # FastCos instead. 3dnow.cpp stays excluded on every arch:
        # mathlib.vpc never lists it, nothing references its _3DNow_*
        # symbols, and its POSIX asm needs -m3dnow, which the nocona
        # baseline excludes.
        "exclude_basenames": ["3dnow.cpp"]
        if (IS_LINUX and ARCH == "x86_64")
        else ["sse.cpp", "3dnow.cpp"],
    },
    "appframework": {
        "type": "static",
        "vpc": "appframework/appframework.vpc",
        "output": LIB_DIR / "libappframework.a",
        "extra_files": ["appframework/sdlmgr.cpp", *([] if IS_LINUX else ["appframework/cocoascreen.mm"])],
        "exclude_basenames": ["cocoamgr.mm"] if not IS_LINUX else [],
    },
    "steam_api": {
        "type": "dylib",
        "output": BIN_DIR / f"libsteam_api{DLL_EXT}",
        "no_memoverride": True,
        "cflags": ["-fvisibility=default"],
        "extra_files": ["build_macos/stubs/steam_api_stub.cpp"],
    },
    "bitmap": {
        "type": "static",
        "vpc": "bitmap/bitmap.vpc",
        "output": LIB_DIR / "libbitmap.a",
    },
    "jpeglib": {
        "type": "static",
        "vpc": "utils/jpeglib/jpeglib.vpc",
        "output": LIB_DIR / "libjpeglib.a",
        "compile_c_as_cpp": True,
    },
    "vtf": {
        "type": "static",
        "vpc": "vtf/vtf.vpc",
        "output": LIB_DIR / "libvtf.a",
    },
    "vpklib": {
        "type": "static",
        "vpc": "vpklib/vpklib.vpc",
        "output": LIB_DIR / "libvpklib.a",
    },
    "dmxloader": {
        "type": "static",
        "vpc": "dmxloader/dmxloader.vpc",
        "output": LIB_DIR / "libdmxloader.a",
    },
    "bonesetup": {
        "type": "static",
        "vpc": "bonesetup/bonesetup.vpc",
        "output": LIB_DIR / "libbonesetup.a",
    },
    "choreoobjects": {
        "type": "static",
        "vpc": "choreoobjects/choreoobjects.vpc",
        "output": LIB_DIR / "libchoreoobjects.a",
    },
    "particles": {
        "type": "static",
        "vpc": "particles/particles.vpc",
        "output": LIB_DIR / "libparticles.a",
    },
    "shaderlib": {
        "type": "static",
        "vpc": "materialsystem/shaderlib/shaderlib.vpc",
        "output": LIB_DIR / "libshaderlib.a",
    },
    "videocfg": {
        "type": "static",
        "vpc": "videocfg/videocfg.vpc",
        "output": LIB_DIR / "libvideocfg.a",
    },
    "resourcefile": {
        "type": "static",
        "vpc": "resourcefile/resourcefile.vpc",
        "output": LIB_DIR / "libresourcefile.a",
    },
    "vgui_controls": {
        "type": "static",
        "vpc": "vgui2/vgui_controls/vgui_controls.vpc",
        "output": LIB_DIR / "libvgui_controls.a",
    },
    "vgui_surfacelib": {
        "type": "static",
        "vpc": "vgui2/vgui_surfacelib/vgui_surfacelib.vpc",
        "output": LIB_DIR / "libvgui_surfacelib.a",
        "extra_files": ["vgui2/vgui_surfacelib/linuxfont.cpp"],
        "exclude_basenames": ["osxfont.cpp"],
    },
    "matsys_controls": {
        "type": "static",
        "vpc": "vgui2/matsys_controls/matsys_controls.vpc",
        "output": LIB_DIR / "libmatsys_controls.a",
    },
    "meshutils": {
        "type": "static",
        "vpc": "meshutils/meshutils.vpc",
        "output": LIB_DIR / "libmeshutils.a",
    },
    "raytrace": {
        "type": "static",
        "vpc": "raytrace/raytrace.vpc",
        "output": LIB_DIR / "libraytrace.a",
        "includes": ["utils/common"],
    },
    "blobulator": {
        "type": "static",
        "vpc": "blobulator/blobulator.vpc",
        "output": LIB_DIR / "libblobulator.a",
        "includes": ["common", "common/blobulator", "blobulator"],
        "cflags": ["-include", str(ROOT / "public/tier0/platform.h")],
    },
    "togl": {
        "type": "dylib",
        "output": BIN_DIR / f"libtogl{DLL_EXT}",
        "defines": ["TOGL_DLL_EXPORT"],
        "includes": ["togl/linuxwin", "public/togl/linuxwin"],
        "extra_files": [
            "togl/linuxwin/dx9asmtogl2.cpp",
            "togl/linuxwin/dxabstract.cpp",
            "togl/linuxwin/glentrypoints.cpp",
            "togl/linuxwin/glmgr.cpp",
            "togl/linuxwin/glmgrbasics.cpp",
            *([] if IS_LINUX else ["togl/linuxwin/glmgrcocoa.mm"]),
            "togl/linuxwin/cglmtex.cpp",
            "togl/linuxwin/cglmfbo.cpp",
            "togl/linuxwin/cglmprogram.cpp",
            "togl/linuxwin/cglmbuffer.cpp",
            "togl/linuxwin/cglmquery.cpp",
            *([] if IS_LINUX else ["togl/linuxwin/intelglmallocworkaround.cpp"]),
        ],
        "libs": ["tier0", "vstdlib", "tier1", "tier2", "interfaces", "mathlib", "SDL2"],
        "sys_libs": ["GL", "dl"] if IS_LINUX else [],
        "frameworks": [] if IS_LINUX else ["OpenGL", "Cocoa", "Carbon", "IOKit", "CoreFoundation", "QuartzCore"],
    },
    "filesystem_stdio": {
        "type": "dylib",
        "vpc": "filesystem/filesystem_stdio.vpc",
        "output": BIN_DIR / f"filesystem_stdio{DLL_EXT}",
        "defines": ["FILESYSTEM_STDIO_EXPORTS", "DONT_PROTECT_FILEIO_FUNCTIONS"],
        "libs": ["tier0", "vstdlib", "tier1", "tier2", "interfaces", "vpklib"],
        "sys_libs": ["pthread", "z"],
    },
    "inputsystem": {
        "type": "dylib",
        "vpc": "inputsystem/inputsystem.vpc",
        "output": BIN_DIR / f"inputsystem{DLL_EXT}",
        "libs": ["tier0", "vstdlib", "steam_api", "tier1", "tier2", "interfaces", "SDL2"],
        "extra_files": ["inputsystem/joystick_linux.cpp"],
        "exclude_basenames": ["joystick_osx.cpp"],
        "frameworks": [] if IS_LINUX else ["Carbon"],
    },
    "soundemittersystem": {
        "type": "dylib",
        "vpc": "soundemittersystem/soundemittersystem.vpc",
        "output": BIN_DIR / f"soundemittersystem{DLL_EXT}",
        "libs": ["tier0", "vstdlib", "tier1", "tier2", "interfaces"],
    },
    "vaudio_miles": {
        "type": "dylib",
        "output": BIN_DIR / f"vaudio_miles{DLL_EXT}",
        "extra_files": ["vaudio_drmp3/vaudio_drmp3.cpp"],
        "includes": ["thirdparty/dr_mp3"],
        "libs": ["tier0", "vstdlib", "tier1"],
    },
    "scenefilecache": {
        "type": "dylib",
        "vpc": "scenefilecache/scenefilecache.vpc",
        "output": BIN_DIR / f"scenefilecache{DLL_EXT}",
        "libs": ["tier0", "vstdlib", "tier1", "interfaces"],
    },
    "vscript": {
        "type": "dylib",
        "vpc": "vscript/vscript.vpc",
        "generate_nut": [("vscript/languages/squirrel/vsquirrel/init.nut", "g_Script_init")],
        "output": BIN_DIR / f"vscript{DLL_EXT}",
        "compile_c_as_cpp": True,
        "libs": ["tier0", "vstdlib", "tier1", "interfaces", "mathlib"],
    },
    "launcher": {
        "type": "dylib",
        "vpc": "launcher/launcher.vpc",
        "output": BIN_DIR / f"launcher{DLL_EXT}",
        "defines": ["LAUNCHERONLY"],
        "libs": ["tier0", "vstdlib", "togl", "steam_api", "appframework", "tier1", "tier2", "tier3", "interfaces", "mathlib", "SDL2"],
        "sys_libs": [] if IS_LINUX else ["iconv"],
        "frameworks": [] if IS_LINUX else ["Carbon", "AppKit", "OpenGL", "IOKit", "Cocoa", "QuartzCore"],
    },
    "portal2_osx": {
        "type": "exe",
        "vpc": "launcher_main/launcher_main.vpc",
        "output": GAME_DIR / EXE_NAME,
        "no_memoverride": True,
        "exclude_basenames": ["errorrenderloop.cpp", "ps3_pathinfo.cpp"],
        "libs": ["tier0", "vstdlib", "launcher"],
        "sys_libs": ["dl"] if IS_LINUX else [],
        "frameworks": [] if IS_LINUX else ["CoreFoundation", "Cocoa"],
    },
    # VPhysics-Jolt: explicit fallback provider. Not part of `all`; it overwrites the same
    # bin/vphysics.dylib, so build it only when you want Jolt instead of the default IVP.
    "joltphysics": {
        "type": "static",
        "output": LIB_DIR / "libjoltphysics.a",
        "extra_files": sorted(
            str(p.relative_to(ROOT))
            for p in (ROOT / "thirdparty/vphysics-jolt/joltphysics/src/Jolt").rglob("*.cpp")
        ),
        "includes": ["thirdparty/vphysics-jolt/joltphysics/src"],
        "defines": ["JPH_DISABLE_CUSTOM_ALLOCATOR", "JPH_DEBUG_RENDERER"],
        "cflags": ["-std=gnu++17"],
        "not_in_all": True,
        "provider": "jolt",
    },
    "vphysics_jolt": {
        "type": "dylib",
        "output": BIN_DIR / f"vphysics{DLL_EXT}",
        "extra_files": [
            "public/collisionutils.cpp",
            "public/filesystem_helpers.cpp",
            "thirdparty/vphysics-jolt/vphysics_jolt/vjolt_collide.cpp",
            "thirdparty/vphysics-jolt/vphysics_jolt/vjolt_collide_trace.cpp",
            "thirdparty/vphysics-jolt/vphysics_jolt/vjolt_constraints.cpp",
            "thirdparty/vphysics-jolt/vphysics_jolt/vjolt_controller_fluid.cpp",
            "thirdparty/vphysics-jolt/vphysics_jolt/vjolt_controller_motion.cpp",
            "thirdparty/vphysics-jolt/vphysics_jolt/vjolt_controller_player.cpp",
            "thirdparty/vphysics-jolt/vphysics_jolt/vjolt_controller_vehicle.cpp",
            "thirdparty/vphysics-jolt/vphysics_jolt/vjolt_controller_shadow.cpp",
            "thirdparty/vphysics-jolt/vphysics_jolt/vjolt_debugrender.cpp",
            "thirdparty/vphysics-jolt/vphysics_jolt/vjolt_environment.cpp",
            "thirdparty/vphysics-jolt/vphysics_jolt/vjolt_friction.cpp",
            "thirdparty/vphysics-jolt/vphysics_jolt/vjolt_interface.cpp",
            "thirdparty/vphysics-jolt/vphysics_jolt/vjolt_keyvalues_schema.cpp",
            "thirdparty/vphysics-jolt/vphysics_jolt/vjolt_object.cpp",
            "thirdparty/vphysics-jolt/vphysics_jolt/vjolt_objectpairhash.cpp",
            "thirdparty/vphysics-jolt/vphysics_jolt/vjolt_parse.cpp",
            "thirdparty/vphysics-jolt/vphysics_jolt/vjolt_querymodel.cpp",
            "thirdparty/vphysics-jolt/vphysics_jolt/vjolt_surfaceprops.cpp",
        ],
        "includes": [
            "thirdparty/vphysics-jolt/vphysics_jolt",
            "thirdparty/vphysics-jolt/joltphysics/src",
        ],
        "defines": ["GAME_PORTAL2", "JPH_DISABLE_CUSTOM_ALLOCATOR", "JPH_DEBUG_RENDERER"],
        "cflags": ["-std=gnu++17", "-Wno-nonportable-include-path"],
        "libs": ["joltphysics", "tier0", "vstdlib", "tier1", "tier2", "interfaces", "mathlib"],
        "not_in_all": True,
        "provider": "jolt",
    },
    # --- IVP / Havok provider (default) ---
    # ivp/ and vphysics/ are matched against retail's vphysics.dll by tools/matching.
    "hk_base": {
        "type": "static",
        "wscript": "ivp/havana/havok/hk_base/wscript",
        "output": LIB_DIR / "libhk_base.a",
        "defines": IVP_DEFINES,
        "provider": "ivp",
    },
    "hk_math": {
        "type": "static",
        "wscript": "ivp/havana/havok/hk_math/wscript",
        "output": LIB_DIR / "libhk_math.a",
        "defines": IVP_DEFINES,
        "provider": "ivp",
    },
    "havana_constraints": {
        "type": "static",
        "wscript": "ivp/havana/wscript",
        "output": LIB_DIR / "libhavana_constraints.a",
        "defines": IVP_DEFINES,
        "provider": "ivp",
    },
    "ivp_compactbuilder": {
        "type": "static",
        "wscript": "ivp/ivp_compact_builder/wscript",
        "output": LIB_DIR / "libivp_compactbuilder.a",
        "defines": IVP_DEFINES,
        # insert_after() modifies its index inside an assignment, with the same result from every compiler
        "cflags": ["-Wno-int-to-pointer-cast", "-Wno-unsequenced"],
        "provider": "ivp",
    },
    "ivp_physics": {
        "type": "static",
        "wscript": "ivp/ivp_physics/wscript",
        "output": LIB_DIR / "libivp_physics.a",
        "defines": IVP_DEFINES,
        # alloca() is declared in <alloca.h> on macOS; four sources call it without including it.
        "cflags": ["-include", "alloca.h"],
        "provider": "ivp",
    },
    "vphysics": {
        "type": "dylib",
        "output": BIN_DIR / f"vphysics{DLL_EXT}",
        "extra_files": [
            "public/collisionutils.cpp",
            "public/filesystem_helpers.cpp",
            *[f"vphysics/{n}.cpp" for n in IVP_VPHYSICS_SOURCES],
        ],
        "includes": [
            "vphysics",
            "ivp/ivp_intern",
            "ivp/ivp_collision",
            "ivp/ivp_physics",
            "ivp/ivp_surface_manager",
            "ivp/ivp_utility",
            "ivp/ivp_controller",
            "ivp/ivp_compact_builder",
            "ivp/havana/havok",
            "ivp/havana",
        ],
        "defines": IVP_DEFINES,
        "libs": [
            "havana_constraints", "hk_math", "hk_base", "ivp_compactbuilder", "ivp_physics",
            "tier0", "vstdlib", "tier1", "tier2", "interfaces", "mathlib",
        ],
        "provider": "ivp",
    },
    "localize": {
        "type": "dylib",
        "output": BIN_DIR / f"localize{DLL_EXT}",
        "extra_files": ["build_macos/stubs/localize_impl.cpp"],
        "libs": ["tier0", "vstdlib", "tier1", "tier2", "interfaces", "mathlib"],
    },
    "valve_avi": {
        "type": "dylib",
        "output": BIN_DIR / f"valve_avi{DLL_EXT}",
        "extra_files": ["avi/bik_ffmpeg.cpp"],
        "cflags": ["-std=gnu++17"],
        "libs": ["tier0", "vstdlib", "tier1", "tier2", "interfaces", "mathlib", "bitmap", "vtf", "SDL2"],
        "ldflags": ["-lavformat", "-lavcodec", "-lavutil", "-lswresample"],
    },
    "materialsystem": {
        "type": "dylib",
        "vpc": "materialsystem/materialsystem.vpc",
        "output": BIN_DIR / f"materialsystem{DLL_EXT}",
        "defines": ["MATERIALSYSTEM_EXPORTS", "DEFINE_MATERIALSYSTEM_INTERFACE"],
        "libs": ["tier0", "vstdlib", "togl", "tier1", "tier2", "interfaces", "mathlib", "bitmap", "vtf", "shaderlib"],
        "frameworks": [] if IS_LINUX else ["OpenGL", "Cocoa"],
    },
    "shaderapidx9": {
        "type": "dylib",
        "vpc": "materialsystem/shaderapidx9/shaderapidx9.vpc",
        "output": BIN_DIR / f"shaderapidx9{DLL_EXT}",
        "defines": ["SHADERAPIDX9", "SHADER_DLL_EXPORT"],
        "libs": ["tier0", "vstdlib", "togl", "tier1", "tier2", "interfaces", "mathlib", "bitmap", "vtf", "videocfg"],
        "frameworks": [] if IS_LINUX else ["OpenGL", "Cocoa", "Carbon", "IOKit"],
    },
    "shaderapiempty": {
        "type": "dylib",
        "vpc": "materialsystem/shaderapiempty/shaderapiempty.vpc",
        "output": BIN_DIR / f"shaderapiempty{DLL_EXT}",
        "libs": ["tier0", "vstdlib", "tier1", "tier2", "interfaces", "mathlib"],
    },
    "stdshader_dx9": {
        "type": "dylib",
        "vpc": "materialsystem/stdshaders/stdshader_dx9.vpc",
        "output": BIN_DIR / f"stdshader_dx9{DLL_EXT}",
        "defines": ["STDSHADER_DX9_DLL_EXPORT", "FAST_MATERIALVAR_ACCESS"],
        "includes": ["materialsystem/stdshaders", "materialsystem/stdshaders/fxctmp9", "materialsystem/stdshaders/vshtmp9"],
        "libs": ["tier0", "vstdlib", "tier1", "interfaces", "mathlib", "shaderlib"],
    },
    "studiorender": {
        "type": "dylib",
        "vpc": "studiorender/studiorender.vpc",
        "output": BIN_DIR / f"studiorender{DLL_EXT}",
        "defines": ["STUDIORENDER_EXPORTS"],
        "libs": ["tier0", "vstdlib", "tier1", "tier2", "tier3", "interfaces", "mathlib", "bitmap"],
    },
    "datacache": {
        "type": "dylib",
        "vpc": "datacache/datacache.vpc",
        "output": BIN_DIR / f"datacache{DLL_EXT}",
        "defines": ["DATACACHE_EXPORTS"],
        "libs": ["tier0", "vstdlib", "tier1", "tier2", "tier3", "interfaces", "mathlib", "vpklib"],
    },
    "vgui2": {
        "type": "dylib",
        "vpc": "vgui2/src/vgui_dll.vpc",
        "output": BIN_DIR / f"vgui2{DLL_EXT}",
        "libs": ["tier0", "vstdlib", "tier1", "tier2", "tier3", "interfaces", "mathlib", "SDL2"],
        "frameworks": [] if IS_LINUX else ["Carbon", "Cocoa", "CoreFoundation"],
    },
    "vguimatsurface": {
        "type": "dylib",
        "vpc": "vguimatsurface/vguimatsurface.vpc",
        "output": BIN_DIR / f"vguimatsurface{DLL_EXT}",
        "defines": ["VGUIMATSURFACE_DLL_EXPORT", "GAMEUI_EXPORTS"],
        "cflags": ["-UENABLE_CHROMEHTMLWINDOW"],
        "exclude_basenames": ["chromehtmlwindow.cpp"],
        "libs": ["tier0", "vstdlib", "tier1", "tier2", "tier3", "interfaces", "mathlib", "bitmap", "dmxloader", "vgui_controls", "vgui_surfacelib", "SDL2"],
        "sys_libs": ["freetype", "fontconfig"],
        "frameworks": [] if IS_LINUX else ["Carbon", "Cocoa", "CoreFoundation", "ApplicationServices"],
    },
    "engine": {
        "type": "dylib",
        "vpc": "engine/engine.vpc",
        "output": BIN_DIR / f"engine{DLL_EXT}",
        "defines": ["ENGINE_DLL", "USE_BREAKPAD_HANDLER=0"],
        "includes": ["engine", "engine/audio", "engine/audio/private", "engine/audio/public", "thirdparty/bzip2"],
        "exclude_basenames": ["snd_dev_direct.cpp", "snd_dev_wave.cpp", "voice_mixer_controls.cpp", "voice_record_dsound.cpp"]
        + (
            [
                "snd_dev_openal.cpp",
                "snd_dev_mac_audioqueue.cpp",
                "voice_record_mac_audioqueue.cpp",
                # The leak's Linux Bink (bink.cpp + binklnx.a, both absent) is
                # replaced by the FFmpeg valve_avi module, like macOS.
                "bink.cpp",
            ]
            if IS_LINUX
            else []
        ),
        "libs": ["tier0", "vstdlib", "togl", "steam_api", "appframework", "tier1", "tier2", "tier3", "interfaces", "mathlib", "bitmap", "vtf", "vpklib", "dmxloader", "vgui_controls", "matsys_controls", "videocfg", "SDL2", "jpeglib"],
        "sys_libs": ["z", "bz2", "pthread", "dl"]
        if IS_LINUX
        else ["z", "bz2", "pthread", "curl"],
        "frameworks": []
        if IS_LINUX
        else ["Carbon", "Cocoa", "OpenGL", "IOKit", "CoreAudio", "AudioToolbox", "AudioUnit", "CoreFoundation", "OpenAL"],
    },
    "matchmakingbase": {
        "type": "static",
        "vpc": "matchmaking/matchmaking_base.vpc",
        "output": LIB_DIR / "libmatchmakingbase.a",
        "defines": ["NO_STEAM"],
        "includes": ["matchmaking"],
    },
    "matchmaking": {
        "type": "dylib",
        "vpc": "matchmaking/matchmaking_portal2.vpc",
        "output": PORTAL2_BIN_DIR / f"matchmaking{DLL_EXT}",
        "defines": ["MATCHMAKING_DLL", "NO_STEAM"],
        "includes": ["matchmaking", "matchmaking/portal2", "common/xlast_portal2"],
        "libs": ["tier0", "vstdlib", "steam_api", "matchmakingbase", "tier1", "tier2", "tier3", "interfaces", "mathlib", "vgui_controls"],
    },
    # Valve's Puzzle Maker, translated from the library it ships in
    "puzzlemaker": {
        "type": "static",
        "make_files": translate.sources,
        "output": LIB_DIR / "libpuzzlemaker.a",
        "includes": ["compat/puzzlemaker"],
        "extra_files": ["compat/puzzlemaker/runtime.c"],
        "cflags": ["-w", f"-I{translate.OUTPUT}"],
    },
    "client": {
        "type": "dylib",
        "vpc": "game/client/client_portal2.vpc",
        "generate_nut": [("game/client/vscript_client.nut", "g_Script_vscript_client")],
        "vpc_conds": {"NO_STEAM": True},
        "output": PORTAL2_BIN_DIR / f"client{DLL_EXT}",
        "defines": ["CLIENT_DLL", "PORTAL2", "PORTAL", "GAMEUI_EMBEDDED", "GAMEUI_EXPORTS", "NO_STEAM"],
        "cflags": ["-include", str(ROOT / "public/tier0/platform.h")],
        
        "extra_files": ["gcsdk/steamextra/rtime.cpp", *(f"compat/puzzlemaker/{name}.cpp" for name in ("maker", "engine", "tier1", "c_library", "pictures"))],
        "includes": [
            "game/client", "game/shared", "game/client/portal", "game/client/portal2",
            "game/client/portal2/gameui", "game/shared/portal", "game/shared/portal2",
            "game/shared/hl2", "game/shared/episodic", "game/shared/multiplayer",
            "game/client/hl2", "game/client/hl2/elements", "public/meshutils", "common/xlast_portal2",
            "build_puzzlemaker", "compat/puzzlemaker/gcsdk",
        ],
        "libs": [
            "tier0", "vstdlib", "steam_api", "tier1", "tier2", "tier3", "interfaces",
            "mathlib", "bitmap", "vtf", "vpklib", "videocfg", "dmxloader", "bonesetup",
            "choreoobjects", "particles", "meshutils", "raytrace", "blobulator",
            "vgui_controls", "matsys_controls", "SDL2", "jpeglib", "puzzlemaker",
        ],
        "sys_libs": ["z"],
        "frameworks": [] if IS_LINUX else ["Carbon", "Cocoa", "CoreFoundation"],
    },
    **TOOL_STATIC_LIBS,
    # --- Map-compile tools (VBSP/VVIS/VRAD) ---
    # Source-built and kept out of `all`: they link the game's runtime dylibs by name at run time
    # (materialsystem, shaderapiempty, vphysics) but build into their own bin. setup-map-tools.sh
    # assembles that bin; see tools/map_tools_materials/README.txt for the lighting flags.
    "lzma": {
        "type": "static",
        "vpc": "utils/lzma/lzma.vpc",
        "output": LIB_DIR / "liblzma.a",
        "not_in_all": True,
    },
    "fgdlib": {
        "type": "static",
        "vpc": "fgdlib/fgdlib.vpc",
        "output": LIB_DIR / "libfgdlib.a",
        "includes": ["utils/common"],
        "not_in_all": True,
    },
    "vbsp": {
        "type": "exe",
        "vpc": "utils/vbsp/vbsp.vpc",
        "output": TOOLS_BIN_DIR / "vbsp",
        "includes": ["utils/common", "utils/vmpi", "hammer"],
        # Same include set the VPC gives tier0, so its headers resolve the same way as in the dylib.
        "cflags": ["-I" + str(ROOT / "tier0")],
        "libs": TOOL_LIBS["vbsp"],
        "not_in_all": True,
    },
    "vvis_dll": {
        "type": "dylib",
        "vpc": "utils/vvis/vvis_dll.vpc",
        "output": TOOLS_BIN_DIR / f"vvis_dll{DLL_EXT}",
        "includes": ["utils/common", "utils/vmpi"],
        "libs": TOOL_LIBS["vvis_dll"],
        "not_in_all": True,
    },
    "vrad_dll": {
        "type": "dylib",
        "vpc": "utils/vrad/vrad_dll.vpc",
        "output": TOOLS_BIN_DIR / f"vrad_dll{DLL_EXT}",
        "includes": ["utils/common", "utils/vmpi"],
        "libs": TOOL_LIBS["vrad_dll"],
        "not_in_all": True,
    },
    "vvis_launcher": {
        "type": "exe",
        "vpc": "utils/vvis_launcher/vvis_launcher.vpc",
        "output": TOOLS_BIN_DIR / "vvis",
        "includes": ["utils/common"],
        "libs": TOOL_LIBS["vvis_launcher"],
        "not_in_all": True,
    },
    "vrad_launcher": {
        "type": "exe",
        "vpc": "utils/vrad_launcher/vrad_launcher.vpc",
        "output": TOOLS_BIN_DIR / "vrad",
        "includes": ["utils/common"],
        "libs": TOOL_LIBS["vrad_launcher"],
        "not_in_all": True,
    },
    "server": {
        "type": "dylib",
        "vpc": "game/server/server_portal2.vpc",
        "generate_nut": [("game/server/vscript_server.nut", "g_Script_vscript_server"), ("game/server/spawn_helper.nut", "g_Script_spawn_helper")],
        "vpc_conds": {"NO_STEAM": True},
        "output": PORTAL2_BIN_DIR / f"server{DLL_EXT}",
        "defines": ["GAME_DLL", "PORTAL2", "PORTAL", "NO_STEAM"],
        "exclude_basenames": ["ugc_file_info_manager.cpp", "ugc_request_manager.cpp", "ugc_utils.cpp", "ugc_workshop_manager.cpp"],
        "cflags": ["-include", str(ROOT / "public/tier0/platform.h")],
        "includes": [
            "game/server", "game/shared", "game/server/portal", "game/server/portal2",
            "game/shared/portal", "game/shared/portal2",
            "game/shared/hl2", "game/shared/episodic", "game/shared/multiplayer",
            "game/server/hl2", "game/server/episodic", "common/xlast_portal2",
        ],
        "libs": [
            "tier0", "vstdlib", "steam_api", "tier1", "tier2", "tier3", "interfaces",
            "mathlib", "bitmap", "vpklib", "videocfg", "dmxloader", "bonesetup",
            "choreoobjects", "particles", "meshutils", "raytrace", "vgui_controls",
            "responserules",
        ],
        "sys_libs": ["z"],
    },
}


def ensure_vphysics_jolt_patched():
    vjolt_dir = ROOT / "thirdparty" / "vphysics-jolt"
    patch_file = ROOT / "patches" / "vphysics-jolt.patch"
    if not vjolt_dir.is_dir():
        print(f"Missing {vjolt_dir}. Clone it with:")
        print("  git clone --recursive https://github.com/misyltoad/VPhysics-Jolt.git thirdparty/vphysics-jolt && git -C thirdparty/vphysics-jolt checkout 4c9016b && git -C thirdparty/vphysics-jolt submodule update --init --recursive")
        sys.exit(1)
    if not any((vjolt_dir / "joltphysics" / "src" / "Jolt").rglob("*.cpp")):
        print("Missing JoltPhysics submodule in thirdparty/vphysics-jolt/joltphysics. Run:")
        print("  git -C thirdparty/vphysics-jolt submodule update --init --recursive")
        sys.exit(1)
    if not patch_file.is_file():
        return
    # Already applied?
    if subprocess.run(["git", "-C", str(vjolt_dir), "apply", "--check", "--reverse", str(patch_file)], capture_output=True).returncode == 0:
        return
    # Cleanly applicable?
    if subprocess.run(["git", "-C", str(vjolt_dir), "apply", "--check", str(patch_file)], capture_output=True).returncode == 0:
        subprocess.run(["git", "-C", str(vjolt_dir), "apply", str(patch_file)], check=True)
        print(f"  [PATCH] Applied {patch_file.relative_to(ROOT)}")
    else:
        print(f"{patch_file.relative_to(ROOT)} does not apply cleanly (local edits in thirdparty/vphysics-jolt?)")
        sys.exit(1)


APP_LAUNCHER_SH = """#!/usr/bin/env bash
set -euo pipefail

BUNDLE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
BUNDLE_GAME="$BUNDLE_DIR/Resources/game"
DATA_DIR="$HOME/Library/Application Support/Portal 2"
RUN_DIR="$DATA_DIR/game"
@GAME_FILES@

quiet=0
if [ "${SDL_MAC_BACKGROUND_APP:-0}" = 1 ] || [ "${PORTAL2_NO_ALERTS:-0}" = 1 ]; then
  quiet=1
fi

launch_error() {
  echo "$1: $2" >&2
  if [ "$quiet" = 0 ]; then
    osascript -e 'on run args' -e 'display alert (item 1 of args) message (item 2 of args)' -e 'end run' "$1" "$2" || true
  fi
}

if [ ! -r "$STEAM_DIR/portal2/pak01_dir.vpk" ]; then
  launch_error "Portal 2 game files not found" "@MISSING@"
  exit 1
fi

trap 'launch_error "Portal 2 could not start" "Check that you can write to $DATA_DIR."' ERR
mkdir -p "$DATA_DIR/SAVE" "$RUN_DIR/portal2/cfg"
# links from an earlier start can lead to another copy of the game files
find "$RUN_DIR" -type l -delete
@LINK_FILES@

# Always point runtime binaries & metadata to this .app bundle
# the engine reads retail's graphics card settings from bin, so bin is a folder of links
mkdir -p "$RUN_DIR/bin"
ln -sfn "$BUNDLE_GAME/bin"/* "$STEAM_DIR/bin/dxsupport_mac.cfg" "$STEAM_DIR/bin"/*.fgd "$RUN_DIR/bin/"
# the libraries in bin look for third-party ones in ../lib
ln -sfn "$BUNDLE_GAME/lib" "$RUN_DIR/lib"
ln -sfn "$BUNDLE_GAME/portal2/bin" "$RUN_DIR/portal2/bin"
# Start the engine through the run dir. It takes its base directory from the path
# it was started with (public/filesystem_init.cpp: Sys_GetExecutableName ->
# FileSystem_GetBaseDir) and composes MAX_PATH content search paths from it, so a
# long App Translocation bundle path overflows them. dyld still resolves
# @executable_path to the bundle, so the dylibs keep loading from there.
ln -sfn "$BUNDLE_GAME/portal2_osx" "$RUN_DIR/portal2_osx"
# The engine rewrites steam_appid.txt on startup, so keep it out of the signed bundle.
printf '620\n' > "$RUN_DIR/steam_appid.txt"

# Persistent saves live in ~/Library/Application Support/Portal 2/SAVE
ln -sfn "$DATA_DIR/SAVE" "$RUN_DIR/portal2/SAVE"

# Symlink retail Steam top-level asset dirs, except platform/config: the
# engine writes InGameDialogConfig.vdf there (SetUserConfigFile), so a whole-
# dir symlink would write through to STEAM_DIR (the signed bundle's assets
# in a self-contained package, the install otherwise). Mirror platform/ like
# update/ below: link the read-only items, copy config/ items seed-once.
for d in portal2_dlc1 portal2_dlc2 sdk_content/maps/instances; do
  mkdir -p "$RUN_DIR/${d%/instances}"
  [ -e "$STEAM_DIR/$d" ] && link_files "$STEAM_DIR/$d" "$RUN_DIR/$d"
done
if [ -e "$STEAM_DIR/platform" ]; then
  mkdir -p "$RUN_DIR/platform/config"
  for item in "$STEAM_DIR/platform"/*; do
    [ -e "$item" ] || continue
    base="$(basename "$item")"
    case "$base" in config|shaders) continue ;; esac
    link_files "$item" "$RUN_DIR/platform/$base"
  done
  ln -sfn "$BUNDLE_GAME/platform/shaders" "$RUN_DIR/platform/shaders"
  for item in "$STEAM_DIR/platform/config"/*; do
    [ -e "$item" ] || continue
    dest="$RUN_DIR/platform/config/${item##*/}"
    [ -e "$dest" ] || cp -R "$item" "$dest"
  done
fi

# The engine prepends update/ to the MOD search path and writes user settings
# (cfg/video.txt, cfg/videodefaults.txt), progress files and the GL shader cache
# there, exactly as retail does. Mirror retail's update tree into the run dir:
# link the read-only payload and copy the files the game writes, so the game
# never writes through to the Steam install and the settings persist here.
if [ -d "$STEAM_DIR/update" ]; then
  mkdir -p "$RUN_DIR/update/cfg" "$RUN_DIR/update/scripts" "$RUN_DIR/update/save"
  for item in "$STEAM_DIR/update"/*; do
    base="$(basename "$item")"
    case "$base" in
      cfg|scripts|save|glshaders.cfg) continue ;;
    esac
    link_files "$item" "$RUN_DIR/update/$base"
  done
  if [ -d "$STEAM_DIR/update/scripts/vscripts" ]; then
    link_files "$STEAM_DIR/update/scripts/vscripts" "$RUN_DIR/update/scripts/vscripts"
  fi
  for dir in cfg scripts save; do
    for item in "$STEAM_DIR/update/$dir"/*; do
      [ -e "$item" ] || continue
      base="$(basename "$item")"
      if [ "$dir" = "scripts" ] && [ "$base" = "vscripts" ]; then continue; fi
      dest="$RUN_DIR/update/$dir/$base"
      [ -e "$dest" ] || cp -R "$item" "$dest"
    done
  done
fi

# Symlink retail Steam portal2/* assets (skip bin, cfg, SAVE)
for item in "$STEAM_DIR/portal2"/*; do
  base="$(basename "$item")"
  case "$base" in
    bin|cfg|SAVE|save|screenshots|puzzles|stats.txt|voice_ban.dt|*.tmp|*.cache|*.log) continue ;;
  esac
  link_files "$item" "$RUN_DIR/portal2/$base"
done
# the Puzzle Maker writes its maps here, and a link would lead it to the installed copy's
[ ! -d "$RUN_DIR/portal2/maps/puzzlemaker" ] || find "$RUN_DIR/portal2/maps/puzzlemaker" -type l -delete

# The engine writes settings here. Never write through to the retail install.
if [ -d "$STEAM_DIR/portal2/cfg" ]; then
  for item in "$STEAM_DIR/portal2/cfg"/*; do
    [ -e "$item" ] || continue
    dest="$RUN_DIR/portal2/cfg/${item##*/}"
    [ -e "$dest" ] || cp -R "$item" "$dest"
  done
fi

cd "$RUN_DIR"
{
  echo "Retail content: $STEAM_DIR"
  echo "Settings seeded from: $STEAM_DIR/portal2/cfg"
  find . -type l -exec ls -ld {} +
} > "$DATA_DIR/runtime-links.txt"
# fontconfig otherwise reads its settings from the folder it was built in
export FONTCONFIG_FILE="$BUNDLE_GAME/fonts.conf"
export DYLD_FALLBACK_LIBRARY_PATH="$BUNDLE_GAME/lib:${DYLD_FALLBACK_LIBRARY_PATH:-}"
trap 'launch_error "Portal 2 exited unexpectedly" "See $DATA_DIR/portal2.log for details."' ERR
# Run the game as our child (never exec) so a signal death can be collected:
# the OS crash daemon writes ~/Library/Logs/DiagnosticReports/portal2_osx-*.ips
# a few seconds after the crash, outside the log folder a tester sends us.
game_pid=""
watchdog_pid=""
status=0
# If this launcher dies while the game runs (e.g. SIGTERM to the launcher's
# process group), kill the game instead of orphaning a headless process. The
# signal is re-raised after cleanup so the caller's exit status stays honest.
# shellcheck disable=SC2154,SC2329  # game_pid/watchdog_pid/$1 are set/clobbered via traps; checkers cannot see indirect calls
forward_signal() {
  trap - TERM INT
  if [ -n "$game_pid" ]; then
    kill -KILL "$game_pid" 2>/dev/null || true
    wait "$game_pid" 2>/dev/null || true
  fi
  if [ -n "$watchdog_pid" ]; then
    kill "$watchdog_pid" 2>/dev/null || true
    wait "$watchdog_pid" 2>/dev/null || true
  fi
  kill -"$1" "$$"
}
trap 'forward_signal TERM' TERM
trap 'forward_signal INT' INT
set -- "$RUN_DIR/portal2_osx" -game portal2 -glmdisablemtgl "$@"
crash_since="$(date +%s)"
"$@" >> "$DATA_DIR/portal2.log" 2>&1 &
game_pid=$!
# While the game runs, reap this launcher promptly if its parent (Finder, a
# test harness) dies, instead of orphaning it. Capture $PPID here: inside the
# subshell it would still name this launcher's parent, but only while our own
# parent lives. LaunchServices (Finder/`open`) parents the launcher to
# launchd (pid 1) from the start, and `kill -0 1` fails for a non-root user
# (EPERM), so there is no mortal parent to watch in that case: only arm the
# watchdog when the captured parent is actually signal-able. Polling beats
# PR_SET_PDEATHSIG, which macOS does not offer. The game dies with its
# launcher via the trap above. `$$` inside the subshell still names the
# launcher (bash keeps the main shell's pid there).
launcher_parent=$PPID
watchdog_pid=""
if kill -0 "$launcher_parent" 2>/dev/null; then
  ( while kill -0 "$launcher_parent" 2>/dev/null; do sleep 1; done; kill -TERM "$$" ) &
  watchdog_pid=$!
fi
status=0
wait "$game_pid" || status=$?
# The game is gone; the crash collector below owns the exit from here.
trap - TERM INT
kill "$watchdog_pid" 2>/dev/null || true
wait "$watchdog_pid" 2>/dev/null || true
watchdog_pid=""
if [ "$status" -gt 128 ] && [ -f "$BUNDLE_GAME/crashcapture.py" ]; then
  # Signal death (>128): wait for ReportCrash, copy the report next to the
  # log, and append a readable backtrace. Best-effort: it must never mask
  # the game's own exit status. PYTHONDONTWRITEBYTECODE keeps the signed
  # bundle clean (the collector imports nothing local, but be safe).
  PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 "$BUNDLE_GAME/crashcapture.py" \\
      --pid "$game_pid" --since "$crash_since" \\
      --bundle "$BUNDLE_GAME" --data-dir "$DATA_DIR" >> "$DATA_DIR/portal2.log" 2>&1 || true
fi
game_pid=""
exit "$status"
"""

MAC_FIND_INSTALL = """STEAM_DIR="${PORTAL2_STEAM_DIR:-}"
if [ -z "$STEAM_DIR" ]; then
  STEAM_DIR="$HOME/Library/Application Support/Steam/steamapps/common/Portal 2"
  if [ ! -d "$STEAM_DIR/portal2" ]; then
    STEAM_DIR="$HOME/Library/Application Support/CrossOver/Bottles/Steam/drive_c/Program Files (x86)/Steam/steamapps/common/Portal 2"
  fi
fi"""

LINUX_FIND_INSTALL = """STEAM_DIR=""
for candidate in \\
  "${PORTAL2_STEAM_DIR:-}" \\
  "$HOME/.local/share/Steam/steamapps/common/Portal 2" \\
  "$HOME/.steam/steam/steamapps/common/Portal 2" \\
  "$HOME/.steam/root/steamapps/common/Portal 2" \\
  "$HOME/snap/steam/common/.local/share/Steam/steamapps/common/Portal 2" \\
  "$HOME/.var/app/com.valvesoftware.Steam/data/Steam/steamapps/common/Portal 2" \\
  "$HOME/.var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps/common/Portal 2"; do
  if [ -n "$candidate" ] && [ -r "$candidate/portal2/pak01_dir.vpk" ]; then
    STEAM_DIR="$candidate"
    break
  fi
done"""


LINK_FILES = """# a link to a folder would let the game make files in the installed copy or the package
link_files() {
  if [ ! -d "$1" ]; then
    ln -sfn "$1" "$2"
    return
  fi
  local from="$1" to="$2" item
  shift 2
  mkdir -p "$to"
  for item in "$from"/*; do
    if [ -d "$item" ]; then
      link_files "$item" "$to/${item##*/}"
    elif [ "${item##*.}" = cache ]; then
      # the game rewrites its sound index when a map brings its own sounds
      cp -f "$item" "$to/"
    elif [ -e "$item" ]; then
      set -- "$@" "$item"
    fi
  done
  [ $# -eq 0 ] || ln -sf "$@" "$to/"
}"""


def launcher(self_contained):
    """The start script. It uses only the package's own game files, or only an installed copy's."""
    if self_contained:
        find = 'STEAM_DIR="' + ("$PKG_DIR" if IS_LINUX else "$BUNDLE_GAME") + '/assets"'
        missing = "This package should hold them, but they are gone. Make it again."
    else:
        find = LINUX_FIND_INSTALL if IS_LINUX else MAC_FIND_INSTALL
        missing = ("This package holds none. Install Portal 2 through Steam, or set PORTAL2_STEAM_DIR to the "
                   "folder of an installed copy.")
    script = LINUX_LAUNCHER_SH if IS_LINUX else APP_LAUNCHER_SH
    return script.replace("@GAME_FILES@", find).replace("@MISSING@", missing).replace("@LINK_FILES@", LINK_FILES)


# Linux runtime launcher, mirroring APP_LAUNCHER_SH's run-dir contract (the
# macOS launcher above stays byte-for-byte; do not merge the two). Differences
# are the platform facts only: Steam locations, the XDG user-data tree, the
# ELF loader path, and no -glmdisablemtgl / crashcapture on Linux. The engine
# derives its base directory from argv[0] (public/filesystem_init.cpp:
# Sys_GetExecutableName) and launcher_main/main.cpp dlopens the CWD-relative
# "bin/launcher.so", so the game must start through the run-dir symlink with
# the run dir as CWD. Retail assets stay external and read-only: run.sh only
# symlinks them in and copies the writable cfg/scripts/save trees, exactly as
# the macOS launcher does.
LINUX_LAUNCHER_SH = """#!/usr/bin/env bash
set -euo pipefail

PKG_DIR="$(cd "$(dirname "$0")" && pwd)"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/Portal 2"
RUN_DIR="$DATA_DIR/game"

@GAME_FILES@

launch_error() {
  echo "$1: $2" >&2
}

if [ ! -r "$STEAM_DIR/portal2/pak01_dir.vpk" ]; then
  launch_error "Portal 2 game files not found" "@MISSING@"
  exit 1
fi

# The writable user-data tree. Nothing below ever writes through these links
# into the retail install or the package.
mkdir -p "$DATA_DIR/SAVE" "$RUN_DIR/portal2/cfg"
# links from an earlier start can lead to another copy of the game files
find "$RUN_DIR" -type l -delete
@LINK_FILES@
trap 'launch_error "Portal 2 could not start" "Check that you can write to $DATA_DIR."' ERR

# Always point runtime binaries & metadata to this package. A stale real
# directory (not a symlink) must fail loud: bare `ln -sfn` into a real dir
# would silently create bin/bin instead of replacing the link.
for link in "$RUN_DIR/portal2/bin" "$RUN_DIR/portal2_linux"; do
  if [ -e "$link" ] && [ ! -L "$link" ]; then
    launch_error "Portal 2 could not start" "$link exists and is not a symlink; move it aside and retry."
    exit 1
  fi
done
# the engine reads retail's graphics card settings from bin, so bin is a folder of links
mkdir -p "$RUN_DIR/bin"
ln -sfn "$PKG_DIR/bin"/* "$STEAM_DIR/bin"/{dxsupport.cfg,dxsupport_mac.cfg,*.fgd} "$RUN_DIR/bin/"
# the libraries in bin look for third-party ones in ../lib
ln -sfn "$PKG_DIR/lib" "$RUN_DIR/lib"
ln -sfn "$PKG_DIR/portal2/bin" "$RUN_DIR/portal2/bin"
# Start the engine through the run dir: its base directory comes from the
# path it was started with, and launcher_main dlopens "bin/launcher.so"
# relative to the CWD, so both must be the run dir.
ln -sfn "$PKG_DIR/portal2_linux" "$RUN_DIR/portal2_linux"
printf '620\n' > "$RUN_DIR/steam_appid.txt"

# Persistent saves live in the user-data tree.
ln -sfn "$DATA_DIR/SAVE" "$RUN_DIR/portal2/SAVE"

# Symlink retail Steam top-level asset dirs (read-only), except
# platform/config: the engine writes InGameDialogConfig.vdf there
# (SetUserConfigFile), so a whole-dir symlink would write through to
# STEAM_DIR (the package's assets in a self-contained package, the
# install otherwise). Mirror platform/ like update/ below.
for d in portal2_dlc1 portal2_dlc2 sdk_content/maps/instances; do
  mkdir -p "$RUN_DIR/${d%/instances}"
  [ -e "$STEAM_DIR/$d" ] && link_files "$STEAM_DIR/$d" "$RUN_DIR/$d"
done
if [ -e "$STEAM_DIR/platform" ]; then
  mkdir -p "$RUN_DIR/platform/config"
  for item in "$STEAM_DIR/platform"/*; do
    [ -e "$item" ] || continue
    base="$(basename "$item")"
    case "$base" in config|shaders) continue ;; esac
    link_files "$item" "$RUN_DIR/platform/$base"
  done
  ln -sfn "$PKG_DIR/platform/shaders" "$RUN_DIR/platform/shaders"
  for item in "$STEAM_DIR/platform/config"/*; do
    [ -e "$item" ] || continue
    dest="$RUN_DIR/platform/config/${item##*/}"
    [ -e "$dest" ] || cp -R "$item" "$dest"
  done
fi

# Mirror retail's update/ tree: link the read-only payload, copy the files
# the game writes (cfg/video.txt etc., scripts, save), so the game never
# writes through to the Steam install and the settings persist here.
if [ -d "$STEAM_DIR/update" ]; then
  mkdir -p "$RUN_DIR/update/cfg" "$RUN_DIR/update/scripts" "$RUN_DIR/update/save"
  for item in "$STEAM_DIR/update"/*; do
    base="$(basename "$item")"
    case "$base" in
      cfg|scripts|save|glshaders.cfg) continue ;;
    esac
    link_files "$item" "$RUN_DIR/update/$base"
  done
  if [ -d "$STEAM_DIR/update/scripts/vscripts" ]; then
    link_files "$STEAM_DIR/update/scripts/vscripts" "$RUN_DIR/update/scripts/vscripts"
  fi
  for dir in cfg scripts save; do
    for item in "$STEAM_DIR/update/$dir"/*; do
      [ -e "$item" ] || continue
      base="$(basename "$item")"
      if [ "$dir" = "scripts" ] && [ "$base" = "vscripts" ]; then continue; fi
      dest="$RUN_DIR/update/$dir/$base"
      [ -e "$dest" ] || cp -R "$item" "$dest"
    done
  done
fi

# Symlink retail portal2/* assets (skip bin, cfg, SAVE and the
# other writable paths the engine owns in the run dir).
for item in "$STEAM_DIR/portal2"/*; do
  base="$(basename "$item")"
  case "$base" in
    bin|cfg|SAVE|save|screenshots|puzzles|stats.txt|voice_ban.dt|*.tmp|*.cache|*.log) continue ;;
  esac
  link_files "$item" "$RUN_DIR/portal2/$base"
done
# the Puzzle Maker writes its maps here, and a link would lead it to the installed copy's
[ ! -d "$RUN_DIR/portal2/maps/puzzlemaker" ] || find "$RUN_DIR/portal2/maps/puzzlemaker" -type l -delete

# The engine writes settings here. Never write through to the retail install.
if [ -d "$STEAM_DIR/portal2/cfg" ]; then
  for item in "$STEAM_DIR/portal2/cfg"/*; do
    [ -e "$item" ] || continue
    dest="$RUN_DIR/portal2/cfg/${item##*/}"
    [ -e "$dest" ] || cp -R "$item" "$dest"
  done
fi

cd "$RUN_DIR"
{
  echo "Retail content: $STEAM_DIR"
  echo "Settings seeded from: $STEAM_DIR/portal2/cfg"
  find . -type l -exec ls -ld {} +
} > "$DATA_DIR/runtime-links.txt"
# Fallback for the bundled closure; the binaries' $ORIGIN RUNPATHs are primary.
if [ -d "$PKG_DIR/lib" ]; then
  export LD_LIBRARY_PATH="$PKG_DIR/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
fi
trap 'launch_error "Portal 2 exited unexpectedly" "See $DATA_DIR/portal2.log for details."' ERR
# Run the game as our child (never exec) so a signal death can be collected
# and the launcher stays responsible for it. If this launcher dies while the
# game runs, kill the game instead of orphaning a headless process. The
# signal is re-raised after cleanup so the caller's exit status stays honest.
game_pid=""
watchdog_pid=""
status=0
# shellcheck disable=SC2154,SC2329  # game_pid/watchdog_pid/$1 are set/clobbered via traps; checkers cannot see indirect calls
forward_signal() {
  trap - TERM INT
  if [ -n "$game_pid" ]; then
    kill -KILL "$game_pid" 2>/dev/null || true
    wait "$game_pid" 2>/dev/null || true
  fi
  if [ -n "$watchdog_pid" ]; then
    kill "$watchdog_pid" 2>/dev/null || true
    wait "$watchdog_pid" 2>/dev/null || true
  fi
  kill -"$1" "$$"
}
trap 'forward_signal TERM' TERM
trap 'forward_signal INT' INT
set -- "$RUN_DIR/portal2_linux" -game portal2 "$@"
"$@" >> "$DATA_DIR/portal2.log" 2>&1 &
game_pid=$!
# While the game runs, reap this launcher promptly if its parent dies,
# instead of orphaning it. Capture $PPID here: inside the subshell it would
# still name this launcher's parent, but only while our own parent lives;
# once reparented it becomes 1, and `kill -0 1` fails for a non-root user
# (EPERM), so the loop exits either way. Polling beats PR_SET_PDEATHSIG,
# which is Linux-specific and needs prctl from C. `$$` inside the subshell
# still names the launcher (bash keeps the main shell's pid there).
launcher_parent=$PPID
( while kill -0 "$launcher_parent" 2>/dev/null; do sleep 1; done; kill -TERM "$$" ) &
watchdog_pid=$!
status=0
wait "$game_pid" || status=$?
trap - TERM INT
kill "$watchdog_pid" 2>/dev/null || true
wait "$watchdog_pid" 2>/dev/null || true
watchdog_pid=""
game_pid=""
exit "$status"
"""


SYSTEM_DYLIB_PREFIXES = ("/usr/lib/", "/System/", "/Library/Apple/")
BUNDLE_LIB_NAME = "lib"


def _otool(path, flag):
    return subprocess.run(["otool", flag, str(path)], capture_output=True, text=True, check=True).stdout


def _macho_deps(path):
    """Libraries a Mach-O loads; otool -L also prints the file's own install name first."""
    deps = [line.strip().split(" (")[0] for line in _otool(path, "-L").splitlines()[1:]]
    ids = {line.strip() for line in _otool(path, "-D").splitlines()[1:]}
    return [dep for dep in deps if dep not in ids]


def _macho_rpaths(path):
    rpaths = []
    lines = _otool(path, "-l").splitlines()
    for i, line in enumerate(lines):
        if line.strip() == "cmd LC_RPATH":
            for follow in lines[i + 1:i + 4]:
                if follow.strip().startswith("path "):
                    rpaths.append(follow.strip()[len("path "):].rsplit(" (offset", 1)[0])
                    break
    return rpaths


def _resolve_dep(dep, macho):
    """Absolute path for a load command, expanding @rpath/@loader_path/@executable_path."""
    if dep.startswith(("@loader_path/", "@executable_path/")):
        return macho.parent / dep.split("/", 1)[1]
    if not dep.startswith("@rpath/"):
        return Path(dep)
    name = dep.split("/", 1)[1]
    for rpath in _macho_rpaths(macho):
        if rpath.startswith(("@loader_path", "@executable_path")):
            base = macho.parent / rpath.split("/", 1)[1] if "/" in rpath else macho.parent
        else:
            base = Path(rpath)
        if (base / name).exists():
            return base / name
    return None


def _bundle_machos(bundle_game):
    tools = [bundle_game / "bin" / TARGETS[name]["output"].name for name in MAP_TOOL_TARGETS
             if TARGETS[name]["type"] == "exe"]
    return [p for p in [bundle_game / EXE_NAME, *tools, *sorted(bundle_game.rglob("*" + DLL_EXT))] if p.is_file()]


def _copy_thirdparty_libs(bundle_game):
    """Copy every non-system dylib the bundle links, transitively, into <bundle>/lib.

    Returns {bundled name: source} so the caller can rewrite the load commands. The copies still
    carry the ids that tools/libraries.py gave them, which is what makes resolution work.
    """
    lib_dir = bundle_game / BUNDLE_LIB_NAME
    machos = _bundle_machos(bundle_game)
    bundled = {p.name for p in machos}
    copies = {}
    # Resolve each copy's own dependencies from the source it came from: its @loader_path rpaths
    # still describe the folder it was built in, not the bundle's.
    queue = [(p, p) for p in machos]
    while queue:
        macho, source = queue.pop()
        for dep in _macho_deps(source):
            if dep.startswith(SYSTEM_DYLIB_PREFIXES):
                continue
            name = dep.rsplit("/", 1)[-1]
            if name in bundled:
                continue
            src = _resolve_dep(dep, source)
            if src is None or not src.is_file():
                print(f"  [ERROR] Cannot resolve {dep} referenced by {source.name}")
                return None
            lib_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src.resolve(), lib_dir / name)
            copies[name] = src.resolve()
            bundled.add(name)
            queue.append((lib_dir / name, src.resolve()))
    return copies


def _bundle_rpaths(macho, bundle_game):
    """The only rpaths a bundled Mach-O needs: enough to reach its own libs and lib/."""
    if macho.parent == bundle_game:
        return ["@executable_path", "@executable_path/bin", "@executable_path/lib"]
    if macho.parent == bundle_game / "bin":
        return ["@loader_path", "@loader_path/../lib"]
    if macho.parent == bundle_game / "portal2" / "bin":
        return ["@loader_path", "@loader_path/../../bin", "@loader_path/../../lib"]
    return ["@loader_path"]


def _relink_bundle(bundle_game):
    """Point every bundled Mach-O at @rpath and drop every other rpath."""
    def install_name_tool(*args):
        # Rewriting load commands invalidates the signatures install_name_tool warns about; the
        # bundle is signed again once every file is final.
        subprocess.run(["install_name_tool", *args], check=True, capture_output=True)

    lib_dir = bundle_game / BUNDLE_LIB_NAME
    for path in sorted(lib_dir.glob("*" + DLL_EXT)):
        install_name_tool("-id", "@rpath/" + path.name, str(path))
    for macho in _bundle_machos(bundle_game):
        for dep in _macho_deps(macho):
            if dep.startswith(SYSTEM_DYLIB_PREFIXES):
                continue
            name = dep.rsplit("/", 1)[-1]
            if dep != "@rpath/" + name:
                install_name_tool("-change", dep, "@rpath/" + name, str(macho))
        desired = _bundle_rpaths(macho, bundle_game)
        existing = _macho_rpaths(macho)
        for rpath in existing:
            if rpath not in desired:
                install_name_tool("-delete_rpath", rpath, str(macho))
        for rpath in desired:
            if rpath not in existing:
                install_name_tool("-add_rpath", rpath, str(macho))


def _hide_builder(bundle_game):
    """Replace this checkout's path in the binaries with one of the same length that names no account."""
    path = os.fsencode(ROOT)
    for macho in _bundle_machos(bundle_game):
        macho.write_bytes(macho.read_bytes().replace(path, b"." + b"/" * (len(path) - 1)))


def _sign_bundle(app_dir, bundle_game):
    """Ad-hoc sign the nested Mach-Os first, then the bundle that seals them."""
    for path in _bundle_machos(bundle_game):
        subprocess.run(["codesign", "--force", "-s", "-", str(path)], check=True, capture_output=True)
    subprocess.run(["codesign", "--force", "--deep", "-s", "-", str(app_dir)], check=True)


def _ship_crashcapture(bundle_game):
    """Bundle the crash-report collector the launcher runs after a game signal death.

    tools/crashcapture.py polls DiagnosticReports for the crashed game's pid,
    copies the report next to portal2.log under crashes/, and appends a
    readable backtrace (symbolicated with atos against the shipped binaries
    when the report itself has no symbol). It runs only on a signal death, so
    a clean exit never pays for it. Returns False on failure.
    """
    src = ROOT / "tools" / "crashcapture.py"
    if not src.is_file():
        print(f"  [ERROR] Missing {src}")
        return False
    try:
        compile(src.read_text(encoding="utf-8"), str(src), "exec")
    except SyntaxError as error:
        print(f"  [ERROR] {src} does not compile: {error}")
        return False
    shutil.copy2(src, bundle_game / "crashcapture.py")
    (bundle_game / "crashcapture.py").chmod(0o755)
    print(f"  Copied crashcapture.py -> {bundle_game / 'crashcapture.py'}")
    return True


def _record_missing_outputs():
    """Record build outputs the tree has but the manifest lacks.

    `python3 build_macos.py app` packages whatever is already in the
    build tree without building anything, so a tree built before
    provenance recording existed (the common case when only the app is
    rebuilt) has first-party outputs with no build record at all. The
    package join then reports them UNVERIFIED for the wrong reason --
    "never recorded", not "recorded and changed" -- and the physics
    provider, which resolves through the vphysics record's
    static_inputs, stays unknown.

    For each TARGETS output already present in the game tree with no
    record, synthesize the record record() would have written for the
    current bytes (see build_provenance.record_output). The link
    command is reconstructed from the target definition the same way
    build_target() builds it, so static_inputs names the archives the
    link actually consumed; build records from a real link always win
    and are never overwritten.
    """
    recorded = build_provenance.load_report()["targets"]
    # Two targets can share one output (vphysics and vphysics_jolt both
    # write bin/vphysics.dylib; only one of them built the bytes on
    # disk), and a record for either one already decides the output:
    # its hash either matches the bytes (the other target did not build
    # them -- synthesizing it would attribute the same bytes to the
    # wrong provider) or it does not (the bytes changed since that
    # link -- synthesizing the other target would fabricate a match).
    # Synthesize only outputs no recorded target claims, and only when
    # a single target can claim them. Two targets sharing one
    # unrecorded output is exactly the ambiguous case -- the record
    # cannot tell which of them built the bytes without having linked
    # it -- so it stays unrecorded and the package reports UNVERIFIED
    # rather than guessing a provider: naming either target in a build
    # records it at link time and resolves the provider.
    claimed = set()
    for target in recorded.values():
        if target.get("output"):
            claimed.add(Path(target["output"]).name)
    by_output = {}
    for name, cfg in TARGETS.items():
        if cfg["type"] not in ("dylib", "exe"):
            continue
        output = Path(cfg["output"])
        if output.parent not in (BIN_DIR, PORTAL2_BIN_DIR, GAME_DIR):
            continue
        if output.is_file():
            by_output.setdefault(output, []).append((name, cfg))
    for output, candidates in by_output.items():
        if output.name in claimed:
            continue
        missing = [(n, c) for n, c in candidates if n not in recorded]
        if not missing:
            continue
        if len(missing) != 1:
            print(f"  [record] {output.name}: multiple targets "
                  f"({', '.join(n for n, _ in missing)}) share this "
                  f"output and none has a build record; leaving it "
                  f"unrecorded rather than guessing a provider")
            continue
        name, cfg = missing[0]
        command = []
        for lib in cfg.get("libs", []):
            lib_cfg = TARGETS.get(lib, {})
            if lib == "interfaces":
                command.append(str(LIB_DIR / "libinterfaces.a"))
            elif lib_cfg.get("type") == "dylib":
                command.append(str(lib_cfg["output"]))
            elif (LIB_DIR / f"lib{lib}.a").is_file():
                command.append(str(LIB_DIR / f"lib{lib}.a"))
            elif lib_cfg.get("output") is not None and Path(lib_cfg["output"]).is_file():
                command.append(str(lib_cfg["output"]))
        if build_provenance.record_output(
                name, output, command, cfg.get("provider")):
            print(f"  [record] {name} (no prior build record; "
                  f"recorded from existing output)")


def _zip_bundle(app_dir):
    zip_path = app_dir.with_suffix(".zip")
    zip_path.unlink(missing_ok=True)
    subprocess.run(["ditto", "-c", "-k", "--keepParent", str(app_dir), str(zip_path)], check=True)
    print(f"  [OK] Zipped -> {zip_path}")


# --- Linux runtime packaging (the "app" target on Linux) -------------------
# Mirrors build_app()'s structure for ELF: copy exe + bin/ + portal2/bin/
# into a portable tree, bundle the complete non-system shared-library
# closure into lib/ and audit every DT_NEEDED. run.sh finds the game files in
# an install (PORTAL2_STEAM_DIR or Steam), or in assets/ in a self-contained
# package, and mirrors them into a writable user-data tree, the same run-dir
# contract the macOS launcher uses.
#
# System ABI boundary: these libraries stay on the target machine and are
# never bundled. The dynamic loader itself (ld-linux-*.so.*), glibc
# (libc/libm/libpthread/libdl/librt/libutil), and the OpenGL/X11 driver stack
# (libGL/libEGL/libOpenGL/libGLX/libxcb/libX11 and friends) must come from the
# system: bundling a private copy of any of them breaks other machines. The
# glibc floor is the build container's (Debian trixie); the audit records the
# exact versioned symbols each binary requires so the floor stays explicit.
# The display/video-input boundary is explicit, never a wildcard: libX11/
# libxcb/libXext are system, and the first-party display closure the real
# container run proved reaches into SDL2/VA-API (libXfixes, libXrender,
# libxcb-render, libxcb-dri3, libdrm, libxkbcommon, libva/libva-x11/libva-drm,
# libvdpau) stays on the system too, because those libraries talk to the
# host X server, DRM/KMS, keyboard, and GPU video drivers by ABI.
# Everything else (SDL2, freetype, fontconfig, libpng, zlib, bzip2,
# FFmpeg, libstdc++/libgcc_s as one consistent pair) is bundled under its SONAME.
# SDL loads the sound, window and controller libraries by name, from the system.

LINUX_SYSTEM_LIBS = frozenset({
    "libc.so.6", "libm.so.6", "libpthread.so.0", "libdl.so.2", "librt.so.1",
    "libutil.so.1", "libanl.so.1", "libresolv.so.2", "libnsl.so.1",
    "libcrypt.so.1", "libBrokenLocale.so.1",
    "libGL.so.1", "libGLU.so.1", "libEGL.so.1", "libOpenGL.so.0", "libGLX.so.0",
    "libGLESv1_CM.so.1", "libGLESv2.so.2", "libGLdispatch.so.0",
    "libwayland-client.so.0", "libwayland-cursor.so.0", "libwayland-egl.so.1",
    "libX11.so.6", "libX11-xcb.so.1", "libxcb.so.1", "libxcb-shm.so.0",
    "libxcb-randr.so.0", "libxcb-image.so.0", "libxcb-keysyms.so.1",
    "libxcb-util.so.1", "libxcb-xfixes.so.0", "libxcb-shape.so.0",
    "libXext.so.6", "libXau.so.6", "libXdmcp.so.6",
    "libXcursor.so.1", "libXi.so.6", "libXrandr.so.2", "libXss.so.1",
    "libXxf86vm.so.1", "libXinerama.so.1",
    # Explicit display/video additions the real container closure proved
    # (SDL2/VA-API chain). Each name is listed, never wildcarded, so an
    # unknown display dep still bundles/fails rather than hiding.
    "libXfixes.so.3", "libXrender.so.1", "libxcb-render.so.0",
    "libxcb-dri3.so.0", "libdrm.so.2", "libxkbcommon.so.0",
    "libva.so.2", "libva-x11.so.2", "libva-drm.so.2", "libvdpau.so.1",
})
LINUX_SYSTEM_LIB_PREFIXES = ("ld-linux-", "ld64.so.", "libGL.so", "libEGL.so",
                             "libOpenGL.so", "libGLX.so", "libGLESv", "libX11.so",
                             "libxcb.so")
# Libraries the engine loads by name at runtime, invisible to DT_NEEDED, that a
# package must carry. None are known for Linux today (what SDL2 loads belongs to
# the system; snd_dev_openal is excluded and vaudio_drmp3 loads nothing), so this
# stays empty; the closure walk consults it anyway, so a future module is bundled
# rather than silently missed. Empty here only records that no such load is
# known today; it cannot prove none exists, so a real launch through run.sh
# remains the check for dlopen-time loads this walk cannot see.
LINUX_DLOPEN_DEPS = {}
# Directory the build container's linker records in its cache for the target
# arch; non-system libraries are resolved here (and per-binary RUNPATH) only.
LINUX_TRIPLET_DIRS = {
    arch: [f"/usr/lib/{triplet}", f"/lib/{triplet}"]
    for arch, triplet in LINUX_TRIPLETS.items()
}
# ELF e_machine values (readelf -h): the arch gate for packaged binaries.
LINUX_ELF_MACHINES = {"arm64": 183, "x86_64": 62, "armhf": 40}  # EM_AARCH64, EM_X86_64, EM_ARM


def _elf_tool_argv(name):
    """argv prefix for an ELF inspection tool, or None when unavailable.

    Always a list of separate argv elements (never one combined
    xcrun+tool executable name). On a Linux host this is the host's tool. On macOS the
    system objdump/nm read ELF; there is no system readelf, so the readelf
    lookup falls back to llvm-readelf only and callers fall through to
    objdump when it is absent (an objdump must not masquerade as readelf:
    it does not accept -d/-V readelf flags).
    """
    found = shutil.which(name)
    if found:
        return [found]
    if IS_MACOS:
        if name == "readelf":
            found = shutil.which("llvm-readelf")
            if found:
                return [found]
            return None
        xcrun = shutil.which("xcrun")
        if xcrun:
            llvm_name = {"objdump": "llvm-objdump", "nm": "llvm-nm"}.get(name)
            if llvm_name:
                return [xcrun, llvm_name]
    return None


def _elf_run(args, path):
    """Run an ELF tool, returning stdout lines, or None with the reason."""
    proc = subprocess.run([*args, str(path)], capture_output=True, text=True)
    if proc.returncode != 0:
        return None, (proc.stderr.strip().splitlines() or [f"{args[0]} failed"])[0]
    return proc.stdout.splitlines(), None


def _elf_parse_dynamic(path):
    """(needed, soname, runpath, rpath, error) for one ELF file.

    One parser serves both real tool shapes because every path feeds it:
    GNU/LLVM readelf -d prints offset-first, parenthesized tags --
    ``0x0000000000000001 (NEEDED)  Shared library: [libtier0.so]`` --
    while objdump -p prints bare tags -- ``NEEDED  libtier0.so``. The tag
    is therefore the first token stripped of parentheses, skipping a
    leading ``0x...`` offset token; the value is the last token with
    ``[]`` stripped (objdump's bare value has none). This one parse()
    covers readelf success, the readelf-failure -> objdump fallback, and
    the no-readelf objdump-only path; the fallback previously fed objdump
    lines to a readelf-only "(NEEDED)" matcher and also parsed empty.
    """

    def parse(lines):
        needed, soname, runpath, rpath = [], None, [], []
        for line in lines:
            parts = line.split()
            if len(parts) < 2:
                continue
            tag = parts[0]
            if tag.startswith("0x") and len(parts) > 2:
                tag = parts[1]
            tag = tag.strip("()")
            value = parts[-1].strip("[]")
            if tag == "NEEDED":
                needed.append(value)
            elif tag == "SONAME":
                soname = value
            elif tag == "RUNPATH":
                runpath = value.split(":")
            elif tag == "RPATH":
                rpath = value.split(":")
        return needed, soname, runpath, rpath

    readelf = _elf_tool_argv("readelf")
    if readelf:
        lines, err = _elf_run([*readelf, "-d"], path)
        if lines is not None:
            return (*parse(lines), None)
        # readelf can fail on a non-ELF; fall through to objdump's verdict.
        objdump = _elf_tool_argv("objdump")
        if objdump:
            lines, err2 = _elf_run([*objdump, "-p"], path)
            if lines is not None:
                return (*parse(lines), None)
        return [], None, [], [], err
    objdump = _elf_tool_argv("objdump")
    if objdump:
        lines, err = _elf_run([*objdump, "-p"], path)
        if lines is None:
            return [], None, [], [], err
        return (*parse(lines), None)
    return [], None, [], [], f"no readelf/objdump available to inspect {path}"


def _elf_machine(path):
    """ELF header e_machine (u16 at offset 18), or None if not ELF."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(20)
    except OSError:
        return None
    if len(head) < 20 or head[:4] != b"\x7fELF":
        return None
    order = "little" if head[5] == 1 else "big"
    return int.from_bytes(head[18:20], order)


def _elf_dynsyms(path):
    """(strong_undefined, provided) dynamic symbols via nm -D, or (None, err).

    Strong undefineds keep their "@VERSION" suffix (bare name when the ref
    carries no version); provided keeps "name" / "name@@VERSION" entries for
    defined global/weak symbols. Tool failure is an error, never an empty
    set: an audit that cannot list symbols must fail closed.

    Defined IFUNC symbols print as lowercase "i" (glibc's memcpy/memmove/
    memset/memchr/strlen/gettimeofday @@GLIBC_2.17) even though they are
    global exports -- "i" is the IFUNC type letter, not a local binding --
    so "i" counts as provided alongside the uppercase defined letters.
    Defined STB_GNU_UNIQUE symbols print as lowercase "u" (libstdc+++
    locale facet ids such as collate<char>::id @@GLIBCXX_3.4.21) even
    though they are global-binding exports the loader binds against --
    "u" likewise counts as provided, version retained.
    Other lowercase defined letters stay excluded: in -D output they would
    be locals, which never satisfy a consumer.
    """
    nm = _elf_tool_argv("nm")
    if not nm:
        return None, f"no nm available to inspect {path}"
    proc = subprocess.run([*nm, "-D", str(path)], capture_output=True, text=True)
    if proc.returncode != 0:
        err = (proc.stderr.strip().splitlines() or [f"{nm[0]} -D failed"])[0]
        return None, f"{err} (inspecting {path})"
    strong, provided = set(), set()
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        kind, token = parts[-2], parts[-1]
        if kind == "U":
            strong.add(token)
        elif kind in ("i", "u") or kind.isupper() or kind == "W":
            provided.add(token)
    return (strong, provided), None


def _elf_undefined(path):
    """Strong undefined dynamic symbols of one ELF (kept for compatibility)."""
    result, err = _elf_dynsyms(path)
    return result[0] if result else set()


def _parse_readelf_version_needs(lines):
    """Version needs from real GNU/LLVM `readelf -V` output.

    Format per library (header and entries are separate lines)::

        Version needs section '...' contains N entry:
         0x0000: Version: 1 File: libc.so.6  Cnt: 2
         0x0010:   Name: GLIBC_2.34  Flags: none  Version: 3
         0x0020:   Name: GLIBC_2.17  Flags: none  Version: 2

    The version-definition block in the same output uses
    "Version definition section" / "File: <self>" / "Ver:" entries and
    carries no "Version:" entry header, so it never matches the
    header/Name arms below. Returns (needs, ver2lib) with names verbatim.
    """
    needs, ver2lib, current = [], {}, None
    for line in lines:
        # Header arm: "0x0000: Version: 1 File: libc.so.6  Cnt: 2". A Name
        # entry also contains "Version:" but never "File:", so this arm
        # must test File: and stay ahead of the entry arm.
        if "File:" in line and "Version:" in line and "Name:" not in line:
            file_part = line.split("File:", 1)[1]
            library = file_part.split()[0] if file_part.split() else ""
            if library:
                current = {"library": library, "versions": []}
                needs.append(current)
            continue
        # Entry arm: "0x0010: Name: GLIBC_2.34  Flags: none  Version: 3".
        # The index token after Name: is the version string; the trailing
        # Version: index is not. (Never require "Ver:" on this line.)
        if current is not None and "Name:" in line and "Version:" in line:
            name_part = line.split("Name:", 1)[1]
            ver = name_part.split()[0] if name_part.split() else ""
            if ver and ver not in current["versions"]:
                current["versions"].append(ver)
                ver2lib[ver] = current["library"]
    return needs, ver2lib


def _parse_version_references(lines):
    """Version needs from objdump -p "Version References:" output."""
    needs, ver2lib, current = [], {}, None
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("required from "):
            current = {"library": stripped[len("required from "):].rstrip(":").strip(),
                       "versions": []}
            needs.append(current)
        elif current is not None and stripped[:1].isdigit():
            ver = stripped.split()[-1]
            if ver and ver not in current["versions"]:
                current["versions"].append(ver)
                ver2lib[ver] = current["library"]
    return needs, ver2lib


def _elf_version_needs(path):
    """Version requirements [{library, versions}] plus a tool error.

    readelf -V where available; objdump -p "Version References:" otherwise
    (macOS has no readelf, and its objdump prints the same needs).
    Returns ([], None) only when a tool ran and found no needs; a missing
    or failing tool returns (needs-so-far, error) so callers fail closed.
    """
    ver2lib = {}
    readelf = _elf_tool_argv("readelf")
    if readelf:
        proc = subprocess.run([*readelf, "-V", str(path)], capture_output=True, text=True)
        if proc.returncode == 0:
            needs, ver2lib = _parse_readelf_version_needs(proc.stdout.splitlines())
            return needs, ver2lib, None
    objdump = _elf_tool_argv("objdump")
    if objdump:
        lines, err = _elf_run([*objdump, "-p"], path)
        if lines is None:
            return [], ver2lib, err
        needs, ver2lib = _parse_version_references(lines)
        return needs, ver2lib, None
    return [], ver2lib, f"no readelf/objdump available to inspect {path}"


def _canonical_symbol(token):
    """Canonical symbol token: provided "name@@VER" (default version) folds
    to consumer spelling "name@VER"; provided "name@VER" (single @,
    non-default) stays a distinct provided token. Bare names unchanged."""
    name, sep, ver = token.partition("@")
    if not sep:
        return token
    return f"{name}@{ver.lstrip('@')}"


def _symbol_provided(token, provided):
    """True when `token` (a strong-undefined spelling) is satisfied by a
    provider set holding raw nm tokens. A versioned consumer needs the
    same version provided (canonical @@ -> @) -- a bare provider never
    silently satisfies it. An unversioned consumer binds to any provider
    of the name (bare or versioned), as the loader would."""
    if token in provided or _canonical_symbol(token) in provided:
        return True
    name, sep, _ = token.partition("@")
    if sep:
        return _canonical_symbol(token) in {_canonical_symbol(p) for p in provided}
    return any(p.partition("@")[0] == name for p in provided)


def _elf_system_exports(lib_names):
    """Dynamic exports of resolved allowlisted system libraries.

    Resolves each name through _linux_library_dirs() and reads its defined
    symbols with the same nm -D the audit uses for packaged files. Returns
    ({names}, error): a system lib that is named by a DT_NEEDED/version need
    but cannot be found or read on the build host fails the audit closed --
    the audit never waves a symbol through on its version prefix alone.
    """
    exports, missing = set(), []
    for name in sorted(lib_names):
        found = next((d / name for d in _linux_library_dirs()
                      if (d / name).is_file()), None)
        if found is None:
            missing.append(name)
            continue
        result, err = _elf_dynsyms(found)
        if err:
            return set(), f"system library {name} ({found}): {err}"
        exports |= result[1]
    if missing:
        return set(), ("allowlisted system libraries not found on this host: "
                       + ", ".join(missing))
    return exports, None


def _is_system_linux_lib(name):
    return name in LINUX_SYSTEM_LIBS or name.startswith(LINUX_SYSTEM_LIB_PREFIXES)


def _linux_library_dirs(extra_dirs=(), extra_env=None):
    """Search dirs for a DT_NEEDED name: explicit, triplet, then /usr/lib."""
    dirs = [Path(d) for d in extra_dirs if d]
    dirs += [Path(d) for d in LINUX_TRIPLET_DIRS.get(ARCH, [])]
    dirs += [Path("/usr/lib"), Path("/lib")]
    env = os.environ if extra_env is None else extra_env
    ld = env.get("PORTAL2_LINUX_LIBDIRS", "")
    dirs += [Path(d) for d in ld.split(":") if d]
    return dirs


def _linux_bundle_rpath(dest_dir, bundle_root):
    """RUNPATH for one packaged ELF: lib/ plus its first-party provider dirs.

    ``bin/*.so`` and ``portal2/bin/*.so`` need ``$ORIGIN`` (same dir) and
    ``$ORIGIN/../bin`` (sibling bin dir) so a DT_NEEDED first-party name
    resolves to the packaged copy in ``bin/`` -- after _linux_copy_closure
    stops duplicating those providers into ``lib/`` -- plus the depth-only
    reach to ``lib/`` for bundled third-party copies. The exe keeps the
    depth-only reach plus ``$ORIGIN/bin`` for its launcher/tier0 needs.
    """
    rel = dest_dir.relative_to(bundle_root)
    depth = len(rel.parts)  # "" (root) -> 0, bin -> 1, portal2/bin -> 2
    if depth == 0:
        return "$ORIGIN/lib:$ORIGIN/bin"
    if depth == 1:
        return "$ORIGIN:$ORIGIN/../lib"
    return "$ORIGIN:$ORIGIN/../bin:$ORIGIN/../../lib"


def _linux_copy_closure(pkg_dir, errors, resolved):
    """Copy the transitive non-system closure into pkg_dir/lib.

    Walks the packaged exe and every .so with readelf -d, resolving each
    DT_NEEDED through the source's own RUNPATH/RPATH (with $ORIGIN expanded
    against the source file) and then the target triplet dirs. System-ABI
    libraries are skipped; anything else that cannot be resolved fails the
    package (errors grows, like macOS's _copy_thirdparty_libs returning
    None) instead of shipping a tree that will not load elsewhere. Copies
    land under their SONAME (falling back to the file name). `resolved`
    records {needed: {from, soname, source}} for the audit manifest.

    A DT_NEEDED name (or the SONAME of the file it would resolve to) that a
    packaged ELF already provides -- exe, bin/*.so, portal2/bin/*.so -- is
    satisfied by that packaged file and never copied into lib/: relinking
    with $ORIGIN reaches bin/ (see _linux_bundle_rpath), so one file serves
    both the DT_NEEDED lookup and launcher_main's dlopen("bin/launcher.so")
    instead of two distinct files sharing one SONAME. An external file that
    carries a packaged SONAME with different bytes is a conflict and fails
    closed below, never a silent skip.
    """
    lib_dir = pkg_dir / BUNDLE_LIB_NAME
    bundled = {}

    def bundle_name(path):
        _, soname, _, _, _ = _elf_parse_dynamic(path)
        return soname or path.name

    # Packaged providers keyed by file name and by SONAME. A parse error
    # here fails the package: a provider we cannot read cannot satisfy.
    packaged = {}
    packaged_sonames = {}
    for path in _linux_bundle_elfs(pkg_dir):
        _, soname, _, _, err = _elf_parse_dynamic(path)
        if err:
            errors.append(f"{path}: {err}")
            continue
        packaged[path.name] = path
        if soname:
            packaged_sonames[soname] = path

    def packaged_provider(name, found):
        """Packaged path satisfying `name` via `found`, or None.

        `found` is the file this consumer's search path reaches for the
        DT_NEEDED. Packaged file-name hits satisfy directly; a packaged
        SONAME hit satisfies only when the external file is byte-identical
        to the packaged copy (same file reached in the package tree, or
        same contents). Different contents under a packaged SONAME return
        the packaged path flagged by the caller as a conflict: the bytes
        differ, so shipping either silently would load the wrong library.
        """
        direct = packaged.get(name)
        if direct is not None:
            return direct, direct.resolve() == found.resolve()
        by_soname_name = packaged_sonames.get(name)
        if by_soname_name is not None:
            return by_soname_name, by_soname_name.resolve() == found.resolve()
        found_soname = bundle_name(found)
        by_found_soname = packaged_sonames.get(found_soname)
        if by_found_soname is None:
            return None, True
        if by_found_soname.resolve() == found.resolve():
            return by_found_soname, True
        digest = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
        return by_found_soname, digest(by_found_soname) == digest(found.resolve())

    queue = []
    for src in _linux_bundle_elfs(pkg_dir):
        queue.append((src, src))
    seen = set()
    while queue:
        target, source = queue.pop()
        if target in seen:
            continue
        seen.add(target)
        needed, _, runpath, rpath, err = _elf_parse_dynamic(source)
        if err:
            errors.append(f"{source}: {err}")
            continue
        search = []
        for entry in runpath + rpath:
            if entry.startswith("$ORIGIN"):
                rest = entry[len("$ORIGIN"):].lstrip("/")
                search.append(source.parent / rest if rest else source.parent)
            elif entry:
                search.append(Path(entry))
        search += _linux_library_dirs()
        for dep in needed + LINUX_DLOPEN_DEPS.get(source.name, []):
            name = dep.rsplit("/", 1)[-1] if "/" in dep else dep
            if _is_system_linux_lib(name):
                resolved.setdefault(name, {"system": True, "from": []})
                resolved[name]["from"].append(str(target.relative_to(pkg_dir)))
                continue
            if name in bundled:
                # Re-resolve through this consumer's own search path: the
                # same DT_NEEDED name may reach a different file (different
                # RUNPATH order) whose SONAME maps to the same bundled dest.
                # Identical bytes share; differing bytes fail closed below
                # via the dest-exists hash compare, never silently.
                again = next((base / name for base in search
                              if (base / name).is_file()
                              and not _is_system_linux_lib((base / name).name)), None)
                if again is None or again.resolve() == bundled[name]:
                    resolved.setdefault(name, {"from": []})
                    resolved[name]["from"].append(str(target.relative_to(pkg_dir)))
                    continue
                found = again
            else:
                found = None
                for base in search:
                    cand = base / name
                    if cand.is_file() and not _is_system_linux_lib(cand.name):
                        found = cand
                        break
            if found is None:
                errors.append(
                    f"unresolved DT_NEEDED {dep} referenced by "
                    f"{target.relative_to(pkg_dir)} (searched: "
                    + ", ".join(str(d) for d in search) + ")")
                continue
            provider, agrees = packaged_provider(name, found)
            if provider is not None:
                if not agrees:
                    errors.append(
                        f"SONAME collision for {name}: packaged "
                        f"{provider.relative_to(pkg_dir)} already provides "
                        f"it but {target.relative_to(pkg_dir)} needs "
                        f"{found.resolve()} (differing contents)")
                    continue
                entry = resolved.setdefault(name, {"packaged": str(
                    provider.relative_to(pkg_dir)), "from": []})
                entry["from"].append(str(target.relative_to(pkg_dir)))
                continue
            dest_name = bundle_name(found)
            dest = lib_dir / dest_name
            lib_dir.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                # Same SONAME reached again via a different search path:
                # identical bytes are sharing, different bytes are a silent
                # wrong-library collision. Fail loud instead of keeping the
                # first copy and dropping the second's dependencies.
                digest = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
                if digest(dest) != digest(found.resolve()):
                    errors.append(
                        f"SONAME collision for {dest_name}: {dest} already holds "
                        f"{bundled.get(dest_name)} but {target.relative_to(pkg_dir)} "
                        f"needs {found.resolve()} (differing contents)")
                    continue
            else:
                shutil.copy2(found.resolve(), dest)
            dest.chmod(dest.stat().st_mode | 0o755)
            bundled[dest_name] = found.resolve()
            bundled[name] = found.resolve()
            entry = resolved.setdefault(name, {"bundled_as": dest_name, "from": []})
            entry.setdefault("bundled_as", dest_name)
            entry["from"].append(str(target.relative_to(pkg_dir)))
            queue.append((dest, found.resolve()))
    return bundled


def _linux_bundle_elfs(pkg_dir):
    """Every ELF the package ships: exe + map tools + bin/*.so + portal2/bin/*.so."""
    tools = [pkg_dir / "bin" / TARGETS[name]["output"].name for name in MAP_TOOL_TARGETS
             if TARGETS[name]["type"] == "exe"]
    out = [p for p in [pkg_dir / EXE_NAME, *tools] if p.is_file()]
    for sub in ("bin", "portal2/bin"):
        out += sorted(p for p in (pkg_dir / sub).glob("*" + DLL_EXT) if p.is_file())
    return out


def _linux_bundled_libs(pkg_dir):
    """Bundled third-party libs in lib/, keyed by SONAME file name.

    Copies land under their SONAME (libSDL2-2.0.so.0, libavcodec.so.61, ...),
    so discovery must glob "*.so*", never "*.so": a bare "*.so" misses every
    versioned SONAME and the audit would flag correct bundles as missing.
    """
    lib_dir = pkg_dir / BUNDLE_LIB_NAME
    if not lib_dir.is_dir():
        return []
    return sorted(p for p in lib_dir.glob("*" + DLL_EXT + "*") if p.is_file())


def _linux_audit(pkg_dir, resolved, tool_errors):
    """Audit the packaged tree; returns (failures, audit dict).

    Checks, per packaged ELF (first-party and bundled lib/ alike): the file
    is ELF for the target arch; every DT_NEEDED is bundled, provided by
    another packaged ELF, or on the documented system allowlist; each
    bundled copy's SONAME matches its file name; no RUNPATH/RPATH still
    points at a build-machine path; and every strong undefined symbol has a
    real provider -- a packaged/bundled dynamic export, or an export of a
    resolved allowlisted system library named by a file's DT_NEEDED or
    version needs (unversioned providers such as libGL/libX11 have no
    version needs to name them by).
    Weak undefineds may legally remain unresolved. A version suffix alone
    (GLIBC_/CXXABI/UUID_1.0/...) never excuses a symbol: without a real
    provider the audit fails closed, as does any ELF-tool failure.
    """
    failures = []
    notes = []
    bundled_paths = _linux_bundled_libs(pkg_dir)
    bundled = {p.name for p in bundled_paths}
    provided = {p.name for p in _linux_bundle_elfs(pkg_dir)} | bundled
    expected_machine = LINUX_ELF_MACHINES.get(ARCH)
    binaries = {}
    # First pass: dynamic exports + version needs for every shipped ELF, so
    # the symbol audit can validate strong undefineds against real providers
    # (packaged/bundled exports, or exports of resolved allowlisted system
    # libraries). Weak undefineds may legally remain unresolved and are
    # never looked up. A version suffix alone proves nothing.
    dynsyms, verneeds = {}, {}
    for path in _linux_bundle_elfs(pkg_dir) + bundled_paths:
        result, err = _elf_dynsyms(path)
        if err:
            failures.append(f"{path.relative_to(pkg_dir)}: {err}")
            continue
        dynsyms[path] = result
        needs, ver2lib, verr = _elf_version_needs(path)
        if verr:
            failures.append(f"{path.relative_to(pkg_dir)}: {verr}")
            continue
        verneeds[path] = (needs, ver2lib)
    packaged_exports = set()
    packaged_canonical = set()
    packaged_names = set()
    for strong, defined in dynsyms.values():
        packaged_exports |= defined
        packaged_canonical |= {_canonical_symbol(p) for p in defined}
        packaged_names |= {p.partition("@")[0] for p in defined}
    system_libs_needed = {lib for needs, _ in verneeds.values()
                          for entry in needs for lib in [entry["library"]]
                          if _is_system_linux_lib(lib)}
    # Unversioned DT_NEEDED-only providers (libGL.so.1 carries no version
    # needs; SDL2's libX11.so.6 exports are bare) never appear above. The
    # closure walk already resolved them as system entries, so union those
    # in -- otherwise their exports never load and every consumer symbol
    # falsely fails the audit.
    system_libs_needed |= {
        name for name, entry in (resolved or {}).items()
        if isinstance(entry, dict) and entry.get("system")
        and _is_system_linux_lib(name)}
    system_exports, sys_err = _elf_system_exports(system_libs_needed)
    if sys_err:
        failures.append(sys_err)
    system_canonical = {_canonical_symbol(p) for p in system_exports}
    system_names = {p.partition("@")[0] for p in system_exports}
    # Bundled lib/ entries get the same per-file checks as first-party ELFs
    # (arch, DT_NEEDED, build-machine RUNPATH): a wrong-arch or
    # dependency-broken bundled copy must fail here, not at dlopen.
    for path in _linux_bundle_elfs(pkg_dir) + bundled_paths:
        rel = str(path.relative_to(pkg_dir))
        machine = _elf_machine(path)
        if machine is None:
            failures.append(f"{rel}: not an ELF file")
            continue
        if expected_machine is not None and machine != expected_machine:
            failures.append(
                f"{rel}: ELF e_machine {machine}, expected {expected_machine} "
                f"for {ARCH}")
        needed, soname, runpath, rpath, err = _elf_parse_dynamic(path)
        if err:
            failures.append(f"{rel}: {err}")
            continue
        for dep in needed:
            name = dep.rsplit("/", 1)[-1]
            if name in provided or name in bundled:
                continue
            if _is_system_linux_lib(name):
                continue
            failures.append(f"{rel}: DT_NEEDED {dep} is neither bundled nor system")
        for entry in runpath + rpath:
            if entry.startswith(("/home/", "/Users/", "/opt/homebrew",
                                  "/tmp/", "/build")) and \
                    not entry.startswith(str(pkg_dir)):
                failures.append(f"{rel}: build-machine RUNPATH entry {entry}")
        strong, _defined = dynsyms.get(path, (set(), set()))
        needs, ver2lib = verneeds.get(path, ([], {}))
        unresolved = []
        for token in sorted(strong):
            name, _, ver = token.partition("@")
            ver = ver.lstrip("@") or None
            # Canonical match: provided name@@VER satisfies consumer
            # name@VER; a bare provider never satisfies a versioned
            # consumer. An unversioned consumer binds to any provider
            # of the name.
            if token in packaged_exports \
                    or _canonical_symbol(token) in packaged_canonical \
                    or (ver is None and name in packaged_names) \
                    or token in system_exports \
                    or _canonical_symbol(token) in system_canonical \
                    or (ver is None and name in system_names):
                continue
            lib = ver2lib.get(ver) if ver else None
            if lib is not None and _is_system_linux_lib(lib) \
                    and (token in system_exports
                         or _canonical_symbol(token) in system_canonical):
                continue
            unresolved.append(token)
        if unresolved:
            failures.append(
                f"{rel}: {len(unresolved)} strong undefined symbol(s) with no "
                f"packaged/bundled/system provider (first: {unresolved[0]})")
        binaries[rel] = {
            "elf_machine": machine,
            "soname": soname,
            "needed": needed,
            "runpath": runpath,
            "rpath": rpath,
            "version_needs": needs,
            "undefined_symbols": sorted(strong),
            "unresolved_symbols": unresolved,
        }
    for name in sorted(bundled):
        _, soname, _, _, err = _elf_parse_dynamic(pkg_dir / BUNDLE_LIB_NAME / name)
        if err:
            failures.append(f"lib/{name}: {err}")
        elif soname and soname != name:
            failures.append(f"lib/{name}: SONAME is {soname}, expected {name}")
    for err in tool_errors:
        # Resolution failures already failed the closure walk; keep them out
        # of the audit's own list so each problem appears once.
        pass
    audit = {
        "arch": ARCH,
        "system_allowlist": sorted(LINUX_SYSTEM_LIBS),
        "system_prefixes": list(LINUX_SYSTEM_LIB_PREFIXES),
        "resolved": resolved,
        "binaries": binaries,
        "notes": notes,
    }
    return failures, audit


def _linux_relink(pkg_dir, patchelf):
    """Set per-depth $ORIGIN RUNPATHs (and SONAMEs) on the packaged ELFs.

    Bundled lib/ copies reach first-party providers in bin/ -- and, via
    $ORIGIN itself, their bundled peers -- so a bundled copy whose
    DT_NEEDED names a packaged bin/ ELF loads the shipped file instead
    of failing. First-party ELFs get _linux_bundle_rpath's reach.
    """
    for path in _linux_bundled_libs(pkg_dir):
        _, soname, _, _, _ = _elf_parse_dynamic(path)
        if soname != path.name:
            subprocess.run([patchelf, "--set-soname", path.name, str(path)],
                           check=True, capture_output=True)
        subprocess.run([patchelf, "--set-rpath",
                        "$ORIGIN:$ORIGIN/../bin:$ORIGIN/../portal2/bin",
                        str(path)], check=True, capture_output=True)
    for path in _linux_bundle_elfs(pkg_dir):
        rpath = _linux_bundle_rpath(path.parent, pkg_dir)
        subprocess.run([patchelf, "--set-rpath", rpath, str(path)],
                       check=True, capture_output=True)


def _linux_tarball(pkg_dir):
    """<package>.tar.gz beside the package dir (and a zip).

    The zip goes through stdlib zipfile, never the external `zip` binary:
    the tools/linux container ships no `zip`, and shelling out crashed the
    final packaging step there with FileNotFoundError after the tarball
    had already been written.
    """
    import tarfile
    import zipfile
    tar_path = pkg_dir.with_name(pkg_dir.name + ".tar.gz")
    if tar_path.exists():
        tar_path.unlink()
    with tarfile.open(tar_path, "w:gz") as tar:
        tar.add(pkg_dir, arcname=pkg_dir.name)
    zip_path = pkg_dir.with_name(pkg_dir.name + ".zip")
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(pkg_dir.rglob("*")):
            if path.is_file() and not path.is_symlink():
                zf.write(path, str(path.relative_to(pkg_dir.parent)))
    print(f"  [OK] Tarball -> {tar_path}")
    print(f"  [OK] Zip -> {zip_path}")


def copy_map_tools(folder):
    """Put the map tools where the Puzzle Maker starts them."""
    for name in MAP_TOOL_TARGETS:
        shutil.copy2(TARGETS[name]["output"], folder)


def build_linux_app(game_files=None, archive=False):
    """Package the Linux build, with a copy of these game files or without any."""
    version = f"linux-{ARCH}"
    pkg_dir = package.folder(version, game_files)
    exe_src = GAME_DIR / EXE_NAME
    if not exe_src.is_file():
        print(f"Missing {GAME_DIR / EXE_NAME}. Build first with: "
              f"python3 build_macos.py --platform linux --arch {ARCH} all app")
        return False
    patchelf = shutil.which("patchelf")
    if not patchelf:
        print("  [ERROR] patchelf not found on PATH; install it (Debian: "
              "apt install patchelf) so the package RUNPATHs can be set")
        return False
    print(f"\n=== Packaging Linux runtime: {pkg_dir} ===")
    if pkg_dir.exists():
        shutil.rmtree(pkg_dir)
    (pkg_dir / "bin").mkdir(parents=True, exist_ok=True)
    (pkg_dir / "portal2" / "bin").mkdir(parents=True, exist_ok=True)

    shutil.copy2(exe_src, pkg_dir / EXE_NAME)
    for src_dir, dst_dir in [(BIN_DIR, pkg_dir / "bin"),
                             (PORTAL2_BIN_DIR, pkg_dir / "portal2" / "bin")]:
        for f in src_dir.glob("*" + DLL_EXT):
            shutil.copy2(f, dst_dir / f.name)
    copy_map_tools(pkg_dir / "bin")

    # Fail loud on a missing game module instead of shipping a tree whose
    # remaining files happen to resolve. Expected set: deduped dylib outputs
    # of TARGETS under bin/ and portal2/bin/ that belong to `all` (a name
    # only an optional, not_in_all provider produces, e.g. a Jolt-only
    # vphysics, is not required; vphysics.so itself is, via IVP).
    expected = {}
    for _name, _t in TARGETS.items():
        if _t.get("type") != "dylib" or _t.get("not_in_all"):
            continue
        _out = _t.get("output")
        if _out is None or _out.parent not in (BIN_DIR, PORTAL2_BIN_DIR):
            continue
        expected[_out.name] = (pkg_dir / "bin" / _out.name
                               if _out.parent == BIN_DIR
                               else pkg_dir / "portal2" / "bin" / _out.name)
    missing = [str(p.relative_to(pkg_dir)) for p in sorted(expected.values())
               if not p.is_file()]
    if missing:
        for name in missing:
            print(f"  [ERROR] Missing required game output: {name}")
        print("  [ERROR] Linux package incomplete; refusing to ship it")
        return False

    shutil.copytree(GAME_DIR / "platform/shaders", pkg_dir / "platform/shaders")

    script = pkg_dir / "run.sh"
    script.write_text(launcher(game_files))
    script.chmod(0o755)

    errors, resolved = [], {}
    copies = _linux_copy_closure(pkg_dir, errors, resolved)
    if not prebuilt.complain("linux-package", "the package", [library_name(str(p)) for p in copies.values()]):
        errors.append("the package holds a prebuilt file that is not allowed")
    if errors:
        for err in errors:
            print(f"  [ERROR] {err}")
        print("  [ERROR] Linux package incomplete; refusing to ship it")
        return False

    # Provenance transform chain: record every shipped ELF's built hash
    # (pre-patchelf) keyed by its package-relative path BEFORE relinking,
    # so package_linux can join first-party outputs to their build
    # records by recorded output path/basename and report the shipped
    # (post-patchelf) hash alongside the built one. Bundled third-party
    # copies have no build record; they stay UNVERIFIED. The audit below
    # remains the correctness gate.
    transforms = {}
    for _src in _linux_bundle_elfs(pkg_dir) + _linux_bundled_libs(pkg_dir):
        transforms[str(_src.relative_to(pkg_dir))] = \
            build_provenance.file_sha(_src)
    _linux_relink(pkg_dir, patchelf)
    build_provenance.package_linux(pkg_dir, transforms=transforms)

    failures, audit = _linux_audit(pkg_dir, resolved, errors)
    audit_path = pkg_dir / "linux-deps-audit.json"
    audit_path.write_text(json.dumps(audit, indent=2) + "\n")
    if failures:
        for failure in failures:
            print(f"  [ERROR] {failure}")
        print(f"  [ERROR] Dependency audit failed; see {audit_path}")
        return False
    for note in audit["notes"]:
        print(f"  [WARN] {note}")

    bundled_count = len(_linux_bundled_libs(pkg_dir))
    if not package.check_builder(pkg_dir, pkg_dir.rglob("*")):
        return False
    print(f"  [OK] Packaged -> {pkg_dir} ({bundled_count} third-party .so bundled)")
    print(f"  [OK] Audit -> {audit_path}")
    if game_files:
        package.add_game_files(game_files, pkg_dir, "assets")
    if archive:
        _linux_tarball(pkg_dir)
    package.report(version, game_files)
    return True


def install_shaders(game_dir, jobs):
    """Compile the shaders that changed and copy them all into a game folder."""
    if subprocess.run([sys.executable, str(ROOT / "tools/shaders/build.py"), "-j", str(jobs)]).returncode:
        return False
    platform_dir = game_dir / "platform"
    # older versions of start-test.sh linked this whole folder into the Steam install
    if platform_dir.is_symlink():
        retail = platform_dir.resolve()
        platform_dir.unlink()
        platform_dir.mkdir()
        for item in retail.iterdir():
            (platform_dir / item.name).symlink_to(item)
    if (platform_dir / "shaders").is_symlink():
        (platform_dir / "shaders").unlink()
    shutil.rmtree(platform_dir / "shaders", ignore_errors=True)
    shutil.copytree(ROOT / "build_shaders/platform/shaders", platform_dir / "shaders")
    return True


def build_app(game_files=None, archive=False):
    """Package the Mac build, with a copy of these game files or without any."""
    exe_src = GAME_DIR / EXE_NAME
    if not exe_src.is_file():
        print(f"Missing {GAME_DIR / EXE_NAME}. Build first with: python3 build_macos.py all app")
        return False

    app_dir = package.folder("mac", game_files)
    contents = app_dir / "Contents"
    macos_dir = contents / "MacOS"
    res_dir = contents / "Resources"
    bundle_game = res_dir / "game"

    print(f"\n=== Packaging macOS app: {app_dir} ===")
    if app_dir.exists():
        shutil.rmtree(app_dir)
    (bundle_game / "bin").mkdir(parents=True, exist_ok=True)
    (bundle_game / "portal2" / "bin").mkdir(parents=True, exist_ok=True)
    macos_dir.mkdir(parents=True, exist_ok=True)

    shutil.copy2(exe_src, bundle_game / EXE_NAME)
    for src_dir, dst_dir in [(BIN_DIR, bundle_game / "bin"), (PORTAL2_BIN_DIR, bundle_game / "portal2" / "bin")]:
        for f in src_dir.glob("*" + DLL_EXT):
            shutil.copy2(f, dst_dir / f.name)
    copy_map_tools(bundle_game / "bin")

    shutil.copytree(GAME_DIR / "platform/shaders", bundle_game / "platform/shaders")

    # every icon is Valve's, so only a package with game files has one
    icon_plist = "\t<key>CFBundleIconFile</key>\n\t<string>Portal 2</string>\n" if game_files else ""

    (contents / "Info.plist").write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
\t<key>CFBundleName</key>
\t<string>Portal 2</string>
\t<key>CFBundleDisplayName</key>
\t<string>Portal 2</string>
\t<key>CFBundleIdentifier</key>
\t<string>com.valvesoftware.portal2.arm64</string>
\t<key>CFBundleVersion</key>
\t<string>1.0</string>
\t<key>CFBundleShortVersionString</key>
\t<string>1.0</string>
\t<key>CFBundlePackageType</key>
\t<string>APPL</string>
\t<key>CFBundleExecutable</key>
\t<string>Portal 2</string>
{icon_plist}\t<key>LSMinimumSystemVersion</key>
\t<string>{os.environ["MACOSX_DEPLOYMENT_TARGET"]}</string>
\t<key>NSHighResolutionCapable</key>
\t<true/>
</dict>
</plist>
""")

    script = macos_dir / "Portal 2"
    script.write_text(launcher(game_files))
    script.chmod(0o755)
    shutil.copy2(ROOT / "tools/fonts.conf", bundle_game)

    if not _ship_crashcapture(bundle_game):
        return False

    copies = _copy_thirdparty_libs(bundle_game)
    if copies is None:
        return False
    if not prebuilt.complain("mac-package", "the app", [library_name(str(p)) for p in copies.values()]):
        return False
    # Provenance transform chain (mirror of build_linux_app): record
    # every bundled Mach-O's built hash BEFORE the install_name_tool
    # relink and ad-hoc signing rewrite their bytes, plus any missing
    # build records for outputs already in the tree, so package() can
    # join shipped bytes to build records by recorded output
    # path/basename and keep both hashes plus the transform. package()
    # runs after signing: the manifest must hash the shipped bytes and
    # be sealed by the bundle signature (Resources/ is sealed), so a
    # manifest written before signing would fail codesign verification
    # and would describe pre-relink bytes, not what ships.
    _record_missing_outputs()
    transforms = {}
    for _src in _bundle_machos(bundle_game):
        transforms[str(_src.relative_to(bundle_game))] = \
            build_provenance.file_sha(_src)
    _relink_bundle(bundle_game)
    _hide_builder(bundle_game)
    _sign_bundle(app_dir, bundle_game)
    build_provenance.package(res_dir, transforms=transforms)
    if not package.check_builder(app_dir, app_dir.rglob("*")):
        return False
    # package() sealed a manifest over the signed bundle, which
    # invalidates the bundle signature. Re-sign so the shipped bundle
    # verifies; the manifest bytes do not change (only the
    # _CodeSignature/CodeResources seal is refreshed), so the hashes
    # package() recorded stay exact for the shipped files.
    if game_files:
        package.add_game_files(game_files, app_dir, "Contents/Resources/game/assets")
        shutil.copy2(bundle_game / "assets/portal2/resource/game.icns", res_dir / "Portal 2.icns")
    _sign_bundle(app_dir, bundle_game)
    print(f"  [OK] Packaged -> {app_dir} ({len(copies)} third-party dylibs bundled, ad-hoc signed)")
    if archive:
        _zip_bundle(app_dir)
    package.report("mac", game_files)
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("targets", nargs="*", default=["tier0"])
    parser.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 8)
    parser.add_argument("-f", "--force", action="store_true")
    parser.add_argument("--polished", action="store_true",
                        help="define PORTAL2_POLISHED, which adds to what retail does. Add -f after switching")
    parser.add_argument("--opt", action="store_true", help="Build optimized (-O3 -gline-tables-only plus host-native tuning)")
    parser.add_argument(
        "--platform",
        choices=["macos", "linux"],
        default=None,
        help="Target platform (default: auto-detected from the host OS)",
    )
    parser.add_argument(
        "--arch",
        choices=["arm64", "x86_64", "armhf"],
        default=None,
        help="Target architecture (default: build host arch; "
        "linux x86_64 and armhf outputs go to build_linux_<arch>/)",
    )
    parser.add_argument(
        "--self-contained",
        metavar="ASSETS",
        type=Path,
        help="with the app target: put the game files into the package, from tools/assets.py's archive "
        "or its unpacked folder. Without this, the package holds none and needs an installed Portal 2",
    )
    parser.add_argument("--zip", action="store_true",
                        help="with the app target: also zip the package, and on Linux make a .tar.gz")
    args = parser.parse_args()

    if args.self_contained:
        if "app" not in args.targets:
            parser.error("--self-contained only applies to the app target")
        package.check_source(args.self_contained,
                             package.folder("mac" if IS_MACOS else f"linux-{ARCH}", args.self_contained))

    if IS_MACOS and ARCH != "arm64":
        parser.error(f"--arch {ARCH} is not supported for macOS; "
                     f"use --platform linux --arch {ARCH}")
    if ARCH not in LINUX_TRIPLETS:
        parser.error(f"unsupported target architecture: {ARCH!r} "
                     f"(expected one of {', '.join(LINUX_TRIPLETS)})")

    if args.polished:
        BASE_DEFINES.append("PORTAL2_POLISHED")

    if args.opt:
        if ARCH != HOST_ARCH:
            parser.error("--opt requires the host architecture (target "
                         f"{ARCH} != host {HOST_ARCH}); native tuning would lie")
        COMMON_CFLAGS[:] = [c for c in COMMON_CFLAGS if c not in ("-O1", "-g")]
        at = 4 if IS_MACOS else 1  # after the target flags
        if IS_LINUX and ARCH == "x86_64":
            # Clang rejects -mcpu=native on x86_64. Drop the nocona/core2
            # baseline so the native -march/-mtune are the only tuning flags
            # (keeping them would let the later baseline win).
            COMMON_CFLAGS[:] = [c for c in COMMON_CFLAGS
                                if c not in LINUX_ARCH_FLAGS["x86_64"]]
            native_tuning = ["-march=native", "-mtune=native"]
        else:
            native_tuning = ["-mcpu=native"]
        COMMON_CFLAGS[at:at] = [*native_tuning, "-O3", "-gline-tables-only"]

    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    LIB_DIR.mkdir(parents=True, exist_ok=True)
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    PORTAL2_BIN_DIR.mkdir(parents=True, exist_ok=True)

    build_app_bundle = "app" in args.targets
    raw_targets = [t for t in args.targets if t != "app"]
    # Depth-first, prerequisites first, so a target always builds after what it links
    # (map_tools -> vbsp -> materialsystem -> togl). Group targets (map_tools) are expanded
    # but never built themselves.
    target_list = []

    def add(t):
        if t in target_list:
            return
        for dep in TARGET_PREREQS.get(t, ()):
            add(dep)
        target_list.append(t)

    if "all" in raw_targets:
        target_list += [t for t in TARGETS if not TARGETS[t].get("not_in_all")]
    for t in raw_targets:
        if t != "all":
            add(t)
    if any(t in ("vphysics_jolt", "joltphysics") for t in target_list):
        ensure_vphysics_jolt_patched()
    libraries.build(prebuilt_target(), LIBRARIES_DIR, args.jobs)
    # Capture one checkout per build so every target record shares a run identity.
    build_provenance.snapshot()
    for t in target_list:
        if t not in TARGETS:
            # `map_tools` is a group of the tool targets; it has nothing of its own to build.
            if t in GROUP_TARGETS:
                continue
            print(f"Unknown target: {t}")
            sys.exit(1)
        if not build_target(t, TARGETS[t], args.jobs, args.force):
            sys.exit(1)
    if not check_game_folder():
        sys.exit(1)
    if ("all" in raw_targets or build_app_bundle) and not install_shaders(GAME_DIR, args.jobs):
        sys.exit(1)
    if build_app_bundle and not (build_linux_app(args.self_contained, args.zip)
                                  if IS_LINUX else
                                  build_app(args.self_contained, args.zip)):
        sys.exit(1)
    print(f"Build manifest: {build_provenance.REPORT}")


if __name__ == "__main__":
    main()

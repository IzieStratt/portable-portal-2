#!/usr/bin/env python3
"""Compile Valve's shader sources into build_shaders/platform/shaders. Every target uses the same files.

    python3 tools/shaders/build.py [-j N] [-f] [SHADER ...]    all shaders, or only those named
    python3 tools/shaders/build.py --compare RETAIL            checks them against a retail copy

This does the work of Valve's buildallshaders.bat and shadercompile.exe on Linux. Valve's lists and
Perl scripts say what to compile, and Valve's compilers do it under Wine. tools/linux/install-deps.sh
installs the packages it needs.

A shader is compiled once for each combination of its settings, 2.2 million times in all. Most settings
change nothing in most combinations, so this finds the combinations whose source is the same after
preprocessing and compiles each source once. Shaders that match their source's checksum are skipped.

A new checkout first downloads the finished set named below, which this script made, from the folder that
$PORTAL2_FILES_URL leads to. It uses only the shaders whose checksum matches their source.
"""
import argparse
import collections
import concurrent.futures
import ctypes
import functools
import hashlib
import itertools
import os
import pathlib
import platform
import queue
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import zlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import prebuilt
from tools.assets import curl

WORK = ROOT / "build_shaders"
OUT = WORK / "platform/shaders"
STAGE = WORK / "src/materialsystem/stdshaders"
# the finished set that a new checkout starts from
FINISHED = "portal2-shaders-03bb7e62.tar.gz"
FINISHED_SHA256 = "03bb7e62b87939dfb2ba102246eb227eede072aa818b1bb3fc4cfba83a13794e"
LZMA = ROOT / "utils/lzma"
LZMA_FILES = """
    lzma.cpp C/Common/Alloc.cpp C/Common/CRC.cpp C/7zip/Common/InBuffer.cpp C/7zip/Common/OutBuffer.cpp
    C/7zip/Common/StreamUtils.cpp C/7zip/Compress/LZ/LZInWindow.cpp C/7zip/Compress/LZ/LZOutWindow.cpp
    C/7zip/Compress/LZMA/LZMADecoder.cpp C/7zip/Compress/LZMA/LZMAEncoder.cpp
    C/7zip/Compress/LZMA_C/LzmaDecode.c C/7zip/Compress/RangeCoder/RangeCoderBit.cpp
""".split()

# valve's script takes this file from the DirectX SDK of April 2007, which the leak lacks
DIRECTX_URL = ("https://download.microsoft.com/download/8/4/A/84A35BF1-DAFE-4AE8-82AF-AD2AE20B6B14/"
               "directx_Jun2010_redist.exe")
DIRECTX_SHA256 = "053f76dcbb28802e23341b6a787e3b0791c0fa5c8d4d011b1044172dbf89c73b"
D3DX = WORK / "d3dx9_33.dll"
D3DX_SHA256 = "c6b7b2ad7742dde5dd8d1a35fdc1c185e586e551ad9c74d3fb21759cd8ca4da8"

# the lists that buildallshaders.bat builds for the PC, with the compiler for each
OLD, NEW = ROOT / "dx9sdk/utilities/dx_proxy.dll", D3DX
LISTS = [("stdshader_dx9_20b", OLD), ("stdshader_dx9_20b_new", NEW), ("stdshader_dx9_30", NEW)]
PROFILES = {"ps20": "ps_2_0", "ps20b": "ps_2_b", "ps30": "ps_3_0", "vs20": "vs_2_0", "vs30": "vs_3_0"}

MAX_BLOCK = 1 << 17         # MAX_SHADER_UNPACKED_BLOCK_SIZE
HASH_CHAINS = 7097          # StaticComboNodeHash_t
NAME = re.compile(r"[A-Za-z_]\w*")


def check_tools():
    """Fail if compiling would run a prebuilt compiler that prebuilt-allowed.txt does not list."""
    tools = [compiler for _, compiler in LISTS] + [ROOT / f"dx9sdk/utilities/{kind}sa.exe" for kind in "vp"]
    names = [prebuilt.name(path, [(WORK, "download", "path"), (ROOT, "repo", "path")]) for path in tools]
    return prebuilt.complain("shaders", "the shader build", names)


def wine(*command, **options):
    env = dict(os.environ, WINEPREFIX=str(WORK / "wine"), WINEDEBUG="-all", WINEDLLOVERRIDES="d3dx9_33=n")
    if platform.machine() != "x86_64":
        env["HODLL"] = "libwow64fex.dll"
    return ["wine", *map(str, command)], dict(options, env=env)


def current(path, source):
    return path.exists() and struct.unpack_from("<I", path.read_bytes(), 24)[0] == checksum(source)


def fetch(shaders):
    """Take what is up to date from the finished set, once per set."""
    done = WORK / f"{FINISHED}.done"
    if done.exists() or "PORTAL2_FILES_URL" not in os.environ:
        return
    WORK.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK) as folder:
        folder = pathlib.Path(folder)
        files = curl(os.environ["PORTAL2_FILES_URL"], "-I", "-o", os.devnull, "-w", "%{url_effective}")
        archive = folder / FINISHED
        if files.returncode or curl(urllib.parse.urljoin(files.stdout, FINISHED), "-o", archive).returncode:
            print(f"Could not download {FINISHED} from the folder of $PORTAL2_FILES_URL")
            return
        if hashlib.sha256(archive.read_bytes()).hexdigest() != FINISHED_SHA256:
            sys.exit(f"The downloaded {FINISHED} is not the expected file")
        subprocess.run(["tar", "-xzf", archive, "-C", folder], check=True)
        for source, name, _ in shaders:
            ready = folder / output(source, name).relative_to(WORK)
            if current(ready, source):
                output(source, name).parent.mkdir(parents=True, exist_ok=True)
                ready.replace(output(source, name))
    done.touch()


def output(source, name):
    return OUT / f"{source.rsplit('.', 1)[1]}/{name}.vcs"


def prepare():
    """Copy the sources with the names and line ends Perl expects, and build the helpers."""
    shutil.rmtree(WORK / "src", ignore_errors=True)
    STAGE.mkdir(parents=True)
    for name in sources():
        (STAGE / name).write_text(read_file(name), encoding="latin-1")
    scripts = WORK / "src/devtools/bin"
    scripts.mkdir(parents=True)
    for name in ("fxc_prep.pl", "vsh_prep.pl", "valve_perl_helpers.pl"):
        shutil.copy(ROOT / "devtools/bin" / name, scripts)
    header = "public/materialsystem/shader_vcs_version.h"
    (WORK / "src" / header).parent.mkdir(parents=True)
    (WORK / "src" / header).write_bytes((ROOT / header).read_bytes().replace(b"\r\n", b"\n"))

    subprocess.run(["i686-w64-mingw32-gcc", "-O2", "-s", "-o", WORK / "compile.exe",
                    ROOT / "tools/shaders/compile.c"], check=True)
    subprocess.run(["clang++", "-O2", "-w", "-shared", "-fPIC", "-DPOSIX", "-DLINUX", "-o", WORK / "liblzma.so",
                    "-x", "c++", *(LZMA / name for name in LZMA_FILES)], check=True)
    if not D3DX.exists():
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            folder = pathlib.Path(folder)
            subprocess.run(["curl", "-fsSL", "--retry", "3", "-o", folder / "directx.exe", DIRECTX_URL], check=True)
            if hashlib.sha256((folder / "directx.exe").read_bytes()).hexdigest() != DIRECTX_SHA256:
                sys.exit(f"{DIRECTX_URL} is not the expected file")
            for archive, name in (("directx.exe", "APR2007_d3dx9_33_x86.cab"), ("APR2007_d3dx9_33_x86.cab", D3DX.name)):
                subprocess.run(["7z", "e", "-y", archive, name], cwd=folder, check=True, stdout=subprocess.DEVNULL)
            shutil.move(folder / D3DX.name, D3DX)
    # it stays between builds, so check it each time and not only when it is downloaded
    if prebuilt.digest(D3DX) != D3DX_SHA256:
        sys.exit(f"  [PREBUILT] {D3DX} is not the file in Microsoft's download. Delete it and run this again.")
    # the first use of a wine prefix fills it, which must not happen in several processes at once
    command, options = wine("wineboot", "-i", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(command, check=True, **options)


def listed_shaders():
    """Yield the source, output name and compiler of each shader, as LoadShaderListFile does."""
    for name, compiler in LISTS:
        for line in (ROOT / f"materialsystem/stdshaders/{name}.txt").read_text(encoding="latin-1").splitlines():
            source = line.split("//")[0].strip().lower()
            if not source:
                continue
            base, kind = source.rsplit(".", 1)
            if kind != "fxc":
                yield source, base, None
            elif name == "stdshader_dx9_30":
                yield source, re.sub(r"_ps(2x|20b|20)", "_ps30", re.sub(r"_vs(20|xx)", "_vs30", base)), compiler
            elif "_ps2x" in base:
                yield source, base.replace("_ps2x", "_ps20"), compiler
                yield source, base.replace("_ps2x", "_ps20b"), compiler
            else:
                yield source, base.replace("_vsxx", "_vs20"), compiler


@functools.cache
def sources():
    return {path.name.lower(): path for path in (ROOT / "materialsystem/stdshaders").iterdir()
            if path.suffix in (".fxc", ".h", ".vsh", ".psh")}


def read_file(name):
    return sources()[name].read_bytes().decode("latin-1").replace("\r\n", "\n")


@functools.cache
def read_source(name):
    """The text of a shader with its includes, which is what Valve's checksum covers."""
    text = []
    for line in read_file(name).splitlines(True):
        include = re.search(r'#include\s+"(.*)"', line, re.I)
        text.append(read_source(include[1].lower()) if include else line)
    return "".join(text)


def checksum(source):
    return zlib.crc32(read_source(source).encode("latin-1"))


# ---- which combinations exist ----

Setting = collections.namedtuple("Setting", "name low count scale")
Config = collections.namedtuple("Config", "settings dynamic centroid fixed skip")


def read_config(source, name):
    """Run fxc_prep.pl, which reads a shader's settings from its comments."""
    with tempfile.TemporaryDirectory(dir=WORK / "src/materialsystem") as folder:
        for path in STAGE.iterdir():
            os.symlink(path, pathlib.Path(folder) / path.name)
        subprocess.run(["perl", "../../devtools/bin/fxc_prep.pl", "-nocpp", "-source", "../..",
                        f"{source}-----{name}"], cwd=folder, check=True)
        text = (pathlib.Path(folder) / "filelistgen.txt").read_text(encoding="latin-1")
    dynamic, static, skip, command = re.search(
        r"#DEFINES-D:\n(.*?)#DEFINES-S:\n(.*?)#SKIP:\n(.*?)\n#COMMAND:\n(.*?)#END", text, re.S).groups()
    settings, scale = [], 1
    for setting, low, high in re.findall(r"(\S+)=(\d+)\.\.(\d+)", dynamic + static):
        settings.append(Setting(setting, int(low), int(high) - int(low) + 1, scale))
        scale *= settings[-1].count
    fixed = dict(re.findall(r"/D(\w+)=(\S*)", command))
    return Config(settings, int(fixed["NUMDYNAMICCOMBOS"]), int(fixed["CENTROIDMASK"]), fixed, skip)


def to_python(expression):
    """Translate a C condition, or return None where valve's parser for SKIP rules would give up."""
    tokens = re.findall(r"\s*(\$?\w+|&&|\|\||[=!<>]=|\S)", expression)
    tokens.reverse()

    def condition():
        text = value()
        while tokens and tokens[-1] in ("&&", "||", "==", "!=", ">=", "<=", ">", "<"):
            sign = tokens.pop()
            text += {"&&": " and ", "||": " or "}.get(sign, sign) + value()
        return text

    def value():
        token = tokens.pop()
        if token == "!":
            return f"(not {value()})"
        if token == "(":
            text = condition()
            if tokens.pop() == ")":
                return f"({text})"
        elif token.isdigit() or token[0] == "$":
            return token
        raise ValueError(token)

    try:
        text = condition()
        return None if tokens else text
    except (IndexError, ValueError):
        return None


def clauses(skip):
    """Split fxc_prep.pl's "(a)||(b)||0" into a and b."""
    depth = start = 0
    for at, char in enumerate(skip):
        depth += (char == "(") - (char == ")")
        if depth == 0 and char == ")":
            yield skip[start:at + 1]
            start = at + 3
    if skip[start:] != "0":
        raise ValueError(f"cannot read SKIP: {skip}")


def combinations(config):
    """The numbers of all combinations that no SKIP rule leaves out."""
    values = {s.name: f"(c//{s.scale}%{s.count}+{s.low})" for s in config.settings}
    skip = re.sub(r"defined\s*\$(\w+)", lambda m: str(int(m[1] in values)), config.skip)
    rules = []
    # valve's parser drops every rule of a shader when it cannot read one, as with a leftover [PC]
    for clause in clauses(skip) if to_python(skip) else ():
        test = re.sub(r"\$(\w+)", lambda m: values.get(m[1], "0"), to_python(clause))
        rules.append((set(re.findall(r"\$(\w+)", clause)) & values.keys(), test))
    found, known = [0], set()
    for setting in reversed(config.settings):
        known.add(setting.name)
        ready = [test for used, test in rules if used <= known]
        rules = [rule for rule in rules if not rule[0] <= known]
        test = " or ".join(ready) or "0"
        found = eval(f"[c for b in found for d in steps for c in (b + d,) if not ({test})]",
                     {"found": found, "steps": range(0, setting.count * setting.scale, setting.scale)})
    return found


# ---- which combinations have the same source ----

def program(source):
    """Turn a shader into steps: text, define, undef, test and jump."""
    text = re.sub(r"/\*.*?\*/|//[^\n]*", lambda m: "\n" * m[0].count("\n") or " ", read_source(source), flags=re.S)
    if "\\\n" in text:
        raise ValueError(f"{source}: continued lines are not supported")
    steps, open_tests, plain = [], [], []

    def flush():
        if plain:
            steps.append(["text", frozenset(NAME.findall("\n".join(plain)))])
            plain.clear()

    def close_branch():
        steps.append(["jump", None])
        open_tests[-1][0].append(steps[-1])
        if open_tests[-1][1]:
            open_tests[-1][1][2] = len(steps)

    for line in text.split("\n"):
        directive = re.match(r"\s*#\s*(\w+)\s*(.*?)\s*$", line)
        if not directive or directive[1] == "pragma" or directive[1] == "error":
            if line.strip():
                plain.append(line)
            continue
        flush()
        word, rest = directive.groups()
        if word in ("if", "ifdef", "ifndef", "elif"):
            if word == "elif":
                close_branch()
            else:
                open_tests.append([[], None])
                if word != "if":
                    rest = ("!" if word == "ifndef" else "") + f"defined({rest.split()[0]})"
            steps.append(["test", rest, None])
            open_tests[-1][1] = steps[-1]
        elif word == "else":
            close_branch()
            open_tests[-1][1] = None
        elif word == "endif":
            jumps, test = open_tests.pop()
            for jump in jumps:
                jump[1] = len(steps)
            if test:
                test[2] = len(steps)
        elif word == "define":
            name, parameters, body = re.match(r"(\w+)(\([^)]*\))?\s*(.*)", rest).groups()
            steps.append(["define", name, None if parameters else body, frozenset(NAME.findall(body))])
        elif word == "undef":
            steps.append(["define", rest.split()[0], None, frozenset()])
        else:
            raise ValueError(f"{source}: unknown directive #{word}")
    flush()
    if open_tests:
        raise ValueError(f"{source}: #if without #endif")
    return steps


class Unknown(Exception):
    pass


def evaluate(expression, macros, known, settings):
    """Evaluate an #if. macros maps a name to its text, or to None when it is undefined."""
    def is_defined(match):
        name = match[1] or match[2]
        return str(int(macros[name] is not None if name in macros else name in settings))

    def expand(match):
        name = match[0]
        if name in macros:
            return f"({resolve(macros[name])})" if macros[name] is not None else "0"
        if name not in settings:
            return "0"
        if name not in known:
            raise Unknown(name)
        return str(known[name])

    def resolve(text):
        return NAME.sub(expand, re.sub(r"defined\s*(?:\(\s*(\w+)\s*\)|(\w+))", is_defined, text))

    return truth(resolve(expression))


@functools.lru_cache(maxsize=None)
def truth(expression):
    test = to_python(expression)
    if test is None:
        raise ValueError(f"cannot read #if {expression}")
    return bool(eval(test, {}))


def split(numbers, setting):
    groups = collections.defaultdict(list)
    scale, count = setting.scale, setting.count
    for number in numbers:
        groups[number // scale % count].append(number)
    return [(index + setting.low, group) for index, group in groups.items()]


def same_source(source, config):
    """Group the combinations by the text that is left after preprocessing."""
    steps = program(source)
    settings = {s.name: s for s in config.settings}
    # valve passes the number of each combination too, which would make every source different
    if any("SHADERCOMBO" in step[-1] for step in steps if step[0] in ("text", "define")):
        raise ValueError(f"{source} uses SHADERCOMBO")
    groups = collections.defaultdict(list)
    states = [(0, {}, dict(config.fixed), (), combinations(config))]
    while states:
        at, known, macros, kept, numbers = states.pop()
        kept = list(kept)
        while at < len(steps):
            step = steps[at]
            if step[0] == "jump":
                at = step[1]
                continue
            if step[0] == "test":
                try:
                    at = at + 1 if evaluate(step[1], macros, known, settings) else step[2]
                except Unknown as unknown:
                    name = unknown.args[0]
                    states += [(at, {**known, name: value}, dict(macros), kept, group)
                               for value, group in split(numbers, settings[name])]
                    break
                continue
            kept.append(at)
            if step[0] == "define":
                macros[step[1]] = step[2]
            at += 1
        else:
            used = frozenset().union(*(steps[i][-1] for i in kept)) & settings.keys()
            parts = [((), numbers)]
            for name in sorted(used):
                parts = [(key + (value,), group) for key, part in parts for value, group in
                         ([(known[name], part)] if name in known else split(part, settings[name]))]
            for key, group in parts:
                groups[tuple(kept), key] += group
    return list(groups.values())


def plan(task):
    source, name, _ = task
    config = read_config(source, name)
    return config, same_source(source, config)


# ---- compiling ----

def job(source, name, config, number):
    values = {**config.fixed, "SHADERCOMBO": number}
    values.update((s.name, number // s.scale % s.count + s.low) for s in config.settings)
    profile = PROFILES[re.search(r"[pv]s\d+b?", name)[0]]
    return " ".join([source, profile, *(f"{key}={value}" for key, value in values.items())]) + "\n"


class Compiler:
    """One compile.exe, which reads a job per line and answers with a shader or an error."""

    def __init__(self, library):
        command, options = wine(WORK / "compile.exe", "Z:" + str(library).replace("/", "\\"), cwd=STAGE,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.process = subprocess.Popen(command, **options)

    def run(self, line):
        self.process.stdin.write(line.encode())
        self.process.stdin.flush()
        header = self.process.stdout.read(8)
        if len(header) < 8:
            raise RuntimeError(f"the compiler stopped on: {line}")
        failed, size = struct.unpack("<II", header)
        data = self.process.stdout.read(size)
        if failed:
            raise RuntimeError(f"{data.decode('latin-1')}\n  {line}")
        return data

    def close(self):
        self.process.stdin.close()
        self.process.wait()


# ---- writing .vcs files, as WriteShaderFiles does ----

def compress(block):
    library = ctypes.CDLL(str(WORK / "liblzma.so"))
    function = library._Z13LZMA_CompressPhjPjj
    function.restype = ctypes.c_void_p
    size = ctypes.c_uint()
    data = function(block, len(block), ctypes.byref(size), 18)
    if not data:
        return struct.pack("<I", 0x80000000 | len(block)) + block
    packed = ctypes.string_at(data, size.value)
    ctypes.CDLL(None).free(ctypes.c_void_p(data))
    return struct.pack("<I", 0x40000000 | len(packed)) + packed


def pack_static(shaders):
    out, block = b"", b""
    for number, code in shaders:
        if len(block) + len(code) + 16 >= MAX_BLOCK:
            out, block = out + compress(block), b""
        block += struct.pack("<II", number, len(code)) + code
    return out + compress(block)


def write_vcs(source, name, config, groups, codes):
    statics = collections.defaultdict(list)
    for index, group in enumerate(groups):
        for number in group:
            statics[number // config.dynamic].append((number % config.dynamic, index))
    packed, first, aliases = {}, {}, []
    # valve walks a hash table here, which decides the copy that the others point to
    for number in sorted(statics, key=lambda n: (n % HASH_CHAINS, n)):
        parts = tuple(sorted(statics[number]))
        if parts not in packed:
            packed[parts] = pack_static([(dynamic, codes[index]) for dynamic, index in parts])
        data = packed[parts]
        if data in first:
            aliases.append((number, first[data]))
        else:
            first[data] = number

    records = sorted((number, data) for data, number in first.items())
    total = config.settings[-1].scale * config.settings[-1].count if config.settings else 1
    header = struct.pack("<iiiIIII", 6, total, config.dynamic, 0, config.centroid, len(records) + 1, checksum(source))
    at = len(header) + 8 * (len(records) + 1) + 4 + 8 * len(aliases)
    table = b""
    for number, data in records:
        table += struct.pack("<II", number, at)
        at += len(data) + 4
    table += struct.pack("<III", 0xFFFFFFFF, at, len(aliases))
    table += b"".join(struct.pack("<II", *alias) for alias in sorted(aliases))
    save(OUT / f"fxc/{name}.vcs", header + table + b"".join(data + b"\xff\xff\xff\xff" for _, data in records))


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".tmp")
    partial.write_bytes(data)
    partial.replace(path)


def build_assembly(source, name):
    """Assemble a .psh, or a .vsh after vsh_prep.pl has written out each combination."""
    kind = source.rsplit(".", 1)[1]
    text = read_source(source)
    with tempfile.TemporaryDirectory(dir=WORK / "src/materialsystem") as folder:
        folder = pathlib.Path(folder)
        for path in STAGE.iterdir():
            os.symlink(path, folder / path.name)
        parts, dynamic = [source], 1
        if kind == "vsh":
            subprocess.run(["perl", "../../devtools/bin/vsh_prep.pl", "-source", "../..", source], cwd=folder,
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            counts = {key: [int(high) - int(low) + 1 for low, high in
                            re.findall(rf'{key}\s*:\s*"[^"]*"\s+"(\d+)\.\.(\d+)"', text)] for key in ("STATIC", "DYNAMIC")}
            dynamic = functools.reduce(lambda a, b: a * b, counts["DYNAMIC"], 1)
            total = functools.reduce(lambda a, b: a * b, counts["STATIC"], dynamic)
            parts = [f"{name}_{i}.tmp" for i in range(total)]
            for part in parts:
                (folder / f"vshtmp9_tmp\\{part}").rename(folder / part)
        codes = []
        for part in parts:
            command, options = wine(ROOT / f"dx9sdk/utilities/{kind[0]}sa.exe", "/nologo", "/Foshader.o", part,
                                    cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            result = subprocess.run(command, **options)
            if not (folder / "shader.o").exists():
                raise RuntimeError(f"{part}: {result.stdout.decode('latin-1')}")
            codes.append((folder / "shader.o").read_bytes())
            (folder / "shader.o").unlink()
    data = struct.pack("<iiiIIII", 4, len(codes), dynamic, 0, 0, 0, zlib.crc32(text.encode("latin-1")))
    at = len(data) + 8 * len(codes)
    for code in codes:
        data += struct.pack("<II", at, len(code))
        at += len(code)
    save(OUT / f"{kind}/{name}.vcs", data + b"".join(codes))


def build(shaders, workers):
    failed = []
    jobs = {OLD: queue.Queue(maxsize=4 * workers), NEW: queue.Queue(maxsize=4 * workers)}
    done, running = queue.Queue(), threading.Semaphore(workers)

    def compile_jobs(library):
        compiler = None
        for count in itertools.count():
            item = jobs[library].get()
            if item is None:
                break
            # the compilers leak memory
            if compiler and count % 2000 == 0:
                compiler.close()
                compiler = None
            compiler = compiler or Compiler(library)
            shader, index, line = item
            try:
                with running:
                    code = compiler.run(line)
            except (RuntimeError, OSError) as error:
                code = error
                compiler.process.kill()
                compiler = None
            done.put((shader, index, code))
        if compiler:
            compiler.close()

    def plan_jobs(pool):
        for shader, (config, groups) in zip(shaders, pool.map(plan, shaders)):
            plans[shader] = config, groups, [None] * len(groups)
            left[shader] = len(groups)
            for index, group in enumerate(groups):
                jobs[shader[2]].put((shader, index, job(shader[0], shader[1], config, group[0])))
        for library in jobs:
            for _ in range(workers):
                jobs[library].put(None)

    plans, left = {}, {}
    with concurrent.futures.ProcessPoolExecutor(workers) as pool:
        threads = [threading.Thread(target=compile_jobs, args=(library,)) for library in jobs for _ in range(workers)]
        planner = threading.Thread(target=plan_jobs, args=(pool,))
        for thread in (*threads, planner):
            thread.daemon = True
            thread.start()
        writes, finished = {}, 0
        while finished < len(shaders):
            shader, index, code = done.get()
            if isinstance(code, Exception):
                if shader not in failed:
                    print(f"{shader[1]}: {code}", file=sys.stderr)
                    failed.append(shader)
            else:
                plans[shader][2][index] = code
            left[shader] -= 1
            if left[shader]:
                continue
            finished += 1
            config, groups, codes = plans.pop(shader)
            print(f"[{finished}/{len(shaders)}] {shader[1]}: {len(groups)} of {sum(map(len, groups))}", flush=True)
            if shader not in failed:
                writes[shader] = pool.submit(write_vcs, shader[0], shader[1], config, groups, codes)
        for write in writes.values():
            write.result()
        planner.join()
        for thread in threads:
            thread.join()
    return not failed


def compare(retail):
    retail = retail / "platform/shaders"
    names = {p.relative_to(retail) for p in retail.rglob("*.vcs")}
    ours = {p.relative_to(OUT) for p in OUT.rglob("*.vcs")}
    different = sorted(n for n in names & ours if (retail / n).read_bytes() != (OUT / n).read_bytes())
    for title, paths in (("missing", names - ours), ("not in retail", ours - names), ("different", different)):
        for path in sorted(paths):
            print(f"{title}: {path}")
    print(f"{len(names & ours) - len(different)} of {len(names)} retail shaders are the same, byte for byte")
    return names == ours and not different


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("shaders", nargs="*", help="names without .vcs, such as phong_ps30")
    parser.add_argument("-j", "--jobs", type=int, default=os.cpu_count())
    parser.add_argument("-f", "--force", action="store_true", help="compile shaders that are up to date")
    parser.add_argument("--compare", metavar="RETAIL", type=pathlib.Path,
                        help="only compare the shaders with this folder's platform/shaders")
    args = parser.parse_args()
    if args.compare:
        sys.exit(not compare(args.compare))

    shaders = list(listed_shaders())
    unknown = set(args.shaders) - {name for _, name, _ in shaders}
    if unknown:
        parser.error(f"no such shader: {', '.join(sorted(unknown))}")

    def wanted(shader):
        source, name, _ = shader
        if args.shaders and name not in args.shaders:
            return False
        return args.force or not current(output(source, name), source)

    shaders = [shader for shader in shaders if wanted(shader)]
    if shaders and not args.force:
        fetch(shaders)
        shaders = [shader for shader in shaders if wanted(shader)]
    if not check_tools():
        sys.exit(1)
    if not shaders:
        return
    if not shutil.which("wine"):
        sys.exit(f"{len(shaders)} shaders are missing or older than their source, and compiling them needs Wine. Set "
                 "PORTAL2_FILES_URL to download the finished set, or run tools/shaders/build.py on the Linux machine "
                 "that builds the other targets and copy its build_shaders/platform here.")
    prepare()
    for source, name, compiler in shaders:
        if not compiler:
            build_assembly(source, name)
    sys.exit(not build([shader for shader in shaders if shader[2]], args.jobs))


if __name__ == "__main__":
    main()

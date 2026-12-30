#!/usr/bin/env python3
"""
Decide whether branches that match more of retail's vphysics.dll may be merged.

  gate.py RETAIL_DLL --base COMMIT BRANCH...

Run it from a checkout you trust, never from the branch it judges. The tools, flags and function
list come from this checkout, and only the ivp/ and vphysics/ sources come from the branch.
Each branch is merged onto the ones accepted before it, and refs/gate/accepted holds the result
with one commit per branch. The exit code is 0 only if every branch is accepted.

A branch passes when it gains a function, loses none, and every function whose compiled code
changed is now exact. The "Matching retail" section of docs/build.md lists the other rules.

different.txt names functions that differ from retail on purpose. No branch may change them,
unless --differs SYMBOL allows it for a branch you have read.
pairs.txt says which function a retail address is, where a person has checked that by hand.
"""

import argparse
import collections
import difflib
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import compile as compiler
import match

WORK = compiler.WORK / "gate"
SRC = WORK / "src"
FOLDERS = "ivp vphysics common public tier0 tier1 tier2 mathlib vstdlib interfaces".split()
SOURCE = re.compile(r"(ivp|vphysics)/[\w./-]+\.(cxx|hxx|cpp|h|inl)")
ARCHES = ("x86_64", "arm64", "armhf")

BANNED = re.compile(r"""_*asm_*|_*emit|naked|_*declspec|__pragma|_Pragma|__(?!m128|int64\b)\w+|_M_\w+|_MSC_\w+
    |_?WIN(32|64|DOWS)|_?LINUX|_?POSIX|_?OSX|GNUC|COMPILER_\w+|PLATFORM_\w+|X64BITS|IVP_WILLAMETTE
    |long|_ReadWriteBarrier|LIBNAME|PROJECTDIR|VPCGAME\w*|NDEBUG""", re.X)
POINTER_SIZE = re.compile(r"sizeof \( (?:[\w: ]*\* *(?:const )?|(?:unsigned )?long(?: int)?|u?intp|u?intptr_t|size_t|wchar_t"
                          r"|long double) ?\)")
SIZE_TEST = re.compile(r"sizeof (?:\( [^()]* \)|\w+) (?:==|!=|<=?|>=?) |(?:==|!=|<|>|<=|>=) (?:\( \w+ \) )?sizeof\b")
# names a decompiler makes up, and addresses in retail's library
DECOMPILED = re.compile(r"\b(?:(?:FUN|DAT|LAB|PTR)_\w*10[01][0-9a-f]{5}|undefined[1248]|(?:param|local|uStack|iStack|fStack)_[0-9a-f]+"
                        r"|(?:[a-z]|pf|pi|pu|ps|pc|pv|pp|ui|un|af|au)Var\d+|(?:in|extraout|unaff)_[A-Z]{2,4}\d*|0x10[01][0-9a-fA-F]{5})\b")
TOKEN = re.compile(r"[A-Za-z_]\w*|\.?\d(?:[eEpP][+-]|[\w.])*|::|->\*?|\+\+|--|<<=?|>>=?|[=!<>+\-*/%&|^]=|&&|\|\||##?|\S")

# clang warnings that mean broken code on some target, then ones a person should look at
UNSAFE = """int-to-pointer-cast int-to-void-pointer-cast pointer-to-int-cast void-pointer-to-int-cast uninitialized
    sometimes-uninitialized return-type return-stack-address array-bounds shift-count-overflow shift-count-negative
    sizeof-pointer-memaccess sizeof-array-argument sizeof-pointer-div null-dereference integer-overflow
    division-by-zero undefined-reinterpret-cast undefined-internal delete-incomplete infinite-recursion
    tautological-constant-out-of-range-compare""".split()
ADVICE = "conditional-uninitialized unsequenced cast-align shorten-64-to-32 shift-overflow tautological-undefined-compare".split()


class Reject(Exception):
    pass


def git(*args, check=True, text=True):
    proc = subprocess.run(["git", "-C", str(ROOT), "-c", "core.quotePath=false", *args], capture_output=True)
    if check and proc.returncode:
        raise Reject(f"git {args[0]} failed: {(proc.stderr or proc.stdout).decode(errors='replace').strip()[:400]}")
    return proc.stdout.decode("utf-8", "replace") if text else proc.stdout


def commit_id(name):
    return git("rev-parse", "--verify", "--end-of-options", f"{name}^{{commit}}").strip()


# source text


def strip(text):
    """Source without comments, on the same lines, with each string replaced by a word that stands for it."""
    text = re.sub(r"(?:[^\n]*\\\n)+[^\n]*", lambda m: m[0].replace("\\\n", "") + "\n" * m[0].count("\\\n"), text)

    def replace(m):
        if m[0][0] == "/":
            return " " + "\n" * m[0].count("\n")
        return f" S{hashlib.sha1(m[0].encode()).hexdigest()[:12]} "
    return re.sub(r"""//[^\n]*|/\*.*?(?:\*/|\Z)|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'""", replace, text, flags=re.S)


class Source:
    def __init__(self, blob):
        self.blob = blob
        self.text = blob.decode("latin1").replace("\r\n", "\n")
        self.lines = [" ".join(TOKEN.findall(line)) for line in strip(self.text).split("\n")]
        self.directives = [line for line in self.lines if line.startswith("#")]
        self.code = " ".join(line for line in self.lines if not line.startswith("#")) + " "


def tainted_macros(tree):
    """Macros that expand to something banned, so using one is the same as writing it."""
    text = git("grep", "-haE", "-A8", r"^\s*#\s*define\s", tree, "--", *(f"{f}/*.{e}" for f in FOLDERS for e in ("h", "hxx", "inl", "cxx", "cpp")))
    bodies = collections.defaultdict(str)
    for m in re.finditer(r"^\s*#\s*define\s+(\w+)((?:.*\\\r?\n)*.*)", text, re.M):
        bodies[m[1]] += m[2] + " "
    bad = {n for n, b in bodies.items() if re.search(r"\b(_*asm_*|_*emit|naked|__pragma|_Pragma|__assume)\b", b)}
    while True:
        more = {n for n, b in bodies.items() if n not in bad and not bad.isdisjoint(re.findall(r"\w+", b))}
        if not more:
            return bad
        bad |= more


def check_text(old, new, tainted):
    """Rules that need only the source. old and new map a path to a Source."""
    problems, before, after = [], collections.Counter(), collections.Counter()
    for path, source in new.items():
        was = old[path]
        if source.directives != was.directives:
            extra = [d for d in source.directives if d not in was.directives]
            problems.append(f"{path}: preprocessor lines may not change" + (f": {extra[0][:80]}" if extra else ""))
        crlf, lf = ([s.blob.count(b"\r\n") for s in (was, source)], [s.blob.count(b"\n") - s.blob.count(b"\r\n") for s in (was, source)])
        if crlf[1] and not crlf[0] or lf[1] and not lf[0]:
            problems.append(f"{path}: line endings changed")
        for s, count in ((was, before), (source, after)):
            count.update(f"the word {w}" for w in s.code.split(" ") if BANNED.fullmatch(w) or w in tainted)
            count["a comparison with sizeof"] += len(SIZE_TEST.findall(s.code))
            count["the size of a pointer or a long"] += len(POINTER_SIZE.findall(s.code))
            count["a digraph or trigraph"] += len(re.findall(r"\?\?[=/'()!<>-]|%:|<%|%>|<:|:>", s.text))
            count["a backslash with spaces after it"] += len(re.findall(r"\\[ \t\f\v]+\n", s.text))
            count["characters outside plain ASCII"] += sum(c > 126 or c < 9 or 13 < c < 32 for c in s.blob)
            count.update(f"the decompiler's name {n}" for n in DECOMPILED.findall(s.text))
    return problems + [f"adds {w}" for w in after - before]


def find_hunks(old, new):
    """Changed line ranges, without those that only touch comments and blank lines."""
    for tag, i, i2, j, j2 in difflib.SequenceMatcher(None, old.lines, new.lines, autojunk=False).get_opcodes():
        if tag != "equal" and any(old.lines[i:i2] + new.lines[j:j2]):
            yield i, i2, j, j2


# building


def write(path, blob):
    target = SRC / path
    if target.read_bytes() != blob:
        target.write_bytes(blob)


def includes():
    """The files each file includes, by lower case name."""
    found = {}
    for folder in FOLDERS:
        for path in (SRC / folder).rglob("*"):
            if path.suffix.lower() in (".h", ".hxx", ".inl", ".cxx", ".cpp", ".c") and path.is_file():
                names = re.findall(rb'^\s*#\s*include\s*[<"]([^>"]+)', path.read_bytes(), re.M)
                found.setdefault(path.name.lower(), set()).update(re.split(r"[\\/]", n.decode("latin1"))[-1].lower() for n in names)
    return found


def dependents(jobs, paths):
    """The jobs whose source is one of paths or includes one, directly or not."""
    graph, wanted = includes(), {Path(p).name.lower() for p in paths}
    while True:
        more = {n for n, uses in graph.items() if n not in wanted and uses & wanted}
        if not more:
            return [j for j in jobs if j[2].name.lower() in wanted]
        wanted |= more


def compile_jobs(jobs, obj):
    compiler.SRC, compiler.OBJ = SRC, obj
    for j in jobs:
        (obj / j[0]).mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        return [f"{path.stem}: {(errors or ['no object'])[0]}" for path, errors in pool.map(compiler.compile_one, jobs) if not path.exists()]


CLANG = """
import json, sys
sys.path.insert(0, sys.argv.pop(1))
import build_macos as b
commands = []
def keep(args):
    commands.append([str(args[0]), args[3]])
    return args[0], args[1], 1, "", ""
b.compile_one = keep
sys.stdout, out = open("/dev/null", "w"), sys.stdout
for name in b.IVP_PREREQS + ["vphysics"]:
    b.build_target(name, b.TARGETS[name], 1, True)
json.dump(commands, out)
"""


def clang_commands():
    """How build_macos.py compiles each physics source for each target, pointed at the gate's sources."""
    found = {}
    swap = re.compile(rf"(?<={re.escape(str(ROOT))}/)(?=(?:{'|'.join(FOLDERS)})(?:/|$))")
    for arch in ARCHES:
        out = subprocess.run([sys.executable, "-c", CLANG, str(ROOT), "--platform", "linux", "--arch", arch],
                             cwd=ROOT, capture_output=True, check=True).stdout
        for source, command in json.loads(out):
            path = str(Path(source).relative_to(ROOT))
            command = command[:command.index("-MMD")]
            found[arch, path] = [swap.sub(str(SRC.relative_to(ROOT)) + "/", a) for a in command] + [str(SRC / path)]
    return found


def clang_check(command):
    """The warnings and errors of one source, without line numbers."""
    flags = [f"-W{w}" for w in UNSAFE + ADVICE]
    proc = subprocess.run([*command[:-1], *flags, "-ferror-limit=0", "-fno-caret-diagnostics", "-fsyntax-only", command[-1]],
                          capture_output=True, text=True, errors="replace")
    found = collections.Counter()
    for line in proc.stderr.splitlines():
        m = re.match(r"(.*?):\d+:\d+: (warning|(?:fatal )?error): (.*?)(?: \[(?:-Werror,)?-W([\w+-]+)[^\]]*\])?$", line)
        if m:
            found[m[1].replace(f"{SRC}/", ""), m[4] if m[2] == "warning" else "error", m[3]] += 1
    if proc.returncode and not any(kind == "error" for _, kind, _ in found):
        found["", "error", "clang failed"] += 1
    return found


# comparing objects


def label(symbol):
    return re.sub(r"\$([A-Z_]+)\d+", r"$\1", symbol)


def shape(f):
    """Everything that decides what a function does, without the compiler's label numbers."""
    return f.code, tuple((r.offset, label(r.symbol) if r.local is None else "", r.relative, r.addend, r.local) for r in f.relocs)


def table_shape(body, relocs):
    return body, tuple((r.offset, label(r.symbol), r.addend) for r in relocs)


def raw_sections(path):
    """Names of all sections, and the content of the linker directives."""
    b = path.read_bytes()
    count, optional = struct.unpack_from("<H12xH", b, 2)
    names, directives = set(), []
    for s in range(count):
        at = 20 + optional + 40 * s
        name = b[at:at + 8].rstrip(b"\0").decode("latin1")
        size, offset = struct.unpack_from("<II", b, at + 16)
        names.add(name)
        if name == ".drectve":
            directives.append(b[offset:offset + size])
    return names, directives


def single_functions(path):
    """Functions of one object that no other object may define too. Inline ones may repeat."""
    b = path.read_bytes()
    symbols, count = struct.unpack_from("<II", b, 8)
    strings, i, single, found = symbols + 18 * count, 0, set(), []
    while i < count:
        at = symbols + 18 * i
        value, section, kind, storage, extra = struct.unpack_from("<IhHBB", b, at + 8)
        if storage == 3 and extra and not value and b[at + 18 + 14] == 1:
            single.add(section)
        elif storage == 2 and kind == 0x20 and section > 0:
            start = strings + struct.unpack_from("<I", b, at + 4)[0] if b[at:at + 4] == bytes(4) else at
            stop = b.index(b"\0", start) if start != at else at + 8
            found.append((section, b[start:stop].rstrip(b"\0").decode("latin1")))
        i += 1 + extra
    return {name for section, name in found if section in single}


class Library:
    """A set of objects, what matches in it, and what the matching functions refer to."""

    def __init__(self, retail, obj):
        self.obj, self.retail = obj, retail
        self.m = match.Matcher(retail, obj)
        self.matched = self.m.matched
        self.copies = collections.defaultdict(list)
        self.tables = {}
        for path in sorted(obj.rglob("*.obj")):
            functions, data = match.load_object(path)
            unit = str(path.relative_to(obj))
            for f in functions:
                self.copies[f.name].append((unit, f))
            self.tables[unit] = data
        self.defined = set(self.copies).union(*self.tables.values())
        # address -> symbol -> functions and tables that use it there
        self.uses = collections.defaultdict(lambda: collections.defaultdict(set))
        self.places = collections.defaultdict(set)
        for a, name in self.matched.items():
            f = self.m.functions[name]
            for r, t in self.m.targets(f, a):
                if r.local is None and not r.symbol.startswith(match.CONSTANTS):
                    self.uses[t][r.symbol].add(name)
                    self.places[r.symbol].add(t)
        for table, at in self.m.places.items():
            if isinstance(table, str) and table in self.m.data and table not in self.m.functions:
                for r in self.m.data[table][1]:
                    t = retail.u32(at + r.offset) - retail.base - r.addend
                    self.uses[t][r.symbol.replace("??_E", "??_G", 1)].add(table)

    def exact_at(self, f, a):
        """Same bytes, same length and same constants."""
        size = self.retail.sizes[a]
        theirs, ours = self.retail.image[a:a + size], f.code
        if len(ours) < size and re.fullmatch(rb"[\x90\xcc]*", theirs[len(ours):]):
            theirs = theirs[:len(ours)]
        masked = {r.offset + k for r in f.relocs for k in range(4)}
        return len(ours) == len(theirs) and all(k in masked or ours[k] == theirs[k] for k in range(len(ours))) \
            and self.m.constants_equal(f, a)

    def live(self, known):
        """Functions that retail's code reaches, as far as matches and known pairs show. The linker drops the others."""
        wanted = set(self.matched.values()) | known | {n for n in self.m.places if isinstance(n, str) and n in self.m.data}
        links = collections.defaultdict(set)
        for name, copies in self.copies.items():
            links[name] = {r.symbol for _, f in copies for r in f.relocs}
        for data in self.tables.values():
            for name, (_, relocs) in data.items():
                links[name] |= {r.symbol.replace("??_E", "??_G", 1) for r in relocs}
        found, todo = set(), wanted
        while todo:
            found |= todo
            todo = {t for n in todo for t in links.get(n, ())} - found
        return found

    def exact(self, f):
        return [a for a, n in self.matched.items() if n == f.name and self.exact_at(f, a)]

    def stands_for(self, symbol, a):
        """Whether a function has the bytes at an address and calls what retail calls there."""
        g = self.m.functions.get(symbol)
        return g is not None and self.exact_at(g, a) and all(
            r.local is not None or r.symbol.startswith(match.CONSTANTS) or self.places.get(r.symbol, {t}) == {t}
            for r, t in self.m.targets(g, a))


def imports(path):
    """Address of each imported function's slot, with the name behind it."""
    data, image = Path(path).read_bytes(), match.Retail(path).image
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    at, found = struct.unpack_from("<I", data, pe + 24 + 104)[0], {}
    while struct.unpack_from("<I", image, at + 12)[0]:
        names, slots = struct.unpack_from("<I", image, at)[0], struct.unpack_from("<I", image, at + 16)[0]
        k = 0
        while entry := struct.unpack_from("<I", image, names + 4 * k)[0]:
            if not entry >> 31:
                found[slots + 4 * k] = image[entry + 2:image.index(b"\0", entry + 2)].decode("latin1")
            k += 1
        at += 20
    return found


class Gate:
    def __init__(self, dll, base, differs):
        self.differs = set(differs)
        self.keep = set((HERE / "different.txt").read_text().split("\n")) - self.differs
        self.retail, self.imports = match.Retail(dll), imports(dll)
        self.current = self.base = commit_id(base)
        self.tainted = tainted_macros(self.base)
        self.warnings = {}
        self.prepare()

    def prepare(self):
        """Compile the base, or reuse it from an earlier run with the same tools."""
        compiler.SRC = SRC
        tools = [HERE / n for n in ("compile.py", "match.py", "functions.txt", "pairs.txt")] + [ROOT / "tools/windows/build.py"]
        key = hashlib.sha256(b"".join(p.read_bytes() for p in tools) + self.base.encode()).hexdigest()[:16]
        shutil.rmtree(SRC, ignore_errors=True)
        SRC.mkdir(parents=True)
        archive = subprocess.Popen(["git", "-C", str(ROOT), "archive", self.base, "--", *FOLDERS], stdout=subprocess.PIPE)
        subprocess.run(["tar", "xf", "-", "-C", str(SRC)], stdin=archive.stdout, check=True)
        if archive.wait():
            sys.exit("git archive failed")
        compiler.link_source()
        self.jobs = list(compiler.jobs())
        self.obj = WORK / f"base-{key}"
        if not (self.obj / "done").exists():
            print(f"compiling the base {self.base[:8]} once", flush=True)
            for old in WORK.glob("base-*"):
                shutil.rmtree(old)
            if failed := compile_jobs(self.jobs, self.obj):
                sys.exit(f"the base does not compile: {failed[0]}")
            (self.obj / "done").touch()
        self.old = Library(self.retail, self.obj)
        pairs = WORK / f"pairs-{key}.json"
        if not pairs.exists():
            pairs.write_text(json.dumps({a: f.name for a, (_, f) in self.old.m.pairs().items()}))
        self.pairs = {int(a): n for a, n in json.loads(pairs.read_text()).items()}
        self.commands = clang_commands()

    def total(self, library):
        return f"{len(library.matched)} functions, {sum(self.retail.sizes[a] for a in library.matched)} bytes"

    def where(self, a):
        return f"{a + self.retail.base:x}"

    def changes(self, branch):
        """The merged tree and the files it changes, or a rejection if a file is off limits."""
        head = commit_id(branch)
        contains = subprocess.run(["git", "-C", str(ROOT), "merge-base", "--is-ancestor", head, "HEAD"]).returncode == 0
        fork = git("merge-base", self.base, head).strip()
        if fork == head:
            raise Reject("adds nothing to the base")
        if contains:
            raise Reject("this checkout contains the branch. Run the gate from a checkout you trust")
        problems, raw = [], ("--raw", "--no-renames", "--no-abbrev", "--no-ext-diff", "--no-textconv", "-z")
        for note, command in (("", ("diff", *raw, fork, head)), (" in its history", ("log", "--no-merges", "--format=", *raw, f"{fork}..{head}"))):
            fields = [x for x in git(*command).split("\0") if x.strip()]
            for info, path in zip(fields[::2], fields[1::2]):
                old, new, _, _, status = info.strip().lstrip(":").split()
                if status != "M" or old != new or not SOURCE.fullmatch(path):
                    problems.append(f"{path}: only existing sources in ivp/ and vphysics/ may change{note}")
        if problems:
            raise Reject("\n".join(dict.fromkeys(problems)))
        tree = git("merge-tree", "--write-tree", "--no-messages", self.current, head, check=False).split()
        if len(tree) != 1:
            raise Reject("conflicts with the base or a branch accepted before it. Rebase it")
        paths = git("diff", "--name-only", "--no-renames", "--no-ext-diff", self.current, tree[0]).split("\n")[:-1]
        if not paths:
            raise Reject("changes nothing")
        sources = [{p: Source(git("cat-file", "blob", f"{side}:{p}", text=False)) for p in paths} for side in (self.current, tree[0])]
        return tree[0], *sources

    def check_active(self, old, new):
        """Every changed line must be compiled for retail's target and for the other ones."""
        problems = []
        for path, source in new.items():
            hunks, lines = list(find_hunks(old[path], source)), source.text.split("\n")
            for k in reversed(range(len(hunks))):
                lines.insert(hunks[k][2], f"gate_mark_{k}_")
            write(path, "\n".join(lines).encode("latin1"))
            users = dependents(self.jobs, [path])
            for target in ("retail's compiler", *ARCHES):
                missing = set(range(len(hunks)))
                for job in users:
                    if not missing:
                        break
                    if target in ARCHES:
                        command = self.commands.get((target, str(job[2].relative_to(SRC))))
                        out = subprocess.run([*command[:-1], "-E", "-w", command[-1]], capture_output=True).stdout.decode("latin1") if command else ""
                    else:
                        out = compiler.run(job, WORK / "preprocess.rsp", ["/E"])
                    missing -= {int(k) for k in re.findall(r"\bgate_mark_(\d+)_", out)}
                problems += [f"{path}:{hunks[k][2] + 1}: this change is not compiled for {target}" for k in sorted(missing)]
            write(path, source.blob)
        return problems

    def run_clang(self, units):
        todo = [(arch, str(j[2].relative_to(SRC))) for j in units for arch in ARCHES]
        todo = [k for k in todo if k in self.commands]
        with ThreadPoolExecutor(os.cpu_count()) as pool:
            return dict(zip(todo, pool.map(lambda k: clang_check(self.commands[k]), todo)))

    def check_clang(self, before, after):
        """Errors and new warnings from the other targets' compiler."""
        problems, notes = collections.defaultdict(set), collections.defaultdict(set)
        for (arch, unit), found in after.items():
            for path, kind, text in found - before[arch, unit]:
                cut = kind == "shorten-64-to-32" and re.search(r"integer precision: '(?:const )?(?:u?intp|u?intptr_t)'", text)
                if kind == "error" or kind in UNSAFE or cut:
                    problems[f"clang: {path}: {text} [{kind}]"].add(arch)
                elif kind in ADVICE:
                    notes[f"clang: {path}: {text} [{kind}]"].add(arch)
        return [[f"{text} on {', '.join(sorted(arches))}" for text, arches in found.items()] for found in (problems, notes)]

    def check_functions(self, new):
        """Every function that changed must be exact, in the right place, used, and refer to the right things."""
        old, problems, notes, changed, deliberate = self.old, [], [], [], []
        for a in sorted(old.matched.keys() - new.matched.keys()):
            if old.matched[a] in self.differs:
                continue
            problems.append(f"loses the match at {self.where(a)} {old.matched[a]}")
        for unit, data in new.tables.items():
            sections, directives = raw_sections(new.obj / unit)
            old_sections, old_directives = raw_sections(old.obj / unit)
            if sections - old_sections - {".text", ".rdata", ".data", ".bss"} or directives != old_directives:
                problems.append(f"{unit}: new kind of section or linker directive")
            known = {label(n): table_shape(*d) for n, d in old.tables[unit].items()}
            for name, d in data.items():
                if not name.startswith(match.CONSTANTS) and known.get(label(name)) != table_shape(*d):
                    at = new.places.get(name) or ({new.m.places[name]} if name in new.m.places else set())
                    if len(at) != 1 or not self.same_data(new, *d, *at):
                        problems.append(f"{unit}: data {name} changed and does not match retail")
        shapes, before = collections.defaultdict(set), set()
        for name, copies in old.copies.items():
            for unit, f in copies:
                before.add((unit, name, shape(f)))
                shapes[label(name)].add(shape(f))
        live = new.live(set(self.pairs.values()))
        for name, copies in new.copies.items():
            for unit, f in copies:
                if (unit, name, shape(f)) in before or shape(f) in shapes[label(name)]:
                    continue
                found = new.exact(f)
                if name in self.keep:
                    problems.append(f"{name} differs from retail on purpose and may not change")
                elif name in self.differs and not found:
                    notes.append(f"{name} differs from retail, as --differs allows. Read it")
                    deliberate.append((unit, f, None))
                elif not found and name in old.copies and name not in live:
                    notes.append(f"{name} changed too. Nothing in retail seems to use it, so it cannot match")
                elif not found:
                    problems.append(f"{unit}: {name} {'changed' if name in old.copies else 'is new'} but is not exact")
                changed += [(unit, f, a) for a in found]
        for name in old.copies.keys() - new.copies.keys():
            problems += [f"removes {name}, which stands for {self.where(a)}" for a, n in self.pairs.items() if n == name and a not in new.matched]

        gained = {a for a in new.matched if a not in old.matched}
        if not deliberate and not gained & {a for _, _, a in changed}:
            problems.append("no function became exact")
        outside = {r.symbol for copies in old.copies.values() for _, f in copies for r in f.relocs}
        checks = {(f.name, a): f for _, f, a in changed}
        for a in gained:
            f = new.m.functions[new.matched[a]]
            checks.setdefault((f.name, a), f)
            if not new.exact_at(f, a):
                problems.append(f"{f.name} matches only part of {self.where(a)}")
        for (name, a), f in checks.items():
            problems += [f"{name} uses {r.symbol}, which nothing defines" for r in f.relocs
                         if r.local is None and r.symbol not in outside and r.symbol not in new.defined]
            wrong, unsure = self.check_references(new, f, a)
            problems += [f"{name} {w}" for w in wrong]
            notes += [f"{name} {w}" for w in unsure]
        return problems + self.check_used(new, gained), notes, gained, changed + deliberate

    def same_data(self, lib, body, relocs, at):
        ours, theirs = bytearray(body), bytearray(self.retail.image[at:at + len(body)])
        for r in relocs:
            t = self.retail.u32(at + r.offset) - self.retail.base - r.addend
            symbol = r.symbol.replace("??_E", "??_G", 1)
            if symbol in lib.m.functions and t in lib.matched and lib.matched[t] != symbol and not lib.stands_for(symbol, t):
                return False
            ours[r.offset:r.offset + 4] = theirs[r.offset:r.offset + 4] = bytes(4)
        while len(ours) > 4 and not ours[-1]:
            ours.pop()
        return ours == theirs[:len(ours)]

    def check_references(self, lib, f, a):
        """What a matching function names, where the bytes alone do not prove it is what retail names."""
        wrong, unsure = [], []
        for r, t in lib.m.targets(f, a):
            s, at = r.symbol, self.where(t)
            if r.local is not None:
                continue
            if s.startswith(match.CONSTANTS):
                if s not in lib.m.data:
                    wrong.append(f"uses the constant {s}, which has no value")
                continue
            others = lib.uses[t].get(s, set()) - {f.name}
            rivals = sorted(o for o, users in lib.uses[t].items() if o != s and users - {f.name})
            if s.startswith("__imp_"):
                name = s[6:] if s[6] == "?" else re.sub(r"^_|@\d+$", "", s[6:])
                if self.imports.get(t) != name:
                    wrong.append(f"calls {name} where retail calls {self.imports.get(t, at)}")
            elif s in lib.m.functions:
                if t in lib.matched:
                    if lib.matched[t] != s and not lib.stands_for(s, t):
                        wrong.append(f"calls {s} where retail calls {lib.matched[t]} at {at}")
                elif s in lib.matched.values() or s in self.pairs.values() and self.pairs.get(t) != s:
                    wrong.append(f"calls {s} where retail calls something else, at {at}")
                elif rivals and not others:
                    wrong.append(f"calls {s} where other functions call {rivals[0]} at {at}")
                elif not others and self.pairs.get(t) != s:
                    unsure.append(f"calls {s}: check by hand that it is {at}, which does not match yet")
            elif s in lib.m.data and not self.same_data(lib, *lib.m.data[s], t):
                wrong.append(f"uses {s}, whose value differs from retail's at {at}")
            elif rivals and not others:
                wrong.append(f"uses {s} where other functions use {rivals[0]} at {at}")
            elif not others:
                unsure.append(f"uses {s}: check by hand that it is {at}, as nothing else refers to it")
        return wrong, unsure

    def check_used(self, lib, gained):
        """A gained function must be reached from code that was there before, at the address it claims."""
        known = self.old.defined
        users = {a: {u for s, us in lib.uses[a].items() if s == lib.matched[a] or lib.stands_for(s, a) for u in us} - {lib.matched[a]} for a in gained}
        reached = {n for n in lib.defined if n in known}
        while more := {lib.matched[a] for a in gained if users[a] & reached} - reached:
            reached |= more
        problems = []
        for a in sorted(gained):
            name = lib.matched[a]
            if name not in reached:
                problems.append(f"{name} is new, and nothing that matches uses it at {self.where(a)}")
            elif self.pairs.get(a) != name and not users[a]:
                problems.append(f"{name} has the bytes of {self.where(a)}, but nothing shows it is that function")
        return problems

    def check_needed(self, old, new, changed):
        """Undo each change, alone or with the other half of its move. One that makes no difference to the exact functions does not belong."""
        problems, trial, wanted = [], WORK / "trial", collections.defaultdict(dict)
        for unit, f, _ in changed:
            wanted[unit][label(f.name)] = shape(f)

        added = collections.Counter(label(n) for data in (WORK / "new").rglob("*.obj") for n in {f.name for f in match.load_object(data)[0]})

        def matters(job, undone):
            """Whether an exact function changes without these changes, or None if they cannot be undone by themselves."""
            unit = f"{job[0]}/{job[2].name}.obj"
            # keep later line numbers, which some assertions compile in
            for fix in (True, False):
                for path in {path for path, _ in undone}:
                    theirs, lines = old[path].text.split("\n"), new[path].text.split("\n")
                    for i, i2, j, j2 in sorted((h for other, h in undone if other == path), reverse=True):
                        lines[j:j2] = theirs[i:i2] + [f"#line {j2 + 1}"] * (fix and i2 - i != j2 - j)
                    write(path, "\n".join(lines).encode("latin1"))
                if not compile_jobs([job], trial):
                    now = {label(f.name): shape(f) for f in match.load_object(trial / unit)[0]}
                    # undoing half of a move leaves a function out
                    kept = {label(f.name) for f in match.load_object(WORK / "new" / unit)[0]}
                    was = {label(n) for n, copies in self.old.copies.items() if any(u == unit for u, _ in copies)}
                    if {n for n in kept - now.keys() if n in was or added[n] == 1} - wanted[unit].keys():
                        return None
                    return any(now.get(n) != s for n, s in wanted[unit].items())
            return None

        def verdict(undone):
            paths = {path for path, _ in undone}
            found = False
            for job in dependents(self.jobs, paths):
                if f"{job[0]}/{job[2].name}.obj" in wanted or str(job[2].relative_to(SRC)) in paths:
                    found = matters(job, undone)
                    if found is not False:
                        break
            if found is False and len(undone) > 1:
                # undoing part of a move out of a header can leave a function that every user of the header defines
                users = dependents(self.jobs, paths)
                shutil.rmtree(trial, ignore_errors=True)
                compile_jobs(users, trial)
                objects = [o.relative_to(trial) for o in trial.rglob("*.obj")]
                ours, undid = ({n for n, k in collections.Counter(n for o in objects for n in single_functions(d / o)).items() if k > 1}
                               for d in (WORK / "new", trial))
                if undid - ours:
                    found = None
            for path in paths:
                write(path, new[path].blob)
            return found

        blocks = []
        for path, source in new.items():
            hunks = list(find_hunks(old[path], source))
            for k, h in enumerate(hunks):
                # the diff can split one end of a move at a blank line or a brace
                if k and not re.search(r"\w", " ".join(source.lines[hunks[k - 1][3]:h[2]])):
                    blocks[-1].append((path, h))
                else:
                    blocks.append([(path, h)])
        for mine in blocks:
            for change in mine:
                needed = verdict([change])
                # the other half of a move can be in another file
                for other in sorted(blocks, key=lambda b: b[0][0] != change[0]):
                    if needed is not None:
                        break
                    if other != mine:
                        needed = verdict(mine + other)
                if needed is False:
                    problems.append(f"{change[0]}:{change[1][2] + 1}: undoing this change makes no difference to the exact functions. Leave it out")
        return problems

    def judge(self, branch):
        tree, old, new = self.changes(branch)
        if problems := check_text(old, new, self.tainted):
            raise Reject("\n".join(problems))
        units = dependents(self.jobs, new)
        try:
            fresh = self.run_clang([j for j in units if ("x86_64", str(j[2].relative_to(SRC))) not in self.warnings])
            self.warnings.update(fresh)
            for path, source in new.items():
                write(path, source.blob)
            if problems := self.check_active(old, new):
                raise Reject("\n".join(problems))
            obj = WORK / "new"
            shutil.rmtree(obj, ignore_errors=True)
            shutil.copytree(self.obj, obj, copy_function=os.link)
            if failed := compile_jobs(units, obj):
                raise Reject("does not compile for retail's target\n" + "\n".join(failed[:5]))
            library = Library(self.retail, obj)
            problems, notes, gained, changed = self.check_functions(library)
            warnings = self.run_clang(units)
            worse, more = self.check_clang(self.warnings, warnings)
            if problems := problems + worse or self.check_needed(old, new, changed):
                raise Reject("\n".join(dict.fromkeys(problems)))
        except Reject:
            for path, source in old.items():
                write(path, source.blob)
            raise
        names = [f"{self.where(a)} {library.matched[a]}" for a in sorted(gained)]
        title = f"Match {len(names)} more physics function{'s' * (len(names) != 1)} with retail" if names else "Differ from retail on purpose"
        self.current = git("commit-tree", tree, "-p", self.current, "-m", title + "\n\n" + "\n".join(names)).strip()
        self.obj = WORK / f"accepted-{self.current[:16]}"
        obj.rename(self.obj)
        library.obj = self.obj
        before, self.old = self.old, library
        self.warnings.update(warnings)
        return before, names, list(dict.fromkeys(notes + more))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("retail", type=Path)
    parser.add_argument("--base", required=True, help="the trusted commit the branches build on")
    parser.add_argument("--differs", action="append", default=[], metavar="SYMBOL", help="a function these branches may change without matching")
    parser.add_argument("branches", nargs="+")
    args = parser.parse_args()
    try:
        gate = Gate(args.retail, args.base, args.differs)
    except Reject as e:
        sys.exit(str(e))
    for old in WORK.glob("accepted-*"):
        shutil.rmtree(old)
    print(f"base {gate.base[:8]}: {gate.total(gate.old)} match", flush=True)
    rejected = 0
    for branch in args.branches:
        try:
            before, names, notes = gate.judge(branch)
        except Reject as e:
            rejected += 1
            print(f"\nREJECTED {branch}", *str(e).split("\n"), sep="\n  ", flush=True)
            continue
        print(f"\nACCEPTED {branch}: {gate.total(gate.old)} match, was {gate.total(before)}",
              *(f"+ {n}" for n in names), *(f"review: {n}" for n in notes), sep="\n  ", flush=True)
    if gate.current != gate.base:
        git("update-ref", "refs/gate/accepted", gate.current)
        print(f"\nreview with: git diff {gate.base[:12]} refs/gate/accepted")
    return rejected > 0


if __name__ == "__main__":
    sys.exit(main())

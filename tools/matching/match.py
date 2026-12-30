#!/usr/bin/env python3
"""
Compare compiled objects with retail Portal 2's vphysics.dll, function by function.

  match.py RETAIL_DLL report           how many functions and bytes match
  match.py RETAIL_DLL near [TEXT]      unmatched functions, smallest difference first
  match.py RETAIL_DLL diff TEXT        both versions of a function side by side

A function matches when every byte is equal once addresses are masked, every function and
variable it names sits at one address in the whole DLL, and its constants are equal. It does not
count where retail's calls or tables of virtual functions show that ours has another function in
that place, with other bytes. report lists those.
near and diff need the capstone module.
"""

import argparse
import bisect
import collections
import difflib
import math
import re
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONSTANTS = ("__real@", "??_C@", "__xmm@")
# shorter functions, such as empty ones, match too many addresses to count twice
SHORT = 16

Function = collections.namedtuple("Function", "name code relocs object")
Reloc = collections.namedtuple("Reloc", "offset symbol relative addend local")


class Retail:
    def __init__(self, path):
        data = Path(path).read_bytes()
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        count, optional = struct.unpack_from("<H12xH", data, pe + 6)
        self.base = struct.unpack_from("<I", data, pe + 24 + 28)[0]
        image = bytearray(struct.unpack_from("<I", data, pe + 24 + 56)[0])
        for i in range(count):
            _, va, size, offset = struct.unpack_from("<4I", data, pe + 24 + optional + 40 * i + 8)
            image[va:va + size] = data[offset:offset + size]
        self.image = bytes(image)
        self.sizes = {}
        for line in (HERE / "functions.txt").read_text().splitlines():
            if not line.startswith("#"):
                address, size = line.split()
                self.sizes[int(address, 16) - self.base] = int(size)
        self.end = max(a + s for a, s in self.sizes.items())

    def u32(self, at):
        return struct.unpack_from("<I", self.image, at)[0]


def load_object(path):
    """Functions and named data of one COFF object."""
    b = path.read_bytes()
    count, symbols, symbol_count, optional = struct.unpack_from("<H4xIIH", b, 2)
    strings = symbols + 18 * symbol_count
    table = [None] * symbol_count
    i = 0
    while i < symbol_count:
        raw = b[symbols + 18 * i:symbols + 18 * i + 8]
        if raw[:4] == bytes(4):
            start = strings + struct.unpack_from("<I", raw, 4)[0]
            raw = b[start:b.index(b"\0", start)]
        value, section, kind, storage, extra = struct.unpack_from("<IhHBB", b, symbols + 18 * i + 8)
        table[i] = (raw.rstrip(b"\0").decode("latin1"), value, section, kind, storage)
        i += 1 + extra
    functions, data = [], {}
    for s in range(count):
        size, offset, relocs, _, n, _, flags = struct.unpack_from("<IIIIHHI", b, 20 + optional + 40 * s + 16)
        body = b[offset:offset + size] if offset else bytes(size)
        entries = [struct.unpack_from("<IIH", b, relocs + 10 * k) for k in range(n)]
        code = flags & 0x20
        names = sorted((y[1], y[0]) for y in table if y and y[2] == s + 1 and not y[0].startswith(".")
                       and (y[3] == 0x20 if code else y[4] in (2, 3)))
        for k, (start, name) in enumerate(names):
            stop = names[k + 1][0] if k + 1 < len(names) else size
            inside = []
            for at, index, kind in entries:
                if start <= at < stop:
                    y = table[index]
                    inside.append(Reloc(at - start, y[0], kind == 0x14, struct.unpack_from("<i", body, at)[0],
                                        y[1] - start if y[2] == s + 1 else None))
            if code:
                functions.append(Function(name, body[start:stop].rstrip(b"\xcc"), inside, path))
            else:
                data[name] = (body[start:stop], inside)
    return functions, data


class Matcher:
    def __init__(self, retail, objects):
        self.retail = retail
        self.functions, self.data = {}, {}
        self.by_object = collections.OrderedDict()
        for path in sorted(objects.rglob("*.obj")):
            functions, data = load_object(path)
            self.by_object[path] = functions
            for f in functions:
                self.functions.setdefault(f.name, f)
            for name, value in data.items():
                self.data.setdefault(name, value)
        self.starts = sorted(retail.sizes)
        self.masked = {name: self.find(f) for name, f in self.functions.items() if f.code}
        self.settle()
        self.disputed = self.find_disputed()
        for a in self.disputed:
            self.matched.pop(a, None)

    def find(self, f):
        """Retail functions with the same bytes outside addresses."""
        mask = bytearray(b"y" * len(f.code))
        for r in f.relocs:
            mask[r.offset:r.offset + 4] = b"nnnn"
        run = max(re.finditer(rb"y+", mask), key=lambda m: len(m[0]), default=None)
        if run is None or len(run[0]) < 3:
            return []
        image, found = self.retail.image, []
        needle = f.code[run.start():run.end()]
        at = image.find(needle, 0, self.retail.end)
        while at >= 0:
            a = at - run.start()
            if a in self.retail.sizes and all(image[a + k] == f.code[k] for k in range(len(f.code)) if mask[k] == ord("y")):
                found.append(a)
            at = image.find(needle, at + 1, self.retail.end)
        return found

    def targets(self, f, address):
        """Each symbol the function names, with the address retail has in its place."""
        for r in f.relocs:
            value = self.retail.u32(address + r.offset)
            if r.relative:
                value = (value + address + r.offset + 4) & 0xFFFFFFFF
            else:
                value -= self.retail.base
            yield r, value - r.addend

    def constants_equal(self, f, address):
        for r, target in self.targets(f, address):
            if r.local is not None:
                if target != address + r.local:
                    return False
            elif r.symbol.startswith(CONSTANTS) and r.symbol in self.data:
                body, relocs = self.data[r.symbol]
                if not relocs and self.retail.image[target:target + len(body)] != body:
                    return False
        return True

    def settle(self, misplaced=frozenset()):
        """Keep only matches that agree on where every symbol is."""
        def key(f, symbol):
            return symbol if symbol[:1] in "?_" and not symbol.startswith(("_$", "_VPHYSICS_")) else (f.object, symbol)

        now = {}
        for name, addresses in self.masked.items():
            good = {a for a in addresses if (name, a) not in misplaced and self.constants_equal(self.functions[name], a)}
            if good:
                now[name] = good
        while True:
            votes = collections.defaultdict(collections.Counter)
            for name, addresses in now.items():
                if len(addresses) == 1:
                    f, (address,) = self.functions[name], addresses
                    votes[name][address] += 5
                    for r, target in self.targets(f, address):
                        if r.local is None and not r.symbol.startswith(CONSTANTS):
                            votes[key(f, r.symbol)][target] += 1
            self.places = {s: c.most_common(1)[0][0] for s, c in votes.items()}
            kept = {}
            for name, addresses in now.items():
                f = self.functions[name]
                good = {a for a in addresses if self.places.get(name, a) == a and all(
                    r.local is not None or r.symbol.startswith(CONSTANTS) or self.places.get(key(f, r.symbol), t) == t
                    for r, t in self.targets(f, a))}
                if good:
                    kept[name] = good
            if kept == now:
                break
            now = kept
        wrong = {s for s in self.data if s in self.places and not self.same_data(s)}
        self.matched = {}
        for name, addresses in now.items():
            f = self.functions[name]
            if any(r.symbol in wrong for r in f.relocs) or (len(addresses) > 1 and len(f.code) < SHORT):
                continue
            for a in addresses:
                self.matched[a] = name

        self.place_short(misplaced)
        more = self.find_misplaced(now)
        if more:
            self.settle(misplaced | more)

    def find_misplaced(self, found):
        """Matches that call an address where a different function was found."""
        def shape(name):
            f = self.functions[name]
            code = bytearray(f.code)
            for r in f.relocs:
                code[r.offset:r.offset + 4] = bytes(4)
            return bytes(code)

        names = collections.defaultdict(set)
        for name, addresses in [*found.items(), *((n, [a]) for a, n in self.matched.items())]:
            for a in addresses:
                names[a].add(name)
        shapes = {a: {shape(n) for n in names[a]} for a in self.matched}
        return {(name, a) for a in self.matched for name in names[a]
                if any(r.symbol in self.functions and t in shapes and shape(r.symbol) not in shapes[t]
                       for r, t in self.targets(self.functions[name], a))}

    def find_disputed(self):
        """Where retail has the bytes of one of our functions, but calls or tables put a different one: address -> names."""
        def fits(name, a):
            f = self.functions[name]
            masked = {r.offset + k for r in f.relocs for k in range(4)}
            return self.constants_equal(f, a) and \
                all(k in masked or c == self.retail.image[a + k] for k, c in enumerate(f.code))

        def refer(uses, relocs):
            for r, a in relocs:
                name = r.symbol if r.symbol in self.functions else r.symbol.replace("??_E", "??_G", 1)
                if r.local is None and name in self.functions and a in self.matched:
                    uses[a].add(name)

        # of the tables that share an address, only the one that agrees best with retail is there
        tables = collections.defaultdict(list)
        for name in sorted(s for s in self.places if isinstance(s, str) and s.startswith("??_7") and s in self.data):
            at = self.places[name]
            relocs = [(r, self.retail.u32(at + r.offset) - self.retail.base - r.addend) for r in self.data[name][1]]
            uses = collections.defaultdict(set)
            refer(uses, relocs)
            tables[at].append((sum(fits(n, a) for a, names in uses.items() for n in names), relocs))
        from_tables = collections.defaultdict(set)
        for rivals in tables.values():
            refer(from_tables, max(rivals, key=lambda x: x[0])[1])

        uses, before = from_tables, None
        while uses != before:
            before, uses = uses, collections.defaultdict(set, {a: set(names) for a, names in from_tables.items()})
            for a, name in self.matched.items():
                # functions with the same bytes share a match, and what refers to it tells which one it is
                for n in {n for n in before.get(a, ()) if fits(n, a)} or {name}:
                    refer(uses, self.targets(self.functions[n], a))
        return {a: wrong for a, names in uses.items() if (wrong := sorted(n for n in names if not fits(n, a)))}

    def place_short(self, misplaced):
        """Match functions too short to search for, where a call or a table of virtual functions gives the address."""
        base = self.retail.base
        for table in [s for s in self.places if isinstance(s, str) and s.startswith("??_7") and s in self.data]:
            for r in self.data[table][1]:
                symbol = r.symbol
                if symbol not in self.functions:
                    symbol = symbol.replace("??_E", "??_G", 1)
                self.places.setdefault(symbol, self.retail.u32(self.places[table] + r.offset) - base - r.addend)
        for name, f in self.functions.items():
            a = self.places.get(name)
            if a in self.matched or a not in self.retail.sizes or len(f.code) > self.retail.sizes[a] or (name, a) in misplaced:
                continue
            masked = {r.offset + k for r in f.relocs for k in range(4)}
            if all(k in masked or f.code[k] == self.retail.image[a + k] for k in range(len(f.code))) and \
                    self.retail.sizes[a] == len(f.code) and self.constants_equal(f, a) and \
                    all(r.local is not None or r.symbol.startswith(CONSTANTS) or self.places.get(r.symbol, t) == t
                        for r, t in self.targets(f, a)):
                self.matched[a] = name

    def same_data(self, symbol):
        body, relocs = self.data[symbol]
        if not any(body):
            return True
        at = self.places[symbol]
        ours, theirs = bytearray(body), bytearray(self.retail.image[at:at + len(body)])
        for r in relocs:
            if r.symbol in self.functions and self.places.get(r.symbol, 0) and \
                    self.retail.u32(at + r.offset) - self.retail.base - r.addend != self.places[r.symbol]:
                return False
            ours[r.offset:r.offset + 4] = theirs[r.offset:r.offset + 4] = bytes(4)
        while len(ours) > 4 and not ours[-1]:
            ours.pop()
        return ours == theirs[:len(ours)]

    def pairs(self):
        """Pair the other functions with retail by who refers to them or by pairs.txt, or else by link order and similarity."""
        weights = {a: weigh(tokens(self.retail.image[a:a + s], a + self.retail.base)) for a, s in self.retail.sizes.items()}
        best = {}
        for functions in self.by_object.values():
            fixed = {f.name: a for a, n in self.matched.items() for f in functions if f.name == n}
            anchors = sorted(a for a in fixed.values() if self.retail.sizes[a] >= 24)
            if not anchors:
                continue
            groups = [[anchors[0]]]
            for a in anchors[1:]:
                if a - groups[-1][-1] < 0x6000:
                    groups[-1].append(a)
                else:
                    groups.append([a])
            group = max(groups, key=len)
            near = self.starts[bisect.bisect_left(self.starts, group[0] - 0x2800):bisect.bisect(self.starts, group[-1] + 0x2800)]
            score = [[0] * (len(near) + 1) for _ in range(len(functions) + 1)]
            like = [[0] * len(near) for _ in functions]
            for i, f in enumerate(functions):
                w = weigh(tokens(f.code, 0, f.relocs))
                for j, a in enumerate(near):
                    like[i][j] = 1.5 if fixed.get(f.name) == a else cosine(w, weights[a])
                    score[i + 1][j + 1] = max(score[i][j + 1], score[i + 1][j],
                                              score[i][j] + (like[i][j] - .45) * math.log(8 + len(f.code)))
            i, j = len(functions), len(near)
            while i and j:
                if score[i][j] == score[i - 1][j]:
                    i -= 1
                elif score[i][j] == score[i][j - 1]:
                    j -= 1
                else:
                    i, j = i - 1, j - 1
                    a, s = near[j], like[i][j]
                    if a not in self.matched and s >= .6 and s > best.get(a, (0,))[0]:
                        best[a] = (s, functions[i])
        # a function that matching code or a table of virtual functions refers to needs no guess
        found = set(self.matched.values())
        known = [line.split() for line in (HERE / "pairs.txt").read_text().splitlines() if line[:1] != "#"]
        for name, a in [*((n, int(a, 16) - self.retail.base) for a, n in known), *self.places.items()]:
            if a in self.retail.sizes and a not in self.matched and name in self.functions and name not in found:
                best = {b: (s, f) for b, (s, f) in best.items() if f.name != name}
                best[a] = (2, self.functions[name])
        return best

    def lines(self, f, address):
        """Both versions as instruction lists, with symbols in place of addresses."""
        relocs = {r.offset + k: r for r in f.relocs for k in range(4)}
        ours, theirs = [], []
        for at, size, name, args in disassemble(f.code, 0):
            r = next((relocs[k] for k in range(at, at + size) if k in relocs), None)
            if name[0] == "j" and r is None:
                args = f"{int(args, 0) - at:+d}" if re.match(r"(0x)?[0-9a-f]+$", args) else args
            elif r:
                args = "*" if name[0] == "j" or name == "call" else ADDRESS.sub("*", args, count=1)
            ours.append((name, args, r.symbol if r else ""))
        names = {a: n for n, a in self.places.items() if isinstance(n, str)}
        base, size = self.retail.base, self.retail.sizes[address]
        for at, _, name, args in disassemble(self.retail.image[address:address + size], address + base):
            to = re.search(r"0x10[01][0-9a-f]{5}", args)
            symbol = ""
            if to and name[0] == "j" and address + base <= int(to[0], 16) < address + base + size:
                args = f"{int(to[0], 16) - at:+d}"
            elif to:
                symbol = names.get(int(to[0], 16) - base, to[0])
                args = "*" if name == "call" and args == to[0] else args.replace(to[0], "*")
            theirs.append((name, args, symbol))
        return ours, theirs


ADDRESS = re.compile(r"(?<![\w*])(0x[0-9a-f]+|\d+)(?=\]|$)")


def disassemble(code, address):
    from capstone import CS_ARCH_X86, CS_MODE_32, Cs
    return Cs(CS_ARCH_X86, CS_MODE_32).disasm_lite(code, address)


def tokens(code, address, relocs=()):
    masked = {r.offset + k for r in relocs for k in range(4)}
    for at, size, name, args in disassemble(code, address):
        if name[0] == "j" or name == "call":
            args = "" if re.match(r"(0x)?[0-9a-f]+$", args) else args
        elif address:
            args = re.sub(r"0x10[0-9a-f]{6}", "*", args)
        elif any(k in masked for k in range(at, at + size)):
            args = re.sub(r"0x[0-9a-f]+|(?<=\[)\d+", "*", args)
        yield f"{name} {args}"


def weigh(words):
    count = collections.Counter()
    for word in words:
        count[word] += 1
        count[word.split(" ")[0]] += .3
    return count, math.sqrt(sum(v * v for v in count.values())) or 1


def cosine(a, b):
    return sum(v * b[0][k] for k, v in a[0].items() if k in b[0]) / (a[1] * b[1])


def is_padding(line):
    return re.match(r"(nop|lea (e\w\w), \[\2\]|mov edi, edi|lea esp, \[esp\])$", f"{line[0]} {line[1]}".strip())


def compare(ours, theirs):
    ours, theirs = ([x for x in side if not is_padding(x)] for side in (ours, theirs))
    def key(x):
        return x[0] if x[0][0] == "j" else x[:2]
    matcher = difflib.SequenceMatcher(None, [key(x) for x in ours], [key(x) for x in theirs], autojunk=False)
    for tag, i, i2, j, j2 in matcher.get_opcodes():
        for k in range(max(i2 - i, j2 - j)):
            yield tag == "equal", ours[i + k] if i + k < i2 else None, theirs[j + k] if j + k < j2 else None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("retail", type=Path)
    parser.add_argument("command", choices=("report", "near", "diff"))
    parser.add_argument("text", nargs="?", default="")
    parser.add_argument("--objects", type=Path, default=HERE.parents[1] / "build_windows" / "matching" / "obj")
    args = parser.parse_args()
    m = Matcher(Retail(args.retail), args.objects)
    sizes, base = m.retail.sizes, m.retail.base

    if args.command == "report":
        done = collections.Counter()
        for a, name in m.matched.items():
            done[m.functions[name].object.relative_to(args.objects).parts[0]] += sizes[a]
        for name, size in done.most_common():
            print(f"{name:20} {size:7} bytes match")
        matched, total = sum(sizes[a] for a in m.matched), sum(sizes.values())
        print(f"{len(m.matched)} of {len(sizes)} functions match ({len(m.matched) / len(sizes):.1%})")
        print(f"{matched} of {total} bytes match ({matched / total:.1%})")
        for a, names in sorted(m.disputed.items()):
            print(f"not counted: {a + base:x} has the bytes of another function than {', '.join(names)}")
        return
    found = []
    for a, (_, f) in m.pairs().items():
        if args.text in f.name or args.text == f"{a + base:x}":
            rows = list(compare(*m.lines(f, a)))
            found.append((sum(not equal for equal, _, _ in rows), a, f, rows))
    found.sort(key=lambda x: x[:2])
    for different, a, f, rows in found:
        print(f"{different:4} lines differ  {a + base:x}  {f.object.stem}  {f.name}")
        if args.command == "diff":
            for equal, ours, theirs in rows:
                left, right = (" ".join(x).strip()[:58] if x else "" for x in (ours, theirs))
                print(f"  {' ' if equal else '*'} {left:58} | {right}")
    if args.command == "near":
        print(f"{len(found)} functions, {sum(sizes[x[1]] for x in found)} bytes")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
Compare the code that moves the player in our 32-bit Windows build with retail's server.dll, client.dll or engine.dll.

  movement.py RETAIL_DLL report         how many functions match, and which do not
  movement.py RETAIL_DLL report --all   the matching functions too
  movement.py RETAIL_DLL diff TEXT      both versions of a function side by side

It starts at the source files that hold movement and follows every call they make, into the shared math too.
match.py says when a function matches. Run tools/windows/build.py first. All of this needs the capstone module.
"""

import argparse
import bisect
import collections
import re
import struct
import sys
from pathlib import Path

import match

ROOT = Path(__file__).resolve().parents[2]
SHARED = """gamemovement portal_gamemovement portal_player_shared trigger_tractorbeam_shared trigger_catapult_shared
paint_power_info paint_power_user_interface movevars_shared"""
FILES = {
    "server": f"{SHARED} player_command movehelper_server",
    "client": f"{SHARED} in_main usercmd prediction movehelper_client",
    "engine": "cmodel cmodel_bsp cmodel_disp dispcoll_common enginetrace gametrace_engine",
}
LIBRARIES = "mathlib tier0 tier1 tier2 tier3 vstdlib bonesetup"


def load_object(path, load=match.load_object):
    """Give file-local C names their file, because several files have a variable of the same name."""
    functions, data = load(path)
    local = {n: f"_$local {path.stem} {n}" for n in data if n[0] == "_" and not n.startswith((*match.CONSTANTS, "__mask@"))}
    rename = lambda relocs: [r._replace(symbol=local.get(r.symbol, r.symbol)) for r in relocs]
    return [f._replace(relocs=rename(f.relocs)) for f in functions], {local.get(n, n): (b, rename(r)) for n, (b, r) in data.items()}


match.load_object = load_object


class Retail(match.Retail):
    """A DLL without a list of functions. Their starts are found in its code and its relocations."""

    def __init__(self, path):
        data = path.read_bytes()
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        count, optional = struct.unpack_from("<H12xH", data, pe + 6)
        self.base = struct.unpack_from("<I", data, pe + 24 + 28)[0]
        image = bytearray(struct.unpack_from("<I", data, pe + 24 + 56)[0])
        for i in range(count):
            at = pe + 24 + optional + 40 * i
            vsize, va, size, offset = struct.unpack_from("<4I", data, at + 8)
            image[va:va + min(size, vsize)] = data[offset:offset + min(size, vsize)]
            if data[at:at + 5] == b".text":
                low, self.end = va, va + min(size, vsize)
        self.image = image = bytes(image)

        # a start after padding is certain. others may be bytes that only look like an address, so they end nothing
        certain = {m.end() for m in re.finditer(rb"\xcc(?=[^\xcc])", image[:self.end]) if m.end() >= low and not m.end() % 16}
        found = {low + m.start() + 5 + struct.unpack("<i", m[1])[0]
                 for m in re.finditer(rb"(?=[\xe8\xe9](....))", image[low:self.end], re.S)}
        at, size = struct.unpack_from("<2I", data, pe + 24 + 96 + 40)
        end = at + size
        while at < end:
            page, block = struct.unpack_from("<2I", image, at)
            if not block:
                break
            for (entry,) in struct.iter_unpack("<H", image[at + 8:at + block]):
                if entry >> 12 == 3:
                    found.add(self.u32(page + (entry & 0xFFF)) - self.base)
            at += block
        ends = sorted(certain) + [self.end]
        self.sizes = {a: len(image[a:ends[bisect.bisect(ends, a)]].rstrip(b"\xcc"))
                      for a in certain | {a for a in found if low <= a < self.end and not a % 16}}

    def u32(self, at):
        return super().u32(at) if 0 <= at <= len(self.image) - 4 else 0


class Matcher(match.Matcher):
    def find(self, f):
        """The same as match.py's, with an index by the first bytes, because these DLLs are 20 times larger."""
        image, spans, at = self.retail.image, [], 0
        for r in sorted(f.relocs):
            spans.append((at, f.code[at:r.offset]))
            at = r.offset + 4
        spans = [(i, code) for i, code in (*spans, (at, f.code[at:])) if code]
        start, key = max(spans, key=lambda s: (min(len(s[1]), 8), -s[0]), default=(0, b""))
        key = key[:8]
        if len(key) < 3:
            return []
        self.index = getattr(self, "index", {})
        if (start, len(key)) not in self.index:
            table = self.index[start, len(key)] = collections.defaultdict(list)
            for a in self.starts:
                table[image[a + start:a + start + len(key)]].append(a)
        size = len(f.code)
        found = [a for a in self.index[start, len(key)].get(key, ())
                 if all(image.startswith(code, a + i) for i, code in spans) and (not (a + size) % 16 or image[a + size] == 0xCC)]
        for a in found:
            self.retail.sizes[a] = size
        return found

    def same_at(self, f, address):
        """Whether a function has the same bytes and constants at one address."""
        hidden = {r.offset + k for r in f.relocs for k in range(4)}
        return all(k in hidden or self.retail.image[address + k] == c for k, c in enumerate(f.code)) and \
            self.constants_equal(f, address)

    def nearest(self, f):
        """The most similar unmatched retail function, looked for beside the matched ones of the same file."""
        near = {self.places[f.name]} if f.name in self.places else set()
        for a, name in self.matched.items():
            if not near or f.name not in self.places:
                if self.functions[name].object == f.object:
                    i = bisect.bisect(self.starts, a)
                    near.update(self.starts[max(0, i - 40):i + 40])
        ours, best = match.weigh(match.tokens(f.code, 0, f.relocs)), (0, None)
        for a in near:
            size = self.retail.sizes.get(a, 0)
            if a not in self.matched and .4 < size / len(f.code) < 2.5:
                theirs = match.weigh(match.tokens(self.retail.image[a:a + size], a + self.retail.base))
                best = max(best, (match.cosine(ours, theirs), a), key=lambda x: x[0])
        return best


def reached(m, files, libraries):
    """Movement's functions and all they call, each with whether it matches."""
    # the linker drops functions that nothing names, such as helpers inlined everywhere
    named = {r.symbol for functions in m.by_object.values() for f in functions for r in f.relocs if r.symbol != f.name}
    named |= {r.symbol for _, relocs in m.data.values() for r in relocs}
    queue = [f.name for path, functions in m.by_object.items() if path.name.split(".")[0] in files
             for f in functions if f.name in named and m.functions[f.name].object == f.object]
    start, seen, matched = set(queue), set(queue), set(m.matched.values())
    for name in queue:
        f = m.functions.get(name) or libraries[name]
        same = name in matched or name in m.places and m.same_at(f, m.places[name])
        if f.code and (same or name in start or name in m.places):
            yield f, same
        for r in f.relocs:
            if r.symbol not in seen and (r.symbol in m.functions or r.symbol in libraries):
                seen.add(r.symbol)
                queue.append(r.symbol)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dll", type=Path, help="retail's server.dll, client.dll or engine.dll")
    parser.add_argument("command", choices=("report", "diff"))
    parser.add_argument("text", nargs="?", default="")
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    side, objects = args.dll.stem, ROOT / "build_windows/obj"
    libraries = {f.name: f for folder in LIBRARIES.split() for path in (objects / folder).rglob("*.obj")
                 for f in load_object(path)[0]}
    m = Matcher(Retail(args.dll), objects / (side if side == "engine" else f"{side}_portal2"))
    rows = [(f.object.name.split(".")[0], f, same) for f, same in reached(m, FILES[side].split(), libraries)]
    if args.command == "report":
        for file in (*FILES[side].split(), "the rest"):
            of = [r for r in rows if r[0] == file or file == "the rest" and r[0] not in FILES[side].split()]
            print(f"{file:32}{sum(r[2] for r in of):5} of {len(of):5} functions"
                  f"{sum(len(r[1].code) for r in of if r[2]):8} of {sum(len(r[1].code) for r in of):8} bytes")
        print(f"{side}: {sum(r[2] for r in rows)} of {len(rows)} functions")
    for file, f, same in sorted(rows, key=lambda r: (r[0], r[1].name)):
        if same:
            if args.all:
                print(f"  same       {len(f.code):6}  {file}  {f.name}")
            continue
        if args.command == "diff" and args.text not in f.name:
            continue
        score, a = m.nearest(f)
        if a is None:
            print(f"  not found  {len(f.code):6}  {file}  {f.name}")
            continue
        print(f"  {score:9.2f}  {len(f.code):6}  {file}  {f.name}  {a + m.retail.base:x}")
        if args.command == "diff":
            for equal, *both in match.compare(*m.lines(f, a)):
                left, right = (" ".join(x).strip()[:70] if x else "" for x in both)
                print(f"  {' ' if equal else '*'} {left:70} | {right}")


if __name__ == "__main__":
    sys.exit(main())

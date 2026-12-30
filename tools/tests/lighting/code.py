#!/usr/bin/env python3
"""Search retail's libraries for the machine code of our 32-bit Windows build.

    code.py RETAIL_BIN BUILD_DIR             how much of each lighting source file is in retail
    code.py RETAIL_BIN BUILD_DIR --differs   also name the functions whose code differs

RETAIL_BIN is a Portal 2 Steam install. Nothing in it runs. A function counts as the same when all
its bytes are in retail's library, leaving out addresses. One that is not is either different, when
matching code or a class names retail's version of it, or was never linked into retail on its own.
"""
import argparse
import collections
import pathlib
import re
import struct
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "matching"))
from match import load_object

SHORT = 24
FILES = {
    "bin/engine.dll": ("walls, floors and models", """engine/engine/gl_lightmap engine/engine/gl_rlight
        engine/engine/gl_rsurf engine/engine/lightcache engine/engine/l_studio engine/engine/staticpropmgr
        engine/engine/shadowmgr engine/engine/gl_matsysiface"""),
    "portal2/bin/client.dll": ("particles, ropes, beams and the finished picture", """
        client_portal2/game/client/c_rope client_portal2/game/client/view_beams
        client_portal2/game/shared/beam_shared client_portal2/game/shared/sprite
        client_portal2/game/client/particlemgr client_portal2/game/client/particles_new
        client_portal2/game/client/clientshadowmgr client_portal2/game/client/viewrender
        client_portal2/game/client/viewpostprocess particles/particles/*"""),
}


class Library:
    def __init__(self, path):
        data = path.read_bytes()
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        count, optional = struct.unpack_from("<H12xH", data, pe + 6)
        self.base = struct.unpack_from("<I", data, pe + 24 + 28)[0]
        image = bytearray(struct.unpack_from("<I", data, pe + 24 + 56)[0])
        for i in range(count):
            at = pe + 24 + optional + 40 * i
            _, place, size, offset = struct.unpack_from("<4I", data, at + 8)
            image[place:place + size] = data[offset:offset + size]
            if data[at:at + 5] == b".text":
                self.start, self.code = place, data[offset:offset + size]
        self.image = bytes(image)

    def find(self, function):
        """Where the function's bytes are, leaving out addresses."""
        mask = bytearray(b"y" * len(function.code))
        for r in function.relocs:
            mask[r.offset:r.offset + 4] = b"nnnn"
        runs = sorted(re.finditer(rb"y+", mask), key=lambda run: run.start() - run.end())
        needle = function.code[runs[0].start():runs[0].end()]
        at = self.code.find(needle)
        while at >= 0:
            start = at - runs[0].start()
            if start >= 0 and all(self.code[start + r.start():start + r.end()] == function.code[r.start():r.end()]
                                  for r in runs):
                return start
            at = self.code.find(needle, at + 1)
        return None

    def named(self, function, start):
        """Everything this function names, with the address retail has in its place."""
        for r in function.relocs:
            if r.local is None:
                to = struct.unpack_from("<i", self.code, start + r.offset)[0]
                yield r.symbol, to + start + r.offset + 4 if r.relative else to - self.base - self.start - r.addend

    def table(self, start):
        """The functions in a table of virtual functions."""
        at = start + self.start
        while True:
            to = struct.unpack_from("<I", self.image, at)[0] - self.base - self.start
            if not 0 <= to < len(self.code):
                return
            yield to
            at += 4


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("retail", type=pathlib.Path)
    parser.add_argument("build", type=pathlib.Path)
    parser.add_argument("--differs", action="store_true")
    args = parser.parse_args()
    for name, (what, files) in FILES.items():
        library = Library(args.retail / name)
        found, places, tables, rows = {}, collections.defaultdict(collections.Counter), {}, []
        for pattern in files.split():
            for path in sorted((args.build / "obj").glob(pattern + ".cpp.obj")):
                functions, data = load_object(path)
                functions = [f for f in functions if len(f.code) >= SHORT]
                tables.update({name: value[1] for name, value in data.items() if name.startswith("??_7")})
                rows.append((path.name[:-len(".cpp.obj")], functions))
                for f in functions:
                    if f.name not in found:
                        found[f.name] = library.find(f)
                        if found[f.name] is not None:
                            for symbol, to in library.named(f, found[f.name]):
                                places[symbol][to] += 1
        for symbol, entries in tables.items():
            if symbol in places:
                for r, to in zip(entries, library.table(places[symbol].most_common(1)[0][0])):
                    places[r.symbol][to] += 1
        print(f"\n{name}: {what}")
        for source, functions in rows:
            sizes = collections.Counter()
            different = []
            for f in functions:
                kind = "same" if found[f.name] is not None else "differs" if f.name in places else "unlinked"
                sizes[kind] += len(f.code)
                if kind == "differs":
                    different.append(f)
            linked = sizes["same"] + sizes["differs"]
            print(f"  {source:<28} {100 * sizes['same'] / max(1, linked):5.1f}% of {linked:>6} linked bytes, "
                  f"{len(different)} functions differ, {sizes['unlinked']} bytes unlinked")
            for f in different if args.differs else ():
                print(f"      {len(f.code):>5} at {library.base + library.start + places[f.name].most_common(1)[0][0]:#x} {f.name}")


if __name__ == "__main__":
    main()

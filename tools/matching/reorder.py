#!/usr/bin/env python3
"""
Find functions that match retail's vphysics.dll once they move elsewhere in their source file.

  reorder.py RETAIL_DLL [TEXT] [--write]

The compiler can pick other registers for a function depending on where it is defined. This
moves each unmatched function whose file or symbol contains TEXT to every other place in its
file. A move counts only if a function becomes exact, no other function gets worse and all
preprocessor lines keep their order, which the gate requires.
--write keeps such moves in ivp/ and vphysics/. Run compile.py first.
"""

import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import compile as compiler
import match

DEFINITION = re.compile(r"^(?!static|inline|struct|class|union|typedef|enum|else|if|for|while|switch|IVP_INLINE)"
                        r"[A-Za-z_][^\n;{}#/=]*\([^;{}]*\)[^;{}()]*\{", re.M)


def source_name(symbol):
    m = re.match(r"\?\?([01])(\w+)@@", symbol)
    if m:
        return f"{m[2]}::{'~' * int(m[1])}{m[2]}"
    m = re.match(r"\?([^?@]+)@(?:([^?@]+)@)?@", symbol)
    return m and (f"{m[2]}::{m[1]}" if m[2] else m[1])


def mask(text):
    """The text with comments, strings and characters blanked out, at the same length."""
    return re.sub(r"""//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'""",
                  lambda m: re.sub(r"[^\r\n]", " ", m[0]), text, flags=re.S)


def directives(text):
    return re.findall(r"^[ \t]*#.*", mask(text), re.M)


def find_body(text, name):
    text = mask(text)
    m = re.search(r"^[^\n;{}#/]*\b" + re.escape(name) + r"\s*\([^;{}]*?\)[^;{}()]*\{", text, re.M)
    if not m:
        return None
    depth, end = 1, m.end()
    while depth and end < len(text):
        depth += (text[end] == "{") - (text[end] == "}")
        end += 1
    level = 0
    for word in re.findall(r"^[ \t]*#[ \t]*(if|el|endif)", text[m.start():end], re.M):
        level += {"if": 1, "el": 0, "endif": -1}[word]
        if level < 0 or word == "el" and not level:
            return None
    return None if depth or level else (m.start(), end)


def masked(f):
    code = bytearray(f.code)
    for r in f.relocs:
        code[r.offset:r.offset + 4] = bytes(4)
    return bytes(code), tuple((r.offset, r.symbol) for r in f.relocs if not r.symbol.startswith("$"))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("retail", type=Path)
    parser.add_argument("text", nargs="?", default="")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    m = match.Matcher(match.Retail(args.retail), compiler.OBJ)
    compiler.link_source()
    trial, skip = compiler.WORK / "reorder", (HERE / "different.txt").read_text().split("\n")
    jobs = {f"{j[0]}/{j[2].name}.obj": j for j in compiler.jobs()}
    units = {}
    for a, (_, f) in sorted(m.pairs().items()):
        unit = str(f.object.relative_to(compiler.OBJ))
        if jobs[unit][2].relative_to(compiler.SRC).parts[0] in ("ivp", "vphysics") and f.name not in skip:
            units.setdefault(unit, {})[f.name] = a
    compiler.OBJ = trial

    def build(unit, text):
        job = jobs[unit]
        (trial / job[0]).mkdir(parents=True, exist_ok=True)
        job[2].write_bytes(text.encode("latin1"))
        path, _ = compiler.compile_one(job)
        return {f.name: f for f in match.load_object(path)[0]} if path.exists() else None

    def exact(f, a):
        code, theirs = masked(f)[0], bytearray(m.retail.image[a:a + m.retail.sizes[a]])
        for r in f.relocs:
            theirs[r.offset:r.offset + 4] = bytes(4)
        return code == bytes(theirs) and m.constants_equal(f, a)

    for unit, near in units.items():
        if not any(args.text in unit + name for name in near):
            continue
        path = jobs[unit][2]
        original = text = path.read_bytes().decode("latin1")
        newline = "\r\n" if "\r\n" in text else "\n"
        try:
            old = build(unit, text)
            done = {n for n, a in near.items() if n in old and exact(old[n], a)}

            def judge(candidate):
                """Functions gained, and whether every other function kept its code."""
                new = build(unit, candidate)
                if new is None or old.keys() - new.keys():
                    return set(), False
                gained = {n for n, a in near.items() if n not in done and exact(new[n], a)}
                return gained, all(n in gained or n in old and masked(f) == masked(old[n]) for n, f in new.items())

            for name in near:
                where = find_body(text, source_name(name) or "?")
                if name in done or args.text not in unit + name:
                    continue
                if not where:
                    print(f"skipping {near[name] + m.retail.base:x} {name}: found no body to move", flush=True)
                    continue
                b, e = where
                print(f"trying {near[name] + m.retail.base:x} {source_name(name)}", flush=True)
                places = [d.start() for d in DEFINITION.finditer(mask(text)) if not b <= d.start() <= e] + [len(text)]
                for at in places:
                    # blank lines in the old place keep line numbers that assertions compile in
                    for blank in ("", newline * text.count("\n", b, e)):
                        moved, before, after = text[b:e] + newline * 2, text[:b] + blank, text[e:]
                        candidate = text[:at] + moved + text[at:b] + blank + after if at < b else \
                            before + text[e:at] + newline + moved + text[at:]
                        gained, clean = judge(candidate)
                        if clean or not gained:
                            break
                    if gained and clean and directives(candidate) != directives(text):
                        print(f"  {', '.join(sorted(gained))} would be exact, but # lines change order", flush=True)
                    elif gained and clean:
                        line = text[at:].split("\n")[0].strip()[:70] or "the end of the file"
                        print(f"  EXACT {', '.join(sorted(gained))}\n  after moving it before: {line}", flush=True)
                        done |= gained
                        if args.write:
                            text = candidate
                            old = build(unit, text)
                            (compiler.ROOT / path.relative_to(compiler.SRC)).write_bytes(text.encode("latin1"))
                        break
                    elif gained:
                        print(f"  {', '.join(sorted(gained))} would be exact, but other functions change", flush=True)
        finally:
            path.write_bytes((text if args.write else original).encode("latin1"))


if __name__ == "__main__":
    main()

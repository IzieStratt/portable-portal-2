#!/usr/bin/env python3
"""Translate Valve's compiled Puzzle Maker to C that every target can compile. The build scripts run this.

The leak has no source for lib/common/puzzlemaker_lib.lib, a 32-bit Windows library. The C goes to
build_puzzlemaker/ and is made again when anything it is made from changes. It is never committed.
"""
import glob
import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(HERE))
import libraries
import link

LIBRARY = ROOT / "lib/common/puzzlemaker_lib.lib"
OUTPUT = ROOT / "build_puzzlemaker"
RECOMPILER = ROOT / "thirdparty/xboxrecomp"
PARTS = 24
# functions that compat/puzzlemaker/engine.cpp has its own version of
REPLACED = ("?ImgUtl_WriteRGBAToJPEG@@YA_NPAEIIPBD@Z",)


def fetch_tools(folder):
    """Compile the disassembler that the translator uses, and make both importable."""
    capstone = libraries.unpack("capstone", folder)
    source = capstone / "src"
    library = capstone / "capstone/lib" / ("libcapstone.dylib" if sys.platform == "darwin" else "libcapstone.so.5")
    library.parent.mkdir(exist_ok=True)
    subprocess.run(["clang", "-shared", "-fPIC", "-O2", "-w", "-DCAPSTONE_HAS_X86", "-DCAPSTONE_USE_SYS_DYN_MEM",
                    f"-I{source}/include", *glob.glob(f"{source}/*.c"), *glob.glob(f"{source}/arch/X86/*.c"),
                    "-o", library], check=True)
    sys.path[:0] = [str(RECOMPILER), str(capstone)]


def add_instructions():
    """Teach the translator the SSE2 instructions it lacks. runtime.h has the functions."""
    from tools.recomp import lifter
    original = lifter.Lifter.lift_instruction

    def lift(self, instruction):
        name, operands = instruction.mnemonic, instruction.operands
        if name in ("cvtdq2ps", "cvtps2pd", "cvtpd2ps", "cvtdq2pd") and operands[1].type == "reg":
            return [f"{operands[0].reg} = pm_{name}({operands[1].reg});"]
        if name == "pause":
            return []
        if name == "movlpd" and operands[0].type == "mem":
            return [f"MEMD({lifter._fmt_mem(operands[0])}) = {operands[1].reg}.d[0];"]
        return original(self, instruction)
    lifter.Lifter.lift_instruction = lift


def translate(image, output):
    from tools.recomp import config
    from tools.recomp.translator import FunctionTranslator
    add_instructions()
    memory = bytes(image.memory)
    config._install([config.Section(s.name, s.va, s.size, s.va - link.BASE, s.size, s.code) for s in image.sections],
                    0, 0, "puzzlemaker_lib")
    label = lambda prefix, name, va: f"{prefix}_{re.sub(r'[^0-9A-Za-z]+', '_', name).strip('_')}_{va:x}"
    entry = lambda name, va, size: {"start": hex(va), "end": va + size, "size": size, "name": name, "_addr": va,
                                    "detection_method": "call_target"}
    known = {f.va: entry(label("pm", f.name, f.va), f.va, f.size) for f in image.functions}
    imports = {place["va"]: name for name, place in image.imports.items()}
    known.update({va: entry(label("ext", name, va), va, 16) for va, name in imports.items()})
    translator = FunctionTranslator(memory, known, seh_prolog=None, seh_epilog=None)
    bodies = [f"void {known[f.va]['name']}(void) {{ pm_import({f.va:#x}u); }}\n" if f.name in REPLACED
              else translator.translate_function(f.va, known[f.va]) for f in image.functions]
    text = "".join(bodies)
    names = {e["name"] for e in known.values()}
    unknown = set(re.findall(r"\b((?:pm|ext|sub)_\w+)\s*\(", text)) - names - set(re.findall(r"\bpm_cvt\w+", text)) - {"pm_import"}
    if "UNIMPL" in text or unknown:
        raise SystemExit(f"cannot translate {sorted(unknown)[:5]} {re.findall('UNIMPL.*', text)[:5]}")

    head = '#define RECOMP_GENERATED_CODE\n#include "runtime.h"\n#include "functions.h"\n'
    (output / "functions.h").write_text("".join(f"void {name}(void);\n" for name in sorted(names)))
    size, part, number = 0, [], 0
    for body in [*bodies, None]:
        if body is None or size > len(text) / PARTS:
            (output / f"part{number:02}.c").write_text(head + "\n".join(part))
            size, part, number = 0, [], number + 1
        if body:
            part.append(body)
            size += len(body)
    table = [f"void {known[va]['name']}(void) {{ pm_import({va:#x}u); }}" for va in imports]
    table += ["const struct pm_function pm_functions[] = {"]
    table += [f"{{{f.va:#x}u, {known[f.va]['name']}}}," for f in image.functions]
    table += ["};", f"const unsigned pm_function_count = {len(image.functions)};"]
    (output / "table.c").write_text(head + "\n".join(table) + "\n")

    quote = lambda name: name.replace("\\", "\\\\")
    pointers = {place["va"]: name for name, place in image.pointers.items()}
    crt = next(s for s in image.sections if s.name == ".CRT")
    symbols = [f'{{{place["va"]:#x}u, "{quote(name)}"}},' for name, place in image.imports.items()]
    symbols += [f'{{{f.va:#x}u, "{f.name}"}},' for f in image.functions if f.name in REPLACED]
    globals_ = [f'{{{place["va"]:#x}u, "{quote(name)}"}},' for name, place in image.data_imports.items()]
    names = [f'{{{f.va:#x}u, "{quote(f.name)}"}},' for f in image.functions]
    end = max(s.va + s.size for s in image.sections)
    used = next(s for s in image.sections if s.name == ".bss").va
    (output / "symbols.h").write_text("\n".join([
        "static const pm_symbol pm_import_names[] = {", *symbols, "};",
        "static const pm_symbol pm_global_names[] = {", *globals_, "};",
        "static const pm_symbol pm_function_names[] = {", *names, "};",
        f"enum {{ PM_BASE = {link.BASE:#x}, PM_IMAGE_SIZE = {end - link.BASE:#x}, PM_IMAGE_DATA = {used - link.BASE:#x}, "
        f"PM_CONSTRUCTORS = {crt.va:#x}, "
        f"PM_CONSTRUCTORS_END = {crt.va + crt.size:#x}, "
        f"PM_PUZZLE_MAKER = {image.find('?g_pPuzzleMaker@@3PAVIPuzzleMaker@@A'):#x} }};"]) + "\n")
    # .bss is zero and stays out
    words = struct.unpack(f"<{(used - link.BASE) // 4}I", memory[:used - link.BASE])
    (output / "image.c").write_text(f"#include <stdint.h>\nconst uint32_t pm_image[{len(words)}] = {{\n" + "\n".join(
        ",".join(map(str, words[i:i + 16])) + "," for i in range(0, len(words), 16)) + "\n};\n")


def fingerprint():
    digest = hashlib.sha256()
    recompiler = sorted(path for path in RECOMPILER.rglob("*") if path.suffix in (".py", ".txt", ".h"))
    for path in (LIBRARY, HERE / "link.py", HERE / "translate.py", *recompiler):
        digest.update(path.read_bytes())
    digest.update(repr(libraries.SOURCES["capstone"]).encode())
    return digest.hexdigest()


def sources():
    """Make the C files if they are missing or old, and return them."""
    stamp, wanted = OUTPUT / "made-from", fingerprint()
    if not stamp.exists() or stamp.read_text() != wanted:
        print("Translating the Puzzle Maker", flush=True)
        shutil.rmtree(OUTPUT, ignore_errors=True)
        OUTPUT.mkdir()
        with tempfile.TemporaryDirectory(dir=OUTPUT) as folder:
            fetch_tools(Path(folder))
            translate(link.Image(LIBRARY), OUTPUT)
            # only the main thread runs the puzzle maker, and thread-local registers are slow
            header = (RECOMPILER / "templates/runtime/recomp_types.h").read_text()
            header, count = re.subn(r"(#  define RECOMP_TLS) .*", r"\1", header)
            if count != 3:
                raise SystemExit("recomp_types.h has changed")
            (OUTPUT / "recomp_types.h").write_text(header)
        stamp.write_text(wanted)
    return sorted(OUTPUT.glob("*.c"))


if __name__ == "__main__":
    print(len(sources()), "files in", OUTPUT.relative_to(ROOT))

#!/usr/bin/env python3
"""Compare 39 translated functions of the Puzzle Maker with Valve's machine code, on 18,000 made-up inputs.

    python3 tools/tests/puzzlemaker/functions.py                 # this computer's own processor
    python3 tools/tests/puzzlemaker/functions.py --arch armhf    # on Linux, another processor, under an emulator
    python3 tools/tests/puzzlemaker/functions.py --valve         # Valve's machine code itself, under Wine
    python3 tools/tests/puzzlemaker/functions.py --keep a.txt    # keep what it printed, to find a difference

Run it after any change to the translator, its version or compat/puzzlemaker. The checksum below is of what
Valve's code does, so --valve has to pass as well. The game does not run, so it needs no retail files.
"""
import argparse
import hashlib
import os
import pathlib
import platform
import struct
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "compat/puzzlemaker"))
import link
import translate

EXPECTED = "8b241b1d4e2bf3b9f6ebe369f9f0d35951949010df2d40a5670a2cdb7e72efea"
TARGETS = {"x86_64": "x86_64-linux-gnu", "arm64": "aarch64-linux-gnu", "armhf": "arm-linux-gnueabihf"}
EMULATORS = {"x86_64": "qemu-x86_64", "arm64": "qemu-aarch64", "armhf": "qemu-arm"}
FUNCTIONS = {
    "F_TRUNC": "?ApproximateQVector3D_Truncate@IntVector3D@@SA?AV1@ABVQVector3D@@@Z",
    "F_BASEW": "?BaseWindingForPlane@@YAPAUwinding_t@@ABVQVector3D@@M@Z",
    "F_CHOP": "?ChopWindingInPlace@@YAXPAPAUwinding_t@@ABVQVector3D@@MM@Z",
    "F_NORMTEX": "?NormalizeTextureShifts@CExportPlane@@AAEXXZ",
    "F_ANGLES": "?QVectorAngles@@YAXABVQVector3D@@0AAV1@@Z",
    "F_PULSE": "?GetPulsingAlpha@@YAMXZ",
    "F_ROTATE": "?glRotateEulerAngles@@YAXABVIntVector3D@@@Z",
    "F_ADDACTION": "?AddAction@CActionFactory@@QAEXPAVIEditorAction@@@Z",
    "F_CATSAVE": "?SaveExtraData@CItemCatapult@@UBEXPAVCKeyValues@@@Z",
    "F_CATLOAD": "?LoadExtraData@CItemCatapult@@UAEXPAVCKeyValues@@@Z",
    "F_VER10": "?UpdateVersionFrom10to11@@YAXPAVCKeyValues@@@Z",
    "VT_MOVE": "??_7CMoveObject@@6B@",
    "CURTIME": "?g_flCurTime@@3NA",
    "POOL": "?winding_pool@@3PAPAUwinding_t@@A",
    "IMP_MEMALLOC": "__imp__g_pMemAlloc",
}


def addresses():
    """Where things are in the linked library, as C."""
    image = link.Image(translate.LIBRARY)
    sections = {section.name: section.va for section in image.sections}
    places = {name: image.find(symbol) for name, symbol in FUNCTIONS.items()}
    # the first instruction of glRotatef that reads memory reads the private pointer to the render state
    rotate = image.find("?glRotatef@@YAXMMMM@Z") - link.BASE
    assert image.memory[rotate + 3] == 0xA1
    places["GLSTATE"], = struct.unpack_from("<I", image.memory, rotate + 4)
    places.update(BASE=link.BASE, DATA=sections[".data"], IMAGE_DATA=sections[".bss"] - link.BASE,
                  SCRATCH=(link.BASE + len(image.memory) + 0xFFFF) & ~0xFFFF)
    imports = "".join(f'    {{{place["va"]:#x}, "{name}"}},\n' for name, place in image.imports.items()).replace("\\", "\\\\")
    return ("static const struct {\n    uint32_t va;\n    const char *name;\n} imports[] = {\n" + imports + "};\n" +
            "".join(f"#define {name} {place:#x}u\n" for name, place in places.items()))


def run(folder, made, arch, valve):
    (folder / "addresses.h").write_text(addresses())
    files = [HERE / "functions.c", HERE / "keyvalues.c"]
    flags = ["-std=gnu11", "-O1", "-w", "-ffp-contract=off", "-fno-strict-aliasing",
             *(f"-I{path}" for path in (folder, HERE, ROOT / "compat/puzzlemaker", translate.OUTPUT))]
    if valve:
        flags += ["--target=i686-w64-mingw32", "-msse2", "-mfpmath=sse", "-D__USE_MINGW_ANSI_STDIO=1",
                  "-Wl,--image-base=0x50000000"]
        files += [HERE / "valve.c", translate.OUTPUT / "image.c"]
        program, runner = folder / "functions.exe", ["wine"]
    else:
        native = {"aarch64": "arm64", "armv7l": "armhf"}.get(platform.machine(), platform.machine())
        other = arch and arch != native
        if other:
            flags += [f"--target={TARGETS[arch]}"]
        if (arch or native) == "armhf":
            flags += ["-march=armv7-a", "-mfpu=neon", "-mfloat-abi=hard"]
        files += [ROOT / "compat/puzzlemaker/runtime.c", HERE / "translated.c", *made]
        program, runner = folder / "functions", [EMULATORS[arch], "-L", f"/usr/{TARGETS[arch]}"] if other else []
    objects = [folder / f"{file.stem}.o" for file in files]
    waiting = [(subprocess.Popen(["clang", *(f for f in flags if not f.startswith("-Wl,")), "-c", file, "-o", made_file]), file)
               for file, made_file in zip(files, objects)]
    failed = [file.name for compiler, file in waiting if compiler.wait()]
    if failed:
        raise SystemExit(f"cannot compile {failed}")
    subprocess.run(["clang", *(f for f in flags if not f.startswith("-I")), *objects, "-lm", "-o", program], check=True)
    env = dict(os.environ, WINEDEBUG="-all", WINEPREFIX=str(folder / "wine"), HODLL="libwow64fex.dll") if valve else None
    try:
        return subprocess.run([*runner, program], env=env, check=True, stdout=subprocess.PIPE).stdout.replace(b"\r\n", b"\n")
    finally:
        if valve:
            # wine's server outlives the program and still writes to the folder
            subprocess.run(["wineserver", "-w"], env=env)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--arch", choices=TARGETS)
    parser.add_argument("--valve", action="store_true", help="run Valve's machine code instead of the translation")
    parser.add_argument("--keep", type=pathlib.Path)
    args = parser.parse_args()
    made = translate.sources()
    with tempfile.TemporaryDirectory(dir=translate.OUTPUT) as folder:
        printed = run(pathlib.Path(folder), made, args.arch, args.valve)
    if args.keep:
        args.keep.write_bytes(printed)
    found = hashlib.sha256(printed).hexdigest()
    print(f"{'PASS' if found == EXPECTED else 'FAIL'} {len(printed.splitlines())} lines {found}")
    return found != EXPECTED


if __name__ == "__main__":
    sys.exit(main())

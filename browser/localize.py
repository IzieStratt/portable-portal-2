"""Hide a merged WebAssembly object's private names, as a shared library does.

Client and server define hundreds of classes with the same names and different layouts, so their names must not meet
in the final link. Neither wasm-ld nor llvm-objcopy can do this for WebAssembly objects.
"""
import re

WEAK, LOCAL, HIDDEN, UNDEFINED, EXPLICIT_NAME = 0x1, 0x2, 0x4, 0x10, 0x40
FUNCTION, DATA, SECTION = 0, 1, 3
COMDAT_INFO, SYMBOL_TABLE = 7, 8
# modules that others link by name. everything else is reached through CreateInterface
LINKED_BY_NAME = {"tier0", "vstdlib", "togl", "steam_api"}
ENTRY_POINTS = {"CreateInterface", "LauncherMain", "__main_argc_argv"}
# each module keeps its own operator new and delete, from memoverride.cpp
ALLOCATORS = re.compile(rb"_Zn[wa]|_Zd[la]|(malloc|free|calloc|realloc|memalign|strdup|_.*_dbg)$")


def read(data, at):
    value = shift = 0
    while True:
        byte = data[at]
        at += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            return value, at


def leb(value):
    out = bytearray()
    while True:
        value, low = value >> 7, value & 0x7F
        out.append(low | (0x80 if value else 0))
        if not value:
            return bytes(out)


def symbols(data, module, counts):
    count, at = read(data, 0)
    out = bytearray(leb(count))
    for _ in range(count):
        kind = data[at]
        flags, at = read(data, at + 1)
        index = name = None
        tail = b""
        if kind != DATA:
            index, at = read(data, at)
        if kind == DATA or (kind != SECTION and (not flags & UNDEFINED or flags & EXPLICIT_NAME)):
            size, at = read(data, at)
            name, at = data[at:at + size], at + size
        if kind == DATA and not flags & UNDEFINED:
            start = at
            for _ in range(3):
                _, at = read(data, at)
            tail = data[start:at]
        if name is not None and kind != SECTION and not flags & (UNDEFINED | LOCAL):
            if name.decode() in ENTRY_POINTS:
                name = f"{module}_{name.decode()}".encode()
                flags &= ~(WEAK | HIDDEN)
                counts["kept"] += 1
            elif module in LINKED_BY_NAME and not flags & (HIDDEN | WEAK) and not ALLOCATORS.match(name):
                counts["kept"] += 1
            else:
                flags = flags & ~WEAK | LOCAL
                counts["hidden"] += 1
        out += bytes([kind]) + leb(flags)
        if index is not None:
            out += leb(index)
        if name is not None:
            out += leb(len(name)) + name
        out += tail
    return bytes(out)


def localize(source, output, module):
    data = source.read_bytes()
    out = bytearray(data[:8])
    counts = {"kept": 0, "hidden": 0}
    at = 8
    while at < len(data):
        section = data[at]
        size, body = read(data, at + 1)
        content = data[body:body + size]
        at = body + size
        if section == 0:
            length, start = read(content, 0)
            if content[start:start + length] == b"linking":
                version, inner = read(content, start + length)
                rebuilt = bytearray(content[:inner])
                while inner < len(content):
                    kind = content[inner]
                    size, inner = read(content, inner + 1)
                    part, inner = content[inner:inner + size], inner + size
                    if kind == COMDAT_INFO:
                        continue
                    if kind == SYMBOL_TABLE:
                        part = symbols(part, module, counts)
                    rebuilt += bytes([kind]) + leb(len(part)) + part
                content = bytes(rebuilt)
        out += bytes([section]) + leb(len(content)) + content
    output.write_bytes(out)
    return f"{counts['hidden']} names hidden, {counts['kept']} kept, {len(out) >> 20} MB"

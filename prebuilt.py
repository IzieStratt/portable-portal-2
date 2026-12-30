"""Fail a build that uses a prebuilt file which prebuilt-allowed.txt does not list.

A file is named by where it comes from, such as repo:lib/public/libprotobuf.lib or system:libz.so.
The build scripts hand this what the linker says it opened, not what a project file asks for.
"""

import functools
import hashlib
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LIST = ROOT / "prebuilt-allowed.txt"
# archives, windows programs and import libraries, elf, mach-o, 16-bit windows libraries
MAGIC = (b"!<arch>\n", b"MZ", b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xf0\x0d\x00")
OBJECT_SUFFIXES = (".obj", ".o")


def digest(path):
    """One SHA-256 for a file, or for every file under a folder with its name."""
    path = Path(path)
    if path.is_file():
        return hashlib.sha256(path.read_bytes()).hexdigest()
    total = hashlib.sha256()
    for name, file in sorted((f.relative_to(path).as_posix(), f) for f in path.rglob("*")):
        if file.is_symlink():
            total.update(f"{name}\0-> {os.readlink(file)}\n".encode())
        elif file.is_file():
            total.update(f"{name}\0{digest(file)}\n".encode())
    return total.hexdigest()


def is_binary(path):
    """True for an object file, library, DLL or program."""
    if str(path).lower().endswith(OBJECT_SUFFIXES):
        return True
    try:
        with open(path, "rb") as file:
            return file.read(8).startswith(MAGIC)
    except OSError:
        return False


@functools.cache
def entries(target):
    """The (pattern, reason) pairs that apply to one target."""
    out, targets = [], ()
    for number, line in enumerate(LIST.read_text().splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            targets = line.strip("[]").split()
            continue
        # two spaces, because paths hold single ones
        pattern, _, reason = line.partition("  ")
        if not reason.strip() or ":" not in pattern:
            raise SystemExit(f"{LIST.name}:{number}: each entry is origin:path, two spaces, then its reason")
        if target in targets:
            # * stays inside one folder, so an entry cannot quietly cover a new one
            out.append((re.compile(re.escape(pattern).replace(r"\*", "[^/]*"), re.I), reason.strip()))
    return out


def name(path, origins):
    """Name a file after the first of the (folder, origin, keep) triples that holds it."""
    path = os.path.normpath(os.path.abspath(path))
    for folder, origin, keep in origins:
        folder = os.path.normpath(str(folder))
        if path.lower().startswith(folder.lower() + os.sep):
            return f"{origin}:{os.path.basename(path) if keep == 'name' else path[len(folder) + 1:]}"
    return f"outside:{path}"


def allowed(target, file_name):
    return any(pattern.fullmatch(file_name) for pattern, _ in entries(target))


def refused(target, names):
    return sorted({n for n in names if not allowed(target, n)})


def complain(target, user, names):
    """Report the files in names that the target may not use. True if there are none."""
    bad = refused(target, names)
    if bad:
        print(f"  [PREBUILT] {user} ({target}) uses prebuilt files that {LIST.name} does not list:")
        for file_name in bad:
            print(f"    {file_name}")
        print("  Build them from source. Add an entry, with its reason, only if that is not possible.")
    return not bad

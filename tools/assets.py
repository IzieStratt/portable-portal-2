#!/usr/bin/env python3
"""Pack the retail Portal 2 assets into one archive, the input for builds and tests.

    python3 tools/assets.py pack [ARCHIVE]        from this machine's Steam install
    python3 tools/assets.py unpack [ARCHIVE]      into $PORTAL2_DIR, by default ~/portal2
    python3 tools/assets.py verify                checks those files against their checksums

pack finds Steam on Mac, Linux and Windows, and in CrossOver bottles. It only reads the install. It
takes files that Steam's own records list and whose contents match them, so saves, settings and
account data stay out. Programs, libraries and files that nothing reads stay out too. A file of a type
that tools/assets.md does not list stops the pack, also when it is inside a VPK or a map. Every file
keeps its name, folder and contents, and files.sha256 lists them all.

unpack without an archive downloads $PORTAL2_FILES_URL. Both need the zstd command and Python 3.12.
"""
import argparse
import concurrent.futures
import hashlib
import io
import json
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import zipfile

HOME = pathlib.Path.home()
ASSETS = pathlib.Path(os.environ.get("PORTAL2_DIR") or HOME / "portal2")
CHECKSUMS = "files.sha256"
FOLDERS = ("portal2/", "portal2_dlc1/", "portal2_dlc2/", "update/", "platform/", "sdk_content/maps/")
# the engine and the map tools read these text files from bin
BIN_TEXT = re.compile(r"bin/[^/]+\.(cfg|fgd)")
# steam installs these, but neither the game nor the map tools read them, and we build the shaders
UNREAD = re.compile(r"portal2/reslists/.*|.*\.(gam|lmp|lua|manifest|swatch|ui|vcc|vdf)"
                    r"|platform/shaders/.*|bin/dxsupport_episodic\.cfg"
                    r"|portal2/(dxsupport_override|unusedcontent|whitelist)\.cfg")
# tools/assets.md says what each type is
TYPES = set("""
    .3ds .bik .bmp .bsp .cache .cfg .cur .dat .ekv .fgd .icns .ico .image .inf .jpg .lst .nut .png .rad
    .raw .rc .res .tga .ttf .txt .vbf .vfont .vmf .vmt .vpk .vtf .wav
""".split())
VPK_TYPES = set(".ani .mdl .pcf .phy .res .vcd .vmt .vtf .vtx .vvd .wav".split())
MAP_TYPES = set(".mdl .vhv .vmt .vtf .vtx .vvd".split())
PROGRAM = (b"MZ", b"\x7fELF", b"#!", b"!<arch>", b"\xca\xfe\xba\xbe", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe")


def steam_folders():
    """The places Steam puts itself, whether or not they exist."""
    if sys.platform == "win32":
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            yield pathlib.Path(winreg.QueryValueEx(key, "SteamPath")[0])
    yield HOME / "Library/Application Support/Steam"
    for name in (".local/share/Steam", ".steam/steam", ".steam/root",
                 "snap/steam/common/.local/share/Steam",
                 ".var/app/com.valvesoftware.Steam/data/Steam",
                 ".var/app/com.valvesoftware.Steam/.local/share/Steam"):
        yield HOME / name
    for bottles in (HOME / "Library/Application Support/CrossOver/Bottles", HOME / ".cxoffice"):
        yield from sorted(bottles.glob("*/drive_c/Program Files (x86)/Steam"))


def libraries(steam):
    """The folders where one Steam keeps its games."""
    yield steam
    listing = steam / "steamapps/libraryfolders.vdf"
    if not listing.exists():
        return
    for path in re.findall(r'"path"\s+"([^"]+)"', listing.read_text(encoding="utf-8")):
        path = path.replace("\\\\", "\\")
        if "drive_c" in steam.parts:
            bottle = pathlib.Path(*steam.parts[:steam.parts.index("drive_c")])
            path = bottle / "dosdevices" / path[:2].lower() / path[3:].replace("\\", "/")
        yield pathlib.Path(path)


def find_install(steam):
    """The game's folder, its build number and what Steam's records say about each file."""
    for root in [steam] if steam else steam_folders():
        for library in libraries(root):
            record = library / "steamapps/appmanifest_620.acf"
            if not record.exists():
                continue
            text = record.read_text(encoding="utf-8")
            files = {}
            for depot, manifest in re.findall(r'"(\d+)"\s*\{\s*"manifest"\s+"(\d+)"', text):
                path = root / f"depotcache/{depot}_{manifest}.manifest"
                if not path.exists():
                    raise SystemExit(f"{path} is missing. Verify the game's files in Steam, then try again.")
                files.update(read_manifest(path.read_bytes()))
            install = library / "steamapps/common" / re.search(r'"installdir"\s+"([^"]+)"', text)[1]
            print(f"Found {install}")
            return install, re.search(r'"buildid"\s+"(\d+)"', text)[1], files
    raise SystemExit("No Portal 2 install found. Give the Steam folder with --steam.")


def fields(message):
    """Yield the numbers and values of the fields in a protobuf message."""
    at = 0

    def varint():
        nonlocal at
        value = shift = 0
        while True:
            byte = message[at]
            at += 1
            value |= (byte & 127) << shift
            shift += 7
            if byte < 128:
                return value

    while at < len(message):
        key, value = varint(), varint()
        if key & 7 == 2:
            value, at = message[at:at + value], at + value
        yield key >> 3, value


def read_manifest(data):
    """Yield each file in a Steam depot manifest with its SHA-1."""
    size, = struct.unpack_from("<I", data, 4)
    for number, value in fields(data[8:8 + size]):
        if number == 1:
            entry = dict(fields(value))
            if not entry.get(3, 0) & 64:  # a folder
                # Steam records zeros for an empty file
                sha1 = entry[5].hex() if entry.get(2) else hashlib.sha1().hexdigest()
                yield entry[1].decode().replace("\\", "/"), sha1


def vpk_names(data):
    """Yield the path of each file that a VPK's directory lists."""
    version, = struct.unpack_from("<I", data, 4)
    at = 12 if version == 1 else 28

    def text():
        nonlocal at
        start, at = at, data.index(0, at) + 1
        return data[start:at - 1].decode()

    while kind := text():
        while folder := text():
            while name := text():
                yield f"{folder}/{name}" + (f".{kind}" if kind != " " else "")
                preload, = struct.unpack_from("<H", data, at + 4)
                at += 18 + preload


def map_names(data):
    """The path of each file in the zip inside a compiled map."""
    start, size = struct.unpack_from("<2i", data, 8 + 16 * 40)
    return zipfile.ZipFile(io.BytesIO(data[start:start + size])).namelist() if size else []


def check_types(names, types, where=""):
    unknown = [name for name in names if pathlib.PurePosixPath(name).suffix.lower() not in types]
    if unknown:
        raise SystemExit(f"These files{where} are of a type that tools/assets.md does not list:\n"
                         + "\n".join(unknown))


class Hashed:
    """A file that hashes what is read from it."""

    def __init__(self, file):
        self.file, self.sha1, self.sha256 = file, hashlib.sha1(), hashlib.sha256()

    def read(self, size):
        data = self.file.read(size)
        self.sha1.update(data)
        self.sha256.update(data)
        return data


def pack(archive, steam):
    install, build, files = find_install(steam)
    archive = archive or pathlib.Path(f"portal2-assets-{build}.tar.zst")
    if archive.exists():
        raise SystemExit(f"{archive} already exists")
    partial = archive.with_name(archive.name + ".partial")
    names = sorted(name for name in files if not UNREAD.fullmatch(name) and (BIN_TEXT.fullmatch(name)
                   or name.startswith(FOLDERS) and not name.startswith("portal2/bin/")))
    check_types(names, TYPES)
    checksums = []
    zstd = subprocess.Popen(["zstd", "-q", "-f", "-T0", "-9", "-o", partial], stdin=subprocess.PIPE)
    try:
        with zstd.stdin, tarfile.open(fileobj=zstd.stdin, mode="w|") as tar:
            for name in names:
                with open(install / name, "rb") as file:
                    if file.read(8).startswith(PROGRAM):
                        raise SystemExit(f"{name} is a program")
                    file.seek(0)
                    info = tarfile.TarInfo(name)
                    info.size = os.fstat(file.fileno()).st_size
                    info.mtime = int(os.fstat(file.fileno()).st_mtime)
                    hashed = Hashed(file)
                    tar.addfile(info, hashed)
                if hashed.sha1.hexdigest() != files[name]:
                    raise SystemExit(f"{name} is not the file Steam installed. Verify the game's files in Steam.")
                if name.endswith("_dir.vpk"):
                    check_types(vpk_names((install / name).read_bytes()), VPK_TYPES, f" in {name}")
                elif name.endswith(".bsp"):
                    check_types(map_names((install / name).read_bytes()), MAP_TYPES, f" in {name}")
                checksums.append(f"{hashed.sha256.hexdigest()}  {name}\n")
            listing = "".join(checksums).encode()
            info = tarfile.TarInfo(CHECKSUMS)
            info.size = len(listing)
            tar.addfile(info, io.BytesIO(listing))
        if zstd.wait():
            raise SystemExit("zstd failed")
        partial.rename(archive)
    finally:
        zstd.wait()
        partial.unlink(missing_ok=True)
    print(f"Packed {len(names)} files into {archive}")


def curl(address, *options):
    """Read a link, signing only requests to the configured private bucket."""
    config = f"url = {json.dumps(address)}\n"
    endpoint = os.environ.get("PORTAL2_SITE_S3_ENDPOINT", "").rstrip("/")
    bucket = os.environ.get("PORTAL2_SITE_BUCKET")
    private = endpoint and bucket and address.startswith(f"{endpoint}/{bucket}/")
    if private:
        if not endpoint.startswith("https://"):
            raise SystemExit("The private bucket needs HTTPS")
        key = os.environ.get("PORTAL2_SITE_READ_KEY_ID")
        secret = os.environ.get("PORTAL2_SITE_READ_SECRET")
        if not key or not secret:
            raise SystemExit("The private bucket needs PORTAL2_SITE_READ_KEY_ID and PORTAL2_SITE_READ_SECRET")
        config += f'aws-sigv4 = "aws:amz:auto:s3"\nuser = {json.dumps(f"{key}:{secret}")}\n'
    return subprocess.run(["curl", "-fsS", *([] if private else ["-L"]), "--retry", "5",
                           "--config", "-", *map(str, options)], input=config, capture_output=True, text=True)


def unpack(archive):
    if ASSETS.exists() and any(ASSETS.iterdir()):
        raise SystemExit(f"{ASSETS} is not empty")
    ASSETS.mkdir(parents=True, exist_ok=True)
    download = None
    if not archive:
        if "PORTAL2_FILES_URL" not in os.environ:
            raise SystemExit("Give an archive, or its address in $PORTAL2_FILES_URL")
        archive = download = ASSETS.with_name(ASSETS.name + ".tar.zst")
        if curl(os.environ["PORTAL2_FILES_URL"], "-C", "-", "-o", download).returncode:
            raise SystemExit("Could not download $PORTAL2_FILES_URL")
    extract(archive, ASSETS)
    if download:
        download.unlink()
    verify()


def extract(archive, folder):
    zstd = subprocess.Popen(["zstd", "-dcq", archive], stdout=subprocess.PIPE)
    try:
        with zstd.stdout, tarfile.open(fileobj=zstd.stdout, mode="r|") as tar:
            tar.extractall(folder, filter="data")
        damaged = ""
    except tarfile.ReadError as error:
        damaged = f": {error}"
    if zstd.wait() or damaged or not (folder / CHECKSUMS).is_file():
        raise SystemExit(f"{archive} is damaged{damaged}")


def verify():
    compare(ASSETS, (ASSETS / CHECKSUMS).read_text().splitlines())


def compare(folder, lines):
    """Stop unless the folder has every file in these lines of files.sha256, unchanged."""
    def wrong(line):
        checksum, name = line.split("  ", 1)
        try:
            with open(folder / name, "rb") as file:
                return hashlib.file_digest(file, "sha256").hexdigest() != checksum and name
        except FileNotFoundError:
            return name

    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        bad = [name for name in pool.map(wrong, lines) if name]
    if bad:
        raise SystemExit("Missing or changed:\n" + "\n".join(bad))
    print(f"All {len(lines)} files in {folder} match")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("pack", "unpack", "verify"))
    parser.add_argument("path", nargs="?", type=pathlib.Path)
    parser.add_argument("--steam", type=pathlib.Path, help="the Steam folder, if it is in an unusual place")
    args = parser.parse_args()
    if args.command == "pack":
        pack(args.path, args.steam)
    elif args.command == "unpack":
        unpack(args.path)
    else:
        verify()


if __name__ == "__main__":
    main()

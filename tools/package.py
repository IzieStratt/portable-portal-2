#!/usr/bin/env python3
"""Build one version of the game and make a copy of it that is ready to play, in dist/.

    python3 tools/package.py VERSION --self-contained ASSETS
    python3 tools/package.py VERSION --needs-game-files

VERSION is mac, linux-x86_64, linux-arm64, linux-armhf, windows-x64 or windows-x86.

--self-contained makes a package that holds Valve's game files and needs nothing else installed. ASSETS
is the archive that tools/assets.py packs, or the folder it unpacks to. Never share this package.
--needs-game-files makes a package without them. It finds them in an installed copy of Portal 2 when it
starts, and does not run without one.

Other options go to the build script, such as -j 4.
"""
import argparse
import pathlib
import re
import shutil
import subprocess
import sys

import assets

ROOT = pathlib.Path(__file__).resolve().parents[1]
START = {"mac": "Open it", "linux": "Start run.sh in it", "windows": "Start portal2.exe in it"}


def folder(version, source):
    """Where the package goes. source is None for the one without game files."""
    suffix = ".app" if version == "mac" else ""
    return ROOT / f"dist/Portal 2-{version}-{'self-contained' if source else 'needs-game-files'}{suffix}"


def game_files(listing):
    """The checksum lines of the game files."""
    return listing.read_text().splitlines()


def check_source(source, package):
    """Stop unless source looks like what tools/assets.py makes. add_game_files checks every byte."""
    if not source.exists():
        raise SystemExit(f"No game files: {source} does not exist")
    if source.resolve().is_relative_to(package.resolve()) or package.resolve().is_relative_to(source.resolve()):
        raise SystemExit(f"{source} and the new package {package} are inside each other")
    if source.is_file():
        with open(source, "rb") as file:
            if file.read(4) != b"\x28\xb5\x2f\xfd":
                raise SystemExit(f"{source} is not an archive from tools/assets.py")
        return
    listing = source / assets.CHECKSUMS
    if not listing.is_file():
        raise SystemExit(f"{source} has no {assets.CHECKSUMS}. Give the archive from tools/assets.py or the folder "
                         "it unpacks to, not a Steam install.")
    names = [line.split("  ", 1)[1] for line in game_files(listing)]
    missing = [name for name in names if not (source / name).is_file()]
    if missing or not names:
        raise SystemExit(f"Game files are missing from {source}:\n" + "\n".join(missing))


def add_game_files(source, package, inside="."):
    """Fill a new folder in the package with the game files and check them all, or remove the package."""
    target = package / inside
    target.mkdir(parents=True)
    try:
        if source.is_file():
            assets.extract(source, target)
        else:
            tops = {line.split("  ", 1)[1].split("/")[0] for line in game_files(source / assets.CHECKSUMS)}
            # -c clones on a Mac, which takes no time or space
            copy = ["cp", "-cRLp"] if sys.platform == "darwin" else ["cp", "-RLp", "--reflink=auto"]
            subprocess.run([*copy, *(source / name for name in sorted(tops)), source / assets.CHECKSUMS, target],
                           check=True)
        lines = game_files(target / assets.CHECKSUMS)
        listed = {line.split("  ", 1)[1] for line in lines}
        for path in sorted(target.rglob("*"), reverse=True):
            if path.is_dir():
                if not any(path.iterdir()):
                    path.rmdir()
            elif path.relative_to(target).as_posix() not in listed:
                path.unlink()
        assets.compare(target, lines)
    except BaseException:
        shutil.rmtree(package)
        raise


def check_builder(package, files):
    """False, with the package deleted, if one of these files in it names this checkout or the builder's home folder."""
    paths = [str(path).encode().lower() for path in (ROOT, pathlib.Path.home())]
    named = []
    for file in sorted(path for path in files if path.is_file()):
        # Windows programs spell paths with backslashes and in any case
        data = file.read_bytes().replace(b"\\", b"/").lower()
        if any(re.search(rb"(?<![\w.])" + re.escape(path), data) for path in paths):
            named.append(str(file.relative_to(package)))
    if named:
        shutil.rmtree(package)
        print("  [ERROR] The package would show who built it, in " + ", ".join(named))
        print("  Files compiled before this check existed need compiling again.")
    return not named


def report(version, source):
    """Say what was made and what it needs."""
    package = folder(version, source)
    size = sum(path.lstat().st_size for path in package.rglob("*") if path.is_file())
    system = version.split("-")[0]
    print(f"\nMade {package.relative_to(ROOT)} ({size / 1e9:.1f} GB)")
    if source:
        print("  SELF-CONTAINED: it holds all the game files and needs no installed copy of Portal 2.\n"
              "  They are Valve's, so do not share this package.\n"
              f"  {START[system]} to play.")
    else:
        start = "Start Play Portal 2.cmd in it" if system == "windows" else START[system]
        print("  NEEDS GAME FILES: it holds none, and runs only where Portal 2 is installed.\n"
              "  It looks in Steam's usual folders, or in $PORTAL2_STEAM_DIR.\n"
              f"  {start} to play.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("version", choices=("mac", "linux-x86_64", "linux-arm64", "linux-armhf",
                                            "windows-x64", "windows-x86"))
    kind = parser.add_mutually_exclusive_group(required=True)
    kind.add_argument("--self-contained", metavar="ASSETS", type=pathlib.Path)
    kind.add_argument("--needs-game-files", action="store_true")
    args, rest = parser.parse_known_args()
    source = args.self_contained and args.self_contained.expanduser().absolute()
    if source:
        check_source(source, folder(args.version, source))
        rest += ["--self-contained", str(source)]
    system, _, arch = args.version.partition("-")
    if system == "windows":
        setup = "setup-toolchain-x64.sh" if arch == "x64" else "setup-toolchain.sh"
        subprocess.run([ROOT / "tools/windows" / setup], check=True)
        command = ["tools/windows/build.py", "--arch", arch, "--app"]
    elif system == "linux":
        command = ["build_macos.py", "--platform", "linux", "--arch", arch, "all", "map_tools", "app"]
    else:
        command = ["build_macos.py", "--platform", "macos", "all", "map_tools", "app"]
    return subprocess.run([sys.executable, *command, *rest], cwd=ROOT).returncode


if __name__ == "__main__":
    sys.exit(main())

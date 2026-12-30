#!/usr/bin/env python3
"""Fail when something is left out of the game or its tests and known-gaps.txt does not list it.

    python3 tools/gaps.py          check, which takes a few seconds and needs no build
    python3 tools/gaps.py --list   also print every gap a player or builder can notice

It finds launch options, files, folders, projects and settings that a build leaves out, stand-ins marked with
STAND_IN, and skipped tests. It cannot find a stand-in that nobody marked.
"""
import argparse
import ast
import fnmatch
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
LIST = ROOT / "known-gaps.txt"
SECTIONS = ("chosen", "told", "not-told", "harmless")
# lists in the build scripts that name what they leave out
LEFT_OUT = {"exclude_basenames": "file", "exclude_files": "file", "SKIPPED_FILES": "file", "EXCLUDED": "project",
            "LEFT_OUT": "folder"}
# the line that starts the game for a player. every option in it counts
LAUNCH = {"build_macos.py": r'^set -- "\$RUN_DIR/.*', "tools/windows/build.py": r'^start "" portal2\.exe.*',
          "browser/index.html": r"^let options = .*"}
SKIP = re.compile(r"""\bskip[( ]"([^"$]+)"|\b(skipTest|skipIf|skipUnless|expectedFailure)\b|["']SKIP\b(?! \{name\}| \$1)""")


def entries():
    """Each entry's pattern, with its section and text."""
    out, section = {}, None
    for number, line in enumerate(LIST.read_text().splitlines(), 1):
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            section = line.strip("[]")
            if section not in SECTIONS:
                raise SystemExit(f"{LIST.name}:{number}: the sections are {', '.join(SECTIONS)}")
            continue
        key, _, text = line.partition("  ")
        if not section or not re.fullmatch(r"[\w-]+:.+@\S+", key) or not text.strip() or key in out:
            raise SystemExit(f"{LIST.name}:{number}: each entry is kind:name@path, two spaces, then its text, once")
        if section != "harmless" and ": " not in text:
            raise SystemExit(f"{LIST.name}:{number}: start the text with the versions it is missing from and a colon")
        out[key] = section, text.strip()
    return out


def left_out(path, tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            lists = [(key.value, value) for key, value in zip(node.keys, node.values) if isinstance(key, ast.Constant)]
        elif isinstance(node, ast.Assign):
            lists = [(target.id, node.value) for target in node.targets if isinstance(target, ast.Name)]
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
            lists = [(node.func.value.id, argument) for argument in node.args]
        else:
            lists = []
        for name, value in lists:
            if kind := LEFT_OUT.get(name):
                yield from (f"{kind}:{item.value}@{path}" for item in ast.walk(value)
                            if isinstance(item, ast.Constant) and (kind != "file" or "." in str(item.value)))
        if isinstance(node, ast.Constant) and re.fullmatch(r"-U\w+|NO_STEAM", str(node.value)):
            yield f"setting:{node.value}@{path}"


def found():
    files = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.py", "*.sh", "browser"],
                           cwd=ROOT, check=True, capture_output=True, text=True).stdout.split()
    out = set()
    for path in files:
        if not (path.startswith(("tools/", "browser/")) or "/" not in path) or path == "tools/gaps.py":
            continue
        text = (ROOT / path).read_text(errors="replace")
        if path.endswith(".py") and not path.startswith("tools/tests/"):
            out.update(left_out(path, ast.parse(text)))
        if path in LAUNCH:
            for line in re.findall(LAUNCH[path], text, re.M):
                out.update(f"option:{option}@{path}" for option in re.findall(r"(?<=[\s'])[-+][a-z]\w+", line)
                           if option != "-game")
        elif path.startswith(("tools/tests/", "start-")):
            out.update(f"option:{option}@{path}" for option in re.findall(r"""(?<=[\s"'])-no[a-z]+\b""", text))
        if path.startswith("tools/te"):
            for match in SKIP.finditer(text):
                out.add(f"skip:{match[1] or match[2] or 'unnamed'}@{path}")
    # git grep exits with 1 when nothing matches
    marked = subprocess.run(["git", "grep", "--untracked", "-oE", r'STAND_IN\( *"[^"]+"', "--", "*.c", "*.cpp", "*.h", "*.mm"], cwd=ROOT,
                            capture_output=True, text=True).stdout
    for line in marked.splitlines():
        path, _, name = line.partition(":")
        out.add(f"stand-in:{name.split(chr(34))[1]}@{path}")
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args()
    listed, present = entries(), found()
    unlisted = sorted(key for key in present if not any(fnmatch.fnmatchcase(key, pattern) for pattern in listed))
    # an entry whose file is not here waits for the branch that has it
    stale = [pattern for pattern in listed if not pattern.startswith("note:") and any(ROOT.glob(pattern.rsplit("@", 1)[1]))
             and not fnmatch.filter(present, pattern)]
    if args.list:
        for section in SECTIONS[:-1]:
            print(f"\n{section}")
            for key, (where, text) in listed.items():
                if where == section:
                    print(f"  {text}")
        print()
    for key in unlisted:
        print(f"NOT LISTED {key}")
    for key in stale:
        print(f"NO LONGER LEFT OUT {key}")
    if unlisted or stale:
        print(f"Put back what is missing, or say in {LIST.name} what a player notices without it. "
              "Remove entries for what is no longer left out.")
        return 1
    untold = sum(section == "not-told" for section, _ in listed.values())
    print(f"every gap found is in {LIST.name}. The owner has not been told about {untold} of them")
    return 0


if __name__ == "__main__":
    sys.exit(main())

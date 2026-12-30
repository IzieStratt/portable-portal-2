#!/usr/bin/env python3
"""Regression tests for build_macos.needs_rebuild dependency handling.

An existing object may be reused only when its .d file exists, parses, and
lists dependencies that still exist and are no newer than the object. A
reused build tree from another checkout root (the .d files still name the
old root) must rebuild instead of silently keeping objects compiled
against the old headers.

    python3 tools/tests/test_build_dependencies.py
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

# build_macos.py reads --platform/--arch from sys.argv at import time;
# hide the test runner's arguments during the import so platform/arch
# detection uses the host defaults and no target is ever picked.
_argv = sys.argv
sys.argv = [_argv[0]]
try:
    import build_macos
finally:
    sys.argv = _argv

needs_rebuild = build_macos.needs_rebuild

T0 = 1_700_000_000  # fixed old timestamp; only relative order matters


class NeedsRebuildTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self._write("foo.cpp", T0)
        self.header = self._write("foo.h", T0 + 10)
        self.obj = self._write("foo.o", T0 + 100)
        self.dep = self.root / "foo.d"
        self._write_dep([self.src, self.header])

    def _write(self, rel, mtime, text="x\n"):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        os.utime(path, (mtime, mtime))
        return path

    def _write_dep(self, deps):
        # Wrap like clang does: backslash-newline continuations.
        joined = " \\\n    ".join(str(d) for d in deps)
        self.dep.write_text(f"{self.obj}: {joined}\n")

    def test_current_dependencies_are_up_to_date(self):
        self.assertFalse(needs_rebuild(self.src, self.obj, self.dep))

    def test_newer_header_rebuilds(self):
        os.utime(self.header, (T0 + 200, T0 + 200))
        self.assertTrue(needs_rebuild(self.src, self.obj, self.dep))

    def test_newer_source_rebuilds(self):
        os.utime(self.src, (T0 + 200, T0 + 200))
        self.assertTrue(needs_rebuild(self.src, self.obj, self.dep))

    def test_missing_listed_dependency_rebuilds(self):
        # The .d file from a build tree made under another checkout root:
        # the path it names is absent under the current mount.
        stale = self.root / "repo" / "include" / "foo.h"
        self._write_dep([self.src, stale])
        self.assertTrue(needs_rebuild(self.src, self.obj, self.dep))

    def test_absent_or_malformed_depfile_rebuilds(self):
        cases = {
            "absent": None,
            "no colon": "not a dependency file\n",
            "no dependencies listed": f"{self.obj}:\n",
            "unbalanced quote": f'{self.obj}: "{self.src}\n',
        }
        for name, text in cases.items():
            with self.subTest(case=name):
                if text is None:
                    self.dep.unlink(missing_ok=True)
                else:
                    self.dep.write_text(text)
                self.assertTrue(needs_rebuild(self.src, self.obj, self.dep))


if __name__ == "__main__":
    unittest.main()

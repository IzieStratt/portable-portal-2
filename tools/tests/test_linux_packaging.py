#!/usr/bin/env python3
"""Regression tests for the Linux packaging ELF audit and provenance chain.

Covers, through the public packaging/audit paths (tool seams stubbed with
actual-format readelf/objdump/nm output, never copied audit logic):

* GNU/LLVM `readelf -V` version-needs parsing: the "Version: N File: LIB
  Cnt: C" header line and the separate "Name: VER ... Version: N" entry
  lines, including a version-definition block that must not be mistaken
  for needs.
* objdump -p "Version References:" parsing (the no-readelf path).
* Symbol version matching: consumer name@VER is satisfied by provider
  name@@VER (default version, canonicalized), never by a bare provider
  or a different version; an unversioned consumer binds to any provider
  of the name. Proven both at the helper and through _linux_audit.
* Unversioned system providers: a DT_NEEDED-only allowlisted library
  (no version needs name it -- libGL/libX11 shape) still has its exports
  loaded from the closure's resolved system entries, so its bare exports
  satisfy unversioned consumers, while unresolved names and wrong
  versions still fail.
* _elf_tool_argv returns separate argv elements (never one
  "xcrun llvm-objdump" executable name), and readelf never falls back to
  an objdump binary.
* _elf_parse_dynamic reads both real tool shapes: GNU readelf -d's
  offset-first parenthesized tags and objdump -p's bare tags, including
  the readelf-failure -> objdump fallback (the 14:13 container failure:
  the old "(NEEDED)"-first-token matcher parsed every real tag empty).
* The explicit system display/video boundary: libXfixes/libXrender/
  libxcb-render/libxcb-dri3/libdrm/libxkbcommon/libva/libvdpau stay
  system; unknown names still bundle (no wildcard hiding).
* _linux_copy_closure never duplicates a packaged provider
  (launcher.so/libtier0.so/libtogl.so/libvstdlib.so/libsteam_api.so)
  into lib/; an external file with different bytes under a packaged
  SONAME still fails closed; _linux_relink RUNPATHs reach bin/ from
  lib/ copies and from first-party ELFs.
* Provenance transform chain: shipped (post-patchelf) bytes joined to
  pre-patchelf build records by recorded output path/basename, retaining
  built and shipped SHA256 plus the patchelf transform; bundled
  third-party copies stay UNVERIFIED; a built-hash mismatch never
  fabricates a match.

No VM, build, patchelf, or game launch is involved; the shipped hash is
simulated by appending a byte after the built hash is captured, exactly
what patchelf's byte change does to the join.

    python3 tools/tests/test_linux_packaging.py
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

# build_macos.py reads --platform/--arch from sys.argv at import time;
# import it as the Linux ARM64 packaging target (same pattern as the
# scratch suite) so DLL_EXT/EXE_NAME/BUILD_DIR describe the Linux paths
# under test regardless of the host running this file.
_argv = sys.argv
sys.argv = [_argv[0], "--platform", "linux", "--arch", "arm64"]
try:
    import build_macos as bm
    import build_provenance as bp
finally:
    sys.argv = _argv

# Real GNU readelf -V shape (two blocks in one output: needs, then defs).
READELF_V = """\
Version needs section '.gnu.version_r' contains 3 entries:
  0x0000: Version: 1  File: libc.so.6  Cnt: 2
  0x0010:   Name: GLIBC_2.34  Flags: none  Version: 3
  0x0020:   Name: GLIBC_2.17  Flags: none  Version: 2
  0x0030: Version: 2  File: libm.so.6  Cnt: 1
  0x0040:   Name: GLIBC_2.17  Flags: none  Version: 4

Version definition section '.gnu.version_d' contains 2 entries:
  0x0000: Verdef: 1  Flags: BASE  Index: 1  Cnt: 1  File: libfoo.so
  0x0010:   Ver: 1  Index: 1  Name: libfoo.so
  0x0020: Verdef: 2  Flags: none  Index: 3  Cnt: 1  File: libfoo.so
  0x0030:   Ver: 3  Index: 3  Name: FOO_1.0
"""

OBJDUMP_VERSION_REFS = """\
Version References:
  required from libc.so.6:
    0x069691b4 0x00 03 GLIBC_2.34
    0x06969197 0x00 02 GLIBC_2.17
  required from libm.so.6:
    0x06969197 0x00 04 GLIBC_2.17
"""

# nm -D shape: bare consumer gets a defined __gmon_start__-style weak
# symbol; versioned consumers keep @VER; providers keep @@VER.
NM_CONSUMER = """\
0000000000000b68 R _IO_stdin_used
                 w __cxa_finalize@GLIBC_2.17
                 U __libc_start_main@GLIBC_2.34
                 U abort@GLIBC_2.17
                 U plain_helper
                 U uuid_generate@UUID_1.0
"""

NM_PROVIDER_OK = """\
0000000000001000 T __libc_start_main@@GLIBC_2.34
0000000000001010 T abort@@GLIBC_2.17
0000000000001020 T plain_helper
0000000000001030 T uuid_generate@@UUID_1.0
"""

# Bare providers only: versioned consumers must NOT be satisfied.
NM_PROVIDER_BARE = """\
0000000000001000 T __libc_start_main
0000000000001010 T abort
0000000000001020 T plain_helper
0000000000001030 T uuid_generate
"""

# Wrong versions: GLIBC_2.2.5 / UUID_9.9 must not satisfy GLIBC_2.34 /
# UUID_1.0 consumers.
NM_PROVIDER_WRONGVER = """\
0000000000001000 T __libc_start_main@@GLIBC_2.2.5
0000000000001010 T abort@@GLIBC_2.17
0000000000001020 T plain_helper
0000000000001030 T uuid_generate@@UUID_9.9
"""

# glibc IFUNC exports print as lowercase "i" in nm -D (STT_GNU_IFUNC,
# GLOBAL binding): memcpy/memmove/memset/memchr/strlen/gettimeofday
# @@GLIBC_2.17. The 14:53 ARM64 package failed 161/166 binaries on
# exactly these six because the parser kept only uppercase types.
NM_IFUNC_CONSUMER = """\
                 U memcpy@GLIBC_2.17
                 U memmove@GLIBC_2.17
                 U memset@GLIBC_2.17
                 U memchr@GLIBC_2.17
                 U strlen@GLIBC_2.17
                 U gettimeofday@GLIBC_2.17
"""

NM_PROVIDER_IFUNC = """\
00000000000a0000 i memcpy@@GLIBC_2.17
00000000000a0010 i memmove@@GLIBC_2.17
00000000000a0020 i memset@@GLIBC_2.17
00000000000a0030 i memchr@@GLIBC_2.17
00000000000a0040 i strlen@@GLIBC_2.17
00000000000a0050 i gettimeofday@@GLIBC_2.17
"""

# IFUNC name at the wrong version must still fail (version retained).
NM_PROVIDER_IFUNC_WRONGVER = """\
00000000000a0000 i memcpy@@GLIBC_2.2.5
00000000000a0010 i memmove@@GLIBC_2.17
00000000000a0020 i memset@@GLIBC_2.17
00000000000a0030 i memchr@@GLIBC_2.17
00000000000a0040 i strlen@@GLIBC_2.17
00000000000a0050 i gettimeofday@@GLIBC_2.17
"""

# No IFUNC provider at all: the six consumers must stay unresolved.
NM_PROVIDER_NO_IFUNC = """\
0000000000001000 T __libc_start_main@@GLIBC_2.34
"""

# STB_GNU_UNIQUE exports print as lowercase "u" in nm -D (libstdc++ locale
# facet ids @@GLIBCXX_3.4.21). The x86_64 package audit rejected libvpl's
# strong-undefined collate<char>::id because the parser kept only
# uppercase/"i" defined types; the bundled libstdc++ defines it as "u".
NM_GNU_UNIQUE_CONSUMER = """\
                 U _ZNSt7__cxx117collateIcE2idE@GLIBCXX_3.4.21
"""

NM_PROVIDER_GNU_UNIQUE = """\
0000000000264640 u _ZNSt7__cxx117collateIcE2idE@@GLIBCXX_3.4.21
"""

# GNU_UNIQUE name at the wrong version must still fail (version retained).
NM_PROVIDER_GNU_UNIQUE_WRONGVER = """\
0000000000264640 u _ZNSt7__cxx117collateIcE2idE@@GLIBCXX_3.4.20
"""

# Same name/version as a lowercase local ("t") must not satisfy: only the
# "u" binding joins "i"/uppercase as provided.
NM_PROVIDER_NO_GNU_UNIQUE = """\
0000000000264640 t _ZNSt7__cxx117collateIcE2idE@@GLIBCXX_3.4.21
"""


class FakeProc:
    def __init__(self, stdout="", returncode=0):
        self.stdout = stdout
        self.returncode = returncode
        self.stderr = ""


def elf_machine_bytes():
    """Minimal ELF64 little-endian e_machine=183 (aarch64) header."""
    head = bytearray(20)
    head[0:4] = b"\x7fELF"
    head[4] = 2  # ELFCLASS64
    head[5] = 1  # little endian
    head[18:20] = (183).to_bytes(2, "little")
    return bytes(head)


class ToolArgvTests(unittest.TestCase):
    def test_argv_is_list_of_separate_elements(self):
        argv = bm._elf_tool_argv("objdump")
        if argv is None:
            self.skipTest("no objdump on this host")
        self.assertIsInstance(argv, list)
        self.assertTrue(all(isinstance(a, str) for a in argv))
        self.assertNotIn(" ", argv[0])

    def test_readelf_never_falls_back_to_objdump(self):
        # With readelf absent everywhere, the readelf lookup must return
        # None (callers fall through to the objdump branch), not an
        # objdump argv that would reject readelf's -d/-V flags.
        with mock.patch.object(bm.shutil, "which", return_value=None):
            self.assertIsNone(bm._elf_tool_argv("readelf"))
            self.assertIsNone(bm._elf_tool_argv("objdump"))
            self.assertIsNone(bm._elf_tool_argv("nm"))

    def test_xcrun_fallback_is_two_argv_elements(self):
        def fake_which(name):
            if name == "xcrun":
                return "/usr/bin/xcrun"
            return None  # no bare tools, no llvm-readelf

        saved = bm.IS_MACOS
        bm.IS_MACOS = True
        try:
            with mock.patch.object(bm.shutil, "which", side_effect=fake_which):
                self.assertEqual(bm._elf_tool_argv("objdump"),
                                 ["/usr/bin/xcrun", "llvm-objdump"])
                self.assertEqual(bm._elf_tool_argv("nm"),
                                 ["/usr/bin/xcrun", "llvm-nm"])
                self.assertIsNone(bm._elf_tool_argv("readelf"))
        finally:
            bm.IS_MACOS = saved

    def test_no_single_executable_name_with_space(self):
        # The historical bug: the two-word tool invocation encoded as one
        # executable string (FileNotFoundError at exec). Guard executable
        # literals in the source (docstring prose may quote the phrase).
        text = (REPO / "build_macos.py").read_text()
        for tool in ("llvm-objdump", "llvm-nm"):
            self.assertNotIn(f'"xcrun {tool}"', text)
            self.assertNotIn(f"'xcrun {tool}'", text)


class ReadelfVersionNeedsTests(unittest.TestCase):
    def test_real_format_header_and_entries(self):
        needs, ver2lib = bm._parse_readelf_version_needs(
            READELF_V.splitlines())
        self.assertEqual(
            needs,
            [{"library": "libc.so.6",
              "versions": ["GLIBC_2.34", "GLIBC_2.17"]},
             {"library": "libm.so.6", "versions": ["GLIBC_2.17"]}])
        # ver2lib is flat by version name: GLIBC_2.17 is needed from both
        # libc and libm, so the last-seen library wins there; `needs` is
        # the authoritative per-library record asserted above.
        self.assertEqual(ver2lib, {"GLIBC_2.34": "libc.so.6",
                                   "GLIBC_2.17": "libm.so.6"})

    def test_definition_block_is_not_needs(self):
        needs, ver2lib = bm._parse_readelf_version_needs(
            READELF_V.splitlines())
        libs = [n["library"] for n in needs]
        self.assertNotIn("libfoo.so", libs)
        self.assertNotIn("FOO_1.0", ver2lib)

    def test_public_path_with_stubbed_readelf(self):
        with mock.patch.object(bm, "_elf_tool_argv",
                               return_value=["/fake/readelf"]):
            with mock.patch.object(bm.subprocess, "run",
                                   return_value=FakeProc(READELF_V, 0)):
                needs, ver2lib, err = bm._elf_version_needs(
                    Path("/any/file.so"))
        self.assertIsNone(err)
        self.assertEqual(ver2lib["GLIBC_2.34"], "libc.so.6")
        self.assertEqual(len(needs), 2)

    def test_objdump_fallback_when_no_readelf(self):
        def fake_tool(name):
            return None if name == "readelf" else ["/fake/objdump"]

        with mock.patch.object(bm, "_elf_tool_argv", side_effect=fake_tool):
            with mock.patch.object(bm, "_elf_run",
                                   return_value=(OBJDUMP_VERSION_REFS.splitlines(), None)):
                needs, ver2lib, err = bm._elf_version_needs(
                    Path("/any/file.so"))
        self.assertIsNone(err)
        self.assertEqual(ver2lib, {"GLIBC_2.34": "libc.so.6",
                                   "GLIBC_2.17": "libm.so.6"})

    def test_missing_tool_fails_closed(self):
        with mock.patch.object(bm, "_elf_tool_argv", return_value=None):
            needs, ver2lib, err = bm._elf_version_needs(Path("/any/file.so"))
        self.assertIsNotNone(err)
        self.assertEqual(needs, [])

    def test_objdump_version_references_parser(self):
        needs, ver2lib = bm._parse_version_references(
            OBJDUMP_VERSION_REFS.splitlines())
        self.assertEqual([n["library"] for n in needs],
                         ["libc.so.6", "libm.so.6"])
        self.assertEqual(needs[0]["versions"], ["GLIBC_2.34", "GLIBC_2.17"])


# Real GNU readelf -d shape (Binutils 2.44, the 14:13 container): the tag
# is the SECOND token; the first is the hex offset. The pre-fix parser
# matched parts[0] == "(NEEDED)" and read every real file as empty.
READELF_D = """\
Dynamic section at offset 0x2de8 contains 29 entries:
  Tag        Type                         Name/Value
 0x0000000000000001 (NEEDED)             Shared library: [libtier0.so]
 0x0000000000000001 (NEEDED)             Shared library: [libSDL2-2.0.so.0]
 0x0000000000000001 (NEEDED)             Shared library: [libc.so.6]
 0x000000000000000e (SONAME)             Library soname: [engine.so]
 0x000000000000001d (RUNPATH)            Library runpath: [$ORIGIN:$ORIGIN/../lib]
 0x000000000000000f (RPATH)              Library rpath: [$ORIGIN/bin]
"""

# Real objdump -p Dynamic Section shape (bare tags, value second).
OBJDUMP_P = """\
Dynamic Section:
  NEEDED       libtier0.so
  NEEDED       libSDL2-2.0.so.0
  NEEDED       libc.so.6
  SONAME       engine.so
  RUNPATH      $ORIGIN:$ORIGIN/../lib
  RPATH        $ORIGIN/bin
"""


class ParseDynamicTests(unittest.TestCase):
    """_elf_parse_dynamic against both real tool output shapes."""

    EXPECTED = (["libtier0.so", "libSDL2-2.0.so.0", "libc.so.6"],
                "engine.so", ["$ORIGIN", "$ORIGIN/../lib"], ["$ORIGIN/bin"])

    def test_real_gnu_readelf_shape(self):
        with mock.patch.object(bm, "_elf_tool_argv",
                               return_value=["/fake/readelf"]):
            with mock.patch.object(bm, "_elf_run",
                                   return_value=(READELF_D.splitlines(), None)):
                needed, soname, runpath, rpath, err = bm._elf_parse_dynamic(
                    Path("/any/engine.so"))
        self.assertIsNone(err)
        self.assertEqual((needed, soname, runpath, rpath), self.EXPECTED)

    def test_objdump_shape_via_readelf_failure_fallback(self):
        # readelf runs but fails: the fallback feeds objdump -p lines to
        # the same parser. Pre-fix this also parsed empty (bare tags vs
        # "(NEEDED)" matcher).
        def fake_tool(name):
            return ["/fake/readelf"] if name == "readelf" else ["/fake/objdump"]

        def fake_run(args, path):
            if "readelf" in args[0]:
                return None, "readelf: not an ELF file"
            return OBJDUMP_P.splitlines(), None

        with mock.patch.object(bm, "_elf_tool_argv", side_effect=fake_tool):
            with mock.patch.object(bm, "_elf_run", side_effect=fake_run):
                needed, soname, runpath, rpath, err = bm._elf_parse_dynamic(
                    Path("/any/engine.so"))
        self.assertIsNone(err)
        self.assertEqual((needed, soname, runpath, rpath), self.EXPECTED)

    def test_objdump_shape_without_readelf(self):
        def fake_tool(name):
            return None if name == "readelf" else ["/fake/objdump"]

        with mock.patch.object(bm, "_elf_tool_argv", side_effect=fake_tool):
            with mock.patch.object(bm, "_elf_run",
                                   return_value=(OBJDUMP_P.splitlines(), None)):
                needed, soname, runpath, rpath, err = bm._elf_parse_dynamic(
                    Path("/any/engine.so"))
        self.assertIsNone(err)
        self.assertEqual((needed, soname, runpath, rpath), self.EXPECTED)

    def test_missing_tools_fail_closed(self):
        with mock.patch.object(bm, "_elf_tool_argv", return_value=None):
            needed, soname, runpath, rpath, err = bm._elf_parse_dynamic(
                Path("/any/engine.so"))
        self.assertIsNotNone(err)
        self.assertEqual((needed, soname, runpath, rpath),
                         ([], None, [], []))


class SystemBoundaryTests(unittest.TestCase):
    """Explicit display/video boundary; no wildcard hiding."""

    SYSTEM = ["libXfixes.so.3", "libXrender.so.1", "libxcb-render.so.0",
              "libxcb-dri3.so.0", "libdrm.so.2", "libxkbcommon.so.0",
              "libva.so.2", "libva-x11.so.2", "libva-drm.so.2",
              "libvdpau.so.1"]

    def test_proved_display_names_are_system(self):
        for name in self.SYSTEM:
            self.assertTrue(bm._is_system_linux_lib(name), name)

    def test_unknown_display_lookalikes_are_not_system(self):
        # No libX*/libxcb* wildcards: near-misses stay bundled/fail loud.
        for name in ("libXrender.so.9", "libxcb-foo.so.0", "libdrm2.so.2",
                     "libva-pdf.so.2", "libxkbcommon-x11.so.0"):
            self.assertFalse(bm._is_system_linux_lib(name), name)


class ClosureDedupTests(unittest.TestCase):
    """_linux_copy_closure: packaged providers satisfy, never duplicate."""

    def _tree(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        pkg = root / "pkg"
        (pkg / "bin").mkdir(parents=True)
        (pkg / "portal2" / "bin").mkdir(parents=True)
        sysroot = root / "sysroot"
        sysroot.mkdir()
        return root, pkg, sysroot

    def _write(self, path, snippet):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(elf_machine_bytes() + snippet)

    def _run_closure(self, pkg, sysroot):
        saved = bm.ARCH
        bm.ARCH = "arm64"
        self.addCleanup(setattr, bm, "ARCH", saved)
        errors, resolved = [], {}
        with mock.patch.object(bm, "_linux_library_dirs",
                               return_value=[sysroot]):
            bm._linux_copy_closure(pkg, errors, resolved)
        return errors, resolved

    def test_packaged_providers_not_copied_to_lib(self):
        _root, pkg, sysroot = self._tree()
        # A first-party consumer in bin/, a packaged provider in bin/,
        # and an external libservice ONLY the provider needs.
        self._write(pkg / "bin" / "consumer.so",
                    b"consumer [libprovider.so] [libservice.so.1]")
        self._write(pkg / "bin" / "libprovider.so",
                    b"provider [libservice.so.1]")
        self._write(sysroot / "libservice.so.1",
                    b"service bytes [libc.so.6]")
        real_parse = bm._elf_parse_dynamic

        def fake_parse(path):
            # REAL parser (bm._elf_parse_dynamic) over canned real-format
            # readelf output derived from each file's bracketed names, so
            # the walk runs production parsing -- the seam whose stubbing
            # hid the empty parse in the 14:13 container run.
            import re as _re
            text = Path(path).read_bytes().decode("utf-8", "replace")
            lines = [f" 0x0000000000000001 (NEEDED)             "
                     f"Shared library: [{lib}]"
                     for lib in _re.findall(r"\[([^\]]+)\]", text)
                     if lib in ("libprovider.so", "libservice.so.1",
                                "libc.so.6")]
            if Path(path).name == "libprovider.so":
                lines.append(
                    " 0x000000000000000e (SONAME)             "
                    "Library soname: [libprovider.so]")
            with mock.patch.object(bm, "_elf_tool_argv",
                                   return_value=["/fake/readelf"]):
                with mock.patch.object(bm, "_elf_run",
                                       return_value=(lines, None)):
                    return real_parse(path)

        saved = bm.ARCH
        bm.ARCH = "arm64"
        self.addCleanup(setattr, bm, "ARCH", saved)
        with mock.patch.object(bm, "_elf_parse_dynamic",
                               side_effect=fake_parse):
            # Built ELFs carry $ORIGIN RUNPATHs into the package tree;
            # emulate that reach through the library-dirs seam.
            with mock.patch.object(bm, "_linux_library_dirs",
                                   return_value=[pkg / "bin", sysroot]):
                errors, resolved = [], {}
                bm._linux_copy_closure(pkg, errors, resolved)
        self.assertEqual(errors, [])
        lib = pkg / "lib"
        # The provider ships once, in bin/ -- lib/ holds only the service.
        self.assertEqual(sorted(p.name for p in lib.glob("*")),
                         ["libservice.so.1"])
        self.assertIn("bin/libprovider.so", resolved["libprovider.so"]
                      ["packaged"].replace("\\", "/"))
        self.assertEqual(resolved["libprovider.so"]["from"],
                         ["bin/consumer.so"])
        self.assertEqual(resolved["libservice.so.1"]["bundled_as"],
                         "libservice.so.1")
        # The service is reached through the provider's own walk.
        self.assertIn("bin/libprovider.so",
                      resolved["libservice.so.1"]["from"])

    def test_packaged_soname_conflict_fails_closed(self):
        _root, pkg, sysroot = self._tree()
        self._write(pkg / "bin" / "consumer.so", b"consumer")
        self._write(pkg / "bin" / "libtier0.so", b"packaged tier0 bytes")
        external = sysroot / "libevil.so.1"
        # External file carries the packaged SONAME with different bytes.
        external.write_bytes(elf_machine_bytes() + b"evil bytes")

        def fake_parse(path):
            name = Path(path).name
            if name == "consumer.so":
                return (["libevil.so.1"], "consumer.so", [], [], None)
            if name == "libtier0.so":
                return ([], "libtier0.so", [], [], None)
            return (["libc.so.6"], "libtier0.so", [], [], None)

        with mock.patch.object(bm, "_elf_parse_dynamic",
                               side_effect=fake_parse):
            errors, resolved = self._run_closure(pkg, sysroot)
        self.assertTrue(
            any("SONAME collision" in e and "libtier0.so" in e
                for e in errors), errors)
        self.assertFalse((pkg / "lib" / "libtier0.so").exists())

    def test_relink_runpaths_reach_bin(self):
        _root, pkg, _sysroot = self._tree()
        self._write(pkg / "bin" / "engine.so", b"engine")
        self._write(pkg / "portal2" / "bin" / "client.so", b"client")
        (pkg / "lib").mkdir(parents=True, exist_ok=True)
        self._write(pkg / "lib" / "libservice.so.1", b"service")

        def fake_parse(path):
            name = Path(path).name
            soname = name if name.startswith("lib") else name
            return ([], soname, [], [], None)

        calls = []

        def fake_run(argv, check=None, capture_output=None):
            calls.append(list(argv))
            return FakeProc("", 0)

        with mock.patch.object(bm, "_elf_parse_dynamic",
                               side_effect=fake_parse):
            with mock.patch.object(bm.subprocess, "run",
                                   side_effect=fake_run):
                bm._linux_relink(pkg, "/fake/patchelf")
        rpaths = {Path(c[-1]).name: c[c.index("--set-rpath") + 1]
                  for c in calls if "--set-rpath" in c}
        self.assertIn("$ORIGIN/../bin", rpaths["libservice.so.1"])
        self.assertIn("$ORIGIN/../bin",
                      rpaths["client.so"])
        self.assertIn("$ORIGIN", rpaths["engine.so"].split(":"))
        self.assertIn("$ORIGIN/../lib", rpaths["engine.so"])


class SymbolMatchTests(unittest.TestCase):
    """Helper-level version rules (audit-level coverage below)."""

    def test_double_at_default_satisfies_consumer(self):
        self.assertTrue(bm._symbol_provided(
            "abort@GLIBC_2.17", {"abort@@GLIBC_2.17"}))
        self.assertTrue(bm._symbol_provided(
            "__libc_start_main@GLIBC_2.34", {"__libc_start_main@@GLIBC_2.34"}))

    def test_bare_provider_never_satisfies_versioned(self):
        self.assertFalse(bm._symbol_provided(
            "abort@GLIBC_2.17", {"abort"}))
        self.assertFalse(bm._symbol_provided(
            "uuid_generate@UUID_1.0", {"uuid_generate"}))

    def test_wrong_version_never_satisfies(self):
        self.assertFalse(bm._symbol_provided(
            "uuid_generate@UUID_1.0", {"uuid_generate@@UUID_9.9"}))
        self.assertFalse(bm._symbol_provided(
            "__libc_start_main@GLIBC_2.34", {"__libc_start_main@@GLIBC_2.2.5"}))

    def test_unversioned_consumer_binds_to_any_provider(self):
        self.assertTrue(bm._symbol_provided("plain_helper", {"plain_helper"}))
        self.assertTrue(bm._symbol_provided("plain_helper",
                                            {"plain_helper@@V1"}))

    def test_canonical_symbol(self):
        self.assertEqual(bm._canonical_symbol("abort@@GLIBC_2.17"),
                         "abort@GLIBC_2.17")
        self.assertEqual(bm._canonical_symbol("abort@GLIBC_2.17"),
                         "abort@GLIBC_2.17")
        self.assertEqual(bm._canonical_symbol("abort"), "abort")

    def test_ifunc_provided_tokens_satisfy_versioned_consumers(self):
        # Parser-level: the raw @@ tokens _elf_dynsyms must return for
        # IFUNC exports satisfy the matching @ consumers (and only them).
        provided = {"memcpy@@GLIBC_2.17", "memset@@GLIBC_2.17"}
        self.assertTrue(bm._symbol_provided("memcpy@GLIBC_2.17", provided))
        self.assertFalse(bm._symbol_provided(
            "memcpy@GLIBC_2.17", {"memcpy@@GLIBC_2.2.5"}))


class AuditPathTests(unittest.TestCase):
    """_linux_audit end-to-end with stubbed tool seams (real-format output)."""

    def _audit(self, provider_nm, consumer_nm=NM_CONSUMER,
               resolved=None, system_exports=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        pkg = Path(tmp.name) / "pkg"
        (pkg / "bin").mkdir(parents=True)
        (pkg / "lib").mkdir(parents=True)
        consumer = pkg / "bin" / "consumer.so"
        provider = pkg / "lib" / "libprovider.so"
        consumer.write_bytes(elf_machine_bytes())
        provider.write_bytes(elf_machine_bytes())

        real_dynsyms = bm._elf_dynsyms

        def fake_dynsyms_for(nm_text):
            # Route through the real nm parser with canned nm output so the
            # @@ tokens flow through production parsing, not a shortcut.
            # Patch the global subprocess.run once (bm.subprocess IS the
            # stdlib module) and call the saved real parser inside.
            def fake(path):
                text = consumer_nm if Path(path).name == "consumer.so" else nm_text
                with mock.patch.object(bm, "_elf_tool_argv",
                                       return_value=["/fake/nm"]):
                    with mock.patch.object(subprocess, "run",
                                           return_value=FakeProc(text, 0)):
                        return real_dynsyms(path)
            return fake

        def fake_parse(path):
            if Path(path).name == "consumer.so":
                return (["libprovider.so", "libc.so.6"], None, [], [], None)
            return (["libc.so.6"], "libprovider.so", [], [], None)

        def fake_version_needs(path):
            if Path(path).name == "consumer.so":
                # No libGL entry: libGL.so.1 has no version needs naming
                # it, so it can only arrive via resolved (DT_NEEDED).
                return ([{"library": "libc.so.6",
                          "versions": ["GLIBC_2.34", "GLIBC_2.17"]},
                         {"library": "libuuid.so.1",
                          "versions": ["UUID_1.0"]}],
                        {"GLIBC_2.34": "libc.so.6",
                         "GLIBC_2.17": "libc.so.6",
                         "UUID_1.0": "libuuid.so.1"}, None)
            return ([{"library": "libc.so.6", "versions": ["GLIBC_2.34"]}],
                    {"GLIBC_2.34": "libc.so.6"}, None)

        saved_arch = bm.ARCH
        bm.ARCH = "arm64"
        self.addCleanup(setattr, bm, "ARCH", saved_arch)
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(
                bm, "_elf_dynsyms", side_effect=fake_dynsyms_for(provider_nm)))
            stack.enter_context(mock.patch.object(
                bm, "_elf_parse_dynamic", side_effect=fake_parse))
            stack.enter_context(mock.patch.object(
                bm, "_elf_version_needs", side_effect=fake_version_needs))
            sys_stub = stack.enter_context(mock.patch.object(
                bm, "_elf_system_exports",
                return_value=(system_exports or set(), None)))
            failures, audit = bm._linux_audit(pkg, resolved or {}, [])
            self._last_system_requested = set(sys_stub.call_args[0][0])
        return failures, audit

    def test_default_version_provider_passes(self):
        failures, audit = self._audit(NM_PROVIDER_OK)
        self.assertEqual(failures, [])
        self.assertEqual(
            audit["binaries"]["bin/consumer.so"]["unresolved_symbols"], [])

    def test_bare_providers_fail_versioned_consumers(self):
        failures, audit = self._audit(NM_PROVIDER_BARE)
        joined = "\n".join(failures)
        self.assertIn("bin/consumer.so", joined)
        self.assertIn("strong undefined", joined)
        unresolved = audit["binaries"]["bin/consumer.so"]["unresolved_symbols"]
        self.assertIn("abort@GLIBC_2.17", unresolved)
        self.assertIn("uuid_generate@UUID_1.0", unresolved)
        self.assertIn("__libc_start_main@GLIBC_2.34", unresolved)
        # The unversioned consumer still binds to its bare provider.
        self.assertNotIn("plain_helper", unresolved)

    def test_unversioned_system_provider_passes(self):
        # B1: libGL.so.1 / libX11.so.6 carry no version needs and export
        # bare names. Their consumers must pass when the closure resolved
        # them as system entries and the host libraries export the names;
        # an unresolved name and a wrong-versioned name must still fail.
        consumer_nm = NM_CONSUMER + (
            "                 U XOpenDisplay\n"
            "                 U glXCreateContext\n"
            "                 U missing_gl_symbol\n"
            "                 U glXVersionWrong@GLX_9.9\n"
        )
        resolved = {
            "libGL.so.1": {"system": True, "from": ["bin/consumer.so"]},
            "libX11.so.6": {"system": True, "from": ["bin/consumer.so"]},
            # Non-system / non-dict entries must not enter the union.
            "libprovider.so": {"from": ["bin/consumer.so"]},
            "libstray.so.1": True,
        }
        system_exports = {"XOpenDisplay", "glXCreateContext",
                          "glXVersionWrong@@GLX_1.0"}
        failures, audit = self._audit(
            NM_PROVIDER_OK, consumer_nm=consumer_nm, resolved=resolved,
            system_exports=system_exports)
        unresolved = audit["binaries"]["bin/consumer.so"]["unresolved_symbols"]
        # The union must reach the export load: the two DT_NEEDED-only
        # system entries arrive via resolved, while a bundled entry and a
        # stray non-dict entry stay out, and the version-needs library
        # remains (the union only adds).
        self.assertIn("libGL.so.1", self._last_system_requested)
        self.assertIn("libX11.so.6", self._last_system_requested)
        self.assertIn("libc.so.6", self._last_system_requested)
        self.assertNotIn("libprovider.so", self._last_system_requested)
        self.assertNotIn("libstray.so.1", self._last_system_requested)
        # Unversioned DT_NEEDED-only providers satisfy their consumers.
        self.assertNotIn("XOpenDisplay", unresolved)
        self.assertNotIn("glXCreateContext", unresolved)
        # ... but unresolved and wrong-versioned names still fail closed.
        self.assertIn("missing_gl_symbol", unresolved)
        self.assertIn("glXVersionWrong@GLX_9.9", unresolved)
        self.assertTrue(any("strong undefined" in f for f in failures))

    def test_wrong_versions_fail(self):
        failures, audit = self._audit(NM_PROVIDER_WRONGVER)
        unresolved = audit["binaries"]["bin/consumer.so"]["unresolved_symbols"]
        self.assertIn("__libc_start_main@GLIBC_2.34", unresolved)
        self.assertIn("uuid_generate@UUID_1.0", unresolved)
        self.assertNotIn("abort@GLIBC_2.17", unresolved)
        self.assertTrue(any("strong undefined" in f for f in failures))

    def test_ifunc_exports_satisfy_consumers(self):
        # Regression (14:53 ARM64 package, 161/166 rejected): glibc
        # IFUNC exports (nm type "i") must count as provided, through the
        # real _elf_dynsyms parser. Wrong-version and missing IFUNC
        # providers must still fail closed.
        failures, audit = self._audit(
            NM_PROVIDER_IFUNC, consumer_nm=NM_IFUNC_CONSUMER)
        self.assertEqual(failures, [])
        self.assertEqual(
            audit["binaries"]["bin/consumer.so"]["unresolved_symbols"], [])

        failures, audit = self._audit(
            NM_PROVIDER_IFUNC_WRONGVER, consumer_nm=NM_IFUNC_CONSUMER)
        unresolved = audit["binaries"]["bin/consumer.so"]["unresolved_symbols"]
        self.assertEqual(unresolved, ["memcpy@GLIBC_2.17"])
        self.assertTrue(any("strong undefined" in f for f in failures))

        failures, audit = self._audit(
            NM_PROVIDER_NO_IFUNC, consumer_nm=NM_IFUNC_CONSUMER)
        unresolved = audit["binaries"]["bin/consumer.so"]["unresolved_symbols"]
        self.assertEqual(sorted(unresolved), sorted([
            "memcpy@GLIBC_2.17", "memmove@GLIBC_2.17", "memset@GLIBC_2.17",
            "memchr@GLIBC_2.17", "strlen@GLIBC_2.17",
            "gettimeofday@GLIBC_2.17"]))
        self.assertTrue(any("strong undefined" in f for f in failures))

    def test_gnu_unique_exports_satisfy_consumers(self):
        # Regression (x86_64 package audit): libstdc++ STB_GNU_UNIQUE
        # exports (nm type "u") must count as provided, through the real
        # _elf_dynsyms parser. Matching version passes; wrong-version,
        # missing, and lowercase-local providers still fail closed.
        failures, audit = self._audit(
            NM_PROVIDER_GNU_UNIQUE, consumer_nm=NM_GNU_UNIQUE_CONSUMER)
        self.assertEqual(failures, [])
        self.assertEqual(
            audit["binaries"]["bin/consumer.so"]["unresolved_symbols"], [])

        failures, audit = self._audit(
            NM_PROVIDER_GNU_UNIQUE_WRONGVER,
            consumer_nm=NM_GNU_UNIQUE_CONSUMER)
        unresolved = audit["binaries"]["bin/consumer.so"]["unresolved_symbols"]
        self.assertEqual(
            unresolved,
            ["_ZNSt7__cxx117collateIcE2idE@GLIBCXX_3.4.21"])
        self.assertTrue(any("strong undefined" in f for f in failures))

        failures, audit = self._audit(
            NM_PROVIDER_NO_GNU_UNIQUE, consumer_nm=NM_GNU_UNIQUE_CONSUMER)
        unresolved = audit["binaries"]["bin/consumer.so"]["unresolved_symbols"]
        self.assertEqual(
            unresolved,
            ["_ZNSt7__cxx117collateIcE2idE@GLIBCXX_3.4.21"])
        self.assertTrue(any("strong undefined" in f for f in failures))

    def test_ifunc_via_system_exports(self):
        # Same exports arriving through _elf_system_exports (host libc)
        # satisfy versioned consumers; the set is fed raw @@ tokens, so
        # this pins version matching on the system path too.
        failures, audit = self._audit(
            NM_PROVIDER_NO_IFUNC, consumer_nm=NM_IFUNC_CONSUMER,
            system_exports={
                "memcpy@@GLIBC_2.17", "memmove@@GLIBC_2.17",
                "memset@@GLIBC_2.17", "memchr@@GLIBC_2.17",
                "strlen@@GLIBC_2.17", "gettimeofday@@GLIBC_2.17"})
        self.assertEqual(failures, [])
        self.assertEqual(
            audit["binaries"]["bin/consumer.so"]["unresolved_symbols"], [])


class ProvenanceSourceTests(unittest.TestCase):
    def test_record_sources_with_only_leak_and_port_history(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = dict(os.environ, GIT_DIR=str(root / ".git"), GIT_WORK_TREE=str(root),
                       GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
                       GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid")

            def git(*args):
                return subprocess.check_output(["git", "-c", "commit.gpgsign=false",
                                                "-c", "core.hooksPath=/dev/null", *args], cwd=root, env=env,
                                               stderr=subprocess.DEVNULL).decode().strip()

            git("init", "--quiet")
            (root / "original.cpp").write_bytes(b"unchanged source\n")
            (root / "changed.cpp").write_bytes(b"original source\n")
            git("add", ".")
            git("commit", "--quiet", "-m", "Import source")
            archive = git("rev-parse", "HEAD")
            (root / "changed.cpp").write_bytes(b"ported source\n")
            git("add", ".")
            git("commit", "--quiet", "-m", "Port source")
            (root / "new.cpp").write_bytes(b"new port source\n")
            output = root / "library.so"
            output.write_bytes(b"built library")
            for function in (bp.snapshot, bp.origins, bp.source):
                function.cache_clear()
                self.addCleanup(function.cache_clear)
            with mock.patch.dict(os.environ, env), \
                 mock.patch.object(bp, "ROOT", root), \
                 mock.patch.object(bp, "ARCHIVE", archive), \
                 mock.patch.object(bp, "REPORT", root / "manifest.json"):
                bp.record("library", output,
                          [root / name for name in ("original.cpp", "changed.cpp", "new.cpp")],
                          [], [], [])
                report = bp.load_report()
            record = report["targets"]["library"]
            self.assertTrue(record["checkout"]["history_available"])
            self.assertEqual(record["sources"], {
                "original.cpp": {"origin": "archive", "sha256": hashlib.sha256(b"unchanged source\n").hexdigest()},
                "changed.cpp": {"origin": "port", "sha256": hashlib.sha256(b"ported source\n").hexdigest()},
                "new.cpp": {"origin": "port", "sha256": hashlib.sha256(b"new port source\n").hexdigest()},
            })


class ProvenanceChainTests(unittest.TestCase):
    """package_linux transform chain through the public path."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.pkg = self.root / "pkg"
        (self.pkg / "bin").mkdir(parents=True)
        (self.pkg / "portal2" / "bin").mkdir(parents=True)
        (self.pkg / "lib").mkdir(parents=True)
        (self.pkg / "portal2").mkdir(exist_ok=True)
        (self.pkg / "run.sh").write_text("#!/bin/sh\n")
        self._saved_report = bp.REPORT
        self._saved_build_dir = bp._build_dir
        bp.bind_build_dir(self.root / "build_linux")
        self.addCleanup(self._restore)

    def _restore(self):
        bp.REPORT = self._saved_report
        bp._build_dir = self._saved_build_dir

    def _write_records(self, built_hashes):
        """Seed a manifest as record() would (output path + built sha)."""
        report = {
            "archive": bp.ARCHIVE,
            "targets": {
                "engine": {
                    "output": "build_linux/game/bin/engine.so",
                    "sha256": built_hashes["bin/engine.so"],
                    "static_inputs": {},
                },
                "vphysics": {
                    "output": "build_linux/game/bin/vphysics.so",
                    "sha256": built_hashes["bin/vphysics.so"],
                    "static_inputs": {"libivp_physics.a": "abc123"},
                },
                "portal2_osx": {
                    "output": "build_linux/game/portal2_linux",
                    "sha256": built_hashes["portal2_linux"],
                    "static_inputs": {},
                },
            },
        }
        bp.write_report(report)

    def _build_pkg(self, mutate=True):
        """Write ELFs, capture built hashes, then simulate patchelf."""
        shipped = {}
        for rel in ("bin/engine.so", "bin/vphysics.so", "portal2_linux",
                    "lib/libcurl.so.4"):
            path = self.pkg / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(elf_machine_bytes() + rel.encode())
            shipped[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
        transforms = {
            rel: hashlib.sha256((self.pkg / rel).read_bytes()).hexdigest()
            for rel in shipped
        }
        if mutate:
            for rel in shipped:
                path = self.pkg / rel
                path.write_bytes(path.read_bytes() + b"\x00patchelf")
        return transforms

    def _package(self, transforms):
        with mock.patch.object(bp, "_elf_needed", return_value=[]):
            with mock.patch.object(bp, "snapshot", return_value={}):
                bp.package_linux(self.pkg, transforms=transforms)
        report = json.loads(bp.REPORT.read_text())
        return report["package"]

    def test_first_party_identity_survives_patchelf(self):
        transforms = self._build_pkg(mutate=True)
        self._write_records(transforms)
        package = self._package(transforms)
        binaries = package["binaries"]
        # Shipped hash differs from built hash after the transform...
        self.assertNotEqual(binaries["bin/engine.so"]["sha256"],
                            transforms["bin/engine.so"])
        # ...yet identity joins via the recorded output basename, and
        # BOTH hashes plus the transform are retained honestly.
        self.assertEqual(binaries["bin/engine.so"]["target"], "engine")
        self.assertEqual(binaries["bin/engine.so"]["built_sha256"],
                         transforms["bin/engine.so"])
        self.assertEqual(binaries["bin/engine.so"]["transform"], "patchelf")
        self.assertEqual(binaries["bin/engine.so"]["transform_via"],
                         "recorded_output")
        self.assertEqual(binaries["portal2_linux"]["target"], "portal2_osx")

    def test_ivp_provider_survives_patchelf(self):
        transforms = self._build_pkg(mutate=True)
        self._write_records(transforms)
        package = self._package(transforms)
        self.assertTrue(package["physics"].startswith("IVP"), package["physics"])
        self.assertEqual(package["binaries"]["bin/vphysics.so"]["target"],
                         "vphysics")

    def test_bundled_dependency_stays_unverified(self):
        transforms = self._build_pkg(mutate=True)
        self._write_records(transforms)
        package = self._package(transforms)
        entry = package["binaries"]["lib/libcurl.so.4"]
        self.assertEqual(entry["target"], "UNVERIFIED")
        self.assertEqual(entry["built_sha256"], transforms["lib/libcurl.so.4"])
        self.assertEqual(entry["transform_via"], "unverified")

    def test_built_hash_mismatch_never_fabricates_match(self):
        transforms = self._build_pkg(mutate=True)
        wrong = dict(transforms)
        wrong["bin/engine.so"] = "0" * 64
        self._write_records(transforms)  # records hold the TRUE built hashes
        package = self._package(wrong)
        self.assertEqual(package["binaries"]["bin/engine.so"]["target"],
                         "UNVERIFIED")
        # Honest record: the (wrong) captured built hash is still shown.
        self.assertEqual(package["binaries"]["bin/engine.so"]["built_sha256"],
                         "0" * 64)

    def test_package_transforms_map_retained(self):
        transforms = self._build_pkg(mutate=True)
        self._write_records(transforms)
        package = self._package(transforms)
        self.assertEqual(package["transforms"], transforms)

    def test_unchanged_bytes_report_no_transform(self):
        transforms = self._build_pkg(mutate=False)
        self._write_records(transforms)
        package = self._package(transforms)
        entry = package["binaries"]["bin/engine.so"]
        self.assertEqual(entry["target"], "engine")
        self.assertEqual(entry["transform"], "none (bytes unchanged)")
        self.assertEqual(entry["sha256"], entry["built_sha256"])


class MacosTransformChainTests(unittest.TestCase):
    """macOS package() transform chain through the public path.

    Mirrors ProvenanceChainTests for Mach-O: shipped (post-relink,
    post-sign) bytes joined to pre-transform build records by recorded
    output path/basename, retaining built and shipped SHA256 plus the
    install_name_tool/codesign transform; bundled dependencies stay
    UNVERIFIED; a built-hash mismatch never fabricates a match. otool
    is stubbed (its output is recorded, not parsed for the join).
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.res = self.root / "Portal 2.app" / "Contents" / "Resources"
        self.game = self.res / "game"
        (self.game / "bin").mkdir(parents=True)
        (self.game / "portal2" / "bin").mkdir(parents=True)
        (self.game / "lib").mkdir(parents=True)
        (self.game / "portal2").mkdir(exist_ok=True)
        macos_dir = self.res.parent / "MacOS"
        macos_dir.mkdir(parents=True, exist_ok=True)
        (macos_dir / "Portal 2").write_text("#!/bin/sh\n")
        self._saved_report = bp.REPORT
        self._saved_build_dir = bp._build_dir
        bp.bind_build_dir(self.root / "build_macos")
        self.addCleanup(self._restore)

    def _restore(self):
        bp.REPORT = self._saved_report
        bp._build_dir = self._saved_build_dir

    def _write_records(self, built_hashes):
        """Seed a manifest as record() would (output path + built sha)."""
        report = {
            "archive": bp.ARCHIVE,
            "targets": {
                "engine": {
                    "output": "build_macos/game/bin/engine.dylib",
                    "sha256": built_hashes["bin/engine.dylib"],
                    "static_inputs": {},
                },
                "vphysics": {
                    "output": "build_macos/game/bin/vphysics.dylib",
                    "sha256": built_hashes["bin/vphysics.dylib"],
                    "static_inputs": {"libivp_physics.a": "abc123"},
                },
                "portal2_osx": {
                    "output": "build_macos/game/portal2_osx",
                    "sha256": built_hashes["portal2_osx"],
                    "static_inputs": {},
                },
            },
        }
        bp.write_report(report)

    def _build_pkg(self, mutate=True):
        """Write Mach-Os, capture built hashes, then simulate the relink."""
        shipped = {}
        for rel in ("bin/engine.dylib", "bin/vphysics.dylib", "portal2_osx",
                    "lib/libSDL2-2.0.0.dylib"):
            path = self.game / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"\xcf\xfa\xed\xfe" + rel.encode())
            shipped[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
        transforms = {
            rel: hashlib.sha256((self.game / rel).read_bytes()).hexdigest()
            for rel in shipped
        }
        if mutate:
            for rel in shipped:
                path = self.game / rel
                path.write_bytes(path.read_bytes() + b"\x00relink+sign")
        return transforms

    def _package(self, transforms):
        def fake_otool(argv, text=True):
            return "fake-process:\n\t@rpath/libtier0.dylib\n"

        with mock.patch.object(bp.subprocess, "check_output",
                               side_effect=fake_otool):
            with mock.patch.object(bp, "snapshot", return_value={}):
                bp.package(self.res, transforms=transforms)
        report = json.loads(bp.REPORT.read_text())
        return report["package"]

    def test_first_party_identity_survives_relink(self):
        transforms = self._build_pkg(mutate=True)
        self._write_records(transforms)
        package = self._package(transforms)
        binaries = package["binaries"]
        # Shipped hash differs from built hash after the transform...
        self.assertNotEqual(binaries["bin/engine.dylib"]["sha256"],
                            transforms["bin/engine.dylib"])
        # ...yet identity joins via the recorded output basename, and
        # BOTH hashes plus the transform are retained honestly.
        self.assertEqual(binaries["bin/engine.dylib"]["target"], "engine")
        self.assertEqual(binaries["bin/engine.dylib"]["built_sha256"],
                         transforms["bin/engine.dylib"])
        self.assertEqual(binaries["bin/engine.dylib"]["transform"],
                         "install_name_tool + builder path removed + codesign -s -")
        self.assertEqual(binaries["bin/engine.dylib"]["transform_via"],
                         "recorded_output")
        self.assertEqual(binaries["portal2_osx"]["target"], "portal2_osx")
        self.assertEqual(package["platform"], "macos")
        self.assertEqual(package["transforms"], transforms)

    def test_ivp_provider_survives_relink(self):
        transforms = self._build_pkg(mutate=True)
        self._write_records(transforms)
        package = self._package(transforms)
        self.assertTrue(package["physics"].startswith("IVP"),
                        package["physics"])
        self.assertEqual(package["binaries"]["bin/vphysics.dylib"]["target"],
                         "vphysics")

    def test_bundled_dependency_stays_unverified(self):
        transforms = self._build_pkg(mutate=True)
        self._write_records(transforms)
        package = self._package(transforms)
        entry = package["binaries"]["lib/libSDL2-2.0.0.dylib"]
        self.assertEqual(entry["target"], "UNVERIFIED")
        self.assertEqual(entry["built_sha256"],
                         transforms["lib/libSDL2-2.0.0.dylib"])
        self.assertEqual(entry["transform_via"], "unverified")

    def test_built_hash_mismatch_never_fabricates_match(self):
        transforms = self._build_pkg(mutate=True)
        wrong = dict(transforms)
        wrong["bin/engine.dylib"] = "0" * 64
        self._write_records(transforms)  # records hold the TRUE built hashes
        package = self._package(wrong)
        self.assertEqual(package["binaries"]["bin/engine.dylib"]["target"],
                         "UNVERIFIED")
        # Honest record: the (wrong) captured built hash is still shown.
        self.assertEqual(package["binaries"]["bin/engine.dylib"]["built_sha256"],
                         "0" * 64)

    def test_unchanged_bytes_report_no_transform(self):
        transforms = self._build_pkg(mutate=False)
        self._write_records(transforms)
        package = self._package(transforms)
        entry = package["binaries"]["bin/engine.dylib"]
        self.assertEqual(entry["target"], "engine")
        self.assertEqual(entry["transform"], "none (bytes unchanged)")
        self.assertEqual(entry["sha256"], entry["built_sha256"])

    def test_record_output_synthesizes_missing_record(self):
        # A pre-built output with no record gets one from its current
        # bytes + implied link command; a later call never overwrites.
        output = self.game / "bin" / "vphysics.dylib"
        output.write_bytes(b"\xcf\xfa\xed\xfevphysics")
        archive = self.root / "libivp_physics.a"
        archive.write_bytes(b"archive")
        command = [str(archive), str(output)]
        self.assertTrue(bp.record_output(
            "vphysics", output, command, "ivp"))
        report = json.loads(bp.REPORT.read_text())
        record = report["targets"]["vphysics"]
        self.assertEqual(record["sha256"],
                         hashlib.sha256(output.read_bytes()).hexdigest())
        self.assertEqual(record["output"],
                         str(output.relative_to(bp.ROOT))
                         if str(output).startswith(str(bp.ROOT))
                         else record["output"])
        self.assertIn("libivp_physics.a", record["static_inputs"])
        self.assertTrue(record["synthesized"])
        self.assertFalse(bp.record_output(
            "vphysics", output, [], None))
        report = json.loads(bp.REPORT.read_text())
        self.assertIn("libivp_physics.a",
                      report["targets"]["vphysics"]["static_inputs"])

    def test_ambiguous_shared_output_stays_unrecorded(self):
        # Regression for the default-producer shortcut: vphysics and
        # vphysics_jolt share bin/vphysics.dylib, and with NEITHER
        # recorded the bytes cannot prove which target built them. A
        # synthesized IVP record for Jolt-built bytes would fabricate
        # attribution, so a shared unrecorded output must stay
        # unrecorded (package reports UNVERIFIED) instead of guessing.
        game_bin = self.root / "build_macos" / "game" / "bin"
        game_bin.mkdir(parents=True, exist_ok=True)
        output = game_bin / "vphysics.dylib"
        output.write_bytes(b"\xcf\xfa\xed\xfeambiguous")
        targets = {
            "vphysics": {"type": "dylib", "output": str(output),
                         "libs": [], "provider": "ivp"},
            "vphysics_jolt": {"type": "dylib", "output": str(output),
                              "libs": [], "not_in_all": True},
        }
        with mock.patch.object(bm, "TARGETS", targets), \
             mock.patch.object(bm, "BIN_DIR", game_bin), \
             mock.patch.object(bm, "PORTAL2_BIN_DIR", game_bin), \
             mock.patch.object(bm, "GAME_DIR", game_bin.parent):
            bm._record_missing_outputs()
        # Nothing was recorded, so no report file is written either.
        report = bp.load_report()
        self.assertNotIn("vphysics", report["targets"])
        self.assertNotIn("vphysics_jolt", report["targets"])

    def test_single_candidate_output_still_synthesizes(self):
        # The guard only blocks SHARED outputs: an output exactly one
        # target can claim is still synthesized from its current bytes.
        game_bin = self.root / "build_macos" / "game" / "bin"
        game_bin.mkdir(parents=True, exist_ok=True)
        output = game_bin / "engine.dylib"
        output.write_bytes(b"\xcf\xfa\xed\xfeengine")
        targets = {"engine": {"type": "dylib", "output": str(output),
                              "libs": []}}
        with mock.patch.object(bm, "TARGETS", targets), \
             mock.patch.object(bm, "BIN_DIR", game_bin), \
             mock.patch.object(bm, "PORTAL2_BIN_DIR", game_bin), \
             mock.patch.object(bm, "GAME_DIR", game_bin.parent):
            bm._record_missing_outputs()
        record = json.loads(bp.REPORT.read_text())["targets"]["engine"]
        self.assertTrue(record["synthesized"])
        self.assertEqual(record["sha256"],
                         hashlib.sha256(output.read_bytes()).hexdigest())


if __name__ == "__main__":
    unittest.main(verbosity=2)

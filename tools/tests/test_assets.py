#!/usr/bin/env python3
"""Pack and unpack a made-up Steam install with tools/assets.py. Needs no Portal 2 files.

    python3 tools/tests/test_assets.py
"""
import hashlib
import http.server
import io
import os
import pathlib
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock
import zipfile

ASSETS = pathlib.Path(__file__).resolve().parents[1] / "assets.py"


def vpk(kind):
    """A version 1 VPK directory with a 3 byte file of each kind, stored in the directory itself."""
    def entry(name):
        return name + b"\0" + struct.pack("<IHHIIH", 0, 3, 0x7FFF, 0, 0, 0xFFFF) + b"abc"

    tree = b"wav\0sound\0" + entry(b"one") + entry(b"two") + b"\0music\0" + entry(b"three") + b"\0\0"
    tree += kind + b"\0 \0" + entry(b"last") + b"\0\0\0"
    return struct.pack("<III", 0x55AA1234, 1, len(tree)) + tree


def level(name):
    """A compiled map with a zip that holds one file, and more data after the zip."""
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as file:
        file.writestr(name, b"data")
    lumps = bytearray(64 * 16)
    struct.pack_into("<2i", lumps, 40 * 16, 1036, len(packed.getvalue()))
    return b"VBSP" + struct.pack("<i", 21) + lumps + bytes(4) + packed.getvalue() + b"entities"


SHIPPED = {
    "portal2/pak01_dir.vpk": vpk(b"vmt"),
    "portal2/maps/lab.bsp": level("materials/cubemap.vtf"),
    "portal2/scripts/vscripts/choreo.nut": b"// script\n",
    "portal2_dlc1/empty.txt": b"",
    "bin/base.fgd": b"@BaseClass\n",
    "bin/dxsupport_episodic.cfg": b"unread",
    "portal2/reslists/lab.lst": b"unread",
    "portal2/scripts/menu.lua": b"unread",
    "bin/engine.dll": b"MZ engine",
    "bin/localize.dll": b"MZ localize",
    "bin/steam_api.dll": b"MZ steam",
    "portal2/bin/server.dll": b"MZ server",
    "portal2.exe": b"MZ game",
    "soundtrack/song.mp3": b"song",
}
BUNDLED = {"portal2/pak01_dir.vpk", "portal2/maps/lab.bsp", "portal2/scripts/vscripts/choreo.nut", "portal2_dlc1/empty.txt", "bin/base.fgd"}
PERSONAL = {"portal2/SAVE/123/save.sav": b"save", "portal2/cfg/config.cfg": b"bind", "platform/config/me.vdf": b"me"}


def varint(number):
    out = b""
    while number > 127:
        out += bytes([number & 127 | 128])
        number >>= 7
    return out + bytes([number])


def field(number, value):
    if isinstance(value, int):
        return varint(number << 3) + varint(value)
    return varint(number << 3 | 2) + varint(len(value)) + value


def manifest(files):
    entries = field(1, field(1, b"portal2") + field(3, 64))
    for name, data in files.items():
        sha1 = hashlib.sha1(data).digest() if data else bytes(20)
        entries += field(1, field(1, name.replace("/", "\\").encode()) + field(2, len(data)) + field(5, sha1))
    return struct.pack("<II", 0x71F617D0, len(entries)) + entries


class AssetsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name).resolve()
        self.archive = self.root / "bundle.tar.zst"
        # a CrossOver bottle with the game in a second Steam library on its own drive
        bottle = self.root / "Library/Application Support/CrossOver/Bottles/Games"
        steam = bottle / "drive_c/Program Files (x86)/Steam"
        library = self.root / "library"
        self.install = library / "steamapps/common/Portal 2"
        for name, data in {**SHIPPED, **PERSONAL}.items():
            path = self.install / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        (steam / "steamapps").mkdir(parents=True)
        (steam / "steamapps/libraryfolders.vdf").write_text('"0"\n{\n\t"path"\t\t"E:\\\\library"\n}\n')
        (bottle / "dosdevices").mkdir()
        (bottle / "dosdevices/e:").symlink_to(self.root)
        (steam / "depotcache").mkdir()
        self.manifest = steam / "depotcache/621_77.manifest"
        self.manifest.write_bytes(manifest(SHIPPED))
        (library / "steamapps/appmanifest_620.acf").write_text(
            '"installdir"\t"Portal 2"\n"buildid"\t"5"\n"621"\n{\n\t"manifest"\t"77"\n}\n')

    def run_tool(self, *args):
        environment = dict(os.environ, HOME=str(self.root), PORTAL2_DIR=str(self.root / "out"))
        return subprocess.run([sys.executable, ASSETS, *args], env=environment, capture_output=True, text=True)

    def test_only_shipped_assets_survive_the_round_trip(self):
        packed = self.run_tool("pack", self.archive)
        self.assertEqual(packed.returncode, 0, packed.stderr)
        unpacked = self.run_tool("unpack", self.archive)
        self.assertEqual(unpacked.returncode, 0, unpacked.stderr)
        out = self.root / "out"
        found = {path.relative_to(out).as_posix(): path.read_bytes() for path in out.rglob("*") if path.is_file()}
        listing = found.pop("files.sha256").decode()
        self.assertEqual(found, {name: SHIPPED[name] for name in BUNDLED})
        self.assertEqual(listing, "".join(
            f"{hashlib.sha256(SHIPPED[name]).hexdigest()}  {name}\n" for name in sorted(BUNDLED)))

        (out / "bin/base.fgd").write_bytes(b"changed")
        (out / "portal2_dlc1/empty.txt").unlink()
        checked = self.run_tool("verify")
        self.assertEqual(checked.returncode, 1)
        self.assertIn("bin/base.fgd", checked.stderr)
        self.assertIn("portal2_dlc1/empty.txt", checked.stderr)

    def test_a_changed_or_unexpected_file_stops_the_pack(self):
        script = self.install / "portal2/scripts/vscripts/choreo.nut"
        for data in (b"// modded\n", b"MZ program"):
            script.write_bytes(data)
            packed = self.run_tool("pack", self.archive)
            self.assertEqual(packed.returncode, 1)
            self.assertIn("choreo.nut", packed.stderr)
            self.assertEqual(list(self.root.glob("bundle*")), [])

    def test_download_follows_plain_links_without_sending_bucket_credentials(self):
        packed = self.run_tool("pack", self.archive)
        self.assertEqual(packed.returncode, 0, packed.stderr)
        archive = self.archive.read_bytes()
        requests = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append((self.path, self.headers.get("Authorization")))
                if self.path == "/link":
                    self.send_response(302)
                    self.send_header("Location", "/bundle")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(archive)))
                    self.end_headers()
                    self.wfile.write(archive)

            def log_message(self, *args):
                pass

        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                with unittest.mock.patch.dict(os.environ, PORTAL2_FILES_URL=f"http://127.0.0.1:{server.server_port}/link",
                                              PORTAL2_SITE_S3_ENDPOINT="https://bucket.invalid",
                                              PORTAL2_SITE_BUCKET="private",
                                              PORTAL2_SITE_READ_KEY_ID="test-key",
                                              PORTAL2_SITE_READ_SECRET="test-secret"):
                    unpacked = self.run_tool("unpack")
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(unpacked.returncode, 0, unpacked.stderr)
        self.assertEqual(requests, [("/link", None), ("/bundle", None)])
        self.assertEqual((self.root / "out/bin/base.fgd").read_bytes(), SHIPPED["bin/base.fgd"])

    def test_a_type_that_is_not_listed_stops_the_pack(self):
        for name, data, reported in (
                ("portal2/scripts/tool.py", b"print()", "portal2/scripts/tool.py"),
                ("portal2/README", b"text", "portal2/README"),
                ("portal2/pak01_dir.vpk", vpk(b"dll"), "last.dll"),
                ("portal2/pak01_dir.vpk", vpk(b" "), "last"),
                ("portal2/maps/lab.bsp", level("scripts/tool.exe"), "scripts/tool.exe")):
            with self.subTest(reported):
                (self.install / name).write_bytes(data)
                self.manifest.write_bytes(manifest({**SHIPPED, name: data}))
                packed = self.run_tool("pack", self.archive)
                self.assertEqual(packed.returncode, 1)
                self.assertIn(reported, packed.stderr)
                self.assertNotIn("Traceback", packed.stderr)
                self.assertEqual(list(self.root.glob("bundle*")), [])
                (self.install / name).write_bytes(SHIPPED.get(name, b""))


if __name__ == "__main__":
    unittest.main()

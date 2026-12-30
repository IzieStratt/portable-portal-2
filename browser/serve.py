#!/usr/bin/env python3
"""Serve the browser build and a folder of game files: python3 browser/serve.py CONTENT [--port N]

Shared memory works only on pages with the two cross-origin headers, and the page reads game files in ranges.
The first start for a folder compresses every file in it.
"""
import argparse
import http.server
import os
import pathlib
import re
import urllib.parse

import listing

HERE = pathlib.Path(__file__).resolve().parent
BUILD = HERE.parent / "build_browser"
TYPES = {".js": "text/javascript", ".wasm": "application/wasm", ".html": "text/html", ".txt": "text/plain", ".png": "image/png"}


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def find(self):
        path = urllib.parse.unquote(urllib.parse.urlparse(self.path).path)
        if path in ("/", "/isolate.js"):
            return HERE / (path[1:] or "index.html")
        for prefix, folder in (("/web/", BUILD / "web"), ("/content/", self.server.content / "pieces")):
            if path.startswith(prefix):
                file = pathlib.Path(os.path.normpath(folder / path[len(prefix):].lstrip("/")))
                return file if file.is_relative_to(folder) and file.is_file() else None

    def answer(self, body):
        self.first, self.tag = 0, None
        file = self.find()
        if not file:
            return self.head(404, 0, "text/plain")
        size = file.stat().st_size
        self.tag = f'"{file.stat().st_mtime_ns:x}-{size:x}"'
        if self.headers.get("If-None-Match") == self.tag:
            return self.head(304, 0, "text/plain")
        start, end = 0, size - 1
        wanted = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
        if wanted and body:
            start, end = int(wanted[1]), min(int(wanted[2] or end), end)
        self.first = start
        self.head(206 if wanted and body else 200, end - start + 1, TYPES.get(file.suffix, "application/octet-stream"),
                  f"bytes {start}-{end}/{size}" if wanted and body else None)
        if body:
            with file.open("rb") as data:
                data.seek(start)
                left = end - start + 1
                while left:
                    part = data.read(min(left, 1 << 20))
                    self.wfile.write(part)
                    left -= len(part)

    def head(self, code, length, kind, part=None):
        print(self.command, code, length if self.command == "GET" else 0, self.first, self.path, flush=True)
        self.send_response(code)
        if code != 304:
            self.send_header("Content-Length", str(length))
        if self.tag:
            self.send_header("ETag", self.tag)
        self.send_header("Content-Type", kind)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if part:
            self.send_header("Content-Range", part)
        self.end_headers()

    def do_GET(self):
        self.answer(True)

    def do_HEAD(self):
        self.answer(False)

    def log_message(self, *_):
        pass


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("content", type=pathlib.Path)
parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
options = parser.parse_args()
server = http.server.ThreadingHTTPServer(("127.0.0.1", options.port), Handler)
server.content = options.content.resolve()
listing.write(server.content)
server.serve_forever()

"""Prepare a folder of game files for the browser: python3 browser/listing.py CONTENT

CONTENT/pieces is what the server gives out. It holds every file as pieces of 512 KB, each compressed on its own, so that
any host can send one with a range request and the page unpacks it. Only files that changed are prepared again.
"""
import collections
import concurrent.futures
import gzip
import hashlib
import pathlib
import shutil
import struct
import sys
import zlib

PIECE = 512 << 10
LOADING = {"picture": "console/portal2_product_1_widescreen", "logo": "vgui/portal2logo", "dots": "vgui/loadbar_dots"}


def changed(path):
    # a copy can keep the old modification time, but not the time its entry changed
    info = path.stat()
    return max(info.st_mtime, info.st_ctime)


def write_icon(folder):
    """Turn the game's own icon into icon.png for the page, at 128x128, where Apple's format has it as plain runs."""
    source, target = folder / "portal2/resource/game.icns", folder / "icon.png"
    if not source.exists() or target.exists():
        return
    data, parts, at = source.read_bytes(), {}, 8
    while at < len(data):
        kind, size = struct.unpack_from(">4sI", data, at)
        parts[kind], at = data[at + 8:at + size], at + size
    # red, then green, then blue. a high first byte repeats the next one
    runs, colors, at = parts[b"it32"], bytearray(), 4
    while at < len(runs):
        count, at = runs[at], at + 1
        if count < 128:
            colors += runs[at:at + count + 1]
            at += count + 1
        else:
            colors += runs[at:at + 1] * (count - 125)
            at += 1
    side = 128
    pixels = bytearray(side * side * 4)
    for channel in range(3):
        pixels[channel::4] = colors[channel * side * side:(channel + 1) * side * side]
    pixels[3::4] = parts[b"t8mk"]
    write_png(target, side, side, 4, pixels)


def read_packed(folder, name):
    """Return a file from the game's packs, or None."""
    index = folder / "pak01_dir.vpk"
    if not index.exists():
        return None
    data = index.read_bytes()
    version, tree = struct.unpack_from("<II", data, 4)
    at = first = 12 if version == 1 else 28
    path, _, rest = name.rpartition("/")
    wanted = rest.rpartition(".")

    def text():
        nonlocal at
        end = data.index(b"\0", at)
        found, at = data[at:end].decode("latin-1"), end + 1
        return found

    while kind := text():
        while inside := text():
            while title := text():
                _, early, archive, start, size, _ = struct.unpack_from("<IHHIIH", data, at)
                at += 18 + early
                if (inside, title, kind) == (path, wanted[0], wanted[2]):
                    head = data[at - early:at]
                    if archive == 0x7FFF:
                        return head + data[first + tree + start:first + tree + start + size]
                    with (folder / f"pak01_{archive:03}.vpk").open("rb") as pack:
                        pack.seek(start)
                        return head + pack.read(size)
    return None


def write_loading(folder):
    """Turn what the game draws while it starts and loads into loading/*.png, for the page to show until the game runs."""
    for name, source in LOADING.items():
        target = folder / f"loading/{name}.png"
        data = None if target.exists() else read_packed(folder / "portal2", f"materials/{source}.vtf")
        if not data:
            continue
        target.parent.mkdir(exist_ok=True)
        (width, height), kind = struct.unpack_from("<HH", data, 16), struct.unpack_from("<i", data, 52)[0]
        if kind == 12:
            # blue, green, red, alpha. the largest size comes last
            pixels = bytearray(data[-width * height * 4:])
            pixels[0::4], pixels[2::4] = pixels[2::4], pixels[0::4]
            write_png(target, width, height, 4, pixels)
            continue
        assert kind == 13, f"{source} is not DXT1"
        pixels, stride = bytearray(width * height * 3), width * 3
        blocks = struct.iter_unpack("<HHI", data[-width * height // 2:])
        for block, (one, two, picks) in enumerate(blocks):
            a, b = ([(c >> 11) * 255 // 31, (c >> 5 & 63) * 255 // 63, (c & 31) * 255 // 31] for c in (one, two))
            mixes = ((2, 1), (1, 2)) if one > two else ((1, 1), (0, 0))
            colors = [bytes(a), bytes(b), *(bytes((x * i + y * j) // (i + j or 1) for x, y in zip(a, b)) for i, j in mixes)]
            at = block // (width // 4) * 4 * stride + block % (width // 4) * 12
            for row in range(4):
                pixels[at:at + 12] = b"".join(colors[picks >> shift & 3] for shift in range(row * 8, row * 8 + 8, 2))
                at += stride
        write_png(target, width, height, 3, pixels)


def write_png(target, width, height, channels, pixels):
    # each row as its difference from the one above compresses best
    stride, above, rows = width * channels, bytes(width * channels), []
    for y in range(height):
        row = pixels[y * stride:(y + 1) * stride]
        rows.append(b"\2" + bytes((a - b) & 255 for a, b in zip(row, above)))
        above = row
    chunks = ((b"IHDR", struct.pack(">IIBBBBB", width, height, 8, {3: 2, 4: 6}[channels], 0, 0, 0)),
              (b"IDAT", zlib.compress(b"".join(rows), 9)), (b"IEND", b""))
    target.write_bytes(b"\x89PNG\r\n\x1a\n" + b"".join(
        struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body)) for kind, body in chunks))


def pack(source, target):
    """Compress a file and return its version, which changes with the content, its size and the size of each piece."""
    target.parent.mkdir(parents=True, exist_ok=True)
    version, size, sizes = hashlib.sha256(), 0, []
    unfinished = target.with_name(target.name + ".new")
    with source.open("rb") as data, unfinished.open("wb") as output:
        while piece := data.read(PIECE):
            packed = gzip.compress(piece, 9, mtime=0)
            # another gzip can pack the same file differently, and the sizes belong to these bytes
            version.update(packed)
            size += len(piece)
            sizes.append(output.write(packed))
    unfinished.replace(target)
    return f"{version.hexdigest()[:16]} {size} {','.join(map(str, sizes)) or '-'}"


def join_pieces(folder, lines):
    """Write pieces/ahead.pieces, which holds once each piece that ahead/MAP.txt lists name, and ahead/order.txt, its contents."""
    pieces, target, order = folder / "pieces", folder / "pieces/ahead.pieces", folder / "ahead/order.txt"
    sizes = {path: [int(size) for size in sizes.split(",") if size != "-"]
             for _, _, sizes, path in (line.split(" ", 3) for line in lines)}
    readers, ranks = collections.defaultdict(int), {}
    for bit, levels in enumerate(sorted(set(folder.glob("ahead/*.txt")) - {order})):
        for rank, line in enumerate(levels.read_text().splitlines()):
            start, path = line.split(" ", 1)
            piece = path, int(start) // PIECE
            if piece[1] < len(sizes.get(path, ())):
                readers[piece] |= 1 << bit
                ranks[piece] = min(ranks.get(piece, rank), rank)
    if not readers:
        target.unlink(missing_ok=True)
        order.unlink(missing_ok=True)
        return
    # pieces that the same levels read stay together, and next to those whose levels differ least, so that every level
    # finds its pieces in a few places
    groups = collections.defaultdict(list)
    for piece, levels in readers.items():
        groups[levels].append(piece)
    at, joined = max(groups, key=lambda levels: (levels.bit_count(), levels)), []
    while True:
        joined += sorted(groups.pop(at), key=lambda piece: (ranks[piece], piece))
        if not groups:
            break
        at = min(groups, key=lambda levels: ((levels ^ at).bit_count(), levels))
    names, versions = [f"{index} {path}" for path, index in joined], {path: line[:16] for line, path in zip(lines, sizes)}
    version = hashlib.sha256("\n".join(f"{versions[path]} {index}" for path, index in joined).encode()).hexdigest()[:16]
    text = "\n".join([version, *names]) + "\n"
    if target.exists() and order.exists() and order.read_text() == text:
        return
    with target.open("wb") as output:
        for path, index in joined:
            with (pieces / f"{path}.pieces").open("rb") as source:
                source.seek(sum(sizes[path][:index]))
                output.write(source.read(sizes[path][index]))
    order.write_text(text)


def write(folder):
    """Write pieces/files.txt with a line for each file: its version, size, sizes of the pieces and path."""
    write_icon(folder)
    write_loading(folder)
    pieces = folder / "pieces"
    output = pieces / "files.txt"
    known, written = {}, 0
    if output.exists():
        written = changed(output)
        known = {line.split(" ", 3)[3]: line for line in output.read_text().splitlines()}
    sources = {path.relative_to(folder).as_posix(): path for path in sorted(folder.rglob("*"))
               if path.is_file() and pieces not in path.parents and path.name != ".DS_Store"}
    targets = {name: pieces / f"{name}.pieces" for name in sources}

    def line(name):
        source, target = sources[name], targets[name]
        if name in known and int(known[name].split(" ", 2)[1]) == source.stat().st_size and target.exists() \
                and changed(source) < written:
            return known[name]
        return f"{pack(source, target)} {name}"

    order = "ahead/order.txt"
    names = [name for name in sources if name != order]
    with concurrent.futures.ThreadPoolExecutor() as pool:
        lines = list(pool.map(line, names))
    pieces.mkdir(exist_ok=True)
    join_pieces(folder, lines)
    targets.pop(order, None)
    if (folder / order).exists():
        sources[order], targets[order] = folder / order, pieces / f"{order}.pieces"
        lines.append(line(order))
    if (folder / "icon.png").exists():
        # the page shows this one itself
        shutil.copyfile(folder / "icon.png", pieces / "icon.png")
    if (folder / "loading").exists():
        shutil.copytree(folder / "loading", pieces / "loading", dirs_exist_ok=True)
    output.write_text("\n".join(lines) + "\n")
    for path in set(pieces.rglob("*.pieces")) - set(targets.values()) - {pieces / "ahead.pieces"}:
        path.unlink()


if __name__ == "__main__":
    write(pathlib.Path(sys.argv[1]).resolve())

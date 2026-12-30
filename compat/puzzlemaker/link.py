"""Link the 32-bit objects of Valve's compiled Puzzle Maker into one memory image, for translate.py to read."""
import collections
import struct

BASE = 0x10000000
DIR32, REL32 = 6, 20
Section = collections.namedtuple("Section", "name va size code")
Function = collections.namedtuple("Function", "name va size")
GROUPS = (".text", ".ext", ".rdata", ".CRT", ".data", ".bss")


class Object:
    def __init__(self, name, data):
        self.name = name
        _, count, _, table, symbols, _, _ = struct.unpack_from("<HHIIIHH", data)
        strings = table + 18 * symbols
        self.sections, self.symbols = [None], {}
        for i in range(count):
            raw = data[20 + 40 * i:][:40]
            _, _, size, at, relocations, _, reloc_count, _, flags = struct.unpack("<IIIIIIHHI", raw[8:])
            name = raw[:8].rstrip(b"\0").decode()
            self.sections.append({
                "name": name, "size": size, "data": data[at:at + size] if at else b"", "align": 1 << max((flags >> 20 & 15) - 1, 0),
                "relocations": [struct.unpack_from("<IIH", data, relocations + 10 * r) for r in range(reloc_count)],
                "comdat": 0, "leader": None, "parent": 0, "keep": not name.startswith((".debug", ".drectve"))})
        i = 0
        while i < symbols:
            raw = data[table + 18 * i:][:18]
            value, section, kind, storage, extra = struct.unpack("<IhHBB", raw[8:])
            if raw[:4] == b"\0\0\0\0":
                start = strings + struct.unpack_from("<I", raw, 4)[0]
                name = data[start:data.index(b"\0", start)].decode()
            else:
                name = raw[:8].rstrip(b"\0").decode()
            aux = data[table + 18 * (i + 1):][:18]
            symbol = {"name": name, "value": value, "section": section, "function": kind == 0x20, "external": storage == 2,
                      "fallback": struct.unpack_from("<I", aux)[0] if storage == 105 else None}
            self.symbols[i] = symbol
            if section > 0:
                target = self.sections[section]
                if storage == 3 and extra and value == 0 and name == target["name"]:
                    target["parent"], target["comdat"] = struct.unpack_from("<HB", aux, 12)
                elif target["comdat"] and not target["leader"]:
                    target["leader"] = symbol
            i += 1 + extra


def read_library(path):
    data = path.read_bytes()
    at, names, objects = 8, b"", []
    while at < len(data):
        name, size = data[at:at + 16].rstrip(), int(data[at + 48:at + 58])
        member = data[at + 60:at + 60 + size]
        at += 60 + size + (size & 1)
        if name == b"//":
            names = member
        elif name != b"/":
            objects.append(Object(names[int(name[1:]):].split(b"\0")[0].decode(), member))
    return sorted(objects, key=lambda o: o.name.lower())


class Image:
    def __init__(self, path):
        objects = read_library(path)
        self.choose_comdats(objects)
        self.symbols, commons, missing = {}, {}, []
        for o in objects:
            for s in o.symbols.values():
                if s["external"] and s["section"] > 0 and o.sections[s["section"]]["keep"]:
                    self.symbols.setdefault(s["name"], (o.sections[s["section"]], s["value"]))
                elif s["external"] and s["section"] == 0 and s["value"]:
                    commons[s["name"]] = max(commons.get(s["name"], 0), s["value"])
        for o in objects:
            for s in o.symbols.values():
                if s["external"] and s["section"] == 0 and s["name"] not in self.symbols and s["name"] not in commons:
                    missing.append(s["name"])
        self.missing = sorted(set(missing))
        self.lay_out(objects, commons)
        self.relocate(objects)
        starts = collections.defaultdict(dict)
        for o in objects:
            for s in o.symbols.values():
                if s["function"] and s["section"] > 0 and o.sections[s["section"]]["keep"]:
                    section = o.sections[s["section"]]
                    starts[id(section)].setdefault(s["value"], (s["name"], section))
        self.functions = []
        for found in starts.values():
            ends = sorted(found)[1:] + [next(iter(found.values()))[1]["size"]]
            for start, end in zip(sorted(found), ends):
                name, section = found[start]
                self.functions.append(Function(name, section["va"] + start, end - start))
        self.functions.sort(key=lambda f: f.va)

    @staticmethod
    def choose_comdats(objects):
        chosen = {}
        for o in objects:
            for section in o.sections[1:]:
                leader = section["leader"]
                if not section["keep"] or section["comdat"] in (0, 5) or not leader or not leader["external"]:
                    continue
                other = chosen.get(leader["name"])
                # 6 asks for the largest copy
                if other and (section["comdat"] != 6 or section["size"] <= other["size"]):
                    section["keep"] = False
                    continue
                if other:
                    other["keep"] = False
                chosen[leader["name"]] = section
        for o in objects:
            for section in o.sections[1:]:
                if section["comdat"] == 5:
                    section["keep"] = section["keep"] and o.sections[section["parent"]]["keep"]

    def lay_out(self, objects, commons):
        """Give everything an address. What the library imports gets one too: code in .ext, and data in .data."""
        groups = collections.defaultdict(list)
        for o in objects:
            for section in o.sections[1:]:
                if section["keep"]:
                    groups[section["name"].split("$")[0]].append(section)
        if set(groups) - set(GROUPS):
            raise SystemExit(f"unknown sections {set(groups) - set(GROUPS)}")
        blank = lambda name, size: {"name": name, "size": size, "data": b"", "align": 16, "relocations": []}
        self.imports, self.data_imports = {}, {}
        for name in self.missing:
            # the public name of a global variable ends in 3 and its type
            is_data = "@@3" in name or name in ("??_7type_info@@6B@", "__fltused") or name.startswith("__imp__g_")
            place = blank("import", 64 if is_data else 16)
            groups[".data" if is_data else ".ext"].append(place)
            self.symbols[name] = (place, 0)
            (self.data_imports if is_data else self.imports)[name] = place
        # these hold the address of a function
        self.pointers = {name: blank("pointer", 4) for name in self.imports if name.startswith("__imp_")}
        for name, place in self.pointers.items():
            groups[".data"].append(place)
            self.symbols[name] = (place, 0)
        for name, size in commons.items():
            self.symbols[name] = (blank("common", size), 0)
            groups[".bss"].append(self.symbols[name][0])
        va, self.sections = BASE + 0x1000, []
        for name in GROUPS:
            start = va
            for section in sorted(groups[name], key=lambda s: s["name"]) if name != ".ext" else groups[name]:
                va = (va + section["align"] - 1) & -section["align"]
                section["va"] = va
                va += section["size"]
            self.sections.append(Section(name, start, va - start, name in (".text", ".ext")))
            va = (va + 0xFFF) & ~0xFFF
        self.memory = bytearray(va - BASE)

    def relocate(self, objects):
        for name, place in self.pointers.items():
            struct.pack_into("<I", self.memory, place["va"] - BASE, self.imports[name]["va"])
        for o in objects:
            for section in o.sections[1:]:
                if not section["keep"]:
                    continue
                start = section["va"] - BASE
                self.memory[start:start + len(section["data"])] = section["data"]
                for offset, symbol, kind in section["relocations"]:
                    target, at = self.address(o, symbol), section["va"] + offset
                    if kind == REL32:
                        target -= at + 4
                    elif kind != DIR32:
                        raise SystemExit(f"{o.name} has an unknown relocation {kind}")
                    value = struct.unpack_from("<I", self.memory, at - BASE)[0] + target
                    struct.pack_into("<I", self.memory, at - BASE, value & 0xFFFFFFFF)

    def address(self, o, index):
        symbol = o.symbols[index]
        if symbol["name"] in self.symbols and (symbol["external"] or symbol["fallback"] is not None):
            section, value = self.symbols[symbol["name"]]
        elif symbol["fallback"] is not None:
            return self.address(o, symbol["fallback"])
        else:
            section, value = o.sections[symbol["section"]], symbol["value"]
            if not section["keep"]:
                raise SystemExit(f"{o.name} uses {symbol['name']} from a copy that was dropped")
        return section["va"] + value

    def find(self, name):
        section, value = self.symbols[name]
        return section["va"] + value

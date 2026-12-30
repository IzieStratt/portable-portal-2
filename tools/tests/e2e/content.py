"""Build a small game folder for tests that need no Portal 2 files.

It holds one hall built from plain brushes, one cube model and the few text files the engine
refuses to start without. Nothing in it comes from Valve.
"""
import math
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

REPO = pathlib.Path(__file__).resolve().parents[3]
HERE = pathlib.Path(__file__).resolve().parent
# the game plays co-op in maps that start with mp_coop
MAPS = ("e2e_hall", "e2e_chamber", "e2e_level", "mp_coop_e2e")
CUBE = 20.0
WALL = "e2e/wall"
DARK = "e2e/dark"
ARGS = ("+cl_drawhud", "0")
# joining another game resets cl_drawhud, and this panel divides by zero at its default size
HUD_LAYOUT = '''"HudLayout"
{
	"TauntEarned" { "fieldName" "TauntEarned" "wide" "250" "tall" "50" }
}
'''

GAMEINFO = '''"GameInfo"
{
	game "PORTAL 2"
	title "PORTAL 2"
	GameData "portal2.fgd"
	FileSystem
	{
		SteamAppId 620
		ToolsAppId 211
		SearchPaths
		{
			Game |gameinfo_path|.
		}
	}
}
'''

SURFACES = '''"default"
{
	"density" "2000"
	"elasticity" "0.25"
	"friction" "0.8"
	"dampening" "0.0"
	"maxspeedfactor" "1.0"
	"jumpfactor" "1.0"
	"gamematerial" "C"
}
"solidmetal" { "base" "default" "density" "2700" "gamematerial" "M" }
"weightedcube" { "base" "solidmetal" "elasticity" "0.1" }
"player" { "base" "default" "density" "1000" }
"player_control_clip" { "base" "default" "gamematerial" "I" }
"projected_wall" { "base" "default" "gamematerial" "G" }
'''

SCHEME = '''"Scheme"
{
	Colors { }
	BaseSettings
	{
		"Dialog.TileWidth" "64"
		"Dialog.TileHeight" "64"
		"HybridButton.Font" "Default"
		"HybridButton.CursorHeight" "20"
		"HybridButton.TextColor" "160 160 160 255"
		"HybridButton.FocusColor" "255 255 255 255"
		"HybridButton.CursorColor" "0 0 255 255"
		"ListButton.Style" "3"
	}
	Fonts
	{
		"Default" { "1" { "name" "DejaVu Sans" "tall" "14" "weight" "400" "range" "0x0000 0x017F" } }
		"DefaultSmall" { "1" { "name" "DejaVu Sans" "tall" "12" "weight" "400" "range" "0x0000 0x017F" } }
		"ChatFont" { "isproportional" "only" "1" { "name" "DejaVu Sans" "tall" "12" "weight" "400" "range" "0x0000 0x017F" } }
	}
	Borders { }
	CustomFontFiles { }
}
'''

# one rule that matches every sound, with ducking off
SOUND_MIXERS = '''"MixGroups"
{
	"All" "" "" "" "-1" "-1" "50" "0" "0" "100" "100"
}
"SoundMixers"
{
	"Default_Mix"
	{
		"All" "1.0"
	}
}
'''


MENU_TOP, MENU_STEP = 100, 30


def menu(frame, **rows):
    """A menu layout with one row under the other, on a grid 480 high."""
    names = list(rows)
    text = (f'"{frame}" {{ "ControlName" "Frame" "fieldName" "{frame}" '
            '"visible" "1" "enabled" "1" "wide" "640" "tall" "480" }\n')
    for number, (name, keys) in enumerate(rows.items()):
        text += (f'"{name}" {{ "ControlName" "BaseModHybridButton" "fieldName" "{name}" '
                 f'"labelText" "{name}" "visible" "1" "enabled" "1" "xpos" "100" '
                 f'"ypos" "{MENU_TOP + MENU_STEP * number}" "wide" "300" "tall" "20" '
                 f'"navUp" "{names[number - 1]}" "navDown" "{names[(number + 1) % len(names)]}" '
                 f'{keys} }}\n')
    return f'"layout" {{ {text} }}\n'


def choices(commands):
    """A row that steps through choices. A row needs a command, even one that does nothing."""
    listed = " ".join(f'"{name}" "{command}"' for name, command in commands.items())
    return f'"command" "none" "Style" "ListButton" "list" {{ {listed} }}'


def named(*names):
    return choices({name: name for name in names})


MENUS = {
    "mainmenu_new": menu("MainMenu", BtnPlay='"command" "SoloPlay"', BtnVideo='"command" "Video"'),
    "video": menu(
        "Video",
        DrpDisplayMode=named("#GameUI_Fullscreen", "#GameUI_Windowed"),
        DrpAspectRatio=named("#GameUI_AspectNormal", "#GameUI_AspectWide16x9",
                             "#GameUI_AspectWide16x10"),
        # the menu numbers resolutions with one character, counting up from "0"
        DrpResolution=choices({f"mode{n}": f"_res{chr(ord('0') + n)}" for n in range(40)}),
        BtnApply='"command" "none" "IgnoreButtonA" "1"'),
    "singleplayer": menu("SinglePlayer", BtnNewGame='"command" "OpenNewGameDialog"'),
    "newgamedialog": '"layout" { "NewGameDialog" { "ControlName" "Frame" "fieldName" "NewGameDialog" '
                     '"visible" "1" "enabled" "1" "wide" "640" "tall" "480" } '
                     '"ChapterList" { "ControlName" "GenericPanelList" "fieldName" "ChapterList" '
                     '"visible" "1" "enabled" "1" "xpos" "100" "ypos" "100" "wide" "300" "tall" "300" } }\n',
    "newgame_chapteritem": '"layout" { "newgame_chapteritem" { "ControlName" "EditablePanel" '
                           '"fieldName" "newgame_chapteritem" "visible" "1" "enabled" "1" "wide" "300" "tall" "20" } '
                           '"LblChapterName" { "ControlName" "Label" "fieldName" "LblChapterName" '
                           '"visible" "1" "enabled" "1" "wide" "300" "tall" "20" } }\n',
}
# the first maps of chapters 1 to 3
CHAPTERS = ("sp_a1_intro1", "sp_a2_laser_intro", "sp_a2_sphere_peek")

# materials the engine asks for every frame, and would search the disk for each time
FRAME_MATERIALS = (
    *(f"vgui/hud/800corner{n}" for n in range(1, 5)),
    *(f"dev/{name}" for name in (
        "blurfilterx_nohdr", "blurfiltery_nohdr", "blurfiltery_nohdr_clear", "blurgaussian_3x3",
        "depth_of_field", "engine_post", "engine_post_splitscreen", "fade_blur",
        "motion_blur", "no_pixel_write")),
)

# draws only the pixels in a range of brightness, which automatic exposure counts
LUMCOMPARE = """"screenspace_general"
{
	"$pixshader" "luminance_compare_ps20"
	"$basetexture" "_rt_FullFrameFB"
	"$disable_color_writes" "1"
}
"""

# 32-bit Windows links Valve's Puzzle Maker, which crashes without these
PUZZLE_ITEMS = """"ItemData"
{
	"Item" { "Type" "ITEM_ENTRY_DOOR" }
	"Item" { "Type" "ITEM_EXIT_DOOR" }
	"Item" { "Type" "ITEM_OBSERVATION_ROOM" }
	"Renderables"
	{
		"Item" { "Type" "ErrorState" }
		"Item" { "Type" "ConnectionHeartSolid" }
	}
}
"""

# 256 room effects that all pass sound through unchanged
DSP_PRESETS = "".join(f"{{ {n} SIMPLE 0.0 1.0 0.0 0.0 0.0 0.0 {{ NULL }} }}\n" for n in range(256))

COUNTER = """thoughts <- 0
function Think()
{
	thoughts++
	return 0.5
}
"""

# particle effects the portal gun starts without checking that they exist
PARTICLES = ("portal_success", "portal_badsurface", "portal_close", "portal_edge", "portal_edge_reverse",
             "portal_projectile_stream")

HLTV_EVENTS = [f"hltv_{name}" for name in
               ("status", "cameraman", "fixed", "chase", "message", "title")]

# event names the engine and game listen for or send, declared without fields
GAME_EVENTS = (
    "achievement_earned",
    "difficulty_changed",
    "finale_start",
    "game_init",
    "game_newmap",
    "player_activate",
    "player_changename",
    "player_connect",
    "player_death",
    "player_disconnect",
    "player_fullyjoined",
    "player_team",
    "replay_status",
    "round_end",
    "round_start",
    "server_addban",
    "server_cvar",
    "server_message",
    "server_pre_shutdown",
    "server_removeban",
    "server_shutdown",
    "server_spawn",
    "spec_target_updated",
    "teamplay_broadcast_audio",
)

# box models the game code precaches by name: the entity in e2e_hall that has the shape, and any
# attachment point. every other missing model falls back to models/error.mdl
MODELS = {
    "models/error.mdl": ("fall_box", None),
    "models/props/metal_box.mdl": ("fall_box", None),
    "models/props/portal_button.mdl": ("plate", None),
    "models/props/laser_emitter.mdl": ("fall_box", "laser_attachment"),
    "models/props/laser_catcher.mdl": ("fall_box", "laser_target"),
}
SHAPES = {"fall_box": (CUBE, CUBE, CUBE), "plate": (30.0, 30.0, 3.0)}


def box_model(name, checksum, half, attachment):
    """A studiohdr_t (public/studio.h, version 49) with one bone, one sequence and no meshes."""
    low, high = [-h for h in half], half
    header_size = 408
    bone = header_size
    hitboxset = bone + 216
    hitbox = hitboxset + 12
    anim = hitbox + 68
    seq = anim + 100
    seq_data = seq + 212
    tail = seq_data + 8
    bone_table = tail
    skin = bone_table + 4
    attach = skin + 4
    strings_at = attach + 92
    strings = bytearray()

    def text(owner, value):
        at = strings_at + len(strings)
        strings.extend(value.encode() + b"\0")
        return at - owner

    out = bytearray(strings_at)

    def put(at, fmt, *values):
        struct.pack_into("<" + fmt, out, at, *values)

    put(0, "4sii64s", b"IDST", 49, checksum, name.encode()[:63])
    put(80, "18f", 0, 0, 0, 0, 0, 0, *low, *high, *low, *high)
    put(152, "i", 0x10)
    put(156, "ii", 1, bone)
    put(172, "ii", 1, hitboxset)
    put(180, "ii", 1, anim)
    put(188, "ii", 1, seq)
    put(220, "iii", 0, 0, skin)
    if attachment:
        put(240, "ii", 1, attach)
        put(attach, "iIi", text(attach, attachment), 0, 0)
        # just outside the front face, not turned
        put(attach + 12, "12f", 1, 0, 0, high[0] + 1, 0, 1, 0, 0, 0, 0, 1, 0)
    put(308, "i", text(0, "weightedcube"))
    put(328, "fi", 40.0, 1)
    put(364, "i", bone_table)

    put(bone, "ii6i", text(bone, "root"), -1, *([-1] * 6))
    put(bone + 32, "3f4f3f3f3f", 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 1, 1, 1, 1, 1, 1)
    put(bone + 96, "12f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0)
    put(bone + 144, "4f", 0, 0, 0, 1)
    put(bone + 160, "i", 0x0007FF00)
    put(bone + 176, "i", text(bone, "weightedcube"))
    put(bone + 180, "i", 1)

    put(hitboxset, "iii", text(hitboxset, "default"), 1, 12)
    put(hitbox, "ii6f", 0, 0, *low, *high)
    put(anim, "iifii", -anim, text(anim, "@idle"), 30.0, 0x20, 1)
    put(seq, "iiii", -seq, text(seq, "idle"), text(seq, ""), 1)
    put(seq + 16, "ii", -1, 0)
    put(seq + 32, "6f", *low, *high)
    put(seq + 56, "ii", 1, seq_data - seq)
    put(seq + 68, "ii", 1, 1)
    put(seq + 76, "ii", -1, -1)
    put(seq + 104, "ff", 0.2, 0.2)
    put(seq + 156, "i", seq_data + 4 - seq)
    put(seq_data, "h", 0)
    put(seq_data + 4, "f", 1.0)
    out += strings
    out += b"\0" * (-len(out) % 4)
    struct.pack_into("<i", out, 76, len(out))
    return bytes(out)


def entity_solid(bsp, targetname):
    """The collision solid VBSP made for a brush entity."""
    data = pathlib.Path(bsp).read_bytes()
    lump = lambda n: struct.unpack_from("<ii", data, 8 + n * 16)
    start, length = lump(0)
    entity = next(block for block in data[start:start + length].decode().split("}")
                  if f'"targetname" "{targetname}"' in block)
    wanted = int(entity.split('"model" "*')[1].split('"')[0])
    at = lump(29)[0]
    while True:
        model, size, key_size, _ = struct.unpack_from("<iiii", data, at)
        if model == wanted:
            return data[at + 16:at + 16 + size]
        if model < 0:
            raise RuntimeError(f"no solid for {targetname} in {bsp}")
        at += 16 + size + key_size


def box_physics(bsp, checksum, targetname):
    """A .phy file with the shape of a brush entity."""
    keys = (b'solid {\n"index" "0"\n"name" "root"\n"mass" "40"\n"surfaceprop" "weightedcube"\n'
            b'"damping" "0"\n"rotdamping" "0"\n"inertia" "1"\n"volume" "64000"\n}\n\0')
    solid = bytearray(entity_solid(bsp, targetname))
    # a map solid holds its brush number where a model solid holds a bone number
    struct.pack_into("<i", solid, 84, 0)
    return struct.pack("<iiii", 16, 0, 1, checksum) + solid + keys


def texture(size=16, gray=160):
    """A plain VTF 7.2 image in BGRA8888 with no mipmaps."""
    header = struct.pack("<4sIIIHHIHH4x3f4xfIBIBBH", b"VTF\0", 7, 2, 80, size, size, 0x200 | 0x100,
                         1, 0, 0.5, 0.5, 0.5, 1.0, 12, 1, 0xFFFFFFFF, 0, 0, 1)
    return header.ljust(80, b"\0") + bytes((gray, gray, gray, 255)) * (size * size)


def particles(names):
    """A particle file (dmxloader/dmxloader.cpp, binary version 1) whose effects have no parts."""
    text = lambda value: value.encode() + b"\0"
    root = text("DmElement") + text("root") + bytes(16)
    systems = b"".join(text("DmeParticleSystemDefinition") + text(name) + struct.pack("<IIII", number, 0, 0, 0)
                       for number, name in enumerate(names, 1))
    count = len(names)
    element_array = 15
    return (text("<!-- dmx encoding binary 1 format pcf 1 -->\n") + struct.pack("<i", count + 1)
            + root + systems + struct.pack("<i", 1) + text("particleSystemDefinitions")
            + struct.pack(f"<Bi{count}i", element_array, count, *range(1, count + 1))
            + struct.pack("<i", 0) * count)


def scenes(name, actor, seconds):
    """A scenes.image (public/scenefilecache/sceneimagefile.h) with one scene.

    The actor plays the test tone from second 0.5 to 1.5, and output OnTrigger1 fires at second 1.
    """
    strings = ["", actor, "voice", "line", "E2E.Tone", "1"]

    def event(kind, start, end, parameter, tail=b""):
        return struct.pack("<bhffhhhBBfBBBBbB", kind, strings.index("line"), start, end,
                           strings.index(parameter), 0, 0, 0, 8, 0, 0, 0, 0, 0, 0, 0) + tail

    speak, trigger, stop = 5, 9, 14
    events = (event(speak, 0.5, 1.5, "E2E.Tone", struct.pack("<bhb", 2, 0, 0)),)
    scene = (struct.pack("<4sbIB", b"bvcd", 4, 0, 2) + event(trigger, 1, -1, "1")
             + event(stop, seconds, -1, "")
             + struct.pack("<BhBhB", 1, strings.index(actor), 1, strings.index("voice"), len(events))
             + b"".join(events) + struct.pack("<bbBB", 1, 1, 0, 0))
    table = 20
    texts = table + 4 * len(strings)
    offsets, pool = [], b""
    for string in strings:
        offsets.append(texts + len(pool))
        pool += string.encode() + b"\0"
    pool += b"\0" * (-len(pool) % 4)
    entry = texts + len(pool)
    summary = entry + 16
    data = summary + 16
    return (struct.pack("<4siiii", b"VSIF", 3, 1, len(strings), entry)
            + struct.pack(f"<{len(offsets)}I", *offsets) + pool
            + struct.pack("<Iiii", zlib.crc32(name.replace("/", "\\").encode()), data, len(scene), summary)
            + struct.pack("<IIii", int(seconds * 1000), 1500, 1, strings.index("E2E.Tone")) + scene)


def tone(hertz=440, seconds=1.0, rate=44100):
    samples = b"".join(struct.pack("<h", round(12000 * math.sin(2 * math.pi * hertz * i / rate)))
                       for i in range(int(rate * seconds)))
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, rate, rate * 2, 2, 16)
    body = b"WAVE" + fmt + struct.pack("<4sI", b"data", len(samples)) + samples
    return struct.pack("<4sI", b"RIFF", len(body)) + body


def mp3(path, hertz):
    """One second of a tone as bare MP3 frames, whatever the name says."""
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=f={hertz}:r=44100:d=1", "-af", "volume=3",
                    "-c:a", "libmp3lame", "-b:a", "128k", "-id3v2_version", "0", "-write_xing", "0",
                    "-f", "mp3", str(path)], check=True)


def movie(path, seconds=6):
    """A clip with a 440 Hz tone as long as its picture. FFmpeg goes by content, not by the name."""
    # the player reads one packet of sound per picture, as in a Bink movie, so the first has it all
    path.parent.mkdir(parents=True)
    subprocess.run(["ffmpeg", "-v", "error",
                    "-f", "lavfi", "-i", f"testsrc=s=320x240:r=30:d={seconds}",
                    "-f", "lavfi", "-i", f"sine=f=440:r=44100:d={seconds}", "-c:v", "mpeg4",
                    "-af", f"asetnsamples={44100 * seconds}",
                    "-c:a", "pcm_s16le", "-f", "matroska", str(path)], check=True)


class Vmf:
    def __init__(self):
        self.next_id = 1
        self.world = []
        self.entities = []

    def _id(self):
        self.next_id += 1
        return self.next_id

    def brush(self, low, high, material=WALL):
        x0, y0, z0 = low
        x1, y1, z1 = high
        faces = (
            ((x0, y1, z1), (x1, y1, z1), (x1, y0, z1), "[1 0 0 0] 0.25", "[0 -1 0 0] 0.25"),
            ((x0, y0, z0), (x1, y0, z0), (x1, y1, z0), "[1 0 0 0] 0.25", "[0 -1 0 0] 0.25"),
            ((x0, y1, z1), (x0, y0, z1), (x0, y0, z0), "[0 1 0 0] 0.25", "[0 0 -1 0] 0.25"),
            ((x1, y1, z0), (x1, y0, z0), (x1, y0, z1), "[0 1 0 0] 0.25", "[0 0 -1 0] 0.25"),
            ((x1, y1, z1), (x0, y1, z1), (x0, y1, z0), "[1 0 0 0] 0.25", "[0 0 -1 0] 0.25"),
            ((x1, y0, z0), (x0, y0, z0), (x0, y0, z1), "[1 0 0 0] 0.25", "[0 0 -1 0] 0.25"),
        )
        sides = "".join(
            'side {{ "id" "{}" "plane" "{}" "material" "{}" "uaxis" "{}" "vaxis" "{}" '
            '"rotation" "0" "lightmapscale" "16" "smoothing_groups" "0" }}\n'.format(
                self._id(), " ".join("({:g} {:g} {:g})".format(*p) for p in points), material, u, v)
            for *points, u, v in faces)
        return f'solid {{ "id" "{self._id()}"\n{sides}}}\n'

    def solid(self, low, high, material=WALL):
        self.world.append(self.brush(low, high, material))

    def entity(self, classname, brushes=(), outputs=(), **keys):
        body = "".join(f'"{key}" "{value}"\n' for key, value in keys.items())
        wires = "".join(f'"{name}" "{target}"\n' for name, target in outputs)
        self.entities.append(
            f'entity {{ "id" "{self._id()}" "classname" "{classname}"\n{body}'
            f'connections {{ {wires} }}\n{"".join(brushes)}}}\n')

    def text(self):
        return ('versioninfo { "mapversion" "1" "formatversion" "100" }\n'
                f'world {{ "id" "1" "mapversion" "1" "classname" "worldspawn" "skyname" "e2e_sky" '
                f'"paintinmap" "1" "maxblobcount" "250"\n{"".join(self.world)}}}\n'
                f'{"".join(self.entities)}')


def centered(origin, half):
    half = half if isinstance(half, tuple) else (half,) * 3
    return tuple(o - h for o, h in zip(origin, half)), tuple(o + h for o, h in zip(origin, half))


def room(low, high):
    """A sealed, lit room with the player at its west end."""
    vmf, wall = Vmf(), 32
    for axis in range(3):
        for side in range(2):
            a = [v - wall for v in low]
            b = [v + wall for v in high]
            if side:
                a[axis] = high[axis]
            else:
                b[axis] = low[axis]
            vmf.solid(a, b)
    vmf.entity("light", origin="0 0 {}".format(high[2] - 160), _light="255 255 255 800")
    vmf.entity("info_player_start", origin=f"{low[0] + 128} 0 1", angles="0 0 0")
    return vmf


def note(name):
    """An output that lets a check see that it fired, through the script variable called name."""
    return f"!self,RunScriptCode,::{name}<-Time(),0,-1"


def hall():
    """Physics boxes, a lift, a train, a button and a door."""
    vmf = room((-1024, -512, 0), (3072, 1024, 768))
    vmf.solid((3040, 300, 0), (3072, 700, 400), DARK)

    def box(name, origin):
        vmf.entity("func_physbox", [vmf.brush(*centered(origin, CUBE))], targetname=name,
                   origin="{:g} {:g} {:g}".format(*origin), spawnflags=0, massscale=0, material=0)

    box("fall_box", (0, 0, 400))

    vmf.entity("func_brush", [vmf.brush(*centered((2900, 0, 3), SHAPES["plate"]))],
               targetname="plate", origin="2900 0 3")
    vmf.entity("func_brush", [vmf.brush((180, -60, 100), (300, 60, 116))], targetname="shelf",
               origin="240 0 108", Solidity=0, vrad_brush_cast_shadows=0)
    box("shelf_box", (240, 0, 137))

    lift_low, lift_high = centered((520, 0, 8), (64, 64, 8))
    vmf.entity("func_movelinear", [vmf.brush(lift_low, lift_high)], targetname="lift",
               origin="520 0 8", movedir="-90 0 0", movedistance=160, speed=80, startposition=0,
               spawnflags=0, blockdamage=0)
    box("lift_box", (520, 0, 38))

    corners = [(900, -200), (1300, -200), (1300, 200), (900, 200)]
    for index, (x, y) in enumerate(corners):
        vmf.entity("path_track", targetname=f"rail_{index}", target=f"rail_{(index + 1) % 4}",
                   origin=f"{x} {y} 64")
    vmf.entity("func_tracktrain", [vmf.brush(*centered((900, -200, 64), 16))], targetname="train",
               target="rail_0", origin="900 -200 64", startspeed=200, speed=200, wheels=50,
               bank=0, orientationtype=1, velocitytype=0, height=0, spawnflags=2 | 8 | 512)
    vmf.entity("npc_personality_core", targetname="rail_core", origin="900 -200 130",
               parentname="train", spawnflags=0)

    vmf.entity("info_landmark_entry", origin="-600 -300 64")
    vmf.entity("func_door", [vmf.brush((-700, 300, 0), (-684, 428, 128))], targetname="door",
               origin="-692 364 64", movedir="-90 0 0", speed=100, wait=-1, lip=0, spawnflags=0)
    vmf.entity("func_button", [vmf.brush((-816, 80, 32), (-800, 112, 64))], targetname="button",
               origin="-808 96 48", movedir="0 0 0", speed=20, wait=1, lip=0,
               spawnflags=1 | 1024, outputs=[("OnPressed", "door,Open,,0,-1")])
    vmf.entity("trigger_multiple", [vmf.brush((180, -60, 0), (300, 60, 24), "tools/toolstrigger")],
               targetname="under_shelf", origin="240 0 12", spawnflags=8, wait=1,
               outputs=[("OnStartTouch", note("under_shelf"))])
    vmf.entity("env_message", targetname="title", origin="0 0 64", message="E2E_TITLE")
    return vmf.text()


def chamber():
    """The puzzle parts of Portal 2, each with its own weighted cube."""
    vmf = room((-1024, -1024, 0), (1024, 1024, 512))

    def cube(name, origin):
        vmf.entity("prop_weighted_cube", targetname=name, origin=origin, CubeType=0, spawnflags=0,
                   PaintPower=4)

    vmf.entity("npc_personality_core", targetname="core", origin="-800 100 40", spawnflags=0)
    cube("carry_cube", "-832 300 20")

    vmf.entity("prop_floor_button", targetname="floor_button", origin="0 500 0",
               outputs=[("OnPressed", note("floor_pressed")),
                        ("OnUnPressed", note("floor_released"))])
    cube("button_cube", "0 640 20")

    vmf.entity("prop_wall_projector", targetname="bridge", origin="400 -1023 200",
               angles="0 90 0", StartEnabled=1)
    cube("bridge_cube", "400 -400 20")

    vmf.entity("prop_tractor_beam", targetname="funnel", origin="700 -1023 160",
               angles="0 90 0", StartEnabled=1, linearForce=250)
    cube("funnel_cube", "860 -400 20")

    vmf.entity("trigger_catapult",
               [vmf.brush((-364, 580, 0), (-276, 668, 16), "tools/toolstrigger")],
               targetname="catapult", origin="-320 624 8", spawnflags=1 | 8, playerSpeed=450,
               physicsSpeed=450, launchTarget="landing", useThresholdCheck=0, useExactVelocity=0,
               entryAngleTolerance=0, applyAngularImpulse=0,
               outputs=[("OnCatapulted", note("flung"))])
    vmf.entity("info_target", targetname="landing", origin="-320 -400 0")
    cube("flung_cube", "-500 624 20")

    vmf.entity("env_portal_laser", targetname="laser", origin="-600 -1020 32", angles="0 90 0",
               StartState=0, LethalDamage=0, AutoAimEnabled=1)
    vmf.entity("prop_laser_catcher", targetname="catcher", origin="-600 -500 32", angles="0 -90 0",
               outputs=[("OnPowered", note("laser_on")), ("OnUnpowered", note("laser_off"))])
    cube("laser_cube", "-500 -760 20")

    # blue gel, which bounces whatever lands on it
    vmf.entity("info_paint_sprayer", targetname="sprayer", origin="-750 800 200", angles="90 0 0",
               PaintType=0, start_active=0, Silent=1, maxblobcount=250, blobs_per_second=40,
               min_speed=400, max_speed=400, blob_spread_radius=10, blob_spread_angle=10)

    for group, second, name, origin, angles in (
            (1, 0, "floor_portal", "0 -500 0", "-90 0 0"),
            (1, 1, "wall_portal", "1024 500 400", "0 180 0"),
            (2, 0, "walk_portal_in", "1024 0 56", "0 180 0"),
            (2, 1, "walk_portal_out", "0 1024 56", "0 -90 0")):
        vmf.entity("prop_portal", targetname=name, origin=origin, angles=angles, Activated=1,
                   PortalTwo=second, LinkageGroupID=group, HalfWidth=32, HalfHeight=56)
        # portals placed by a map only learn where they are from this input
        vmf.entity("logic_auto", spawnflags=1, origin="0 0 400",
                   outputs=[("OnMapSpawn", f"{name},NewLocation,{origin} {angles},0,-1")])
    cube("portal_cube", "120 -500 20")
    return vmf.text()


def level():
    """What a level of the campaign is made of: a gun, a turret, a fizzler, a script and a scene."""
    vmf = room((-1024, -1024, 0), (1024, 1024, 512))

    vmf.entity("npc_portal_turret_floor", targetname="turret", origin="-300 -800 24",
               angles="0 0 0", spawnflags=64, DamageForce=0, TurretRange=1024,
               outputs=[("OnDeploy", note("turret_saw")), ("OnTipped", note("turret_tipped"))])

    vmf.entity("trigger_portal_cleanser",
               [vmf.brush((-600, 600, 0), (-584, 1000, 200), "tools/toolstrigger")],
               targetname="fizzler", origin="-592 800 100", spawnflags=1 | 8, Visible=0,
               outputs=[("OnDissolve", note("dissolved")), ("OnFizzle", note("fizzled"))])
    vmf.entity("prop_weighted_cube", targetname="fizzle_cube", origin="-700 700 20", CubeType=0,
               spawnflags=0)

    vmf.entity("logic_script", targetname="counter", origin="0 0 300", vscripts="e2e_counter",
               thinkfunction="Think")

    # orange gel, which speeds up whoever walks on it
    for index in range(4):
        vmf.entity("info_paint_sprayer", targetname="sprayer",
                   origin=f"{-300 + 150 * index} 300 200", angles="90 0 0", PaintType=2,
                   start_active=0, Silent=1, maxblobcount=250, blobs_per_second=40, min_speed=400,
                   max_speed=400, blob_spread_radius=60, blob_spread_angle=10)

    vmf.entity("npc_personality_core", targetname="speaker", origin="0 900 40", spawnflags=0)
    vmf.entity("logic_choreographed_scene", targetname="scene", origin="0 0 300",
               SceneFile="scenes/e2e.vcd", busyactor=0, onplayerdeath=0,
               outputs=[("OnStart", note("scene_start")), ("OnTrigger1", note("scene_middle")),
                        ("OnCompletion", note("scene_end"))])

    vmf.entity("info_landmark_exit", origin="0 0 64")
    vmf.entity("point_changelevel", targetname="exit", origin="0 0 64")
    return vmf.text()


def coop():
    """A room with a start for each robot. Both wait there until the map has named a co-op level."""
    vmf = room((-512, -512, 0), (512, 512, 512))
    for team, y in ((2, -200), (3, 200)):
        vmf.entity("info_coop_spawn", origin=f"-300 {y} 1", angles="0 0 0", StartingTeam=team,
                   Enabled=1)
    vmf.entity("logic_script", origin="0 0 300", vscripts="e2e_coop")
    return vmf.text()


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        data = data.encode()
    path.write_bytes(data)


def build(build_dir, out):
    """Write the game folder to out. build_dir holds a finished build with map_tools."""
    build_dir, out = pathlib.Path(build_dir), pathlib.Path(out)
    game = out / "portal2"
    shutil.rmtree(out, ignore_errors=True)
    _write(game / "gameinfo.txt", GAMEINFO)
    _write(game / "steam.inf", "PatchVersion=2.0.0.1\nProductName=portal2\nappID=620\n")
    _write(game / "scripts/surfaceproperties_manifest.txt",
           '"surfaceproperties_manifest" { "file" "scripts/surfaceproperties.txt" }\n')
    _write(game / "scripts/surfaceproperties.txt", SURFACES)
    _write(game / "scripts/game_sounds_manifest.txt",
           '"game_sounds_manifest" { "precache_file" "scripts/game_sounds_e2e.txt" }\n')
    _write(game / "scripts/game_sounds_e2e.txt",
           '"E2E.Tone" { "channel" "CHAN_STATIC" "volume" "1.0" "pitch" "100" '
           '"soundlevel" "SNDLVL_NONE" "wave" "e2e/tone.wav" }\n')
    _write(game / "scripts/titles.txt", "$holdtime 1\nE2E_TITLE\n{\ntext\n}\n")
    _write(game / "scripts/soundmixers.txt", SOUND_MIXERS)
    _write(game / "scripts/dsp_presets.txt", DSP_PRESETS)
    _write(game / "scripts/hudlayout.res", HUD_LAYOUT)
    _write(game / "scripts/weapon_portalgun.txt",
           'WeaponData { "printname" "gun" "viewmodel" "models/error.mdl" '
           '"playermodel" "models/error.mdl" "bucket" "0" "bucket_position" "0" '
           '"clip_size" "-1" "primary_ammo" "None" "secondary_ammo" "None" }\n')
    _write(game / "scripts/vscripts/e2e_counter.nut", COUNTER)
    _write(game / "scripts/vscripts/e2e_coop.nut", 'AddBranchLevelName(1, "mp_coop_e2e")\n')
    _write(game / "sound/e2e/tone.wav", tone())
    mp3(game / "sound/e2e/song.mp3", 550)
    mp3(game / "sound/e2e/speech.wav", 660)
    _write(game / "scenes/scenes.image", scenes("scenes/e2e.vcd", "speaker", 2))
    movie(game / "media/e2e.bik")
    _write(game / "scripts/soundscapes_manifest.txt", '"soundscapes_manifest" { }\n')
    _write(game / "particles/particles_manifest.txt",
           '"particles_manifest" { "file" "!particles/e2e.pcf" }\n')
    _write(game / "particles/e2e.pcf", particles(PARTICLES))
    for scheme in ("SourceScheme", "ClientScheme", "ChatScheme", "basemodui_scheme"):
        _write(game / f"resource/{scheme}.res", SCHEME)
    for name, layout in MENUS.items():
        _write(game / f"resource/ui/basemodui/{name}.res", layout)
    # New Game copies the names of locked chapters without checking that they exist
    names = "".join(f'"SP_PRESENCE_TEXT_CH{n}" "Chapter {n}\\nName {n}"\n' for n in range(1, 11))
    (game / "resource/basemodui_english.txt").write_text(
        f'"lang" {{ "Language" "English" "Tokens" {{\n{names}}} }}\n', encoding="utf-16")
    for name, events in (("hltvevents", HLTV_EVENTS), ("gameevents", GAME_EVENTS)):
        _write(game / f"resource/{name}.res",
               f'"{name}"\n{{\n' + "".join(f'\t"{event}" {{ }}\n' for event in events) + "}\n")
    _write(game / "scripts/vscripts/transitions/lightboard_startup_sequences.txt",
           '"lightboard_startup_sequences" { "Startups" { "e2e" { } } }\n')
    _write(game / "scripts/challenge_mode_end_node_positions.txt", '"node_positions" { }\n')
    _write(out / "portal2_dlc2/scripts/editoritems.txt", PUZZLE_ITEMS)
    _write(game / "cfg/valve.rc", "stuffcmds\n")
    # the axes of the retail file
    _write(game / "cfg/joy_configuration.cfg",
           'joy_name "Xbox360 controller"\njoy_advanced 1\njoy_advaxisx 3\njoy_advaxisy 1\n'
           'joy_advaxisr 2\njoy_advaxisu 4\njoyadvancedupdate\n')
    _write(game / "materials/e2e/wall.vmt", '"LightmappedGeneric" { "$surfaceprop" "default" }\n')
    _write(game / f"materials/{DARK}.vmt",
           '"LightmappedGeneric" { "$surfaceprop" "default" "$color" "[0.003 0.003 0.003]" }\n')
    _write(game / "materials/tools/toolstrigger.vmt",
           '"LightmappedGeneric" { "%compiletrigger" "1" "%compilenodraw" "1" }\n')
    for name in FRAME_MATERIALS:
        _write(game / f"materials/{name}.vmt",
               '"UnlitGeneric" { "$no_draw" "1" "$c0_x" "0" "$c0_y" "0" "$bloomamount" "0" }\n')
    _write(game / "materials/dev/lumcompare.vmt", LUMCOMPARE)
    for number in (1, 2):
        for wide in ("", "_widescreen"):
            _write(game / f"materials/console/portal2_product_{number}{wide}.vtf", texture())
    for name in ("console/startup_loading", "vgui/portal2logo"):
        _write(game / f"materials/{name}.vtf", texture())
    temporary = tempfile.mkdtemp(prefix="portal2-maptools-")
    # the tools look for their libraries in ../bin
    tools = pathlib.Path(temporary) / "bin"
    tools.mkdir()
    for item in (build_dir / "tools/bin").iterdir():
        shutil.copy2(item, tools)
    suffix = "dylib" if sys.platform == "darwin" else "so"
    for name in ("libtier0", "libvstdlib", "libtogl", "filesystem_stdio", "materialsystem",
                 "shaderapiempty", "vphysics"):
        shutil.copy2(build_dir / f"game/bin/{name}.{suffix}", tools)
    env = dict(os.environ, LD_LIBRARY_PATH=str(tools))
    for name, text in zip(MAPS, (hall(), chamber(), level(), coop())):
        vmf = game / f"maps/{name}.vmf"
        _write(vmf, text)
        for tool in (["vbsp", "-lightifmissing"], ["vvis", "-fast"],
                     ["vrad", "-fast", "-both", "-bounce", "0"]):
            command = [str(tools / tool[0]), *tool[1:], "-game", str(game), str(vmf.with_suffix(""))]
            done = subprocess.run(command, env=env, cwd=tools, text=True, errors="replace", timeout=300,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            if done.returncode:
                raise RuntimeError(f"{tool[0]} failed on {name}:\n{done.stdout[-3000:]}")
            # the tools allow at most 16
            threads = f"\n{min(os.cpu_count(), 16)} threads"
            if threads not in done.stdout:
                raise RuntimeError(f"{tool[0]} did not start{threads}:\n{done.stdout[-3000:]}")
    shutil.rmtree(temporary)
    bsp = game / f"maps/{MAPS[0]}.bsp"
    for name in CHAPTERS:
        shutil.copy2(bsp, bsp.with_name(f"{name}.bsp"))
    for number, (name, (shape, attachment)) in enumerate(MODELS.items(), 1):
        _write(game / name,
               box_model(name[len("models/"):], number, SHAPES[shape], attachment))
        _write((game / name).with_suffix(".phy"), box_physics(bsp, number, shape))

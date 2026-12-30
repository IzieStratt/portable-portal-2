"""Compile pinned versions of the outside libraries that the game ships. The build scripts run this.

A library is compiled again only when its version or the commands below change. Every target plays movies
with the same small FFmpeg. Linux also gets SDL here, and the Mac gets SDL and its font libraries. Linux takes
its font libraries from Debian, and Windows gets SDL from its setup scripts.
"""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
# version, address and SHA-256
SOURCES = {
    "ffmpeg": ("7.1.6", "https://ffmpeg.org/releases/ffmpeg-7.1.6.tar.gz",
               "1a7aae86579728e9516fd3736771f513d25643fd205beb0feda7672bd06be7d8"),
    "freetype": ("2.15.0", "https://downloads.sourceforge.net/project/freetype/freetype2/2.15.0/freetype-2.15.0.tar.xz",
                 "93cd47eb719c325107f2d3cf087d06299e944c3b48a40b55537302304dea1dd5"),
    # newer versions need Meson
    "fontconfig": ("2.17.1", "https://gitlab.freedesktop.org/api/v4/projects/890/packages/generic/fontconfig/2.17.1/"
                             "fontconfig-2.17.1.tar.xz",
                   "9f5cae93f4fffc1fbc05ae99cdfc708cd60dfd6612ffc0512827025c026fa541"),
    # the version that the Windows setup scripts download
    "sdl2": ("2.32.10", "https://github.com/libsdl-org/SDL/releases/download/release-2.32.10/SDL2-2.32.10.tar.gz",
             "5f5993c530f084535c65a6879e9b26ad441169b3e25d789d83287040a9ca5165"),
    # tools that a Mac lacks, used here and then deleted
    "cmake": ("4.5.2", "https://github.com/Kitware/CMake/releases/download/v4.5.2/cmake-4.5.2-macos-universal.tar.gz",
              "55d0cc30ab949dfa074a84cce5b90b45554ed035e032cd6470bc8dae09e86778"),
    "gperf": ("3.3", "https://ftp.gnu.org/gnu/gperf/gperf-3.3.tar.gz",
              "fd87e0aba7e43ae054837afd6cd4db03a3f2693deb3619085e6ed9d8d9604ad8"),
    # the disassembler that translates the puzzle maker, see compat/puzzlemaker/translate.py
    "capstone": ("5.0.6", "https://files.pythonhosted.org/packages/d5/b0/"
                          "1f126035a4cbc6f488b97e4bd57a46a28b6ba29ca8b938cbda840601a18a/capstone-5.0.6.tar.gz",
                 "b11a87d67751b006b9b44428d59c99512e6d6c89cf7dff8cdd92d9065628b5a0"),
}
MAC_LIBRARIES = ("ffmpeg", "freetype", "fontconfig", "sdl2")
LINUX_LIBRARIES = ("ffmpeg", "sdl2")
FFMPEG_LIBRARIES = ("avcodec", "avformat", "avutil", "swresample")
# the end-to-end tests make their movie with matroska, mpeg4 and pcm, because FFmpeg cannot write Bink
FFMPEG_OPTIONS = """
    --enable-shared --disable-static --disable-everything --enable-demuxer=bink,matroska
    --enable-parser=mpeg4video --enable-protocol=file
    --enable-decoder=bink,binkaudio_dct,binkaudio_rdft,mpeg4,pcm_s16le
    --disable-autodetect --disable-network --disable-x86asm --disable-programs --disable-doc
    --disable-avdevice --disable-avfilter --disable-postproc --disable-swscale
""".split()
EMSCRIPTEN = ROOT / "build_browser/toolchain/install/emscripten"
FFMPEG_TARGETS = {
    "mac": ["--cc=clang", "--arch=arm64"],
    "linux-x86_64": ["--arch=x86_64", "--cc=clang --target=x86_64-linux-gnu"],
    "linux-arm64": ["--arch=aarch64", "--cc=clang --target=aarch64-linux-gnu"],
    "linux-armhf": ["--arch=arm", "--cpu=armv7-a", "--cc=clang --target=arm-linux-gnueabihf",
                    "--extra-cflags=-mfpu=neon"],
    "win32": ["--arch=x86", "--cross-prefix=i686-w64-mingw32-"],
    "win64": ["--arch=x86_64", "--cross-prefix=x86_64-w64-mingw32-"],
    "browser": ["--arch=wasm32", "--enable-cross-compile", "--target-os=none", "--disable-asm", "--disable-stripping",
                "--disable-shared", "--enable-static", *(f"--{tool}={EMSCRIPTEN}/em{tool}" for tool in ("ar", "nm", "ranlib")),
                f"--cc={EMSCRIPTEN}/emcc", "--extra-cflags=-pthread -fwasm-exceptions -sSUPPORT_LONGJMP=wasm -msimd128"],
}

LINUX_TRIPLETS = {"linux-x86_64": "x86_64-linux-gnu", "linux-arm64": "aarch64-linux-gnu",
                  "linux-armhf": "arm-linux-gnueabihf"}
# configure leaves out a feature whose headers are missing. DYNAMIC means that sdl loads the library if it is there
SDL2_FEATURES = """
    VIDEO_DRIVER_X11_DYNAMIC VIDEO_DRIVER_X11_DYNAMIC_XCURSOR VIDEO_DRIVER_X11_DYNAMIC_XINPUT2
    VIDEO_DRIVER_X11_DYNAMIC_XFIXES VIDEO_DRIVER_X11_DYNAMIC_XRANDR VIDEO_DRIVER_X11_DYNAMIC_XSS
    VIDEO_DRIVER_WAYLAND_DYNAMIC VIDEO_DRIVER_WAYLAND_DYNAMIC_LIBDECOR VIDEO_OPENGL_GLX VIDEO_OPENGL_EGL
    AUDIO_DRIVER_PULSEAUDIO_DYNAMIC AUDIO_DRIVER_PIPEWIRE_DYNAMIC AUDIO_DRIVER_ALSA_DYNAMIC
    JOYSTICK_LINUX JOYSTICK_HIDAPI HAPTIC_LINUX HAVE_LIBUDEV_H HAVE_DBUS_DBUS_H
""".split()


def commands(name, target, prefix):
    """What to run in the unpacked source."""
    if name == "ffmpeg":
        options = [*FFMPEG_OPTIONS, *FFMPEG_TARGETS[target]]
        if target.startswith("linux"):
            options += ["--enable-cross-compile", "--target-os=linux", "--host-cc=clang", "--enable-rpath",
                        *(f"--{tool}=llvm-{tool}" for tool in ("ar", "nm", "ranlib", "strip"))]
        elif target.startswith("win"):
            options += ["--enable-cross-compile", "--target-os=mingw32", "--host-cc=clang",
                        "--extra-ldflags=-static-libgcc"]
        # the Mac's app has its own way to hide the folder, see build_macos.py
        # a mac's sed takes -i only with an ending for the old file
        hide = [] if target == "mac" else [["sed", "-i.bak", f"s|{prefix}|.|g", "config.h"]]
        return [["./configure", f"--prefix={prefix}", *options], *hide, ["make", "install"]]
    if name == "sdl2" and target == "mac":
        return [["./configure", f"--prefix={prefix}", "--disable-static", "--disable-video-x11",
                 "--disable-hidapi-libusb"], ["make", "install"]]
    if name == "sdl2":
        triplet = LINUX_TRIPLETS[target]
        return [["./configure", f"--prefix={prefix}", f"--host={triplet}", "--disable-static", "--disable-rpath",
                 "--disable-libsamplerate", "--disable-sndio", "--disable-jack", "--disable-ibus",
                 "--disable-video-kmsdrm", "LDFLAGS=-Wl,-s", f"CPPFLAGS=-ffile-prefix-map={prefix}=.",
                 f"PKG_CONFIG_LIBDIR=/usr/lib/{triplet}/pkgconfig:/usr/share/pkgconfig"],
                *(["grep", f"define .*{feature} ", "include/SDL_config.h"] for feature in SDL2_FEATURES),
                ["make", "install"]]
    if name == "fontconfig":
        return [["./configure", f"--prefix={prefix}", "--disable-static", "--disable-docs", "--disable-nls",
                 "--disable-cache-build", f"FREETYPE_CFLAGS=-I{prefix}/include/freetype2",
                 f"FREETYPE_LIBS=-L{prefix}/lib -lfreetype", "EXPAT_CFLAGS= ", "EXPAT_LIBS=-lexpat"],
                ["make", "install"],
                # the settings that the packaged app uses
                ["ln", "-sf", f"{ROOT}/tools/fonts.conf", f"{prefix}/etc/fonts/fonts.conf"]]
    # hvf needs a newer macos
    options = [f"-DFT_DISABLE_{library}=ON" for library in ("PNG", "HARFBUZZ", "BROTLI", "BZIP2", "HVF")]
    return [["cmake", "-S", ".", "-B", "build", "-DCMAKE_BUILD_TYPE=Release", f"-DCMAKE_INSTALL_PREFIX={prefix}",
             "-DCMAKE_INSTALL_LIBDIR=lib", f"-DCMAKE_INSTALL_NAME_DIR={prefix}/lib",
             # cmake otherwise searches Homebrew and MacPorts by itself
             "-DCMAKE_IGNORE_PREFIX_PATH=/opt/homebrew;/usr/local;/opt/local", "-DBUILD_SHARED_LIBS=ON", *options],
            ["cmake", "--build", "build"], ["cmake", "--install", "build"]]


def unpack(name, folder):
    """Download a source, check it, and return the folder it unpacks to."""
    version, url, expected = SOURCES[name]
    archive = folder / f"{name}.archive"
    subprocess.run(["curl", "-fsSL", "--retry", "3", "-o", archive, url], check=True)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != expected:
        raise SystemExit(f"{url} is not the expected file")
    source = folder / name
    source.mkdir()
    subprocess.run(["tar", "-xf", archive, "-C", source, "--strip-components=1"], check=True)
    return source


def run(command, source, env, log):
    with open(log, "ab") as output:
        if subprocess.run(command, cwd=source, env=env, stdout=output, stderr=output).returncode:
            print("\n".join(log.read_text(errors="replace").splitlines()[-40:]))
            raise SystemExit(f"{' '.join(command[:2])} failed. {log} has all of its output.")


def finish_windows(target, prefix, folder):
    """Put FFmpeg where the project files look, with import libraries that Microsoft's linker reads."""
    shutil.rmtree(folder / "include/ffmpeg", ignore_errors=True)
    for name in ("include", "lib", "bin"):
        (folder / name).mkdir(parents=True, exist_ok=True)
    shutil.copytree(prefix / "include", folder / "include/ffmpeg")
    if target == "win32":
        # visual c++ 2010 lacks this header, and ffmpeg's only need the types
        (folder / "include/ffmpeg/inttypes.h").write_text("#include <stdint.h>\n")
    # an earlier version's files, and their copies beside the game
    for old in (*folder.glob("bin/*.dll"), *folder.glob("lib/*.lib"), *folder.parent.glob("game/bin/*.dll")):
        if old.name.startswith(("av", "sw")):
            old.unlink()
    for library in FFMPEG_LIBRARIES:
        dll, = prefix.glob(f"bin/{library}-*.dll")
        definition, = prefix.glob(f"lib/{library}-*.def")
        shutil.copy2(dll, folder / "bin")
        subprocess.run(["llvm-dlltool", "-m", "i386" if target == "win32" else "i386:x86-64", "-D", dll.name,
                        "-d", definition, "-l", folder / f"lib/{library}.lib"], check=True)


def build(target, folder, jobs):
    """Compile what changed since the last time into folder."""
    folder = pathlib.Path(folder).resolve()
    windows = target.startswith("win")
    todo = {}
    for name in MAC_LIBRARIES if target == "mac" else ("ffmpeg",) if windows or target == "browser" else LINUX_LIBRARIES:
        recipe = json.dumps([SOURCES[name], commands(name, target, "PREFIX"), os.environ.get("MACOSX_DEPLOYMENT_TARGET")])
        built = folder / f"{name}.built"
        if not built.exists() or built.read_text() != recipe:
            todo[name] = recipe
    if not todo:
        return
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as work:
        work = pathlib.Path(work)
        prefix = work / "install" if windows else folder
        # only the system's own tools, so that nothing else on this machine ends up in a library
        env = {"PATH": f"{work}/tools/bin:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(work), "LC_ALL": "C",
               "MAKEFLAGS": f"-j{jobs}", "CMAKE_BUILD_PARALLEL_LEVEL": str(jobs),
               # the system's python is too old for emscripten
               "EMSDK_PYTHON": sys.executable,
               **{name: os.environ[name] for name in ("DEVELOPER_DIR", "MACOSX_DEPLOYMENT_TARGET") if name in os.environ}}
        for name, recipe in todo.items():
            print(f"Compiling {name} {SOURCES[name][0]} for {target}", flush=True)
            log = folder / f"{name}.log"
            log.unlink(missing_ok=True)
            (folder / f"{name}.built").unlink(missing_ok=True)
            if name == "fontconfig":
                tool = unpack("gperf", work)
                run(["./configure", f"--prefix={work}/tools"], tool, env, log)
                run(["make", "install"], tool, env, log)
            elif name not in LINUX_LIBRARIES and not (work / "cmake").exists():
                env["PATH"] = f"{unpack('cmake', work)}/CMake.app/Contents/bin:{env['PATH']}"
            source = unpack(name, work)
            for command in commands(name, target, prefix):
                run(command, source, env, log)
            if windows:
                finish_windows(target, prefix, folder)
            (folder / f"{name}.built").write_text(recipe)

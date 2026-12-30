"""Start, drive and stop one Linux or Windows game for the end-to-end tests."""
import os
import pathlib
import platform
import re
import secrets
import shutil
import socket
import struct
import subprocess
import time

SAMPLE_RATE = 44100


def expect(condition, message):
    if not condition:
        raise AssertionError(message)


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


# no input but the console
# Valve's Windows code ignores -nojoy, and one game's test controller reaches every game
NO_INPUT = ("-nomouse", "-nomousegrab", "-nojoy", "+joystick", "0")
# how most tests start the game
WINDOW = ("-windowed", "-w", "800", "-h", "600", *NO_INPUT)


def program(build_dir):
    """The game's own program in a build folder."""
    windows = pathlib.Path(build_dir) / "game/portal2.exe"
    return windows if windows.exists() else windows.with_name("portal2_linux")


def emulator(program):
    """The command that runs a program built for another system, or nothing for this one."""
    if program.suffix == ".exe":
        data = program.read_bytes()[:4096]
        machine, = struct.unpack_from("<H", data, struct.unpack_from("<I", data, 60)[0] + 4)
        # Debian's wine command starts a 64-bit program as a second process, which the tests cannot watch
        wine64 = "/usr/lib/wine/wine64"
        return [wine64 if machine == 0x8664 and os.path.exists(wine64) else "wine"]
    machine = struct.unpack("<H", program.read_bytes()[18:20])[0]
    name = {40: "arm", 183: "aarch64"}.get(machine)
    return [f"qemu-{name}"] if name and name not in platform.machine() else []


class Game:
    """One game in a folder of its own, under Xvfb, driven through its network console."""

    options = ("-game", "portal2", "-novid")

    def __init__(self, build_dir, content_dir, run_dir):
        self.build_dir = build_dir
        self.portal2 = pathlib.Path(run_dir) / "portal2"
        shutil.copytree(content_dir, run_dir, symlinks=True)
        self.setup(run_dir)
        self.program = program(build_dir)
        self.wine = self.run / "wine" if self.program.suffix == ".exe" else None
        build = self.program.parent
        shutil.copytree(build / "bin", self.run / "bin", dirs_exist_ok=True)
        if (build.parent / "tools/bin").is_dir():
            shutil.copytree(build.parent / "tools/bin", self.run / "bin", dirs_exist_ok=True)
        shutil.copytree(build / "portal2/bin", self.portal2 / "bin")
        shutil.copy2(self.program, self.run)
        (self.run / "platform").mkdir(exist_ok=True)
        (self.run / "platform/shaders").symlink_to((build / "platform/shaders").resolve())
        (self.run / "steam_appid.txt").write_text("620\n")
        if self.wine:
            self.make_prefix(build.parent / "wine")
        self.command = [*emulator(self.program), f"./{self.program.name}"]
        self.cwd = self.run

    def setup(self, run_dir):
        self.run = pathlib.Path(run_dir)
        self.sound = self.run / "sound.raw"
        self.port = free_port()
        # an address of its own, so games side by side do not fight over the server's port
        self.address = "127.{}.{}.{}".format(*(secrets.randbelow(254) + 1 for _ in range(3)))
        self.password = secrets.token_hex(8)
        (self.run / "home").mkdir()

    def before(self):
        """What a test does just before the game starts."""

    def make_prefix(self, built):
        """A Wine folder of its own, because one Wine server draws on one display."""
        system = built.resolve() / "drive_c/windows"
        shutil.copytree(built, self.wine, symlinks=True,
                        ignore=lambda folder, _: ["windows"] if folder == str(built / "drive_c") else ())
        (self.wine / "drive_c/windows").symlink_to(system)
        self.sound.touch()
        (self.run / "home/asound.conf").write_text(
            'pcm.!default { type plug slave { pcm recorded format S16_LE rate 44100 channels 2 } }\n'
            f'pcm.recorded {{ type file slave.pcm null file "{self.sound}" format raw }}\n')

    def start(self, *extra, window=WINDOW, screen=(1280, 1024)):
        self.link = None
        wide, tall = screen
        read, write = os.pipe()
        self.server = subprocess.Popen(
            ["Xvfb", "-displayfd", str(write), "-nolisten", "tcp", "-screen", "0",
             f"{wide}x{tall}x24"], pass_fds=[write], stderr=subprocess.DEVNULL)
        os.close(write)
        with os.fdopen(read) as number:
            display = ":" + number.readline().strip()
        expect(display != ":", "Xvfb did not start")
        # SDL waits for the udev service to report controllers, and containers have none
        self.env = dict(os.environ, HOME=str(self.run / "home"), DISPLAY=display,
                        LIBGL_ALWAYS_SOFTWARE="1", SDL_JOYSTICK_DISABLE_UDEV="1",
                        # compiled shaders outlive the game, which starts 8 seconds sooner with them
                        MESA_SHADER_CACHE_DIR=os.path.expanduser("~/.cache"),
                        # puts large blocks far from small ones, where pointers cut to 32 bits fail
                        GLIBC_TUNABLES="glibc.malloc.mmap_threshold=524288",
                        SDL_AUDIODRIVER="disk", SDL_DISKAUDIOFILE=str(self.sound))
        if self.wine:
            # Wine plays through ALSA, and SDL's disk output is too slow in it
            del self.env["SDL_AUDIODRIVER"]
            self.env.update(WINEPREFIX=str(self.wine), WINEDEBUG="fixme-all",
                            # without its debugger, a game that crashes exits
                            WINEDLLOVERRIDES="mscoree,mshtml,winedbg.exe=",
                            # hangover's default translator, box64, hangs on some code
                            HODLL="libwow64fex.dll",
                            ALSA_CONFIG_PATH=f"/usr/share/alsa/alsa.conf:{self.run}/home/asound.conf")
        elif emulator(self.program):
            # frames take seconds and the game mixes once in each, so its sound device plays at 1/20 speed
            self.env["SDL_DISKAUDIODELAY"] = "920"
        self.desktop = subprocess.Popen(["openbox"], env=self.env, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL)
        self.before()
        command = [*self.command, *self.options, *window, "-condebug",
                   "-ip", self.address, "-netconport", str(self.port),
                   "-netconpassword", self.password,
                   "+sv_lan", "1", "+sv_cheats", "1", "+developer", "1", *extra]
        if self.wine:
            # Wine plays in real time, and slow frames beside other games would leave gaps in the sound
            command += ["+snd_mixahead", "0.3",
                        # otherwise Valve's code hides where a crash was and exits with code 100
                        "-nominidumps"]
        with open(self.run / "stdout.log", "wb") as log:
            self.process = subprocess.Popen(command, cwd=self.cwd, env=self.env, stdout=log,
                                            stderr=subprocess.STDOUT)

    def stop(self):
        if self.wine:
            subprocess.run(["wineserver", "-k"], env=self.env)
        for process in (self.process, self.desktop, self.server):
            process.kill()
            process.wait()

    def died(self):
        """What the game printed last if it is gone, or an empty string."""
        try:
            self.process.wait(0.5)
        except subprocess.TimeoutExpired:
            return ""
        tail = (self.run / "stdout.log").read_text(errors="replace")[-1000:]
        return f"the game exited with code {self.process.returncode}:\n{tail}"

    def console(self, *commands, timeout=20):
        try:
            return self.send(commands, timeout)
        except OSError as error:
            raise AssertionError(self.died() or f"no console: {error}") from error

    def send(self, commands, timeout):
        # one connection for the whole run: the engine can crash when connections come and go while
        # another thread prints
        if not self.link:
            self.link = socket.create_connection((self.address, self.port), timeout=5)
            self.link.sendall(f"PASS {self.password}\n".encode())
            self.link.settimeout(0.5)
        end = "END_" + secrets.token_hex(6)
        self.link.sendall("\n".join((*commands, f"echo {end}", "")).encode())
        reply = b""
        deadline = time.monotonic() + timeout
        while end.encode() not in reply:
            expect(time.monotonic() < deadline, f"no reply to {commands} in {timeout} s")
            try:
                chunk = self.link.recv(65536)
            except socket.timeout:
                continue
            if not chunk:
                raise ConnectionError(f"closed during {commands}")
            reply += chunk
        return reply.decode(errors="replace")

    def value(self, expression, timeout=20):
        token = "V_" + secrets.token_hex(6)
        reply = self.console(f'script printl("{token}=" + ({expression}))', timeout=timeout)
        found = re.search(token + r"=(.*)", reply)
        expect(found, f"{expression} printed nothing: {reply[-400:]}")
        return found.group(1).strip()

    def fired(self, note):
        """Whether an output wrapped in content.note() has fired in this map."""
        return self.value(f'"{note}" in getroottable()') == "true"

    def state(self, name):
        """Server time and position of a named entity, read in the same tick."""
        entity = 'Entities.FindByClassname(null, "player")' if name == "player" else \
            f'Entities.FindByName(null, "{name}")'
        numbers = re.findall(r"-?\d+\.?\d*(?:e-?\d+)?",
                             self.value(f'Time() + " " + {entity}.GetOrigin()'))
        expect(len(numbers) == 4, f"cannot read the position of {name}: {numbers}")
        return float(numbers[0]), tuple(float(n) for n in numbers[1:])

    def recorded(self):
        """How many bytes of sound the game has played."""
        return self.sound.stat().st_size // 4 * 4

    def recording(self, start, seconds):
        """The sound played since start, once it holds this many seconds by the device's own clock."""
        deadline = time.monotonic() + 120
        while self.recorded() < start + seconds * 4 * SAMPLE_RATE:
            expect(time.monotonic() < deadline, "the sound device stopped")
            time.sleep(0.05)
        return self.sound.read_bytes()[start:]

    def desktop_tool(self, *arguments):
        return subprocess.run(["xdotool", *map(str, arguments)], env=self.env, check=True,
                              capture_output=True, text=True, timeout=20).stdout

    def window(self):
        # wine hides the window for about 0.2 seconds when it leaves fullscreen
        return self.desktop_tool("search", "--sync", "--onlyvisible", "--pid", self.process.pid).split()[-1]

    def window_size(self):
        """Width and height of the game's window as the desktop sees it."""
        size = self.desktop_tool("getwindowgeometry", "--shell", self.window())
        return tuple(int(re.search(rf"{side}=(\d+)", size)[1]) for side in ("WIDTH", "HEIGHT"))

    def place(self, name, position, angles=(0, 0, 0)):
        entity = f'Entities.FindByName(null, "{name}")'
        self.console("script {}.SetAngles({}, {}, {})".format(entity, *angles),
                     "script {}.SetOrigin(Vector({}, {}, {}))".format(entity, *position),
                     f"ent_fire {name} Wake")

    def wait(self, seconds):
        """Wait in game time, which runs slower than the clock under software rendering."""
        now = float(self.value("Time()", timeout=60))
        end = now + seconds
        moved = time.monotonic()
        while now < end:
            expect(time.monotonic() < moved + 60, "game time stopped")
            time.sleep(0.05)
            before, now = now, float(self.value("Time()", timeout=60))
            if now != before:
                moved = time.monotonic()

    def wait_for_log(self, text, timeout, start=0):
        """Wait for a regular expression in the log after start, and return the match."""
        log = self.portal2 / "console.log"
        deadline = time.monotonic() + timeout
        while True:
            found = re.search(text, log.read_bytes()[start:].decode(errors="replace"))
            if found:
                return found
            if self.process.poll() is not None:
                raise AssertionError(self.died())
            expect(time.monotonic() < deadline, f"no {text!r} in the log after {timeout} s")
            time.sleep(0.02)

    def log_size(self):
        return (self.portal2 / "console.log").stat().st_size

    def wait_for_player(self, timeout=60):
        deadline = time.monotonic() + timeout
        while True:
            try:
                if self.value('Entities.FindByClassname(null, "player") != null') == "true":
                    return
            except AssertionError:
                if self.process.poll() is not None:
                    raise
            expect(time.monotonic() < deadline, f"no player after {timeout} s")
            time.sleep(0.25)

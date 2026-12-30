#!/usr/bin/env python3
"""Check an isolated two-player co-op session through its network consoles.

Start a host with +maxplayers 2 +map mp_coop_start and connect a second process,
or start a split-screen host with +ss_map mp_coop_start. Use +developer 1 on the
host so VScript output reaches the console. This test does not launch games or
change maps unless --launch is given. With --client-port (or --launch) it also
checks that console input in the second process reaches the host as user
commands by making that player jump. For same-machine UDP testing, both
processes need +net_usesocketsforloopback 1 and distinct client/server ports,
and the second process must use a distinct relative -game (for example
./portal2) so the singleton lock does not collide.

--launch starts both processes hidden from
an APFS clone of the app, on console ports 29012/29013 and free UDP ports (so
it cannot collide with another run on the same machine), and always tears down
the processes it started: console quit, then SIGTERM/SIGKILL to its own process
group, then a check that both console ports are free. Leftovers from an earlier
run of this test (a process running from its own clone) are killed before it
starts.
"""
import argparse
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
CLONE = os.path.join(REPO, ".amp", "in", "coop-console", "Portal 2.app")
HOST_HOME = os.path.join(REPO, ".amp", "in", "coop-console", "host-home")
CLIENT_HOME = os.path.join(REPO, ".amp", "in", "coop-console", "client-home")
LOCK_ROOT = os.path.join(REPO, ".amp", "in", "coop-console", "lock")
LAUNCH_HOST_PORT, LAUNCH_CLIENT_PORT = 29012, 29013


def query(port, password, commands):
    marker = "COOP_END_" + secrets.token_hex(8)
    with socket.create_connection(("127.0.0.1", port), timeout=3) as connection:
        connection.settimeout(.2)
        connection.sendall((f"PASS {password}\n{commands}\necho {marker}\n").encode())
        output = b""
        deadline = time.monotonic() + 5
        # Remote status is answered asynchronously by the server, after the local echo.
        terminator = b"#end" if commands == "status" else marker.encode()
        while terminator not in output:
            if time.monotonic() >= deadline:
                if commands == "status" and marker.encode() in output:
                    break
                raise AssertionError(f"Console {port} did not finish the query: {output.decode(errors='replace')}")
            try:
                chunk = connection.recv(32768)
            except socket.timeout:
                continue
            if not chunk:
                raise AssertionError(f"Console {port} closed during the query")
            output += chunk
    return output.decode(errors="replace")


def wait_for_players(port, password, count=2):
    deadline = time.monotonic() + 60
    output = ""
    while True:
        try:
            output = query(port, password, "status")
        except (OSError, AssertionError) as error:
            # Loading a map briefly drops the console connection.
            output = str(error)
        else:
            active = re.findall(r'^#\s+\d+\s+\d+\s+".*".*\bactive\b', output, re.MULTILINE)
            if len(active) >= count:
                if count == 2:
                    print(output.strip())
                return
        if time.monotonic() >= deadline:
            raise AssertionError(f"Console {port} did not report {count} active players:\n{output}")
        time.sleep(1)


def player_height(host_port, password, expr):
    token = "COOP_HEIGHT_" + secrets.token_hex(8) + "="
    reply = query(host_port, password, f'script printl("{token}"+{expr}.GetOrigin().z)')
    return float(re.findall(re.escape(token) + r"(-?[0-9.]+)", reply)[-1])


def wait_until_landed(host_port, password, expr, timeout=25.0):
    """Return the remote player's height once it has stopped moving.

    The remote player spawns about 300 units above the floor and falls for a
    couple of seconds; a jump sent during the fall (or before it starts)
    measures nothing. Wait for the fall to begin, then for the height to hold
    still for about a second.
    """
    started = time.monotonic()
    first = last = player_height(host_port, password, expr)
    moved = False
    stable = 0
    while time.monotonic() - started < timeout:
        time.sleep(0.2)
        height = player_height(host_port, password, expr)
        if abs(height - first) > 5.0:
            moved = True
        if moved and abs(height - last) < 0.5:
            stable += 1
            if stable >= 5:  # about a second without vertical movement
                return height
        else:
            stable = 0
        if not moved and time.monotonic() - started > 8.0:
            return height  # already on the ground; no fall to wait for
        last = height
    raise AssertionError(f"Remote player did not land within {timeout:g}s (z {last})")


# --------------------------------------------------------------------------- launch/teardown

def game_pids():
    out = subprocess.run(["pgrep", "-x", "portal2_osx"], capture_output=True, text=True).stdout
    return [int(x) for x in out.split()]


def owns_clone(pid):
    args = subprocess.run(["ps", "-o", "args=", "-p", str(pid)],
                          capture_output=True, text=True).stdout
    return CLONE in args


def free_udp_port():
    """A UDP port nothing else is using, so runs cannot collide on one machine."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def port_listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def wait_port_free(port, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not port_listening(port):
            return True
        time.sleep(0.25)
    return False


def kill_own_leftovers():
    """Kill games left behind by an earlier run of this test (its own clone)."""
    killed = []
    for pid in game_pids():
        if not owns_clone(pid):
            continue
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.kill(pid, sig)
            except OSError:
                break
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if subprocess.run(["ps", "-p", str(pid)],
                                  capture_output=True).returncode != 0:
                    break
                time.sleep(0.25)
            if subprocess.run(["ps", "-p", str(pid)], capture_output=True).returncode != 0:
                break
        killed.append(pid)
    if killed:
        print(f"stopped {len(killed)} leftover game(s) from an earlier run: {killed}")
    return killed


def clone_app():
    if os.path.exists(CLONE):
        return
    sys.path.insert(0, os.path.join(HERE, "campaign"))
    import run as campaign
    os.makedirs(os.path.dirname(CLONE), exist_ok=True)
    campaign.clone_app(CLONE)


def launch(name, console_port, home, udp, client_udp, password, extra, map_name=None):
    sys.path.insert(0, os.path.join(HERE, "campaign"))
    import run as campaign
    os.makedirs(os.path.join(LOCK_ROOT, name), exist_ok=True)
    if not os.path.isdir(os.path.join(home, "Library", "Application Support", "Portal 2")):
        campaign.seed_run_tree(home, CLONE)
    env = dict(os.environ)
    env.update(HOME=home, PORTAL2_STEAM_DIR=campaign.RETAIL_ROOT, PORTAL2_TEST_NO_ALERTS="1",
               SDL_MAC_BACKGROUND_APP="1", SDL_WINDOW_ACTIVATE_WHEN_SHOWN="0",
               SDL_WINDOW_ACTIVATE_WHEN_RAISED="0", SDL_AUDIODRIVER="dummy", PORTAL2_TEST_WINDOW="1",
               PORTAL2_TEST_LOCKDIR=os.path.join(LOCK_ROOT, name),
               DYLD_INSERT_LIBRARIES=campaign.ensure_windowshim() + ":" + campaign.ensure_lockshim())
    game = os.path.join(CLONE, "Contents", "Resources", "game")
    env["FONTCONFIG_FILE"] = os.path.join(game, "fonts.conf")
    command = [os.path.join(game, "portal2_osx"), "-game", "portal2", "-novid", "-glmdisablemtgl",
               "-windowed", "-noborder", "-negx", "6000", "-negy", "6000", "-w", "800", "-h", "600",
               "-nomouse", "-nomousegrab", "-nosound", "-nojoy", "-condebug",
               "-netconport", str(console_port), "-netconpassword", password,
               "-ip", "127.0.0.1", "-port", str(udp), "+clientport", str(client_udp),
               "+sv_lan", "1", "+sv_cheats", "1", "+developer", "1", "+fps_max", "30"]
    if map_name:
        command += ["+map", map_name]
    command += extra
    os.makedirs(os.path.join(REPO, ".amp", "in", "coop-console"), exist_ok=True)
    log = open(os.path.join(REPO, ".amp", "in", "coop-console", f"{name}-stdout.log"), "ab")
    proc = subprocess.Popen(command, cwd=os.path.join(home, "Library", "Application Support",
                                                     "Portal 2", "game"),
                            env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                            start_new_session=True)
    proc.console_port = console_port
    deadline = time.monotonic() + 15
    hidden = False
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise AssertionError(f"{name} exited during launch (code {proc.returncode})")
        if hidden or campaign.hide(proc.pid):
            hidden = True
            if time.monotonic() > deadline - 10:
                break
        time.sleep(0.25)
    if not hidden:
        stop(proc, password)
        raise AssertionError(f"{name}: could not hide its window; stopped it")
    print(f"{name}: pid {proc.pid}, console {console_port}, hidden")
    return proc


def server_udp_port(host_port, password):
    """The host's actual UDP port, as reported by `status`.

    The engine may move its server port when it reconfigures the network, so
    the port it was asked to use is not necessarily the one to connect to.
    """
    reply = query(host_port, password, "status")
    match = re.search(r"udp/ip\s*:\s*[0-9.]+:(\d+)", reply)
    if not match:
        raise AssertionError(f"could not read the host's UDP port from status:\n{reply}")
    return int(match.group(1))


def wait_console(port, proc, password, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise AssertionError(f"game exited before console {port} answered")
        try:
            query(port, password, 'script printl("COOP_PING")')
            return
        except (OSError, AssertionError):
            time.sleep(0.5)
    raise AssertionError(f"console {port} never answered")


def stop(proc, password):
    """Stop one game this test started; never touch anything else."""
    if proc is None:
        return
    if proc.poll() is None:
        try:
            query(proc.console_port, password, "quit")
        except (OSError, AssertionError):
            pass
    for sig, patience in ((signal.SIGTERM, 8.0), (signal.SIGKILL, 5.0)):
        deadline = time.monotonic() + patience
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return
            time.sleep(0.25)
        try:
            os.killpg(proc.pid, sig)
        except OSError:
            pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        print(f"WARNING: pid {proc.pid} would not exit even after SIGKILL")


def launch_pair(password):
    """Start a hidden host and a second process connected to it over UDP."""
    kill_own_leftovers()
    if len(game_pids()) >= 3:
        raise AssertionError(f"too many games already running ({game_pids()}); "
                             "at most 4 are allowed across all workers")
    for port in (LAUNCH_HOST_PORT, LAUNCH_CLIENT_PORT):
        if not wait_port_free(port, timeout=10):
            raise AssertionError(f"console port {port} is still held by another process")
    clone_app()
    host_udp, host_client_udp = free_udp_port(), free_udp_port()
    client_udp, client_client_udp = free_udp_port(), free_udp_port()
    print(f"udp ports: host {host_udp}/{host_client_udp}, client {client_udp}/{client_client_udp}")
    host = client = None
    try:
        host = launch("host", LAUNCH_HOST_PORT, HOST_HOME, host_udp, host_client_udp, password,
                      ["+net_usesocketsforloopback", "1", "+maxplayers", "2"],
                      map_name="mp_coop_start")
        wait_console(LAUNCH_HOST_PORT, host, password)
        wait_for_players(LAUNCH_HOST_PORT, password, count=1)
        host_udp = server_udp_port(LAUNCH_HOST_PORT, password)
        print(f"host udp port: {host_udp}")
        for attempt in range(1, 4):
            client = launch("client", LAUNCH_CLIENT_PORT, CLIENT_HOME, client_udp,
                            client_client_udp, password,
                            ["+net_usesocketsforloopback", "1",
                             "+connect", f"127.0.0.1:{host_udp}"])
            try:
                wait_console(LAUNCH_CLIENT_PORT, client, password)
                # The second process must actually reach the host before the
                # checks mean anything; a lost connect packet is retried.
                wait_for_players(LAUNCH_HOST_PORT, password)
                break
            except AssertionError as error:
                print(f"client launch attempt {attempt}: {error}")
                stop(client, password)
                client = None
                if attempt == 3:
                    raise
        return host, client
    except BaseException:
        stop(client, password)
        stop(host, password)
        raise


# --------------------------------------------------------------------------- checks

def check_session(host_port, client_port, password):
    wait_for_players(host_port, password)
    if client_port:
        wait_for_players(client_port, password)

    first = 'Entities.FindByClassname(null,"player")'
    second = f'Entities.FindByClassname({first},"player")'
    token = "COOP_MODEL_" + secrets.token_hex(8) + "="
    output = query(host_port, password,
                   f'script printl("{token}"+{first}.GetModelName())\n'
                   f'script printl("{token}"+{second}.GetModelName())')
    models = re.findall(re.escape(token) + r"([^\r\n]+)", output)
    expected = ["models/player/ballbot/ballbot.mdl", "models/player/eggbot/eggbot.mdl"]
    assert sorted(models) == sorted(expected), f"Expected both robots, got {models}:\n{output}"
    print("PASS: two active co-op players with Atlas and P-body models")

    if client_port:
        # The second player belongs to the other process. Console input there
        # must reach the host as user commands, so that player has to jump.
        # It spawns in the air and falls first, so wait for it to land.
        before = wait_until_landed(host_port, password, second)
        query(client_port, password, "+jump")
        peak = before
        try:
            for _ in range(15):
                time.sleep(0.1)
                peak = max(peak, player_height(host_port, password, second))
        finally:
            query(client_port, password, "-jump")
        assert peak - before > 10, \
            f"Remote jump did not move the client player on the host (z {before} -> {peak})"
        print(f"PASS: client console input moved the remote player on the host "
              f"(z {before:.1f} -> {peak:.1f})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host-port", type=int, help="Console of a running host; omit with --launch")
    parser.add_argument("--client-port", type=int, help="Second process console; omit for split-screen")
    parser.add_argument("--password", required=True)
    parser.add_argument("--launch", action="store_true",
                        help="start (and always tear down) a hidden host + second process")
    args = parser.parse_args()

    if not args.launch:
        if not args.host_port:
            parser.error("--host-port is required unless --launch is given")
        check_session(args.host_port, args.client_port, args.password)
        return 0

    host = client = None
    ports_free = True
    try:
        host, client = launch_pair(args.password)
        check_session(LAUNCH_HOST_PORT, LAUNCH_CLIENT_PORT, args.password)
    finally:
        stop(client, args.password)
        stop(host, args.password)
        freed = {port: wait_port_free(port) for port in (LAUNCH_HOST_PORT, LAUNCH_CLIENT_PORT)}
        print(f"teardown: ports {LAUNCH_HOST_PORT}/{LAUNCH_CLIENT_PORT} free: "
              f"{freed[LAUNCH_HOST_PORT]}/{freed[LAUNCH_CLIENT_PORT]}")
        ports_free = all(freed.values())
    return 0 if ports_free else 1


if __name__ == "__main__":
    sys.exit(main())

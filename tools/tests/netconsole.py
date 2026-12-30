#!/usr/bin/env python3
"""Exercise an isolated game's -netconport/-netconpassword using only echo commands."""
import argparse
import secrets
import socket
import time


def expect(connection, token):
    output = b""
    deadline = time.monotonic() + 5
    while token not in output:
        if time.monotonic() >= deadline:
            raise AssertionError(f"No console reply for {token!r}: {output[-500:]!r}")
        try:
            chunk = connection.recv(4096)
        except socket.timeout:
            continue
        if not chunk:
            raise AssertionError("Game closed the console connection")
        output += chunk


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--password", required=True)
    args = parser.parse_args()
    prefix = secrets.token_hex(8).encode()

    def connect():
        connection = socket.create_connection(("127.0.0.1", args.port), timeout=5)
        connection.settimeout(.2)
        return connection

    with connect() as connection:
        connection.sendall(b"echo " + prefix + b"_UNAUTHORIZED\n")
        expect(connection, b"Must send PASS command")

    # Repeated connections and idle gaps exercise nonblocking reads. On LP64,
    # an uninitialized unsigned long FIONREAD count previously crashed the game.
    for repeat in range(3):
        with connect() as connection:
            connection.sendall(("PASS " + args.password + "\n").encode())
            for i in range(10):
                token = prefix + f"_{repeat}_{i}".encode()
                command = b"echo " + b"x" * 300 + token + b"\n"
                connection.sendall(command[:7])
                time.sleep(.05)
                connection.sendall(command[7:])
                expect(connection, token)
                time.sleep(.05)
    print("PASS: unauthenticated access denied; 30 fragmented echoes across 3 connections")


if __name__ == "__main__":
    main()

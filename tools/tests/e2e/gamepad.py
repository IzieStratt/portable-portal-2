"""A virtual Xbox 360 controller made by the Linux kernel. Needs root and /dev/uinput.

Reads one command per line: "plug", "stick X Y Z RX" with the axes from -1 to 1, the left stick first, or "unplug".
"""
import fcntl
import glob
import os
import struct
import sys
import time

SET_EVENT, SET_KEY, SET_AXIS, CREATE = 0x40045564, 0x40045565, 0x40045567, 0x5501
SYNC, KEY, AXIS = 0, 1, 3
STICKS, HAT = range(6), (16, 17)


def plug():
    pad = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
    for kind in (KEY, AXIS):
        fcntl.ioctl(pad, SET_EVENT, kind)
    for button in range(0x130, 0x13F):
        fcntl.ioctl(pad, SET_KEY, button)
    high, low = [0] * 64, [0] * 64
    for axis in (*STICKS, *HAT):
        fcntl.ioctl(pad, SET_AXIS, axis)
        high[axis], low[axis] = (32767, -32768) if axis in STICKS else (1, -1)
    before = set(glob.glob("/dev/input/event*"))
    os.write(pad, struct.pack("<80sHHHHi", b"Microsoft X-Box 360 pad", 3, 0x45E, 0x28E, 0x114, 0)
             + struct.pack("<128i", *high, *low) + bytes(512))
    fcntl.ioctl(pad, CREATE)
    while set(glob.glob("/dev/input/event*")) == before:
        time.sleep(0.01)
    for node in set(glob.glob("/dev/input/event*")) - before:
        os.chmod(node, 0o666)
    return pad


def main():
    pad = None
    for line in sys.stdin:
        command, *values = line.split()
        if command == "plug":
            pad = plug()
        elif command == "unplug":
            os.close(pad)
        else:
            events = [(AXIS, axis, round(float(v) * 32767)) for axis, v in enumerate(values)]
            for event in (*events, (SYNC, 0, 0)):
                os.write(pad, struct.pack("<qqHHi", 0, 0, *event))
        print("ok", flush=True)


if __name__ == "__main__":
    main()

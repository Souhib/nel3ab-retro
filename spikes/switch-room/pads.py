#!/usr/bin/env python3
"""Four private uinput pads. This helper runs in the prototype container as root.

Only /dev/uinput is passed in. The freshly created event devices belong to the
host user, and only those devices are passed to the emulator. No physical input
device is opened. Commands are JSON datagrams on a private Unix socket.
"""

import contextlib
import json
import os
import selectors
import signal
import socket
import threading
import time
from pathlib import Path

from evdev import AbsInfo, UInput
from evdev import ecodes as e
from pad_journal import Journal
from pad_rumble import level, send_rumble

ROOT = Path("/run-data")
# Xbox 360 codes, because SDL reads these pads as Xbox 360 controllers. For
# them BTN_X (also named BTN_NORTH) is the left X button and BTN_Y the top Y
# button. Ryubing's profile maps the Switch X to the top button. With
# BTN_NORTH, the page's X reached the game as Y (Mario Party, 2026-09-11).
BUTTONS = {
    "a": e.BTN_A,
    "b": e.BTN_B,
    "x": e.BTN_Y,
    "y": e.BTN_X,
    "l": e.BTN_TL,
    "r": e.BTN_TR,
    "minus": e.BTN_SELECT,
    "plus": e.BTN_START,
    "ls": e.BTN_THUMBL,
    "rs": e.BTN_THUMBR,
    "home": e.BTN_MODE,
}
# An Xbox 360 room reads these pads as what they are: Xenia's SDL mapping puts
# the left X on BTN_X (0x133) and the top Y on BTN_Y (0x134), and the page's
# X and Y are already the left and top buttons. Swapping them as for Ryubing
# would send X as Y. The layout is chosen by the adapter (`pad_command`).
LAYOUTS = {
    "switch": BUTTONS,
    "xbox": {**BUTTONS, "x": e.BTN_X, "y": e.BTN_Y},
}


def layout(environ=os.environ) -> dict:
    name = environ.get("NEL3AB_PAD_LAYOUT", "switch")
    if name not in LAYOUTS:
        raise ValueError(f"unknown pad layout {name!r}")
    return LAYOUTS[name]


AXES = {
    "lx": e.ABS_X,
    "ly": e.ABS_Y,
    "rx": e.ABS_RX,
    "ry": e.ABS_RY,
    "zl": e.ABS_Z,
    "zr": e.ABS_RZ,
    "dx": e.ABS_HAT0X,
    "dy": e.ABS_HAT0Y,
}


def publish_devices(root: Path, devices: list[str]) -> None:
    """Write devices.json whole, or not at all: a fresh provisional name, then a rename.

    The room reads this file as soon as it exists (`read_devices` in
    docker/switch-room.py and moteurs/socle/lancement.py). `write_text` created it
    empty and filled it afterwards: on 8 December 2026 a loaded machine let the room
    read it in between, and the room stopped on JSONDecodeError before its engine
    (labo Switch, §10). The rename makes it appear whole.

    No link is followed (ADR D36): the provisional name is created from the folder's
    descriptor with O_EXCL | O_NOFOLLOW, and `rename` replaces a link at devices.json
    instead of writing through it. A provisional name left by a killed helper, or put
    there by someone else, is removed first without being followed.
    """
    folder = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    provisional = f".devices.json.{os.getpid()}.tmp"
    try:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(provisional, dir_fd=folder)
        fd = os.open(
            provisional,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o644,
            dir_fd=folder,
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(json.dumps(devices))
            os.replace(provisional, "devices.json", src_dir_fd=folder, dst_dir_fd=folder)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(provisional, dir_fd=folder)
            raise
    finally:
        os.close(folder)


def main():
    # Both layouts declare the same key codes, permuted: SDL numbers buttons by
    # code, so the device stays the same Xbox 360 pad whichever room uses it.
    buttons = layout()
    caps = {e.EV_KEY: list(BUTTONS.values()), e.EV_FF: [e.FF_RUMBLE]}
    caps[e.EV_ABS] = [
        (
            code,
            AbsInfo(
                0,
                0 if name in ("zl", "zr") else -1 if name in ("dx", "dy") else -32768,
                255 if name in ("zl", "zr") else 1 if name in ("dx", "dy") else 32767,
                0,
                0,
                0,
            ),
        )
        for name, code in AXES.items()
    ]
    # Isolated browser tests create another set without borrowing live pads.
    # The name also distinguishes their sysfs nodes during startup discovery.
    label = os.environ.get("NEL3AB_PAD_LABEL", "nel3ab Switch prototype")
    pads = [
        UInput(
            caps,
            name=f"{label} P{i + 1}",
            vendor=0x045E,
            product=0x028E,
            bustype=e.BUS_USB,
            version=0x0114,
            phys=f"nel3ab-switch-{i + 1}",
            max_effects=16,
        )
        for i in range(4)
    ]
    uid = int(os.environ.get("HOST_UID", "1000"))
    devices = []
    for i in range(4):
        matches = [
            p
            for p in Path("/sys/class/input").glob("event*")
            if (p / "device/name").read_text().strip() == f"{label} P{i + 1}"
        ]
        if len(matches) != 1:
            raise RuntimeError(f"expected one private P{i + 1}, found {len(matches)}")
        path = Path("/dev/input") / matches[0].name
        os.chmod(path, 0o600)
        os.chown(path, uid, uid)
        devices.append(str(path))
    publish_devices(ROOT, devices)
    address = ROOT / "pads.sock"
    address.unlink(missing_ok=True)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    sock.bind(str(address))
    os.chmod(address, 0o600)
    os.chown(address, uid, uid)
    stopping = threading.Event()

    def stop(*_):
        stopping.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    journal = Journal()
    try:
        serve(sock, pads, buttons, journal, stopping, str(ROOT / "rumble.sock"))
    finally:
        for pad in pads:
            pad.close()
        address.unlink(missing_ok=True)
        journal.close(time.monotonic())


def serve(sock, pads, buttons, journal, stopping, rumble_address):
    """Commands from the worker and effects from the emulator, until `stopping`.

    Nothing here waits on Docker: every line goes through `journal`, whose own
    thread writes it. On 2026-11-26 Smash sent about 107 vibrations a second,
    each printed with flush=True by this loop, which also applies the buttons
    (ENT-3, DON-14; test_pads_loop.py).
    """
    selector = selectors.DefaultSelector()
    selector.register(sock, selectors.EVENT_READ, None)
    for i, pad in enumerate(pads):
        selector.register(pad.fd, selectors.EVENT_READ, i)
    effects = [{} for _ in pads]
    last = [0.0] * len(pads)
    active = [False] * len(pads)
    current = [{} for _ in pads]
    rumble_available = True

    def empty():
        return {
            (kind, code): 0
            for kind, codes in ((e.EV_KEY, BUTTONS), (e.EV_ABS, AXES))
            for code in codes.values()
        }

    def apply(i, desired):
        # A full snapshot must not release then press a held button. The real
        # evdev test caught those false edges on 2026-09-07. Emit only changes.
        for (kind, code), value in desired.items():
            if current[i].get((kind, code)) != value:
                pads[i].write(kind, code, value)
        pads[i].syn()
        current[i] = desired

    def neutral(i):
        apply(i, empty())
        active[i] = False

    try:
        for i in range(len(pads)):
            neutral(i)
        while not stopping.is_set():
            for key, _ in selector.select(0.05):
                if key.data is None:
                    raw = sock.recv(4096)
                    try:
                        command = json.loads(raw)
                        i = command["player"] - 1
                        if not 0 <= i < len(pads):
                            raise ValueError("player must be 1..4")
                        desired = empty()
                        for name in command.get("buttons", []):
                            desired[e.EV_KEY, buttons[name]] = 1
                        for name, value in command.get("axes", {}).items():
                            if not isinstance(value, int):
                                raise ValueError("axis must be an integer")
                            maximum = (
                                255
                                if name in ("zl", "zr")
                                else 1
                                if name in ("dx", "dy")
                                else 32767
                            )
                            minimum = (
                                0
                                if name in ("zl", "zr")
                                else -1
                                if name in ("dx", "dy")
                                else -32768
                            )
                            desired[e.EV_ABS, AXES[name]] = max(minimum, min(maximum, value))
                        apply(i, desired)
                        active[i] = True
                        last[i] = time.monotonic()
                    except (ValueError, KeyError, TypeError) as error:
                        journal.line({"invalid": str(error)})
                else:
                    i = key.data
                    for event in pads[i].read():
                        if event.type == e.EV_UINPUT and event.code == e.UI_FF_UPLOAD:
                            upload = pads[i].begin_upload(event.value)
                            effects[i][upload.effect.id] = (
                                upload.effect.u.ff_rumble_effect.strong_magnitude,
                                upload.effect.u.ff_rumble_effect.weak_magnitude,
                            )
                            upload.retval = 0
                            pads[i].end_upload(upload)
                        elif event.type == e.EV_UINPUT and event.code == e.UI_FF_ERASE:
                            erase = pads[i].begin_erase(event.value)
                            effects[i].pop(erase.effect_id, None)
                            erase.retval = 0
                            pads[i].end_erase(erase)
                        elif event.type == e.EV_FF:
                            magnitude = (
                                max(effects[i].get(event.code, (0, 0))) if event.value else 0
                            )
                            # Summed per second, never printed here (pad_journal.py).
                            journal.rumble(
                                i + 1,
                                event.value,
                                effects[i].get(event.code),
                                level(magnitude),
                                time.monotonic(),
                            )
                            delivered = send_rumble(
                                sock,
                                bytes((i + 1, level(magnitude))),
                                rumble_address,
                            )
                            if delivered != rumble_available:
                                journal.line({"rumble_available": delivered})
                                rumble_available = delivered
            journal.tick(time.monotonic())
            # Prototype heartbeat guard, deliberately short enough for scripted
            # tests: measured expiry is checked before this can serve a room.
            for i in range(len(pads)):
                if active[i] and time.monotonic() - last[i] > 1:
                    neutral(i)
                    journal.line({"neutral": i + 1})
    finally:
        for i in range(len(pads)):
            neutral(i)
        selector.close()


if __name__ == "__main__":
    main()

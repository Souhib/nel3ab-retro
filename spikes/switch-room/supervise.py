#!/usr/bin/env python3
"""Give the emulator its window-close event before taking its display away."""

# Commands come from our CLI launcher and private compositor, never the network.
# Pass argument arrays without a shell; the emulator path is an operator choice.
# ruff: noqa: S603

import json
import os
import re
import select
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path


class Seats:
    """Only Ryubing reads this private copy. The worker keeps owning /pads/seats.

    On 2026-12-23 Mario Kart asked every 50 ms for two controllers after P2
    left. Reconnecting that neutral port ended the loop. Never add a controller
    on a lone request or at startup: Mario Tennis counts each one as a player.
    """

    def __init__(self, source, target, output):
        self.source = source
        self.target = target
        self.output = output
        self.real = set()
        self.connected = set()
        self.departed = set()
        self.pending = b""
        self.request = self.failed = None
        self.until = 0
        self.error = None

    def tick(self):
        try:
            self.update()
            self.error = None
        except OSError as error:
            # A missed read or failed rename must not tear down the game.
            if self.error != error.errno:
                self.error = error.errno
                sys.stderr.write(json.dumps({"seats_errno": error.errno}) + "\n")

    def update(self):
        descriptor = os.open(self.source, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        try:
            raw = os.read(descriptor, 16)
        finally:
            os.close(descriptor)
        if not re.fullmatch(rb"[1-4]( [1-4]){0,3}\n", raw):
            return
        real = {int(w) for w in raw.split()}
        if real != self.real:
            # A seat swap (including the worker's idle seat 1) must not
            # create another player. Two departures can span two polls.
            departed = set()
            if real < self.connected:
                departed = self.connected - real
                if time.monotonic() < self.until:
                    departed.update(self.departed - real)
            self.publish(real)
            self.real = real
            self.departed = departed
            self.pending = b""
            self.request = self.failed = None
            # The first refusal came 26 ms after unplugging on 2026-12-23.
            # Allow for Ryubing's 250 ms poll and a busy room. Later requests
            # can belong to a new match and must not invite former players.
            self.until = time.monotonic() + 3 if departed else 0
        elif self.failed and self.failed[1] >= 2 and time.monotonic() < self.until:
            missing = self.failed[0] - len(real)
            neutral = sorted(self.departed)[:missing]
            self.publish(real.union(neutral))
            self.until = 0
            event = {"neutral_seats": neutral, "seats": sorted(real), "requested": self.failed[0]}
            self.output.write((json.dumps(event) + "\n").encode())
            self.output.flush()

    def publish(self, seats):
        if self.connected != seats:
            tmp = self.target.with_suffix(".tmp")
            tmp.write_text(" ".join(map(str, sorted(seats))) + "\n")
            tmp.replace(self.target)
            self.connected = seats

    def feed(self, chunk):
        self.output.write(chunk)
        if time.monotonic() >= self.until:
            self.pending = b""
            return
        # Forward even binary output verbatim. Keep only a partial HID line.
        lines = (self.pending + chunk).split(b"\n")
        self.pending = lines.pop()[-256:]
        for line in lines:
            _, marker, payload = line.partition(b" ServiceHid Start: Stubbed. ControllerApplet ")
            if not marker:
                continue
            if payload.startswith(b"Arg "):
                match = re.fullmatch(rb"Arg ([2-4]) \1 [01] [01]\r?", payload)
                self.request = int(match[1]) if match else None
            elif payload.startswith(b"ReturnResult "):
                count, self.request = self.request, None
                result = re.fullmatch(rb"ReturnResult ([1-4]) 0\r?", payload)
                if (
                    count is None
                    or result is None
                    or int(result[1]) != len(self.real)
                    or not 1 <= count - len(self.real) <= len(self.departed)
                ):
                    self.failed = None
                else:
                    previous = self.failed[1] if self.failed and self.failed[0] == count else 0
                    self.failed = (count, previous + 1)


def game_process(executable, env, output):
    if executable != "/emulator/publish/Ryujinx" or not env.get("NEL3AB_SEATS_FILE"):
        return None
    target = Path(env["XDG_RUNTIME_DIR"]) / "ryubing-seats"
    monitor = Seats(Path(env["NEL3AB_SEATS_FILE"]), target, output)
    monitor.tick()
    env["NEL3AB_SEATS_FILE"] = str(target)
    return monitor


def wait_game(child, close_window, stopping, timeout=30, healthy=lambda: True, monitor=None):
    """Keep abnormal exits and forced shutdowns visible to Docker and the report.

    Thirty seconds is a recovery ceiling for this prototype, not a measured
    save duration. It bounds a wedged game; expiry is explicitly a failure.
    """
    requested = None
    acknowledged = False
    forced = False
    next_tick = 0
    while child.poll() is None:
        if not healthy():
            forced = True
            child.kill()
            break
        if stopping.is_set():
            if requested is None:
                requested = time.monotonic()
            if not acknowledged:
                acknowledged = close_window(child.pid)
            if time.monotonic() - requested >= timeout:
                forced = True
                child.kill()
                break
        # The event stays set during shutdown; Event.wait would then busy-loop.
        if monitor is None:
            time.sleep(0.1)
        else:
            now = time.monotonic()
            if now >= next_tick:
                monitor.tick()
                next_tick = now + 0.1
            if not forward(child.stdout, monitor, max(0, next_tick - now)):
                time.sleep(max(0, next_tick - time.monotonic()))
    if monitor is not None:
        # Only the remaining pipe contents. A descendant can inherit stdout
        # and stay alive after an emulator crash.
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline and forward(child.stdout, monitor, 0):
            pass
    status = child.wait()
    return {
        "exit_code": status if status >= 0 else 128 - status,
        "stop_requested": requested is not None,
        "window_closed": acknowledged,
        "forced": forced,
        "stop_seconds": None if requested is None else time.monotonic() - requested,
    }


def forward(pipe, monitor, timeout):
    if not select.select([pipe], [], [], timeout)[0]:
        return False
    chunk = os.read(pipe.fileno(), 65536)
    if not chunk:
        return False
    monitor.feed(chunk)
    monitor.output.flush()
    return True


def refresh_hz(environ):
    """The compositor rate the room chose, 60 unless SWITCH_REFRESH_HZ says otherwise.

    This is the rate at which Sway composes on the server, not what players see:
    the game still presents its own 60 or 30 images a second, and the recorder
    copies each one when it arrives. A faster rate only shortens the wait between
    the emulator handing over an image and Sway composing it: 8.5 ms median at
    60 Hz on the test program (2026-09-10), half a period on average.
    """
    text = environ.get("SWITCH_REFRESH_HZ", "60")
    if not text.isdigit() or not 30 <= int(text) <= 240:
        raise ValueError(f"SWITCH_REFRESH_HZ must be a whole number from 30 to 240, not {text!r}")
    return int(text)


def x11_wanted(environ):
    """Whether the engine draws through Xwayland, off unless NEL3AB_SWAY_X11 is "1".

    Xenia Edge (01ca7a5, and its head of 2026-11-21) asks for every Wayland
    frame through a paint request whose bookkeeping two threads share without
    a lock. On 2026-11-21 Sonic kept running at 60 frames a second while the
    picture stopped after 40 seconds; a window resize showed one new frame and
    stopped again. Under X11 its GPU thread presents by itself.
    """
    text = environ.get("NEL3AB_SWAY_X11", "0")
    if text not in ("0", "1"):
        raise ValueError(f"NEL3AB_SWAY_X11 must be 0 or 1, not {text!r}")
    return text == "1"


def sway_config(width=1280, height=720, refresh_hz=60, x11=False):
    """The compositor's configuration. Pure, so its one load-bearing line can be pinned.

    The refresh rate is written. Without it, wlroots gives a headless output a
    refresh of zero and composes "when it can", which depends on machine load:
    the real room held 31.5 frames per second on the Looney Tunes title screen,
    almost all in two-period gaps (234 of 249), while an identical probe with an
    explicit 60 Hz held 58.9 (452 of 470 at one period), at the same moment on
    the same machine. Measured 2026-09-09 from the /video stream, as the page
    reads it. The recorder's `-B 60` only declares a rate; this line imposes it.

    With `x11`, Xwayland starts with Sway and no window is forced full screen.
    A window made full screen by the compositor tells wxWidgets it already is,
    so Xenia's own request returns early and its menu bar stays on the picture
    (seen on 2026-11-21). Xenia's `--fullscreen=true` makes the request itself.
    """
    return (
        f"output HEADLESS-1 mode {width}x{height}@{refresh_hz}Hz\n"
        "default_border none\n"
        "focus_follows_mouse no\n"
        + ("" if x11 else 'for_window [app_id=".*"] fullscreen enable\n')
        + "seat seat0 hide_cursor 1\n"
        + f"xwayland {'force' if x11 else 'disable'}\n"
    )


# X11's fixed socket folder, inside the room's own container; only listed here.
def x_display(directory=Path("/tmp/.X11-unix")):  # noqa: S108
    """The display Sway's Xwayland listens on, as ":N", or None until it listens.

    Two sockets would leave the choice to chance: the room's container starts
    with an empty /tmp, so a second one is a defect worth stopping for.
    """
    sockets = sorted(
        path.name for path in directory.glob("X*") if path.name[1:].isdigit() and path.is_socket()
    )
    if len(sockets) > 1:
        raise RuntimeError(f"several X displays in {directory}: {', '.join(sockets)}")
    return f":{sockets[0][1:]}" if sockets else None


def main():
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    display_file = Path("/run-data/display.json")
    display_file.unlink(missing_ok=True)
    config = runtime / "sway.conf"
    x11 = x11_wanted(os.environ)
    config.write_text(sway_config(refresh_hz=refresh_hz(os.environ), x11=x11))
    # Profiling belongs to the game, not the compositor.
    compositor_env = {k: v for k, v in os.environ.items() if not k.startswith("MANGOHUD")}
    with Path("/run-data/sway.log").open("w") as log:
        compositor = subprocess.Popen(
            ["/usr/bin/sway", "--config", str(config)], env=compositor_env, stdout=log, stderr=log
        )
        try:
            # This only bounds compositor startup. No game has started yet.
            deadline = time.monotonic() + 15
            while True:
                sockets = list(runtime.glob("sway-ipc.*.sock"))
                displays = [p for p in runtime.glob("wayland-*") if p.is_socket()]
                x_screen = x_display() if x11 else None
                if compositor.poll() is not None:
                    raise RuntimeError("Sway stopped before opening its display; see sway.log")
                if len(sockets) == len(displays) == 1 and (x_screen or not x11):
                    break
                if time.monotonic() > deadline:
                    raise RuntimeError(
                        "Sway did not open its private display"
                        + (" and its Xwayland" if x11 else "")
                        + " in 15 seconds"
                    )
                time.sleep(0.05)
            env = dict(os.environ, SWAYSOCK=str(sockets[0]), WAYLAND_DISPLAY=displays[0].name)
            if x11:
                env["DISPLAY"] = x_screen

            def ipc(command):
                result = subprocess.run(
                    ["/usr/bin/swaymsg", "-r", command], env=env, capture_output=True, timeout=2
                )
                replies = json.loads(result.stdout) if result.returncode == 0 else []
                return bool(replies) and all(entry.get("success", False) for entry in replies)

            def close_window(pid):
                try:
                    return ipc(f'[pid="{pid}"] kill')
                except (OSError, subprocess.TimeoutExpired, ValueError):
                    return False

            monitor = game_process(sys.argv[1], env, sys.stdout.buffer)
            stdout = subprocess.PIPE if monitor is not None else None
            with subprocess.Popen(sys.argv[1:], env=env, stdout=stdout) as child:
                temporary = display_file.with_suffix(".tmp")
                temporary.write_text(json.dumps({"display": displays[0].name, "pid": child.pid}))
                temporary.replace(display_file)
                report = wait_game(
                    child,
                    close_window,
                    stopping,
                    healthy=lambda: compositor.poll() is None,
                    monitor=monitor,
                )
                Path("/run-data/lifecycle.json").write_text(json.dumps(report, indent=2) + "\n")
                sys.stdout.write(json.dumps({"emulator_shutdown": report}) + "\n")
                return report["exit_code"]
        finally:
            # The child has exited before the display is removed. SIGTERM here
            # affects only Sway; no display disconnect can race the game's save.
            if compositor.poll() is None:
                compositor.terminate()
                try:
                    compositor.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    compositor.kill()
                    compositor.wait()
            display_file.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())

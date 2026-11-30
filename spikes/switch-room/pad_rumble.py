"""Forward vibration separately from the controller state."""

import socket

# The lowest level the page receives; anything under it is sent as zero.
# Ryubing (475615f) fills the side of a pad that a game did not name with its
# neutral value, amplitude 0.01 (NpadDevices._neutralVibrationValue). Smash
# names one side per call, so a game at rest gave this loop (557, 0) and
# (0, 98) 120 times a second, level 2 of 255, on the character screen
# (2026-11-30). A phone has no strength: the page turns any level above zero
# into a full-strength pulse (`navigator.vibrate`). Level 3 starts at 768,
# 1.2 % of a motor; the same rule serves every room that runs this loop.
FLOOR = 3


def level(magnitude):
    """The level sent for an effect's strongest motor (0 to 65535), 0 to 255."""
    sent = magnitude // 256
    return sent if sent >= FLOOR else 0


def send_rumble(sock, packet, address):
    # On 2026-09-09 EACCES on the worker socket destroyed all four pads during
    # Mario Tennis. Feedback is optional: a refused or full receiver must never
    # stop reading buttons. MSG_DONTWAIT also bounds a live but stalled receiver.
    try:
        sock.sendto(packet, socket.MSG_DONTWAIT, address)
    except OSError:
        return False
    return True

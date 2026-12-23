"""Rejouer les demandes de manettes du 23 décembre 2026 sans lancer de jeu."""

import io
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from supervise import game_process, wait_game

RYUBING = "/emulator/publish/Ryujinx"


def request(want=2, got=1):
    prefix = b"00:30:16.025 |S| {Common} ServiceHid Start: Stubbed. ControllerApplet "
    return (
        prefix + f"Arg {want} {want} 1 0\n".encode() + prefix + f"ReturnResult {got} 0\n".encode()
    )


class Reconnect(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.real = self.root / "seats"
        self.real.write_text("1 2\n")
        self.env = {"NEL3AB_SEATS_FILE": str(self.real), "XDG_RUNTIME_DIR": str(self.root)}
        self.output = io.BytesIO()
        self.monitor = game_process(RYUBING, self.env, self.output)
        self.game = Path(self.env["NEL3AB_SEATS_FILE"])

    def change(self, seats):
        self.real.write_text(seats + "\n")
        self.monitor.tick()
        self.assertEqual(self.game.read_text().strip(), seats)

    def test_reconnect_only_after_two_failures_and_release_on_return(self):
        self.assertEqual(self.game.read_text(), "1 2\n")
        self.change("1")
        self.monitor.feed(request())
        self.monitor.tick()
        self.assertEqual(self.game.read_text(), "1\n")
        self.monitor.feed(request()[:28])
        self.monitor.feed(request()[28:])
        self.monitor.tick()
        self.assertEqual(self.game.read_text(), "1 2\n", "Mario Kart attend toujours la place 2")
        self.assertEqual(self.real.read_text(), "1\n")
        self.assertIn(b'"neutral_seats": [2]', self.output.getvalue())
        self.change("1 2")
        self.change("1")
        self.monitor.tick()
        self.assertEqual(self.game.read_text(), "1\n")

    def test_no_phantom_players_or_stale_requests(self):
        self.monitor.feed(request() * 2)
        self.change("1")
        self.monitor.feed(request() + request(got=2) + request())
        self.monitor.tick()
        self.assertEqual(self.game.read_text(), "1\n")
        self.monitor.feed(request(3) * 2)
        self.monitor.tick()
        self.assertEqual(self.game.read_text(), "1\n")
        self.change("1 3")
        self.monitor.feed(request() * 2)
        self.monitor.tick()
        self.assertEqual(self.game.read_text(), "1 3\n")

    def test_restore_only_required_ports_including_first(self):
        self.change("1 2 3 4")
        self.change("3")
        self.monitor.feed(request(3) * 2)
        self.monitor.tick()
        self.assertEqual(self.game.read_text(), "1 2 3\n")
        self.change("1 3 4")

    def test_no_interception_on_other_engines(self):
        env = {"NEL3AB_SEATS_FILE": str(self.real)}
        self.assertIsNone(game_process("/emulator/other", env, self.output))
        self.assertEqual(env["NEL3AB_SEATS_FILE"], str(self.real))
        self.assertIsNone(game_process(RYUBING, {}, self.output))

    def test_forward_large_binary_log_and_keep_exit_status(self):
        command = [
            sys.executable,
            "-c",
            "import os;os.write(1,b'\\xff'*500000);raise SystemExit(17)",
        ]
        with subprocess.Popen(command, stdout=subprocess.PIPE) as child:  # noqa: S603
            report = wait_game(child, lambda _: False, threading.Event(), monitor=self.monitor)
        self.assertEqual(report["exit_code"], 17)
        self.assertEqual(self.output.getvalue(), b"\xff" * 500000)

    def test_two_departures_in_quick_succession_and_expiry(self):
        self.change("1 2 3")
        self.change("1 2")
        self.change("1")
        self.monitor.feed(request(3) * 2)
        self.monitor.tick()
        self.assertEqual(self.game.read_text(), "1 2 3\n")
        self.change("1 2 3")
        self.change("1")
        self.monitor.until = 0
        self.monitor.feed(request(3) * 2)
        self.monitor.tick()
        self.assertEqual(self.game.read_text(), "1\n")

    def test_a_change_of_solo_player_is_not_a_multiplayer_departure(self):
        self.change("1")
        self.monitor.until = 0
        self.change("2")
        self.monitor.feed(request() * 2)
        self.monitor.tick()
        self.assertEqual(self.game.read_text(), "2\n")

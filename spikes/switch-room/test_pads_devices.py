"""devices.json appears whole, and the helper follows no link to write it.

The room reads devices.json as soon as it exists (`read_devices`). Until
8 December 2026 the helper wrote it with `write_text`, which creates the file
empty and fills it afterwards: on a loaded machine the room read it in between
and stopped on JSONDecodeError before its engine (labo Switch, §10).
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_pads_layout import load

pads_module = load()
PATHS = [f"/dev/input/event{n}" for n in range(4)]


class PublishDevices(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def names(self):
        return sorted(path.name for path in self.root.iterdir())

    def test_devices_json_is_renamed_into_place_whole(self):
        seen = []
        real_replace = os.replace

        def replace(source, destination, **folders):
            # At the rename: nothing at devices.json yet, the whole list beside it.
            seen.append(
                (
                    (self.root / "devices.json").exists(),
                    json.loads((self.root / source).read_text()),
                )
            )
            return real_replace(source, destination, **folders)

        with patch.object(pads_module.os, "replace", replace):
            pads_module.publish_devices(self.root, PATHS)
        self.assertEqual(seen, [(False, PATHS)])
        self.assertEqual(json.loads((self.root / "devices.json").read_text()), PATHS)
        self.assertEqual(self.names(), ["devices.json"])

    def test_a_link_at_devices_json_is_replaced_not_written_through(self):
        elsewhere = self.root / "elsewhere"
        elsewhere.write_text("keep")
        (self.root / "devices.json").symlink_to(elsewhere)
        pads_module.publish_devices(self.root, PATHS)
        self.assertEqual(elsewhere.read_text(), "keep")
        self.assertFalse((self.root / "devices.json").is_symlink())
        self.assertEqual(json.loads((self.root / "devices.json").read_text()), PATHS)

    def test_a_link_at_the_provisional_name_is_removed_not_followed(self):
        elsewhere = self.root / "elsewhere"
        elsewhere.write_text("keep")
        (self.root / f".devices.json.{os.getpid()}.tmp").symlink_to(elsewhere)
        pads_module.publish_devices(self.root, PATHS)
        self.assertEqual(elsewhere.read_text(), "keep")
        self.assertEqual(self.names(), ["devices.json", "elsewhere"])

    def test_a_failed_write_leaves_neither_devices_json_nor_its_provisional(self):
        # The twin is the first test: the same call, written, leaves devices.json only.
        with (
            patch.object(pads_module.json, "dumps", side_effect=OSError("disque plein")),
            self.assertRaisesRegex(OSError, "disque plein"),
        ):
            pads_module.publish_devices(self.root, PATHS)
        self.assertEqual(self.names(), [])


if __name__ == "__main__":
    unittest.main()

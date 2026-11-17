"""Tests: Charakterauswahl fürs Maskottchen (charaktere.py)."""

from pathlib import Path
import tempfile
import unittest
from unittest import mock

from jobpilot import charaktere


class CharakterTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.extra = Path(tempfile.mkdtemp())
        (self.extra / "Wolfi.vrm").write_bytes(b"glTF" + b"\0" * 16)
        patches = [mock.patch.object(charaktere, "FOLDER", self.folder / "Charaktere"),
                   mock.patch.object(charaktere, "EXTRA", [self.extra])]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_list_and_current(self):
        names = [c["name"] for c in charaktere.available()]
        self.assertEqual(names, ["Wölfchen (gezeichnet)", "Lobo-Chan"])          # Wolfi.vrm = Lobo-Chan
        lobo = charaktere.available()[1]
        self.assertEqual(charaktere.current({"character": lobo["id"]})["name"], "Lobo-Chan")
        # gelöschte Datei: zurück zu Wölfchen
        self.assertEqual(charaktere.current({"character": "vrm:/weg/da.vrm"})["id"], charaktere.WOELFCHEN)

    def test_add_checks_file(self):
        bad = self.extra / "kaputt.vrm"
        bad.write_bytes(b"nope")
        with self.assertRaisesRegex(ValueError, "kein gültiges VRM"):
            charaktere.add(bad)
        with self.assertRaisesRegex(ValueError, "VRM-Datei"):
            charaktere.add(self.extra / "bild.png")
        good = self.extra / "Neko_Chan.vrm"
        good.write_bytes(b"glTF" + b"\0" * 8)
        added = charaktere.add(good)
        self.assertEqual(added["name"], "Neko Chan")
        self.assertTrue((self.folder / "Charaktere" / "Neko_Chan.vrm").is_file())


if __name__ == "__main__":
    unittest.main()

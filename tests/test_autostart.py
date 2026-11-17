"""Autostart-Eintrag: anlegen, aktualisieren, entfernen – fremde Dateien bleiben unberührt."""

from pathlib import Path
import tempfile
import unittest

from jobpilot import autostart


class AutostartTests(unittest.TestCase):
    def test_sync(self):
        entry = Path(tempfile.mkdtemp()) / "autostart" / "de.skye.Jobpilot.desktop"
        autostart.sync(True, True, entry)
        self.assertIn("--hintergrund", entry.read_text())
        autostart.sync(True, False, entry)                     # Einstellung geändert -> aktualisiert
        self.assertNotIn("--hintergrund", entry.read_text())
        autostart.sync(False, False, entry)
        self.assertFalse(entry.exists())

    def test_foreign_file_is_left_alone(self):
        entry = Path(tempfile.mkdtemp()) / "de.skye.Jobpilot.desktop"
        entry.write_text("[Desktop Entry]\nExec=etwas-anderes\n")
        autostart.sync(False, True, entry)
        self.assertTrue(entry.exists())
        autostart.sync(True, True, entry)
        self.assertIn("etwas-anderes", entry.read_text())


if __name__ == "__main__":
    unittest.main()

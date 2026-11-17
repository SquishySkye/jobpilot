"""Datenhaltung: Migration alter Daten und begrenzte Sicherungen."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from jobpilot import storage


class StorageTests(unittest.TestCase):
    def test_migrates_version_1(self):
        directory = Path(tempfile.mkdtemp())
        (directory / "data").mkdir()
        old = {"schema_version": 1, "profile": {"name": "Alt"}, "settings": {"allowed_recipients": "a@b.de"},
               "jobs": [{"id": "1", "status": "Neu"}], "history": []}
        (directory / "data" / "state.json").write_text(json.dumps(old))
        store = storage.Store(directory / "data", directory / "backup")
        data = store.snapshot()
        self.assertEqual(data["schema_version"], 2)
        self.assertEqual(data["profile"]["name"], "Alt")
        self.assertEqual(data["settings"]["send_mode"], "approval")
        self.assertTrue(data["jobs"][0]["description_loaded"])

    def test_unknown_version_is_rejected(self):
        directory = Path(tempfile.mkdtemp())
        (directory / "data").mkdir()
        (directory / "data" / "state.json").write_text(json.dumps({"schema_version": 99}))
        with self.assertRaises(ValueError):
            storage.Store(directory / "data", directory / "backup")

    def test_backups_are_limited(self):
        directory = Path(tempfile.mkdtemp())
        store = storage.Store(directory / "data", directory / "backup")
        # Abstand 0: jede Änderung sichert, damit die Begrenzung greift
        with mock.patch.object(storage, "MAX_BACKUPS", 3), mock.patch.object(storage, "BACKUP_INTERVAL", 0):
            for index in range(6):
                store.log(f"Eintrag {index}")
        self.assertEqual(len(list((directory / "backup").glob("state-*.json"))), 3)

    def test_backups_are_spaced(self):
        """Viele Änderungen kurz hintereinander: nur eine Sicherung, Daten trotzdem vollständig."""
        directory = Path(tempfile.mkdtemp())
        store = storage.Store(directory / "data", directory / "backup")
        for index in range(5):
            store.log(f"Eintrag {index}")
        self.assertEqual(len(list((directory / "backup").glob("state-*.json"))), 1)
        self.assertEqual(len(storage.Store(directory / "data", directory / "backup").snapshot()["history"]), 5)

    def test_job_copy_is_independent(self):
        directory = Path(tempfile.mkdtemp())
        store = storage.Store(directory / "data", directory / "backup")
        store.change(lambda data: data["jobs"].append({"id": "x", "status": "Neu"}))
        store.job("x")["status"] = "verändert"
        self.assertEqual(store.job("x")["status"], "Neu")
        with self.assertRaises(ValueError):
            store.job("fehlt")


if __name__ == "__main__":
    unittest.main()

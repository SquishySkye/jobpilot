"""Private lokale Daten, atomare Schreibvorgänge und versionierte Sicherungen."""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time

SCHEMA_VERSION = 2
MAX_BACKUPS = 100          # ältere Datensicherungen werden gelöscht
# Höchstens so oft (s) eine Sicherung schreiben. Früher entstand bei JEDER Änderung eine Kopie des
# ganzen Zustands (mehrere MB) – bei einem Suchlauf Dutzende in wenigen Sekunden, und die 100
# Sicherungen deckten dann nur noch Minuten ab. Mit Abstand reichen sie über Stunden zurück.
BACKUP_INTERVAL = 120


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def local_time(stamp: str) -> str:
    """ISO-Zeitstempel (UTC) als lokale Uhrzeit für die Anzeige."""
    try:
        return datetime.fromisoformat(stamp).astimezone().strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return stamp[:16]


def defaults() -> dict:
    return {
        "profile": {"name": "", "email": "", "phone": "", "street": "", "city": "",
                    "summary": "", "skills": "",
                    # Vorlieben für Vorstellungsgespräche (termine.py): Wochentage 0=Mo, Uhrzeit,
                    # Dauer, Vorbereitung, Puffer, Anreise (auto/oepnv/rad/fixed), Vorlauf in Stunden
                    "interview_days": [0, 1, 2, 3, 4], "interview_from": 9, "interview_to": 16,
                    "interview_minutes": 60, "prep_minutes": 60, "buffer_minutes": 15,
                    "travel_mode": "auto", "travel_fixed": 30, "notice_hours": 24},
        "search": {"terms": "", "location": "", "radius": 25, "offer_type": "arbeit",
                   "sources": ["ba", "arbeitnow"], "at_region": "", "remote_only": False,
                   "required": "", "excluded": "", "pages": 3},
        "settings": {"model": "gemma3:4b", "min_score": 75, "daily_limit": 3,
                     # Leveling (fortschritt.py): Tagesziel (≤ Limit) und Erinnerung am Nachmittag
                     "daily_goal": 3, "reminder": True, "reminder_hour": 16, "reminded_on": "",
                     # kleines Wolf-Maskottchen, das auf dem Desktop erinnert/informiert (maskottchen.py)
                     "mascot": True, "mascot_app": True,     # Desktop / im Programmfenster
                     "character": "woelfchen",                # oder "vrm:<Pfad>" (charaktere.py)
                     "interval_minutes": 120, "auto_enabled": False,
                     # "approval": Automatik bereitet vor, du gibst frei; "automatic": sendet selbst
                     "send_mode": "approval", "draft_style": "template", "auto_ai_text": False,
                     "letter_pdf": True,
                     "smtp_host": "", "smtp_port": 465, "smtp_user": "", "smtp_security": "SSL",
                     # Antworten im Postfach suchen (postfach.py); Passwort optional im Schlüsselbund
                     "imap_host": "", "imap_port": 993, "keyring": False, "mail_check": True,
                     "mail_checked_at": "",
                     # Google Kalender + automatische Terminabstimmung (aus, bis du es einschaltest)
                     "google_client_id": "", "google_client_secret": "", "google_connected": False,
                     "auto_schedule": False, "auto_offer_reply": False,
                     # vor jeder automatischen Antwort nachfragen (Standard an); Einwilligung mit Datum
                     "confirm_auto_reply": True, "auto_reply_consent": "",
                     # beim Anmelden starten (autostart.py); im Hintergrund = ohne Fenster,
                     # Schließen versteckt nur (Beenden: Strg+Q)
                     "autostart": True, "start_hidden": True,
                     "attachments": [], "template_confirmed": False,
                     # hochgeladene Bewerbungsunterlagen (siehe documents.py)
                     "documents": {"cover": "", "cover_mode": "generate", "cv": "", "letter": "",
                                   "certificates": [], "photo": "", "package": "single",
                                   # komplette Bewerbung als Designvorlage (vorlage.py)
                                   "application": "", "application_pdf": "", "application_fields": {}}},
        "template": "Sehr geehrte Damen und Herren,\n\n"
                    "hiermit bewerbe ich mich bei {firma} als {stelle}.\n\n"
                    "{profil}\n\n"
                    "Über die Einladung zu einem persönlichen Gespräch freue ich mich.\n\n"
                    "Mit freundlichen Grüßen\n{name}",
        "jobs": [], "history": [], "last_search": "", "schema_version": SCHEMA_VERSION,
    }


def migrate(loaded: dict) -> dict:
    """Ältere Datenstände auf die aktuelle Version bringen (nichts geht verloren)."""
    version = loaded.get("schema_version")
    if version == 1:
        # Version 1 hatte eine Empfänger-Freigabeliste; die Automatik prüft jetzt den
        # Versandmodus. Die Liste bleibt als Notiz erhalten, wird aber nicht mehr benötigt.
        loaded.setdefault("settings", {}).setdefault("send_mode", "approval")
        for job in loaded.get("jobs", []):
            job.setdefault("description_loaded", True)
        loaded["schema_version"] = version = 2
    if version != SCHEMA_VERSION:
        raise ValueError("Unbekannte Datenversion. Bestehende Daten bleiben unverändert.")
    return loaded


class Store:
    """Ein Prozess hält die Daten; Leser erhalten stets unabhängige Kopien."""

    def __init__(self, directory: Path | None = None, backups: Path | None = None):
        self.directory = directory or Path.home() / "Coding/Dateien/jobpilot"
        self.backups = backups or Path.home() / "Coding/Backups/jobpilot/data"
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.directory / "state.json"
        self.lock = threading.RLock()
        self.last_backup = 0.0         # monotone Zeit der letzten Sicherung (0 = noch keine)
        self.data = defaults()
        if self.path.exists():
            loaded = migrate(json.loads(self.path.read_text(encoding="utf-8")))
            for key, value in loaded.items():
                if key in ("profile", "search", "settings"):
                    self.data[key].update(value)
                else:
                    self.data[key] = value

    def snapshot(self) -> dict:
        with self.lock:
            return copy.deepcopy(self.data)

    def section(self, name: str) -> dict:
        """Kopie nur eines Bereichs (z. B. "settings", "profile"). Viel billiger als snapshot():
        Der ganze Zustand mit allen Stellen ist mehrere MB groß (deepcopy ~4 ms), die
        Einstellungen nur ein paar KB."""
        with self.lock:
            return copy.deepcopy(self.data[name])

    def job(self, job_id: str) -> dict:
        """Kopie einer einzelnen Stelle – statt get_job(snapshot(), …), das jedes Mal alle Stellen
        kopierte, nur um eine davon zu lesen."""
        with self.lock:
            return copy.deepcopy(get_job(self.data, job_id))

    def setting(self, key: str, default=None):
        """Einzelne Einstellung lesen – für Aufrufe in jedem Bild (Maskottchen-Takt).
        Kopiert nur, wenn der Wert veränderlich ist (dict/list), damit niemand die Daten verändert."""
        with self.lock:
            value = self.data["settings"].get(key, default)
            return copy.deepcopy(value) if isinstance(value, (dict, list)) else value

    def change(self, function):
        """Schreibt erst eine Sicherung, dann eine vollständige neue Version."""
        with self.lock:
            candidate = copy.deepcopy(self.data)
            result = function(candidate)
            due = MAX_BACKUPS > 0 and (not self.last_backup
                                       or time.monotonic() - self.last_backup >= BACKUP_INTERVAL)
            if self.path.exists() and due:
                self.last_backup = time.monotonic()
                self.backups.mkdir(parents=True, exist_ok=True, mode=0o700)
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
                shutil.copy2(self.path, self.backups / f"state-{stamp}.json")
                self._prune_backups()
            fd, temporary = tempfile.mkstemp(prefix=".state-", dir=self.directory)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as output:
                    json.dump(candidate, output, ensure_ascii=False, indent=2)
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(temporary, self.path)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            self.data = candidate
            return result

    def _prune_backups(self):
        # Zeitstempel im Namen sortieren chronologisch; nur die neuesten MAX_BACKUPS behalten.
        backups = sorted(self.backups.glob("state-*.json"))
        for old in backups[:-MAX_BACKUPS]:
            old.unlink(missing_ok=True)

    def log(self, message: str):
        self.change(lambda data: data["history"].append({"time": now(), "message": message}))


def get_job(data: dict, job_id: str) -> dict:
    for job in data["jobs"]:
        if job["id"] == job_id:
            return job
    raise ValueError("Diese Stelle ist nicht mehr vorhanden.")

"""Autostart bei der Anmeldung (XDG-Autostart, von systemd/niri-Sitzung ausgewertet).

Jobpilot legt dafür ~/.config/autostart/de.skye.Jobpilot.desktop an. Die Datei trägt die
Markierung X-Jobpilot-Autostart, damit Jobpilot nur seine eigene Datei ändert oder löscht.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENTRY = Path.home() / ".config/autostart/de.skye.Jobpilot.desktop"
MARK = "X-Jobpilot-Autostart=true"


def content(hidden: bool) -> str:
    command = f"{ROOT / 'start.sh'}" + (" --hintergrund" if hidden else "")
    return ("[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Jobpilot\n"
            "Comment=Jobsuche und Bewerbungen – prüft beim Anmelden auf Antworten\n"
            f"Exec={command}\n"
            "Icon=de.skye.Jobpilot\n"
            "Terminal=false\n"
            "X-GNOME-Autostart-enabled=true\n"
            f"{MARK}\n")


def sync(enabled: bool, hidden: bool, entry: Path = ENTRY):
    """Autostart-Datei passend zur Einstellung anlegen, aktualisieren oder entfernen.
    Eine fremde Datei gleichen Namens (ohne Markierung) bleibt unangetastet."""
    if entry.exists() and MARK not in entry.read_text(encoding="utf-8", errors="replace"):
        return
    if enabled:
        wanted = content(hidden)
        if not entry.exists() or entry.read_text(encoding="utf-8") != wanted:
            entry.parent.mkdir(parents=True, exist_ok=True)
            entry.write_text(wanted, encoding="utf-8")
    elif entry.exists():
        entry.unlink()

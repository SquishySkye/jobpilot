"""App-Passwort im System-Schlüsselbund (Secret Service: GNOME Keyring / KWallet).

Nur wenn die Nutzerin/der Nutzer es in den Einstellungen einschaltet. Das Passwort steht nie
in state.json oder einer anderen Datei von Jobpilot; der Schlüsselbund ist verschlüsselt und
wird mit der Anmeldung entsperrt. Dadurch kann Jobpilot beim Start ohne Eingabe ins Postfach
schauen. Ausschalten löscht den Eintrag wieder.
"""

from __future__ import annotations

import gi

gi.require_version("Secret", "1")
from gi.repository import Secret  # noqa: E402

SCHEMA = Secret.Schema.new("de.skye.Jobpilot.Mail", Secret.SchemaFlags.NONE,
                           {"server": Secret.SchemaAttributeType.STRING,
                            "user": Secret.SchemaAttributeType.STRING})


def _attributes(server: str, user: str) -> dict:
    return {"server": server.strip().lower(), "user": user.strip().lower()}


def load(server: str, user: str) -> str:
    """Gespeichertes Passwort oder "" (auch wenn kein Schlüsselbund erreichbar ist)."""
    if not server.strip() or not user.strip():
        return ""
    try:
        return Secret.password_lookup_sync(SCHEMA, _attributes(server, user), None) or ""
    except Exception:
        return ""


def save(server: str, user: str, password: str):
    if not server.strip() or not user.strip() or not password:
        raise ValueError("Server, Benutzername und App-Passwort werden zum Speichern benötigt.")
    Secret.password_store_sync(SCHEMA, _attributes(server, user), Secret.COLLECTION_DEFAULT,
                               f"Jobpilot – E-Mail {user}", password, None)


def delete(server: str, user: str):
    try:
        Secret.password_clear_sync(SCHEMA, _attributes(server, user), None)
    except Exception:
        pass

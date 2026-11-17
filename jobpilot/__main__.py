"""Start und lesender Verbindungstest; das Kommando verschickt keine Testbewerbung."""

import argparse
import fcntl
import json
from pathlib import Path
import sys
import tempfile

from .sources import BA_BASE, BA_HEADERS, request_json
from .storage import Store


def main():
    parser = argparse.ArgumentParser(description="Jobpilot – lokale Bewerbungsassistenz")
    parser.add_argument("--check-services", action="store_true", help="Jobbörsen und Ollama lesend prüfen")
    parser.add_argument("--smoke", action="store_true", help="GUI kurz mit temporären leeren Daten öffnen")
    parser.add_argument("--hintergrund", action="store_true",
                        help="ohne Fenster starten (Autostart); Postfach/Termine laufen weiter")
    arguments = parser.parse_args()
    if arguments.check_services:
        result = {}
        failed = False
        checks = (("Bundesagentur", BA_BASE + "/pc/v6/jobs?was=Kaufmann&size=1", BA_HEADERS),
                  ("Arbeitnow", "https://www.arbeitnow.com/api/job-board-api?page=1", None),
                  ("Ollama", "http://127.0.0.1:11434/api/tags", None))
        for name, url, headers in checks:
            try:
                data = request_json(url, headers=headers)
                if name == "Bundesagentur":
                    result[name] = {"anzeigen_gesamt": data.get("maxErgebnisse")}
                elif name == "Arbeitnow":
                    result[name] = {"anzeigen": len(data["data"])}
                else:
                    result[name] = {"modelle": [model["name"] for model in data["models"]]}
            except Exception as error:
                result[name] = {"fehler": str(error)}
                failed = True
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(failed)
    from .gui import Application
    if arguments.smoke:
        with tempfile.TemporaryDirectory(prefix="jobpilot-smoke-") as directory:
            return Application(Store(Path(directory) / "data", Path(directory) / "backup"), smoke=True).run([sys.argv[0]])
    store = Store()
    # flock verhindert konkurrierende Timer/Versandvorgänge in zwei Prozessen.
    with (store.directory / "instance.lock").open("a") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            # Läuft schon (z. B. im Hintergrund): Fenster der laufenden Instanz nach vorn holen
            app = Application(store)
            app.register(None)
            if app.get_is_remote():
                app.activate()
                return 0
            print("Jobpilot läuft bereits.", file=sys.stderr)
            return 1
        return Application(store, hidden=arguments.hintergrund).run([sys.argv[0]])


if __name__ == "__main__":
    raise SystemExit(main())

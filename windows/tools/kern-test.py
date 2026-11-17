"""Prüft die gebaute jobpilot-kern.exe: starten, Port lesen, Status und Assistentin abfragen, beenden."""

import json
import subprocess
import sys
import tempfile
from urllib.request import Request, urlopen

# Die Windows-Konsole ist cp1252; Antworten der Assistentin enthalten Emojis
sys.stdout.reconfigure(encoding="utf-8")
exe = sys.argv[1]
with tempfile.TemporaryDirectory() as home:
    process = subprocess.Popen([exe, "--token", "test", "--daten", home], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, text=True, encoding="utf-8")
    port = json.loads(process.stdout.readline())["port"]

    def call(name, body=None):
        request = Request(f"http://127.0.0.1:{port}/api/{name}", headers={"X-Jobpilot-Token": "test"},
                          data=None if body is None else json.dumps(body).encode())
        with urlopen(request, timeout=30) as response:
            answer = json.loads(response.read())
        assert answer["ok"], answer
        return answer["result"]

    print("Status:", call("status")["version"])
    print("Plan:", call("plan")["text"].splitlines()[0])
    print("Antwort:", call("ask", {"text": "Hallo"})["text"])
    print("Einstellungen:", list(call("settings")["choices"]))
    # Speichern muss ankommen (0.5.0: unter Windows ging jedes Speichern verloren)
    call("settings", {"search": {"terms": "Elektriker"}})
    assert call("settings")["search"]["terms"] == "Elektriker", "Speichern kam nicht an"
    print("Speichern: ok")
    process.stdin.close()                 # Kern beendet sich, wenn stdin schließt
    process.wait(timeout=15)
    print("Kern beendet mit", process.returncode)
    sys.exit(process.returncode)

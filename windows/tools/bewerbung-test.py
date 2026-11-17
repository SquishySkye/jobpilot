"""Bewerbungstest: erstellt mit dem gebauten Kern komplette Bewerbungen und prüft, ob sie stimmen.

Aufruf: python bewerbung-test.py <jobpilot-kern(.exe)> <Ausgabeordner>
Läuft mit Wegwerf-Daten, ohne KI (Vorlage mit Platzhaltern) und ohne Versand. Vier Fälle decken
Deutschland/Österreich in beide Richtungen ab. Geprüft wird in der fertigen PDF-Mappe:
  • Absender (Name, Anschrift) und Datum mit Wohnort
  • Anschriftfeld: Firma, Straße, PLZ Ort – Land nur bei Post ins Ausland
  • Betreff „Bewerbung als …“, Text aus der Vorlage mit Firma und Stelle eingesetzt
  • keine übrig gebliebenen Platzhalter ({firma} …), Lebenslauf als zweite Seite in der Mappe
  • Einzeldateien (Anschreiben / Lebenslauf) für Portale
Alle Seiten landen als PNG im Ausgabeordner, damit ein Mensch sie ansehen kann.
"""

from datetime import date
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.request import Request, urlopen

import pymupdf

sys.stdout.reconfigure(encoding="utf-8")       # Windows-Konsole ist cp1252
KERN, OUT = sys.argv[1], Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)

TEMPLATE = ("Sehr geehrte Damen und Herren,\n\n"
            "mit großem Interesse habe ich Ihre Anzeige als {stelle} gelesen und bewerbe mich hiermit bei {firma} "
            "in {ort}.\n\n{profil}\n\nÜber eine Einladung zu einem persönlichen Gespräch freue ich mich sehr.\n\n"
            "Mit freundlichen Grüßen\n{name}")
SUMMARY = "Ich bin gelernter Elektriker mit fünf Jahren Erfahrung in Gebäudetechnik und Schaltschrankbau."

# (Name, Bewerber/in, Stelle, Firmenanschrift, erwartete Länderzeile oder None)
CASES = [
    ("de-nach-de", {"name": "Max Muster", "street": "Hauptstraße 5", "city": "90402 Nürnberg", "country": "DE"},
     ("Elektriker (m/w/d)", "Muster Elektro GmbH", "München"), ("Industriestraße 12", "80331 München"), None),
    ("at-nach-at", {"name": "Anna Beispiel", "street": "Herrengasse 3", "city": "8010 Graz", "country": "AT"},
     ("Elektrotechniker/in", "Alpen Technik GmbH", "Wien"), ("Mariahilfer Straße 99", "1060 Wien"), None),
    ("at-nach-de", {"name": "Anna Beispiel", "street": "Herrengasse 3", "city": "8010 Graz", "country": "AT"},
     ("Servicetechniker", "Bayern Service AG", "Rosenheim"), ("Bahnhofstraße 1", "83022 Rosenheim"), "Deutschland"),
    ("de-nach-at", {"name": "Max Muster", "street": "Hauptstraße 5", "city": "90402 Nürnberg", "country": "DE"},
     ("Monteur", "Tirol Montage GmbH", "Innsbruck"), ("Museumstraße 20", "6020 Innsbruck"), "Österreich"),
]

failures = []


def check(case: str, ok: bool, what: str):
    print(f"  {'OK    ' if ok else 'FEHLER'} {what}")
    if not ok:
        failures.append(f"{case}: {what}")


def make_cv(folder: Path) -> Path:
    """Einseitiger Lebenslauf als PDF (Anlage der Mappe)."""
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 90), "Lebenslauf", fontsize=20)
    page.insert_text((72, 130), "2019–2024 Elektriker, Beispielfirma", fontsize=11)
    path = folder / "lebenslauf.pdf"
    document.save(path)
    return path


with tempfile.TemporaryDirectory() as home:
    process = subprocess.Popen([KERN, "--token", "test", "--daten", home], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, text=True, encoding="utf-8")
    port = json.loads(process.stdout.readline())["port"]

    def call(name, body=None):
        request = Request(f"http://127.0.0.1:{port}/api/{name}", headers={"X-Jobpilot-Token": "test"},
                          data=None if body is None else json.dumps(body).encode())
        with urlopen(request, timeout=120) as response:
            answer = json.loads(response.read())
        if not answer["ok"]:
            raise RuntimeError(f"{name}: {answer['error']}")
        return answer["result"]

    call("document", {"kind": "cv", "path": str(make_cv(Path(home)))})
    for case, profile, (title, company, place), (street, postcode_city), country_line in CASES:
        print(f"\n== {case}: {profile['city']} -> {company}, {postcode_city}")
        call("settings", {"profile": {**profile, "email": "test@example.org", "phone": "0123 456789",
                                      "summary": SUMMARY}, "template": TEMPLATE})
        job_id = call("manual", {"title": title, "company": company, "location": place,
                                 "description": f"Wir suchen eine/n {title}. Das Mindestentgelt beträgt "
                                                "2.800,00 EUR brutto pro Monat. Bewerbung an jobs@example.org"})
        call("address", {"id": job_id, "street": street, "place": postcode_city})
        call("prepare", {"id": job_id})
        call("draft", {"id": job_id, "approved": True, "recipient": "jobs@example.org", "recipient_confirmed": True})
        files = call("export", {"id": job_id})
        package = Path(files[1])
        with pymupdf.open(package) as document:
            pages = document.page_count
            letter = document[0].get_text()
            for index, page in enumerate(document, 1):
                page.get_pixmap(dpi=80).save(OUT / f"{case}-seite{index}.png")
        lines = [line.strip() for line in letter.splitlines() if line.strip()]
        today = date.today().strftime("%d.%m.%Y")
        home_town = profile["city"].split(" ", 1)[1]

        check(case, pages == 2, f"Mappe hat 2 Seiten (Anschreiben + Lebenslauf): {pages}")
        check(case, profile["name"] in letter and profile["street"] in letter, "Absender mit Name und Anschrift")
        check(case, f"{home_town}, {today}" in letter, f"Datumszeile „{home_town}, {today}“")
        for part in (company, street, postcode_city):
            check(case, part in lines, f"Anschriftfeld enthält „{part}“")
        if country_line:
            check(case, country_line in lines, f"Länderzeile „{country_line}“ (Post ins Ausland)")
        else:
            check(case, "Deutschland" not in lines and "Österreich" not in lines, "keine Länderzeile (Inland)")
        subject_ok = f"Bewerbung als {title}" in letter
        check(case, subject_ok, f"Betreff „Bewerbung als {title}“")
        if not subject_ok:
            # Zur Fehlersuche: so liest ein Bewerbermanagementsystem die Zeilen aus der PDF
            for line in letter.splitlines():
                if title.split()[0] in line:
                    print("      gelesen:", repr(line), [hex(ord(c)) for c in line if not c.isalnum() and c != " "])
        check(case, company in letter.replace("\n", " ") and title in letter, "Firma und Stelle im Text eingesetzt")
        check(case, "fünf Jahren Erfahrung" in letter.replace("\n", " "), "Profiltext ({profil}) eingesetzt")
        check(case, "{" not in letter and "}" not in letter, "keine übrig gebliebenen Platzhalter")
        check(case, any(Path(f).name.startswith("Lebenslauf_") for f in files), "Einzeldatei Lebenslauf für Portale")
        check(case, "2.800 € brutto/Monat" in call("job?id=" + job_id)["salary"], "Gehalt aus der Anzeige erkannt")

    process.stdin.close()
    process.wait(timeout=15)

print("\n" + ("ALLES OK" if not failures else "FEHLER:\n" + "\n".join(failures)))
sys.exit(1 if failures else 0)

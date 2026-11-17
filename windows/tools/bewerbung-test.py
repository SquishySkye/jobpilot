"""Bewerbungstest: erstellt mit dem gebauten Kern komplette Bewerbungen und prüft, ob sie stimmen.

Aufruf: python bewerbung-test.py <jobpilot-kern(.exe)> <Ausgabeordner>
Läuft mit Wegwerf-Daten, ohne KI (Vorlage mit Platzhaltern) und ohne Versand. Vier Fälle decken
Deutschland/Österreich in beide Richtungen ab. Geprüft wird in der fertigen PDF-Mappe:
  • Absender (Name, Anschrift) und Datum mit Wohnort
  • Anschriftfeld: Firma, Straße, PLZ Ort – Land nur bei Post ins Ausland, in GROSSBUCHSTABEN (DIN 5008)
  • Datum nach Zielland: Deutschland „17.11.2026“, Österreich „17. November 2026“ (Jänner)
  • Betreff „Bewerbung als …“, Text aus der Vorlage mit Firma und Stelle eingesetzt
  • keine übrig gebliebenen Platzhalter ({firma} …), Lebenslauf als zweite Seite in der Mappe
  • Einzeldateien (Anschreiben / Lebenslauf) für Portale
Alle Seiten landen als PNG im Ausgabeordner, damit ein Mensch sie ansehen kann.
"""

from datetime import date

MONTHS_AT = ["Jänner", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
             "November", "Dezember"]
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, urlopen

import pymupdf

sys.stdout.reconfigure(encoding="utf-8")       # Windows-Konsole ist cp1252
sys.stdout.reconfigure(line_buffering=True)   # Ausgaben sofort ins CI-Protokoll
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
     ("Servicetechniker", "Bayern Service AG", "Rosenheim"), ("Bahnhofstraße 1", "83022 Rosenheim"), "DEUTSCHLAND"),
    ("de-nach-at", {"name": "Max Muster", "street": "Hauptstraße 5", "city": "90402 Nürnberg", "country": "DE"},
     ("Monteur", "Tirol Montage GmbH", "Innsbruck"), ("Museumstraße 20", "6020 Innsbruck"), "ÖSTERREICH"),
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


def sample_application(folder: Path) -> Path:
    """Eigene Bewerbung im eigenen Design (wie aus Word exportiert): Deckblatt, Anschreiben an eine alte Firma, Lebenslauf."""
    blue = (0.12, 0.3, 0.47)
    document = pymupdf.open()
    cover = document.new_page()
    cover.draw_rect(pymupdf.Rect(0, 0, cover.rect.width, 30), color=None, fill=blue)
    cover.insert_text((200, 200), "BEWERBUNG", fontsize=30, color=blue)
    cover.insert_text((200, 240), "als Industriemechaniker (m/w/d)", fontsize=14)
    cover.insert_text((200, 262), "bei der Alte Maschinenbau GmbH", fontsize=12)
    letter = document.new_page()
    for x, y, text, size in [(72, 60, "Max Muster", 16), (72, 80, "Weg 1 · 90402 Nürnberg · max@example.de", 8),
                             (72, 140, "Alte Maschinenbau GmbH", 11), (72, 155, "Industriestraße 5", 11),
                             (72, 170, "70173 Stuttgart", 11), (430, 230, "Nürnberg, 14.09.2026", 11),
                             (72, 265, "Bewerbung als Industriemechaniker (m/w/d)", 12),
                             (72, 300, "Sehr geehrte Damen und Herren,", 11),
                             (72, 328, "die Alte Maschinenbau GmbH steht für Präzision.", 11),
                             (72, 356, "Über ein Gespräch freue ich mich.", 11),
                             (72, 384, "Mit freundlichen Grüßen", 11), (72, 430, "Max Muster", 11)]:
        letter.insert_text((x, y), text, fontsize=size)
    cv = document.new_page()
    cv.insert_text((72, 80), "Lebenslauf", fontsize=22, color=blue)
    cv.insert_text((72, 120), "2018-2021 Ausbildung, Beispielwerk AG", fontsize=11)
    path = folder / "Meine Bewerbung.pdf"
    document.save(path)
    return path


def sample_word(folder: Path) -> Path:
    """Dieselbe Bewerbung als Word-Datei (der häufigste Fall bei echten Nutzern): Upload geht über LibreOffice."""
    import docx
    from docx.enum.text import WD_BREAK
    document = docx.Document()
    document.add_paragraph("BEWERBUNG")
    document.add_paragraph("als Industriemechaniker (m/w/d) bei der Alte Maschinenbau GmbH")
    document.paragraphs[-1].add_run().add_break(WD_BREAK.PAGE)
    for text in ["Max Muster", "Weg 1 · 90402 Nürnberg", "", "Alte Maschinenbau GmbH", "Industriestraße 5",
                 "70173 Stuttgart", "", "Nürnberg, 14.09.2026", "", "Bewerbung als Industriemechaniker (m/w/d)", "",
                 "Sehr geehrte Damen und Herren,", "die Alte Maschinenbau GmbH steht für Präzision.",
                 "Über ein Gespräch freue ich mich.", "Mit freundlichen Grüßen", "Max Muster"]:
        document.add_paragraph(text)
    document.paragraphs[-1].add_run().add_break(WD_BREAK.PAGE)
    document.add_paragraph("Lebenslauf")
    document.add_paragraph("2018-2021 Ausbildung, Beispielwerk AG")
    path = folder / "Meine Bewerbung.docx"
    document.save(path)
    return path


with tempfile.TemporaryDirectory() as home:
    process = subprocess.Popen([KERN, "--token", "test", "--daten", home], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, text=True, encoding="utf-8")
    port = json.loads(process.stdout.readline())["port"]

    def call(name, body=None):
        request = Request(f"http://127.0.0.1:{port}/api/{name}", headers={"X-Jobpilot-Token": "test"},
                          data=None if body is None else json.dumps(body).encode())
        started = time.monotonic()
        with urlopen(request, timeout=300) as response:
            answer = json.loads(response.read())
        # Langsame Aufrufe melden: so sieht man im CI-Protokoll, wo die Zeit bleibt
        if time.monotonic() - started > 10:
            print(f"  (Aufruf {name.split('?')[0]} dauerte {time.monotonic() - started:.0f} s)", flush=True)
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
        # Datum nach dem Standard des ZIELLANDS: Österreich ausgeschrieben (ÖNORM-üblich), Deutschland numerisch
        day = date.today()
        target_at = len(postcode_city.split()[0]) == 4
        today = f"{day.day}. {MONTHS_AT[day.month - 1]} {day.year}" if target_at else day.strftime("%d.%m.%Y")
        home_town = profile["city"].split(" ", 1)[1]

        check(case, pages == 2, f"Mappe hat 2 Seiten (Anschreiben + Lebenslauf): {pages}")
        check(case, profile["name"] in letter and profile["street"] in letter, "Absender mit Name und Anschrift")
        check(case, f"{home_town}, {today}" in letter, f"Datumszeile nach Zielland „{home_town}, {today}“")
        for part in (company, street, postcode_city):
            check(case, part in lines, f"Anschriftfeld enthält „{part}“")
        if country_line:
            check(case, country_line in lines, f"Länderzeile „{country_line}“ (Post ins Ausland)")
        else:
            check(case, "DEUTSCHLAND" not in lines and "ÖSTERREICH" not in lines, "keine Länderzeile (Inland)")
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
        check(case, letter.count("Mit freundlichen Grüßen") == 1, "Grußformel genau einmal")
        check(case, any(Path(f).name.startswith("Lebenslauf_") for f in files), "Einzeldatei Lebenslauf für Portale")
        check(case, "2.800 € brutto/Monat" in call("job?id=" + job_id)["salary"], "Gehalt aus der Anzeige erkannt")

    # --- Komplette eigene Bewerbung als Vorlage: Design bleibt, Firma/Stelle/Datum/Anschrift je Zielland ---
    print("\n== Komplette Bewerbung als Vorlage")
    call("remove_document", {"kind": "cv"})
    call("settings", {"profile": {"name": "Max Muster", "street": "Weg 1", "city": "90402 Nürnberg", "country": "DE",
                                  "email": "max@example.de"}, "template": ""})
    template = sample_application(Path(home))
    print("  Hochladen:", call("document", {"kind": "application", "path": str(template)}))
    info = call("documents")["application"]
    check("vorlage", info["company"] == "Alte Maschinenbau GmbH", f"alte Firma erkannt: {info['company']!r}")
    check("vorlage", info["roles"] == ["cover", "letter", "cv"], f"Seiten erkannt: {info['roles']}")
    for case, (title, company, place), (street, postcode_city), target_at in [
            ("vorlage-de", ("Mechatroniker (m/w/d)", "Neue Technik AG", "Augsburg"), ("Werkstraße 3", "86150 Augsburg"), False),
            ("vorlage-at", ("Mechatroniker (m/w/d)", "Donau Anlagen GmbH", "Linz"), ("Hafenstraße 8", "4020 Linz"), True)]:
        print(f"\n== {case}: {company}, {postcode_city}")
        job_id = call("manual", {"title": title, "company": company, "location": place,
                                 "description": f"Wir suchen {title} für unsere Anlagen."})
        call("address", {"id": job_id, "street": street, "place": postcode_city})
        call("prepare", {"id": job_id, "ai": True})          # ohne Ollama: nur sichere Ersetzungen
        call("draft", {"id": job_id, "approved": True, "recipient": "jobs@example.org", "recipient_confirmed": True})
        files = call("export", {"id": job_id})
        with pymupdf.open(Path(files[1])) as document:
            pages = [page.get_text() for page in document]
            for index, page in enumerate(document, 1):
                page.get_pixmap(dpi=80).save(OUT / f"{case}-seite{index}.png")
        day = date.today()
        expected_date = day.strftime("%d.%m.%Y")     # Vorlage hat „14.09.2026“: ihr Format bleibt
        flat = [" ".join(text.split()) for text in pages]
        check(case, len(pages) == 3, f"3 Seiten wie die Vorlage (Deckblatt, Anschreiben, Lebenslauf): {len(pages)}")
        check(case, company in flat[0] and "Alte Maschinenbau" not in flat[0], "Deckblatt: neue Firma, alte weg")
        check(case, "Mechatroniker" in flat[0], "Deckblatt: neue Stelle")
        check(case, company in flat[1] and street in flat[1] and postcode_city in flat[1], "Anschriftfeld: neue Firma mit Anschrift")
        check(case, "Alte Maschinenbau" not in flat[1] and "Stuttgart" not in flat[1], "keine Reste der alten Firma im Anschreiben")
        check(case, f"Nürnberg, {expected_date}" in flat[1], f"Datum im Format der Vorlage „Nürnberg, {expected_date}“")
        check(case, ("ÖSTERREICH" in flat[1]) == target_at, "Länderzeile ÖSTERREICH nur bei Post nach Österreich")
        check(case, "Bewerbung als Mechatroniker (m/w/d)" in flat[1], "Betreff mit neuer Stelle")
        check(case, "Beispielwerk AG" in flat[2], "Lebenslauf unverändert übernommen")
        check(case, flat[1].count("Mit freundlichen Grüßen") == 1, "Grußformel genau einmal")
        raw_lines = [line.strip() for line in pages[1].splitlines()]
        check(case, "Sehr geehrte Damen und Herren," in raw_lines and "Über ein Gespräch freue ich mich." in raw_lines,
              "Absätze bleiben getrennt (Anrede und Schlusssatz je eigene Zeile)")

    # --- Dieselbe Bewerbung als Word-Datei: Upload darf nicht hängen (früher endloses „wird gelesen …“) ---
    print("\n== Komplette Bewerbung als Word-Datei")
    started = time.monotonic()
    try:
        print("  Hochladen:", call("document", {"kind": "application", "path": str(sample_word(Path(home)))}))
        seconds = time.monotonic() - started
        info = call("documents")["application"]
        check("word", seconds < 150, f"Word-Upload fertig nach {seconds:.0f} s")
        check("word", info["company"] == "Alte Maschinenbau GmbH", f"alte Firma erkannt: {info['company']!r}")
        job_id = call("manual", {"title": "Monteur", "company": "Donau Anlagen GmbH", "location": "Linz",
                                 "description": "Wir suchen Monteur."})
        call("address", {"id": job_id, "street": "Hafenstraße 8", "place": "4020 Linz"})
        started = time.monotonic()
        call("prepare", {"id": job_id, "ai": True})
        call("draft", {"id": job_id, "approved": True, "recipient": "jobs@example.org", "recipient_confirmed": True})
        files = call("export", {"id": job_id})
        seconds = time.monotonic() - started
        with pymupdf.open(Path(files[1])) as document:
            flat = [" ".join(page.get_text().split()) for page in document]
            for index, page in enumerate(document, 1):
                page.get_pixmap(dpi=80).save(OUT / f"word-at-seite{index}.png")
        print(f"  Mappe aus Word erstellt in {seconds:.0f} s")
        check("word", any("Donau Anlagen GmbH" in text and "ÖSTERREICH" in text for text in flat),
              "Anschreiben aus Word: neue Firma und Länderzeile ÖSTERREICH")
        check("word", not any("Alte Maschinenbau" in text for text in flat), "keine Reste der alten Firma")
    except Exception as error:                    # Zeitüberschreitung oder Fehlermeldung des Kerns
        check("word", False, f"Word-Bewerbung: {error} (nach {time.monotonic() - started:.0f} s)")

    process.stdin.close()
    process.wait(timeout=15)

print("\n" + ("ALLES OK" if not failures else "FEHLER:\n" + "\n".join(failures)))
sys.exit(1 if failures else 0)

"""Gemeinsame Testhilfen: simuliertes Netzwerk (Jobbörsen, Ollama) und simulierter Mailserver."""

import json
from pathlib import Path
import tempfile
from urllib.parse import parse_qs, urlsplit

from jobpilot.storage import Store

BA_LIST = {"maxErgebnisse": 2, "ergebnisliste": [
    {"stellenangebotsTitel": "Fachinformatiker Systemintegration (m/w/d)", "firma": "Opal GmbH",
     "referenznummer": "10000-1", "externeURL": "", "homeofficemoeglich": False, "entfernung": 4,
     "stellenlokationen": [{"adresse": {"strasse": "Opalweg", "hausnummer": "7", "plz": "90408",
                                        "ort": "Nürnberg"}}], "alleBerufe": ["Fachinformatiker"]},
    {"stellenangebotsTitel": "Lagerhelfer Nachtschicht", "firma": "Logistik AG",
     "referenznummer": "10000-2", "stellenlokationen": [{"adresse": {"plz": "90411", "ort": "Nürnberg"}}]},
]}
BA_DETAIL = {"stellenangebotsBeschreibung": "Wir suchen Unterstützung im Linux-Betrieb. "
                                            "Bewerbung bitte an jobs@opal.example"}
ARBEITNOW = {"data": [{"title": "Python Developer", "company_name": "Remote Ltd", "location": "Berlin",
                       "description": "<p>Python and Linux</p>", "url": "https://example.com/1", "slug": "py-1",
                       "remote": True, "tags": ["python"], "created_at": 1}], "links": {"next": None}}
EURES_LIST = {"numberRecords": 1, "jvs": [
    {"id": "AT-123", "title": "Systemtechniker (m/w/d)", "employer": {"name": "Alpen IT GmbH"},
     "description": "<p>Linux-Betrieb in Wien</p>", "locationMap": {"AT": ["AT13"]}, "creationDate": 1700000000000}]}
EURES_DETAIL = {"jvProfiles": {"de": {"jobDescription": "<p>Wir betreuen Linux-Betrieb. Kontakt: job@alpen.example</p>"}}}
PROFILE = {"name": "Max Muster", "email": "max@example.de", "phone": "0911 1", "street": "Weg 1",
           "city": "90402 Nürnberg", "summary": "Ich betreue seit drei Jahren Linux-Server.", "skills": "Linux, Python"}


class FakeNet:
    """Ersetzt request_json: liefert je nach URL Jobbörsen- oder Ollama-Antworten."""

    def __init__(self, score=88, gaps=None, fail_ba=False):
        self.score, self.gaps, self.fail_ba = score, gaps or [], fail_ba
        self.calls = []

    def __call__(self, url, payload=None, timeout=30, headers=None):
        self.calls.append(url)
        if "jobsuche-service/pc/v6/jobs" in url:
            if self.fail_ba:
                raise OSError("BA nicht erreichbar")
            assert headers and headers.get("X-API-Key")
            page = int(parse_qs(urlsplit(url).query)["page"][0])
            return BA_LIST if page == 1 else {"ergebnisliste": []}
        if "jobdetails" in url:
            return BA_DETAIL
        if "jv-search/search" in url:
            assert payload["locationCodes"] and headers.get("User-Agent")
            return EURES_LIST if payload["page"] == 1 else {"numberRecords": 1, "jvs": []}
        if "/public/jv/id/" in url:
            return EURES_DETAIL
        if "arbeitnow" in url:
            return ARBEITNOW
        if url.endswith("/api/generate"):
            if payload["system"].startswith("Du liest aus einer E-Mail"):
                # Termin-Fakten: vom Test vorgegeben (FakeNet.extraction)
                return {"done": True, "response": json.dumps(self.extraction)}
            if payload["system"].startswith("Du ordnest eine E-Mail ein"):
                return {"done": True, "response": json.dumps({"art": getattr(self, "kind", "einladung")})}
            if payload.get("format"):   # Bewertung (JSON)
                data = json.loads(payload["prompt"])
                review = {"score": self.score, "job_summary": "Linux-Betrieb im Team.", "summary": "Du passt gut.", "strengths": ["Linux"],
                          "gaps": self.gaps, "uncertainties": [],
                          "evidence": [{"profile_quote": "Linux-Server", "job_quote": "Linux-Betrieb"}]}
                assert "Linux" in data["job"]["description"]
                return {"done": True, "response": json.dumps(review)}
            if payload["system"].startswith("Du hilfst, ein vorhandenes"):
                # Anpassen: nennt die alte Firma, schlägt keine Satzänderung vor
                data = json.loads(payload["prompt"])
                old = next((name for name in ("Alt GmbH", "Alte Maschinenbau GmbH") if name in data["anschreiben"]), "")
                self.adapted = getattr(self, "adapted", 0) + 1
                return {"done": True, "response": json.dumps(
                    {"anrede": "", "alte_firma": old, "alte_stelle": "", "aenderungen": []})}
            if payload["system"].startswith("Du passt ein vorhandenes"):
                # Anpassen: Original zurück, nur Firma getauscht (wie ein braves Modell)
                data = json.loads(payload["prompt"].split("\n\nDer letzte Versuch")[0])
                text = data["anschreiben"]
                for old in (data["alte_firma"], "Alt GmbH", "Alte Maschinenbau GmbH"):
                    if old:
                        text = text.replace(old, data["neue_stelle"]["company"])
                self.adapted = getattr(self, "adapted", 0) + 1
                return {"done": True, "response": text}
            return {"done": True, "response": "Sehr geehrte Damen und Herren,\n\nKI-Text.\n\nMit freundlichen Grüßen\nMax Muster"}
        raise AssertionError("unerwartete URL " + url)


class FakeSMTP:
    """Simulierter Mailserver: merkt sich gesendete Nachrichten."""
    sent = []

    def __init__(self, host, port, **kwargs):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def ehlo(self):
        pass

    def starttls(self, context=None):
        pass

    def login(self, user, password):
        self.user = user

    def send_message(self, message, from_addr=None, to_addrs=None):
        FakeSMTP.sent.append(message)
        return {}


def temp_store(**changes):
    """Neuer Datenspeicher in einem Wegwerf-Ordner, mit Testprofil."""
    directory = Path(tempfile.mkdtemp(prefix="jobpilot-test-"))
    store = Store(directory / "data", directory / "backup")

    def setup(data):
        data["profile"].update(PROFILE)
        data["search"].update(terms="Fachinformatiker", location="Nürnberg", sources=["ba"], pages=1,
                              excluded="Nachtschicht")
        data["settings"].update(smtp_host="smtp.example", smtp_user="max", daily_limit=5)
        for section, values in changes.items():
            data[section].update(values)
    store.change(setup)
    return store

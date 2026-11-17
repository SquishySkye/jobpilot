"""Stellensuche (Bundesagentur für Arbeit, EURES/Österreich, Arbeitnow), Textimport und Kontaktextraktion."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import functools
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
import zipfile
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from . import anschrift, land

MAX_BYTES = 12 * 1024 * 1024
EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,}")


class PlainText(HTMLParser):
    """Entfernt HTML und ignoriert Skripte; Webseiten werden niemals ausgeführt."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden += 1
        if tag in ("p", "br", "li", "div", "h1", "h2", "h3"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.hidden:
            self.hidden -= 1
        if tag in ("p", "li", "div"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def plain_text(value: str) -> str:
    parser = PlainText()
    parser.feed(value)
    return re.sub(r"\n\s*\n+", "\n\n", "".join(parser.parts)).strip()


def request_json(url: str, payload: dict | None = None, timeout: int = 30, headers: dict | None = None) -> dict:
    request = Request(url, data=None if payload is None else json.dumps(payload).encode(),
                      headers={"User-Agent": "Jobpilot/0.2 (personal job search)",
                               "Accept": "application/json", "Content-Type": "application/json",
                               **(headers or {})})
    with urlopen(request, timeout=timeout) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Die Antwort ist zu groß.")
    return json.loads(raw)


def tokens(value: str) -> list[str]:
    """Kommas/Zeilen trennen Alternativen; mehrteilige Begriffe bleiben erhalten."""
    return [part.strip().casefold() for part in re.split(r"[,\n]", value) if part.strip()]


def has_term(text: str, term: str) -> bool:
    # Wortgrenzen verhindern z. B. einen Treffer für Java in JavaScript.
    return re.search(r"(?<!\w)" + re.escape(term.casefold()) + r"(?!\w)", text.casefold()) is not None


def eligibility(job: dict, criteria: dict, server_matched: bool | None = None) -> list[str]:
    """Gründe, warum eine Stelle nicht zu den Suchfiltern passt (leer = passt).
    server_matched: Die Quelle hat Suchbegriff und Ort/Umkreis selbst geprüft (Bundesagentur);
    dann werden diese nicht noch einmal per Textvergleich geprüft."""
    if server_matched is None:
        server_matched = job.get("source") in ("Bundesagentur", "EURES")
    text = " ".join(str(job.get(key, "")) for key in ("title", "company", "description", "tags"))
    reasons = []
    terms = tokens(criteria["terms"])
    if not server_matched and terms and not any(has_term(text, term) for term in terms):
        reasons.append("Kein Suchbegriff gefunden")
    if criteria.get("remote_only") and not job.get("remote"):
        reasons.append("Keine bestätigte Remote-Stelle")
    location = criteria.get("location", "").strip().casefold()
    if not server_matched and location and location not in job.get("location", "").casefold():
        reasons.append("Gewünschter Ort nicht angegeben")
    for term in tokens(criteria.get("required", "")):
        if not has_term(text, term):
            reasons.append(f"Pflichtbegriff fehlt: {term}")
    for term in tokens(criteria.get("excluded", "")):
        if has_term(text, term):
            reasons.append(f"Ausschlussbegriff: {term}")
    return reasons


def make_job(title: str, company: str, location: str, description: str,
             url: str = "", source: str = "Manuell", external_id: str = "", **extra) -> dict:
    identity = f"{source}:{external_id}" if external_id else f"{company.casefold()}|{title.casefold()}|{location.casefold()}"
    text = plain_text(description)
    candidates = sorted(set(EMAIL.findall(text)))
    return {"id": hashlib.sha256(identity.encode()).hexdigest()[:24], "title": title.strip(),
            "company": company.strip(), "location": location.strip(), "description": text,
            "url": url if urlsplit(url).scheme in ("http", "https") else "", "source": source,
            "external_id": external_id,
            "remote": False, "tags": [], "email_candidates": candidates,
            "recipient": "", "recipient_confirmed": False, "review": None,
            "address": None,           # Firmenanschrift fürs Anschriftfeld (siehe anschrift.py)
            "draft": "", "draft_kind": "", "draft_approved": False,
            "status": "Neu", "created_at": "", "description_loaded": True,
            # wörtliche Gehaltsangabe der Anzeige (land.salary), wird nach dem Nachladen erneuert
            "salary": land.salary(text), **extra}


# --- Quellen -------------------------------------------------------------------------------

BA_BASE = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service"
BA_HEADERS = {"X-API-Key": "jobboerse-jobsuche"}   # öffentlicher Schlüssel der BA-Jobsuche
# Angebotsarten der Bundesagentur (Parameter "angebotsart")
OFFER_TYPES = {"arbeit": ("Arbeit", 1), "ausbildung": ("Ausbildung / Duales Studium", 4),
               "praktikum": ("Praktikum / Trainee", 34), "selbststaendig": ("Selbstständigkeit", 2)}
SOURCES = {"ba": "Bundesagentur für Arbeit", "eures": "Österreich (EURES, inkl. AMS)", "arbeitnow": "Arbeitnow"}

# EURES: Stellenportal der EU; das AMS speist österreichische Stellen dort ein.
EURES_BASE = "https://europa.eu/eures/api/jv-searchengine"
EURES_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Jobpilot/0.3",
                 "Origin": "https://europa.eu", "Referer": "https://europa.eu/eures/portal/jv-se/search?lang=de"}
# Auswahl für die Österreich-Suche: ganz Österreich, automatisch (aus Ort/PLZ), Bundesländer (NUTS 2)
# und darunter die feineren Regionen (NUTS 3). EURES filtert selbst nur verlässlich nach NUTS 2,
# NUTS 3 prüft Jobpilot danach an der Regionsangabe jeder Anzeige.
AT_REGIONS = {"": "Ganz Österreich", land.AUTO_REGION: "Automatisch (aus Ort/PLZ)",
              **land.AT_STATES,
              **{code: f"  {name} ({land.AT_STATES[code[:4]]})" for code, name in land.AT_NUTS3.items()
                 if code[:4] in land.AT_STATES and name != land.AT_STATES[code[:4]]}}


def ba_job_url(refnr: str) -> str:
    return "https://www.arbeitsagentur.de/jobsuche/jobdetail/" + refnr


def search_ba(criteria: dict, fetch=request_json) -> tuple[list[dict], int]:
    """Jobsuche der Bundesagentur: ein Aufruf je Suchbegriff, mit Umkreissuche um den Ort.
    Die Liste enthält keine Beschreibung; sie wird bei Bedarf mit ba_details() geladen."""
    found, scanned = {}, 0
    offer = OFFER_TYPES.get(criteria.get("offer_type", "arbeit"), OFFER_TYPES["arbeit"])[1]
    for term in tokens(criteria["terms"]) or [""]:
        for page in range(1, max(1, min(int(criteria.get("pages", 3)), 5)) + 1):
            params = {"was": term, "angebotsart": offer, "page": page, "size": 50}
            if criteria.get("location", "").strip():
                params.update(wo=criteria["location"].strip(), umkreis=int(criteria.get("radius", 25)))
            result = fetch(BA_BASE + "/pc/v6/jobs?" + urlencode(params), headers=BA_HEADERS)
            items = result.get("ergebnisliste") or []
            if not isinstance(items, list):
                raise ValueError("Die Bundesagentur hat ein unbekanntes Antwortformat geliefert.")
            for item in items:
                scanned += 1
                places = item.get("stellenlokationen") or [{}]
                address = places[0].get("adresse", {})
                location = " ".join(part for part in (address.get("plz", ""), address.get("ort", "")) if part)
                refnr = item.get("referenznummer", "")
                job = make_job(item.get("stellenangebotsTitel", ""), item.get("firma", ""), location,
                               "", item.get("externeURL") or ba_job_url(refnr), "Bundesagentur", refnr,
                               remote=item.get("homeofficemoeglich") is True,
                               tags=item.get("alleBerufe", []), created_at=item.get("datumErsteVeroeffentlichung", ""),
                               description_loaded=False, distance_km=item.get("entfernung"),
                               address=anschrift.from_ba(address))   # Straße, wenn die BA sie nennt
                if job["title"] and job["company"] and not eligibility(job, criteria, server_matched=True):
                    found[job["id"]] = job
            if len(items) < 50 or scanned >= int(result.get("maxErgebnisse", 0) or 0):
                break
    return list(found.values()), scanned


@functools.lru_cache(maxsize=64)
def _ba_detail_cached(refnr: str) -> dict:
    encoded = base64.b64encode(refnr.encode()).decode()
    return request_json(BA_BASE + "/pc/v4/jobdetails/" + encoded, headers=BA_HEADERS)


def _ba_detail(refnr: str, fetch=request_json) -> dict:
    """Detailantwort der BA (Nummer Base64-kodiert). Beschreibung und Anschrift stammen aus derselben
    Antwort; früher wurde sie dafür zweimal geladen. Mit der echten Abfrage wird zwischengespeichert,
    mit einer Testattrappe (fetch) nicht."""
    if fetch is request_json:
        return _ba_detail_cached(refnr)
    encoded = base64.b64encode(refnr.encode()).decode()
    return fetch(BA_BASE + "/pc/v4/jobdetails/" + encoded, headers=BA_HEADERS)


def ba_details(refnr: str, fetch=request_json) -> str:
    """Stellenbeschreibung einer BA-Anzeige."""
    return plain_text(_ba_detail(refnr, fetch).get("stellenangebotsBeschreibung", "") or "")


def ba_address(refnr: str, fetch=request_json) -> dict | None:
    """Vollständige Anschrift des Arbeitsorts einer BA-Anzeige (None, wenn die Straße fehlt)."""
    places = _ba_detail(refnr, fetch).get("stellenlokationen") or [{}]
    return anschrift.from_ba(places[0].get("adresse"))


def _first(value, *keys, default=""):
    """Erstes vorhandene Feld aus einer verschachtelten Antwort (EURES-Felder sind uneinheitlich)."""
    for key in keys:
        current = value
        for part in key.split("."):
            current = current.get(part) if isinstance(current, dict) else None
        if current not in (None, "", [], {}):
            return current
    return default


def eures_job_url(job_id: str) -> str:
    return f"https://europa.eu/eures/portal/jv-se/jv-details/{job_id}?lang=de"


def eures_region(criteria: dict) -> str:
    """Gewählte Österreich-Region; "auto" = Bundesland aus dem Suchort, sonst aus dem Wohnort."""
    region = str(criteria.get("at_region", "") or "").casefold()
    if region == land.AUTO_REGION:
        region = land.region_for(criteria.get("location", "")) or land.region_for(criteria.get("home", ""))
    return region if region in land.AT_STATES or region in land.AT_NUTS3 else ""


def _eures_date(value) -> str:
    """EURES liefert Millisekunden seit 1970; gespeichert wird wie bei der BA ein ISO-Datum
    (Tag nach Wiener Zeit – kurz vor Mitternacht veröffentlicht zählt sonst zum Vortag)."""
    if isinstance(value, (int, float)) and value > 0:
        return datetime.fromtimestamp(value / 1000, tz=ZoneInfo("Europe/Vienna")).date().isoformat()
    return str(value or "")


def search_eures(criteria: dict, fetch=request_json) -> tuple[list[dict], int]:
    """Stellen in Österreich über die EURES-Suche (POST mit JSON, ein Aufruf je Suchbegriff).
    Antwortformat live bestätigt am 17.11.2026: {"numberRecords", "jvs": [{"id", "title",
    "description", "creationDate" (ms), "locationMap": {"AT": ["AT224"]}, "employer": {"name"}}]}."""
    found, scanned = {}, 0
    region = eures_region(criteria)
    state = region[:4] if region else "at"            # EURES filtert nach Bundesland
    for term in tokens(criteria["terms"]) or [""]:
        for page in range(1, max(1, min(int(criteria.get("pages", 3)), 5)) + 1):
            body = {"resultsPerPage": 50, "page": page, "sortSearch": "BEST_MATCH",
                    "keywords": [{"keyword": term, "specificSearchCode": "EVERYWHERE"}] if term else [],
                    "publicationPeriod": None, "occupationUris": [], "skillUris": [], "requiredExperienceCodes": [],
                    "positionScheduleCodes": [], "sectorCodes": [], "educationAndQualificationLevelCodes": [],
                    "positionOfferingCodes": [], "locationCodes": [state], "euresFlagCodes": [],
                    "otherBenefitsCodes": [], "requiredLanguages": [], "minNumberPost": None, "sessionId": "jobpilot"}
            result = fetch(EURES_BASE + "/public/jv-search/search", body, headers=EURES_HEADERS)
            items = result.get("jvs")
            if not isinstance(items, list):
                raise ValueError("EURES hat ein unbekanntes Antwortformat geliefert.")
            for item in items:
                scanned += 1
                job_id = str(item.get("id", ""))
                regions = item.get("locationMap") or {}
                codes = [str(code).casefold() for values in regions.values() for code in (values or [])] \
                    if isinstance(regions, dict) else []
                # feinere Region (NUTS 3) gewählt: nur Anzeigen aus genau dieser Region
                if len(region) == 5 and codes and region not in codes:
                    continue
                location = ", ".join(dict.fromkeys(land.region_name(code) for code in codes[:2])) or "Österreich"
                description = _first(item, "description", "jobDescription")
                job = make_job(_first(item, "title"), _first(item, "employer.name", "employerName"), location,
                               str(description), eures_job_url(job_id), "EURES", job_id,
                               tags=item.get("positionScheduleCodes") or [],
                               created_at=_eures_date(item.get("creationDate")),
                               description_loaded=False, country=land.AUSTRIA)
                if job["title"] and job["company"] and not eligibility(job, criteria, server_matched=True):
                    found[job["id"]] = job
            if len(items) < 50 or scanned >= int(result.get("numberRecords", 0) or 0):
                break
    return list(found.values()), scanned


def eures_detail(job_id: str, fetch=request_json) -> dict:
    """Alles Brauchbare einer EURES-Anzeige: {"text", "emails", "address", "city"}.
    address ist eine vollständige Anschrift, wenn die Anzeige Straße und PLZ nennt (sonst None);
    Quelle heißt dann wie bei der BA nach dem Portal."""
    detail = fetch(f"{EURES_BASE}/public/jv/id/{job_id}?lang=de", headers=EURES_HEADERS)
    profiles = detail.get("jvProfiles") or {}
    profile = {}
    if isinstance(profiles, dict) and profiles:
        # deutsches Sprachprofil bevorzugen, sonst das erste vorhandene
        profile = profiles.get("de") or next(iter(profiles.values()))
    text = plain_text(str(_first(profile, "jobDescription", "description") or _first(detail, "description")))
    emails = sorted({contact for contact in EMAIL.findall(json.dumps(profile, ensure_ascii=False))})
    address, city = None, ""
    for place in profile.get("locations") or []:
        if not isinstance(place, dict):
            continue
        postcode, town = str(place.get("postalCode") or "").strip(), str(place.get("cityName") or "").strip()
        city = city or " ".join(part for part in (postcode, town) if part)
        street = " ".join(str(line).strip() for line in (place.get("addressLines") or []) if str(line).strip())
        candidate = anschrift.make(street, postcode, town, "EURES", country=land.COUNTRY_NAMES[land.AUSTRIA])
        if anschrift.complete(candidate):
            address = candidate
            break
    return {"text": text, "emails": emails, "address": address, "city": city}


def eures_details(job_id: str, fetch=request_json) -> tuple[str, list[str]]:
    """Vollständige Beschreibung und Kontakt-E-Mails einer EURES-Anzeige (ältere Schnittstelle)."""
    info = eures_detail(job_id, fetch)
    return info["text"], info["emails"]


def search_arbeitnow(criteria: dict, fetch=request_json) -> tuple[list[dict], int]:
    """Die öffentliche API liefert aktuelle Seiten; gefiltert wird lokal."""
    found = {}
    scanned = 0
    for page in range(1, max(1, min(int(criteria.get("pages", 3)), 5)) + 1):
        result = fetch("https://www.arbeitnow.com/api/job-board-api?" + urlencode({"page": page}))
        if not isinstance(result.get("data"), list):
            raise ValueError("Arbeitnow hat ein unbekanntes Antwortformat geliefert.")
        for item in result["data"]:
            scanned += 1
            job = make_job(item.get("title", ""), item.get("company_name", ""),
                           item.get("location", ""), item.get("description", ""),
                           item.get("url", ""), "Arbeitnow", item.get("slug", ""),
                           remote=item.get("remote") is True, tags=item.get("tags", []),
                           created_at=str(item.get("created_at", "")))
            if job["title"] and job["company"] and not eligibility(job, criteria):
                found[job["id"]] = job
        if not result.get("links", {}).get("next"):
            break
    return list(found.values()), scanned


def search_jobs(criteria: dict, fetch=request_json) -> tuple[list[dict], int, list[str]]:
    """Alle gewählten Quellen abfragen. Rückgabe: Treffer, geprüfte Anzeigen, Meldungen je Quelle.
    Fällt eine Quelle aus, liefern die anderen trotzdem Ergebnisse. Die Quellen laufen parallel
    (jede in einem eigenen Thread), die Reihenfolge der Meldungen bleibt die der Auswahl."""
    functions = {"ba": search_ba, "eures": search_eures, "arbeitnow": search_arbeitnow}
    chosen = [source for source in (criteria.get("sources") or ["ba", "arbeitnow"]) if source in functions]

    def run(source):
        try:
            return source, functions[source](criteria, fetch), None
        except Exception as error:   # Netzwerk-/Formatfehler einer Quelle
            return source, None, error

    jobs, scanned, notes = {}, 0, []
    with ThreadPoolExecutor(max_workers=max(1, len(chosen))) as pool:
        results = list(pool.map(run, chosen))
    for source, result, error in results:
        if error is not None:
            notes.append(f"{SOURCES[source]}: Fehler – {error}")
            continue
        found, count = result
        scanned += count
        notes.append(f"{SOURCES[source]}: {count} geprüft, {len(found)} Treffer")
        for job in found:
            jobs[job["id"]] = job
    if not jobs and notes and all("Fehler" in note for note in notes):
        raise ValueError("; ".join(notes))
    return list(jobs.values()), scanned, notes


def import_text(path: Path) -> str:
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("Dokumente dürfen höchstens 12 MB groß sein.")
    suffix = path.suffix.lower()
    if suffix in (".txt", ".md"):
        text = path.read_text(encoding="utf-8-sig")
    elif suffix == ".pdf":
        try:
            # pdftotext -layout hält Spalten im Lebenslauf am besten zusammen (Linux)
            result = subprocess.run(["pdftotext", "-layout", str(path.resolve()), "-"],
                                    capture_output=True, timeout=30, check=True)
            text = result.stdout.decode("utf-8")
        except FileNotFoundError:
            # ohne poppler (Windows): Text mit PyMuPDF, nach Lesereihenfolge sortiert
            import pymupdf
            with pymupdf.open(path) as document:
                text = "\n".join(page.get_text("text", sort=True) for page in document)
    elif suffix == ".docx":
        with zipfile.ZipFile(path) as document:
            info = document.getinfo("word/document.xml")
            if info.file_size > MAX_BYTES:
                raise ValueError("Der entpackte Dokumenttext ist zu groß.")
            tree = ElementTree.fromstring(document.read(info))
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        text = "\n".join("".join(p.itertext()) for p in tree.findall(".//w:p", ns))
    else:
        raise ValueError("Bitte TXT, Markdown, DOCX oder eine PDF mit auswählbarem Text verwenden.")
    if not text.strip():
        raise ValueError("Kein Text gefunden. Gescannte PDFs benötigen zunächst Texterkennung.")
    return text.strip()

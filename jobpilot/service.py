"""Arbeitsablauf: Suche, Bewertung, Entwürfe, Freigabe und E-Mail-Versand.

Versandmodi (Einstellung "send_mode"):
  approval   (Standard) Die Automatik sucht, bewertet und schreibt Entwürfe. Passende Stellen
             landen mit Status "Zur Freigabe"; gesendet wird erst nach deinem Klick.
  automatic  Die Automatik sendet selbst, wenn alle Bedingungen in auto_reasons() erfüllt
             sind. Alles andere landet ebenfalls zur Freigabe.
Ein Versandjournal verhindert doppelte Bewerbungen bei derselben Firma und Position.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import re
import smtplib
import ssl
import shutil
import tempfile
import threading

from . import anschrift, documents, firma, land, link, postfach, termine
from .intelligence import (PLACEHOLDER, adapt_letter, context_fingerprint, generate, render_template,
                           reply_draft, review_job, rewrite_draft)
from .sources import (EMAIL, ba_address, ba_details, eligibility, eures_detail, import_text, make_job,
                      request_json, search_jobs, tokens)
from .storage import Store, defaults, get_job, now

# Status, nach denen keine weitere Bewerbung für diese Stelle/Firma+Position möglich ist
FINAL_STATES = {"Gesendet", "Versand läuft", "Versand unklar", "Beworben (Portal)"}
QUEUE_STATE = "Zur Freigabe"
PORTAL_STATE = "Im Portal abschließen"     # "Ja" geklickt, Stelle hat nur ein Bewerbungsportal
MAX_REVIEWS_PER_CYCLE = 25        # ~5 s je Bewertung mit gemma3:4b; Rest folgt im Nachlauf


def valid_email(value: str) -> bool:
    return bool(EMAIL.fullmatch(value)) and not any(char in value for char in "\r\n")


def application_key(job: dict) -> str:
    # Quellenübergreifende Sperre für dieselbe Position beim selben Unternehmen.
    normalize = lambda value: re.sub(r"\W+", "", value.casefold())
    return normalize(job["company"]) + ":" + normalize(job["title"])


def draft_fingerprint(data: dict, job: dict) -> str:
    # Entwürfe hängen zusätzlich vom ganzen Profil (Name, Kontakt) und der Vorlage ab
    docs = data["settings"].get("documents", {})
    material = {"context": context_fingerprint(data["profile"], job), "profile": data["profile"],
                "template": data["template"],
                # neue Bewerbung unter Unterlagen hochgeladen -> Entwürfe passen nicht mehr
                "application": docs.get("application", "")}
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()


def draft_is_stale(data: dict, job: dict) -> bool:
    """Entwurf stammt aus einer älteren Vorlage oder einem älteren Profil (z. B. „vier Jahre“,
    obwohl die Vorlage inzwischen „drei Jahre“ sagt)."""
    return bool(job.get("draft", "").strip()) and job.get("draft_fingerprint") != draft_fingerprint(data, job)


def has_placeholders(template: str) -> bool:
    """Vorlage passt sich nur an, wenn Firma und Stelle als Platzhalter darin stehen."""
    return "{firma}" in template and "{stelle}" in template


def cover_mail(profile: dict, job: dict) -> str:
    """Kurze Begleitmail, wenn das Anschreiben als PDF anhängt (kurzer Stellentitel)."""
    from .vorlage import short_title
    signature = "\n".join(part for part in (profile["name"], profile.get("phone", ""), profile["email"]) if part.strip())
    return ("Sehr geehrte Damen und Herren,\n\n"
            f"anbei sende ich Ihnen meine Bewerbungsunterlagen für die Stelle als {short_title(job['title'])}. "
            "Mein Anschreiben, meinen Lebenslauf und meine Zeugnisse finden Sie im Anhang.\n\n"
            "Über eine Rückmeldung freue ich mich.\n\n"
            "Mit freundlichen Grüßen\n" + signature)


def file_slug(job: dict) -> str:
    """Firmenname für Datei- und Ordnernamen. Ein Platzhalter wie „siehe Beschreibung“ ergibt keinen
    Sinn im Dateinamen – dann (nur bei alten Einträgen möglich) der kurze Stellentitel."""
    from .vorlage import short_title
    name = job["company"] if not firma.is_placeholder(job["company"]) else short_title(job["title"])
    return re.sub(r"[^\w-]+", "_", name).strip("_")[:50] or "Bewerbung"


def person_stem(data: dict) -> str:
    """Eigener Name für Unterlagen, die für jede Firma gleich sind (Lebenslauf_Max_Muster.pdf)."""
    return documents.file_slug(data["profile"].get("name", "")) if data["profile"].get("name") else ""


def package_stem(data: dict, job: dict) -> str:
    """Namensteil der firmenbezogenen Dateien: "<Name>_<Firma>" (Anschreiben_Max_Muster_Firma.pdf)."""
    return "_".join(part for part in (person_stem(data), file_slug(job)) if part)


def folder_name(job: dict) -> str:
    """Ablageordner einer Bewerbung: Zeit, Firma und kurzer Stellentitel
    (z. B. 20261029-143000_Loxone_Teamlead_Software_Development) – auf einen Blick erkennbar."""
    from .vorlage import GENDER, short_title
    title = GENDER.sub("", short_title(job["title"])).strip()          # ohne „(m/w/d)“
    title = re.sub(r"[^\w-]+", "_", title).strip("_")[:40]
    parts = [f"{datetime.now():%Y%m%d-%H%M%S}", file_slug(job)]
    if title and title.casefold() != parts[1].casefold():
        parts.append(title)
    return "_".join(parts)


class Service:
    def __init__(self, store: Store, fetch=None):
        self.store = store
        self.send_lock = threading.Lock()
        self.password = os.environ.get("JOBPILOT_SMTP_PASSWORD", "")
        self.fetch = fetch          # für Tests: Ersatz für Netzwerkzugriffe (None = echt)
        # Suche nach der Firmenanschrift im Internet (Impressum). Mit Ersatz-Netz (Tests) aus,
        # damit kein Test echte Seiten abruft; Tests setzen hier eigene Funktionen ein.
        self.web = None if fetch else {"fetch": anschrift.fetch_page, "search": anschrift.search_web,
                                       "osm": anschrift.osm_lookup}
        settings = store.snapshot()["settings"]
        if not self.password and settings.get("keyring"):
            # Nur wenn ausdrücklich eingeschaltet: Passwort aus dem verschlüsselten Schlüsselbund
            from . import schluesselbund
            self.password = schluesselbund.load(settings.get("smtp_host", ""), settings.get("smtp_user", ""))

    def _fetch_kwargs(self):
        return {"fetch": self.fetch} if self.fetch else {}

    def recover(self):
        """Nach Absturz niemals ungeprüft eine möglicherweise zugestellte Mail wiederholen."""
        data = self.store.snapshot()
        if data["settings"].get("auto_enabled") or any(j["status"] == "Versand läuft" for j in data["jobs"]):
            def update(state):
                state["settings"]["auto_enabled"] = False
                for job in state["jobs"]:
                    if job["status"] == "Versand läuft":
                        job["status"] = "Versand unklar"
            self.store.change(update)

    # --- Suche --------------------------------------------------------------------------
    def search(self) -> str:
        data = self.store.snapshot()
        if not tokens(data["search"]["terms"]):
            raise ValueError("Bitte mindestens einen Suchbegriff eintragen.")
        # Wohnort mitgeben: "Automatisch" bei der Österreich-Region nimmt sonst das Bundesland daraus
        criteria = {**data["search"], "home": data["profile"].get("city", "")}
        jobs, scanned, notes = search_jobs(criteria, **self._fetch_kwargs())

        def merge(state):
            added = 0
            searched_at = now()
            existing = {j["id"]: j for j in state["jobs"]}
            for job in jobs:
                job["seen_at"] = searched_at
                if job["id"] not in existing:
                    state["jobs"].append(job)
                    added += 1
                    continue
                old = existing[job["id"]]
                old["seen_at"] = searched_at
                # Geänderte Anzeige: Bewertung/Entwurf verwerfen (bei nachgeladenen
                # Beschreibungen kann die Liste das nicht erkennen)
                if (old["status"] not in FINAL_STATES and job.get("description_loaded")
                        and old["description"] != job["description"]):
                    old.update(description=job["description"], review=None, draft="",
                               draft_approved=False, status="Anzeige geändert",
                               email_candidates=job["email_candidates"])
            state["last_search"] = searched_at
            message = f"Suche: {scanned} Anzeigen geprüft, {len(jobs)} Treffer, {added} neu. " + " · ".join(notes)
            state["history"].append({"time": now(), "message": message})
            return message
        return self.store.change(merge)

    def ensure_description(self, job_id: str):
        """Beschreibung von Bundesagentur- und EURES-Anzeigen bei Bedarf nachladen."""
        job = self.store.job(job_id)
        if job.get("description_loaded", True) or job.get("source") not in ("Bundesagentur", "EURES"):
            return
        emails, address = [], None
        if job["source"] == "Bundesagentur":
            text = ba_details(job["external_id"], **self._fetch_kwargs())
        else:
            try:
                info = eures_detail(job["external_id"], **self._fetch_kwargs())
                text, emails, address = info["text"], info["emails"], info["address"]
            except Exception:
                text = ""          # Detailabruf gestört: Kurzbeschreibung aus der Suche behalten
            text = text or job["description"]
        if not text.strip():
            text = "(Für diese Anzeige gibt es keinen Text. Bitte die Originalanzeige öffnen.)"

        def update(state):
            current = get_job(state, job_id)
            current.update(description=text, description_loaded=True,
                           email_candidates=sorted(set(EMAIL.findall(text)) | set(emails)),
                           # Gehalt steht oft erst im vollen Text (Österreich: Pflichtangabe am Ende)
                           salary=land.salary(text) or current.get("salary"))
            # EURES nennt manchmal die Anschrift des Arbeitsorts – nur übernehmen, wenn noch keine da ist
            if address and not anschrift.complete(current.get("address")):
                current["address"] = address
        self.store.change(update)

    # --- Firmenname ------------------------------------------------------------------------
    def ensure_company(self, job_id: str) -> str:
        """Platzhalter wie „siehe Beschreibung“ durch den echten Firmennamen aus dem Anzeigentext
        ersetzen (nur wenn er wörtlich darin steht). Rückgabe: der Firmenname, leer wenn unbekannt.
        Pro Anzeigentext wird nur einmal gesucht."""
        job = self.store.job(job_id)
        if not firma.is_placeholder(job["company"]):
            return job["company"]                # echter Name: nichts nachladen
        self.ensure_description(job_id)          # der Name steht nur im vollständigen Anzeigentext
        data = self.store.snapshot()
        job = get_job(data, job_id)
        searched = hashlib.sha256(job.get("description", "").encode()).hexdigest()
        if job.get("company_searched") == searched:
            return ""
        name = firma.from_text(job, data["settings"]["model"], **self._fetch_kwargs())

        def update(state):
            current = get_job(state, job_id)
            if not firma.is_placeholder(current["company"]):
                return                           # inzwischen von Hand eingetragen
            current["company_searched"] = searched
            if name:
                current.update(company_raw=current["company"], company=name, company_source="Anzeige")
        self.store.change(update)
        if name:
            self.store.log(f"Firmenname für „{job['title']}“ aus der Anzeige erkannt: {name}.")
        return name

    def set_company(self, job_id: str, name: str):
        """Firmennamen von Hand eintragen (z. B. wenn die Anzeige nur „siehe Beschreibung“ nennt)."""
        name = " ".join(name.split())
        if firma.is_placeholder(name):
            raise ValueError("Bitte den echten Firmennamen eintragen.")

        def update(state):
            current = get_job(state, job_id)
            if current["status"] in FINAL_STATES:
                raise ValueError("Bereits versendete Bewerbungen bleiben unverändert.")
            if current["company"] != name:
                current.setdefault("company_raw", current["company"])
                current.update(company=name, company_source="Manuell")
        self.store.change(update)

    # --- Firmenanschrift ----------------------------------------------------------------
    def ensure_address(self, job_id: str, force: bool = False) -> dict | None:
        """Vollständige Anschrift der Firma ermitteln und an der Stelle speichern:
        Bundesagentur -> Anzeigentext -> Impressum der Firmen-Website (-> OpenStreetMap).
        Eine vorhandene vollständige Anschrift bleibt (von Hand eingetragene immer).
        Die Internetsuche läuft je Stelle nur einmal; force=True sucht erneut.
        Rückgabe: die Anschrift oder None, wenn nichts Eindeutiges zu finden war."""
        self.ensure_company(job_id)              # mit „siehe Beschreibung“ fände die Suche nichts
        job = self.store.job(job_id)
        if anschrift.complete(job.get("address")) and not (force and job["address"].get("source") != "Manuell"):
            return job["address"]
        found = None
        if job.get("source") == "Bundesagentur" and job.get("external_id"):
            try:
                found = ba_address(job["external_id"], **self._fetch_kwargs())
            except Exception:
                found = None                     # Detailabruf gestört: nächste Quelle
        found = found or anschrift.from_ad(job)
        if not found and self.web and (force or not job.get("address_searched")):
            found = anschrift.lookup(job, **self.web)

        def update(state):
            current = get_job(state, job_id)
            current["address_searched"] = now()
            if found:
                current["address"] = found
                state["history"].append({"time": now(), "message":
                                         f"Anschrift für {current['company']}: {found['street']}, "
                                         f"{found['postcode']} {found['city']} (Quelle: {found['source']})."})
        self.store.change(update)
        return found

    def set_address(self, job_id: str, street: str, place: str):
        """Anschrift von Hand eintragen ("Musterstraße 1", "12345 Ort"). Leere Felder löschen sie."""
        street, place = " ".join(street.split()), " ".join(place.split())
        if not street and not place:
            self.store.change(lambda state: get_job(state, job_id).update(address=None))
            return
        if not street:
            raise ValueError("Bei der Anschrift fehlt „Straße und Hausnummer“.")
        # "83026 Rosenheim", auch "D-83026 Rosenheim" oder "83026, Rosenheim"
        match = re.fullmatch(r"(?:[A-Za-z]{1,2}\s?[-–]\s?)?(\d{4,5})[\s,]+(.+)", place)
        if not match:
            raise ValueError("Bei der Anschrift bitte „PLZ und Ort“ so eintragen: 83026 Rosenheim "
                             f"(eingetragen ist: „{place}“).")
        address = anschrift.make(street, match.group(1), match.group(2), "Manuell")
        self.store.change(lambda state: get_job(state, job_id).update(address=address))

    def add_manual(self, title, company, location, description, url="", remote=False):
        if not all(value.strip() for value in (title, company, description)):
            raise ValueError("Titel, Unternehmen und Beschreibung sind erforderlich.")
        job = make_job(title, company, location, description, url, remote=remote)

        def add(data):
            if any(j["id"] == job["id"] for j in data["jobs"]):
                raise ValueError("Diese Stelle wurde bereits hinzugefügt.")
            data["jobs"].append(job)
        self.store.change(add)
        return job["id"]

    def apply_from_link(self, url: str, progress=lambda text: None, browser=None) -> str:
        """Bewerbung aus einem Link: Anzeige lesen (link.py), als Stelle anlegen, bewerten,
        Anschreiben schreiben, Firmenanschrift suchen und in "Zur Freigabe" legen.
        Es wird nie automatisch gesendet – die Nutzerin/der Nutzer gibt die Bewerbung dort frei.
        Rückgabe: ID der Stelle."""
        data = self.store.snapshot()
        model = data["settings"].get("model", "")
        ask = (lambda m, system, prompt, schema: generate(m, system, prompt, schema, **self._fetch_kwargs())) \
            if model else None
        progress("Lese die Stellenanzeige …")
        # Seitenabruf: echt, in Tests nur über eingesetzte Ersatzfunktionen (nie echtes Netz)
        def offline(*_args, **_kwargs):
            raise OSError("kein Netz im Test")
        page = self.web["fetch"] if self.web else (offline if self.fetch else anschrift.fetch_page)
        found = link.job_from_url(url, model, ask, fetch_page=page, fetch_json=self.fetch or request_json,
                                  browser=browser)    # browser: eingebauter Browser der Oberfläche
        job = make_job(found["title"], found["company"], found["location"], found["description"], found["url"],
                       source=found["source"], external_id=found["external_id"], created_at=now()[:10])
        job["remote"] = found["remote"]
        if found.get("address"):
            job["address"] = found["address"]

        def add(state):
            existing = next((j for j in state["jobs"] if j["id"] == job["id"]), None)
            if existing is not None:
                if existing["status"] in FINAL_STATES:
                    raise ValueError(f"Bei {existing['company']} hast du dich auf diese Stelle schon beworben.")
                return                                   # schon vorhanden: weiter mit der bestehenden
            state["jobs"].append(job)
            state["history"].append({"time": now(), "message": f"Stelle aus Link: {job['title']} · {job['company']}"})
        self.store.change(add)
        job_id = job["id"]
        progress("Prüfe, wie gut die Stelle passt …")
        if model:
            self.review(job_id)
        data = self.store.snapshot()
        progress("Schreibe das Anschreiben …")
        if not get_job(data, job_id).get("draft"):
            # wie im Automatiklauf: Vorlage ohne Platzhalter (hochgeladenes Anschreiben) -> immer KI
            use_ai = data["settings"].get("draft_style") == "ai" or not has_placeholders(data["template"])
            self.prepare(job_id, ai=use_ai)
        progress("Suche die Firmenanschrift …")
        if not anschrift.complete(self.store.job(job_id).get("address")):
            self.ensure_address(job_id)
        current = self.store.job(job_id)
        if not current.get("recipient") and len(current.get("email_candidates", [])) == 1:
            address = current["email_candidates"][0]     # Vorschlag, muss noch bestätigt werden
            self.store.change(lambda state: get_job(state, job_id).update(recipient=address))
        self.set_status(job_id, QUEUE_STATE)
        return job_id

    # --- Bewertung und Entwurf ----------------------------------------------------------
    def review(self, job_id: str):
        self.ensure_description(job_id)
        self.ensure_company(job_id)
        data = self.store.snapshot()
        job = get_job(data, job_id)
        result = review_job(data["profile"], job, data["search"], data["settings"]["model"], **self._fetch_kwargs())

        def update(state):
            current = get_job(state, job_id)
            if result["fingerprint"] != context_fingerprint(state["profile"], current, state["search"]):
                raise ValueError("Das Profil wurde während der Prüfung geändert. Bitte erneut prüfen.")
            current["review"] = result
            if current["status"] not in FINAL_STATES and current["status"] != QUEUE_STATE:
                current["status"] = "Bewertet"
        self.store.change(update)

    def prepare(self, job_id: str, ai=False):
        self.ensure_description(job_id)
        self.ensure_company(job_id)
        data = self.store.snapshot()
        job = get_job(data, job_id)
        if job["status"] in FINAL_STATES:
            raise ValueError("Für diese Bewerbung ist bereits ein Versand erfasst.")
        firma.require(job)                       # nie ein Anschreiben an „siehe Beschreibung“
        if not ai and not has_placeholders(data["template"]):
            # Ein hochgeladenes Anschreiben enthält noch die alte Firma/Stelle
            raise ValueError("Deine Vorlage enthält keine Platzhalter {firma} und {stelle} – sonst bliebe die alte "
                             "Firma im Text. Bitte „Mit KI anpassen“ nutzen oder die Vorlage anpassen.")
        if not ai:
            text = render_template(data["template"], data["profile"], job)
        elif has_placeholders(data["template"]):
            # Gerüst mit {firma}/{stelle}: KI formuliert frei aus
            text = rewrite_draft(data["template"], data["profile"], job, data["settings"]["model"],
                                 **self._fetch_kwargs())
        else:
            # Vorhandenes Anschreiben: nur an die Stelle anpassen, Inhalt bleibt weitgehend gleich
            text = self.adapted_letter(data, job)

        def update(state):
            current = get_job(state, job_id)
            if draft_fingerprint(data, job) != draft_fingerprint(state, current):
                raise ValueError("Die Eingaben wurden inzwischen geändert. Bitte erneut vorbereiten.")
            current.update(draft=text, draft_kind="KI" if ai else "Vorlage", draft_approved=False,
                           draft_fingerprint=draft_fingerprint(data, job))
            if current["status"] != QUEUE_STATE:
                current["status"] = "Entwurf"
        self.store.change(update)

    def save_draft(self, job_id: str, text: str | None, approved: bool, recipient: str,
                   recipient_confirmed: bool):
        """Eingaben der Bewerbungsseite speichern. text=None: Anschreiben im Editor nicht bearbeitet.
        Nur ein wirklich von Hand geänderter Text gilt danach als passend zur aktuellen Vorlage –
        bloßes Speichern (z. B. vor Senden/Export) stempelt nie einen alten Entwurf als aktuell ab."""
        def update(data):
            job = get_job(data, job_id)
            if job["status"] in FINAL_STATES:
                raise ValueError("Bereits versendete Bewerbungen bleiben unverändert.")
            if text is not None and text != job["draft"]:
                job.update(draft=text, draft_kind="Manuell", draft_fingerprint=draft_fingerprint(data, job))
            job.update(draft_approved=approved, recipient=recipient, recipient_confirmed=recipient_confirmed)
        self.store.change(update)

    def refresh_draft(self, job_id: str) -> bool:
        """Veralteten Entwurf vor Vorschau, Export und Freigabe aus der aktuellen Vorlage neu
        erstellen – sonst landet der alte Text in der Bewerbung. Rückgabe: True, wenn neu erstellt.
        Von Hand bearbeitete Texte werden nie überschrieben; dann muss der Nutzer selbst entscheiden."""
        data = self.store.snapshot()
        job = get_job(data, job_id)
        if job["status"] in FINAL_STATES or not draft_is_stale(data, job):
            return False
        if job.get("draft_kind") == "Manuell":
            raise ValueError("Vorlage oder Profil wurden geändert, dieses Anschreiben hast du aber von Hand "
                             "bearbeitet. Bitte den Text prüfen und speichern oder neu erstellen lassen.")
        status = job["status"]
        self.prepare(job_id, ai=job.get("draft_kind") == "KI" or not has_placeholders(data["template"]))
        if status == PORTAL_STATE:
            # prepare() setzt sonst "Entwurf" – der Portal-Schritt bleibt offen
            self.store.change(lambda state: get_job(state, job_id).update(status=status))
        self.store.log(f"Anschreiben für {job['company']} aus der geänderten Vorlage neu erstellt.")
        return True

    def adapted_letter(self, data: dict, job: dict) -> str:
        """Vorhandenes Anschreiben minimal anpassen. Mit Designvorlage wird sofort geprüft, ob es
        auf seiner Seite bleibt und nichts überdeckt; sonst lässt Jobpilot es kürzer fassen."""
        docs = {**documents.default_documents(), **data["settings"].get("documents", {})}
        old = {}
        if docs["application_pdf"]:
            info = self.application_info() or {}
            old = {"company": info.get("company", ""), "title": info.get("title", "")}
        letter, model = data["template"], data["settings"]["model"]
        limit = None
        for attempt in range(3):
            text = adapt_letter(letter, data["profile"], job, model, old, limit, **self._fetch_kwargs())
            if not docs["application"]:
                return text
            try:
                with tempfile.TemporaryDirectory(prefix="jobpilot-pruefung-") as folder:
                    documents.build_package(data, {**job, "draft": text}, Path(folder))
                return text
            except ValueError as error:
                if "zu lang" not in str(error) and "überdeckt" not in str(error):
                    raise
                limit = int(len(text) * 0.9)          # nächster Versuch: rund 10 % kürzer
        raise ValueError("Das angepasste Anschreiben passt nicht auf die Seite der Vorlage. "
                         "Bitte die Vorlage etwas kürzen.")

    def set_status(self, job_id: str, status: str):
        def update(data):
            job = get_job(data, job_id)
            if job["status"] in FINAL_STATES:
                raise ValueError("Für diese Stelle ist bereits eine Bewerbung erfasst.")
            job["status"] = status
        self.store.change(update)

    def mark_portal(self, job_id: str):
        """Bewerbung über ein Firmen-/Jobportal: als beworben festhalten (Dublettenschutz)."""
        def update(data):
            job = get_job(data, job_id)
            if job["status"] in FINAL_STATES:
                raise ValueError("Für diese Stelle ist bereits eine Bewerbung erfasst.")
            if any(j["id"] != job_id and j["status"] in FINAL_STATES and application_key(j) == application_key(job)
                   for j in data["jobs"]):
                raise ValueError("Für diese Position und Firma ist bereits eine Bewerbung erfasst.")
            job.update(status="Beworben (Portal)", sent_at=now(),
                       send_day=datetime.now().astimezone().date().isoformat(), outcome=job.get("outcome") or "Offen")
            folder = job.get("export_folder", "")
            if folder and Path(folder).is_dir():
                job["application_record"] = {"folder": folder, "sent_at": now(), "route": "portal",
                                             "to": job.get("url", ""), "subject": "Bewerbung über das Firmenportal",
                                             "files": [str(path) for path in sorted(Path(folder).iterdir())]}
            data["history"].append({"time": now(), "message": f"Über Portal beworben: {job['title']} bei {job['company']}."})
        self.store.change(update)

    # --- Bewerbungsarchiv und Antworten ---------------------------------------------------
    def archive(self, job_id: str, message: EmailMessage):
        """Gesendete Bewerbung dauerhaft ablegen: komplette Mail (.eml) und ihre Anhänge, dazu
        ein Eintrag an der Stelle (application_record) mit allen Angaben."""
        data = self.store.snapshot()
        job = get_job(data, job_id)
        folder = self.store.directory / "Bewerbungen" / folder_name(job)
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        mail = folder / "Bewerbung.eml"
        mail.write_bytes(bytes(message))
        files = [mail]
        for part in message.iter_attachments():
            name = Path(part.get_filename() or "Anhang").name
            path = folder / name
            path.write_bytes(part.get_content())
            files.append(path)
        for path in files:
            path.chmod(0o600)
        body = message.get_body(("plain",))
        record = {"folder": str(folder), "sent_at": now(), "route": "email", "to": message["To"],
                  "subject": message["Subject"], "files": [str(path) for path in files]}
        self.store.change(lambda state: get_job(state, job_id).update(
            application_record=record, outcome=get_job(state, job_id).get("outcome") or "Offen",
            replies=[{"direction": "out", "from_addr": data["profile"]["email"], "to": message["To"],
                      "subject": message["Subject"], "date": now(), "text": body.get_content() if body else "",
                      "message_id": message["Message-ID"], "read": True}]))

    def applications(self) -> list[dict]:
        """Alle abgeschickten Bewerbungen, neueste zuerst."""
        data = self.store.snapshot()
        done = [job for job in data["jobs"] if job["status"] in FINAL_STATES]
        return sorted(done, key=lambda job: job.get("sent_at", ""), reverse=True)

    def check_mail(self, imap_factory=None, use_ai=True) -> list[dict]:
        """Postfach nach Antworten durchsuchen (nur lesend). Neue Antworten werden an der
        Bewerbung gespeichert, eingeordnet und der Bewerbungsstand angepasst.
        Rückgabe: neue Antworten [{"job_id", "title", "company", "kind", "summary"}]"""
        data = self.store.snapshot()
        settings = data["settings"]
        if not settings.get("imap_host"):
            settings["imap_host"] = postfach.guess_imap_host(settings.get("smtp_host", ""))
        jobs = [job for job in data["jobs"] if job["status"] in FINAL_STATES]
        if not jobs:
            return []
        known = {reply.get("message_id") for job in jobs for reply in job.get("replies", [])}
        own = data["profile"].get("email", "")
        # nur Mails vollständig laden, die neu sind und laut Kopfzeilen zu einer Bewerbung passen können
        wanted = lambda head: head["message_id"] not in known and postfach.maybe_reply(head, jobs, own)
        messages = postfach.fetch_since(settings, self.password, postfach.since_for(jobs), imap_factory, wanted)
        model = settings.get("model", "") if use_ai else ""
        ask = (lambda m, system, prompt, schema: generate(m, system, prompt, schema, **self._fetch_kwargs())) \
            if model else None
        found = []
        for message in messages:
            if not message["message_id"] or message["message_id"] in known:
                continue
            job = next((job for job in jobs if postfach.match(message, job, data["profile"].get("email", ""))), None)
            if job is None:
                continue
            kind, summary = postfach.classify(message, job, model, ask)
            known.add(message["message_id"])
            found.append({"job_id": job["id"], "title": job["title"], "company": job["company"],
                          "kind": postfach.KINDS[kind], "summary": summary,
                          "reply": {**message, "direction": "in", "kind": postfach.KINDS[kind],
                                    "summary": summary, "read": False}})

        def update(state):
            for item in found:
                current = get_job(state, item["job_id"])
                current.setdefault("replies", []).append(item["reply"])
                current["replies"].sort(key=lambda reply: reply.get("date", ""))
                current["outcome"] = postfach.next_outcome(current.get("outcome", "Offen"),
                                                           next(k for k, v in postfach.KINDS.items() if v == item["kind"]))
                state["history"].append({"time": now(), "message":
                                         f"Antwort von {current['company']}: {item['kind']} – {item['summary'][:120]}"})
            state["settings"]["mail_checked_at"] = now()
        self.store.change(update)
        # Automatische Reaktion (nur wenn eingeschaltet): Gesprächstermine abstimmen, Zusagen beantworten
        settings = self.store.snapshot()["settings"]
        consent = bool(settings.get("auto_reply_consent"))      # ohne Einwilligung nie im eigenen Namen
        execute = not settings.get("confirm_auto_reply", True)   # Standard: vorher nachfragen
        for item in found:
            item["action"], item["pending"] = "", False
            try:
                job = get_job(self.store.snapshot(), item["job_id"])
                active = (job.get("interview") or {}).get("status") in ("vorgeschlagen", "bestätigt")
                if consent and settings.get("auto_schedule") and (
                        item["kind"] in ("Einladung / Interesse", "Absage") or active):
                    item["action"] = self.schedule(item["job_id"], item["reply"], execute=execute)
                if consent and settings.get("auto_offer_reply") and item["kind"] == "Zusage":
                    if execute:
                        item["action"] = (item["action"] + " " + self.offer_reply(item["job_id"])).strip()
                    else:
                        self.store.change(lambda state, j=item["job_id"], m=item["reply"]["message_id"]:
                                          get_job(state, j).update(pending_reply={
                                              "kind": "zusage", "message_id": m,
                                              "summary": "Auf die Zusage antworten (Dank, Details folgen).",
                                              "text": ""}))
                        item["action"] = "Wartet auf deine Freigabe: auf die Zusage antworten."
                item["pending"] = bool(get_job(self.store.snapshot(), item["job_id"]).get("pending_reply"))
            except termine.CalendarExpired as error:
                # Verbindung abgelaufen: Kalender als getrennt markieren, Automatik pausieren
                self.store.change(lambda state: state["settings"].update(google_connected=False, auto_schedule=False))
                item["action"] = str(error)
                self.store.log(str(error))
            except Exception as error:
                item["action"] = f"Automatik gestoppt – bitte selbst antworten ({str(error)[:120]})."
                self.store.log(f"Automatische Antwort an {item['company']} fehlgeschlagen: {error}")
        return [{key: value for key, value in item.items() if key != "reply"} for item in found]

    # --- Vorstellungsgespräche automatisch abstimmen (termine.py) ---------------------------
    def calendar(self):
        """Verbundener Google Kalender oder None (Refresh-Token liegt im Schlüsselbund)."""
        from . import schluesselbund
        settings = self.store.snapshot()["settings"]
        if not settings.get("google_connected") or not settings.get("google_client_id"):
            return None
        token = schluesselbund.load("google-calendar", settings["google_client_id"])
        if not token:
            return None
        return termine.GoogleCalendar(settings["google_client_id"], settings["google_client_secret"], token)

    def connect_calendar(self, authorize=termine.authorize):
        """Einmalige Google-Anmeldung im Browser; Refresh-Token in den Schlüsselbund."""
        from . import schluesselbund
        settings = self.store.snapshot()["settings"]
        token = authorize(settings["google_client_id"], settings["google_client_secret"])
        schluesselbund.save("google-calendar", settings["google_client_id"], token)
        self.store.change(lambda state: state["settings"].update(google_connected=True))

    def disconnect_calendar(self):
        from . import schluesselbund
        settings = self.store.snapshot()["settings"]
        schluesselbund.delete("google-calendar", settings.get("google_client_id", ""))
        self.store.change(lambda state: state["settings"].update(google_connected=False, auto_schedule=False))

    def schedule(self, job_id: str, message: dict, calendar=None, get=None, execute: bool = True) -> str:
        """Eine eingegangene Mail zum Vorstellungsgespräch verarbeiten (siehe termine.py).
        execute=False: nur planen und als „wartet auf Freigabe“ ablegen (Einstellung „nachfragen“).
        Rückgabe: Beschreibung für Verlauf/Benachrichtigung ("" = nichts zu tun)."""
        state = dict(self.store.job(job_id).get("interview") or {})
        if state.get("last_handled") == message.get("message_id"):
            return ""
        calendar = calendar or self.calendar()
        if calendar is None:
            return ""
        data = self.store.snapshot()
        job, profile, settings = get_job(data, job_id), data["profile"], data["settings"]
        prefs = {key: profile.get(key, value) for key, value in termine.DEFAULT_PREFS.items()}
        ask = lambda m, system, prompt, schema: generate(m, system, prompt, schema, **self._fetch_kwargs())
        info = termine.extract(message, job, settings["model"], ask)
        origin = " ".join(part for part in (profile.get("street", ""), profile.get("city", "")) if part.strip())
        destination = info["address"] or (f"{job['company']}, {job['location']}" if job.get("location") else "")
        try:
            travel = termine.travel_minutes(origin, destination, prefs, info["format"], **({"get": get} if get else {}))
        except Exception:
            travel = int(prefs["travel_fixed"])          # Kartendienst nicht erreichbar: fester Wert
        if execute:
            return self._act(job_id, message, info, travel, prefs, calendar)
        # Nur planen: was würde passieren? -> als Frage an der Bewerbung ablegen
        plan = termine.decide(info, state, self._busy(calendar, state), prefs, travel)
        if plan.action in ("none", "ask_user"):
            note = "" if plan.action == "none" else "Bitte selbst klären: " + plan.reason
        else:
            note = self._describe(plan)
            pending = {"kind": "termin", "message_id": message.get("message_id"), "travel": travel,
                       "info": {**info, "slots": [[s.isoformat(), e.isoformat()] for s, e in info["slots"]],
                                "confirmed": info["confirmed"].isoformat() if info["confirmed"] else ""},
                       "summary": note,
                       "text": "" if plan.action == "cancel" else termine.reply_text(plan, message, profile, info)}
            self.store.change(lambda state_: get_job(state_, job_id).update(pending_reply=pending))
            note = "Wartet auf deine Freigabe: " + note
        self.store.change(lambda state_: get_job(state_, job_id).setdefault("interview", {}).update(
            last_handled=message.get("message_id")))
        return note

    @staticmethod
    def _describe(plan) -> str:
        if plan.action == "cancel":
            return "Gespräch wurde abgesagt – Kalendereinträge entfernen."
        if plan.action == "accept":
            return f"Termin zusagen und eintragen: {termine.when(plan.slot[0])}."
        if plan.action == "confirm":
            return f"Bestätigten Termin fest eintragen: {termine.when(plan.slot[0])}."
        return "Neue Termine vorschlagen und vormerken: " + "; ".join(termine.when(s) for s, _ in plan.proposals) + "."

    @staticmethod
    def _busy(calendar, state) -> list:
        """Belegte Zeiten der nächsten Monate – ohne die eigenen Vormerkungen dieser Bewerbung."""
        now_ = datetime.now(termine.ZONE)
        busy = calendar.busy(now_, now_ + timedelta(days=termine.MAX_DAYS_AHEAD))
        own = {(event["start"], event["end"]) for event in state.get("events", [])}
        return [(s, e) for s, e in busy if (s.isoformat(), e.isoformat()) not in own]

    def approve_pending(self, job_id: str, calendar=None) -> str:
        """„Senden“ auf die Frage: geplanten Schritt jetzt ausführen (Kalender wird frisch geprüft)."""
        data = self.store.snapshot()
        job = get_job(data, job_id)
        pending = job.get("pending_reply")
        if not pending:
            raise ValueError("Es wartet keine Antwort auf Freigabe.")
        message = next((reply for reply in job.get("replies", []) if reply.get("message_id") == pending["message_id"]),
                       None)
        if message is None:
            raise ValueError("Die zugehörige Nachricht ist nicht mehr vorhanden.")
        if pending["kind"] == "zusage":
            note = self.offer_reply(job_id)
        else:
            calendar = calendar or self.calendar()
            if calendar is None:
                raise ValueError("Der Google Kalender ist nicht verbunden.")
            info = dict(pending["info"])
            info["slots"] = [(termine._parse_time(s), termine._parse_time(e)) for s, e in info["slots"]]
            info["confirmed"] = termine._parse_time(info["confirmed"]) if info["confirmed"] else None
            prefs = {key: data["profile"].get(key, value) for key, value in termine.DEFAULT_PREFS.items()}
            try:
                note = self._act(job_id, message, info, pending["travel"], prefs, calendar)
            except termine.CalendarExpired:
                self.store.change(lambda state: state["settings"].update(google_connected=False))
                raise
        self.store.change(lambda state: get_job(state, job_id).pop("pending_reply", None))
        return note

    def reject_pending(self, job_id: str):
        """„Nicht senden“: Frage verwerfen, nichts wird geschrieben."""
        def update(state):
            job = get_job(state, job_id)
            if job.pop("pending_reply", None):
                state["history"].append({"time": now(), "message": f"Automatische Antwort an {job['company']} verworfen."})
        self.store.change(update)

    def _act(self, job_id: str, message: dict, info: dict, travel: int, prefs: dict, calendar) -> str:
        """Entscheiden und ausführen: erst Kalender, dann Mail – scheitert die Mail, werden neue
        Einträge entfernt."""
        data = self.store.snapshot()
        job, profile = get_job(data, job_id), data["profile"]
        state = dict(job.get("interview") or {})
        plan = termine.decide(info, state, self._busy(calendar, state), prefs, travel)
        state.update(last_handled=message.get("message_id"), travel=travel,
                     format=info["format"] if info["format"] != "unbekannt" else state.get("format", "unbekannt"),
                     address=info["address"] or state.get("address", ""), link=info["link"] or state.get("link", ""))
        record = job.get("application_record") or {}
        description, location = termine.event_details(job, info, message, record)
        title = f"Vorstellungsgespräch: {job['company']} – {job['title']}"
        created, note = [], ""

        def add(summary, start, end, tentative=False, kind="gespräch"):
            event_id = calendar.create(summary, start, end, description, location, tentative)
            created.append({"id": event_id, "start": start.isoformat(), "end": end.isoformat(),
                            "kind": kind, "tentative": tentative})

        def add_with_travel(start, end):
            # Gespräch fest eintragen, dazu Vorbereitung und Fahrt als eigene, blockierende Einträge
            add(title, start, end)
            if travel:
                add(f"Anfahrt: {job['company']}", start - timedelta(minutes=travel), start, kind="fahrt")
                add(f"Rückfahrt: {job['company']}", end, end + timedelta(minutes=travel), kind="fahrt")
            if prefs["prep_minutes"]:
                begin = start - timedelta(minutes=travel + prefs["prep_minutes"])
                add(f"Vorbereitung: {job['company']}", begin, start - timedelta(minutes=travel), kind="vorbereitung")

        def clear():
            for event in state.get("events", []):
                calendar.delete(event["id"])

        try:
            if plan.action == "cancel":
                clear()
                state.update(events=[], status="abgesagt", proposals=[])
                note = "Gespräch abgesagt – Kalendereinträge entfernt."
            elif plan.action in ("accept", "confirm"):
                add_with_travel(*plan.slot)
                self._schedule_reply(job_id, termine.reply_text(plan, message, profile, info), created, calendar)
                clear()
                state.update(events=created, status="bestätigt", proposals=[],
                             slot=[plan.slot[0].isoformat(), plan.slot[1].isoformat()])
                note = f"Termin zugesagt und eingetragen: {termine.when(plan.slot[0])}."
            elif plan.action == "propose":
                for start, end in plan.proposals:
                    add(f"Vorgemerkt: {title}", start, end, tentative=True)
                self._schedule_reply(job_id, termine.reply_text(plan, message, profile, info), created, calendar)
                clear()
                state.update(events=created, status="vorgeschlagen", rounds=state.get("rounds", 0) + 1,
                             proposals=[[s.isoformat(), e.isoformat()] for s, e in plan.proposals])
                note = "Neue Termine vorgeschlagen und vorgemerkt: " + "; ".join(
                    termine.when(start) for start, _ in plan.proposals) + "."
            elif plan.action == "ask_user":
                note = "Bitte selbst klären: " + plan.reason
        finally:
            def update(current_state):
                get_job(current_state, job_id)["interview"] = state
                if note:
                    current_state["history"].append({"time": now(), "message": f"Termin {job['company']}: {note}"})
            self.store.change(update)
        return note

    def _schedule_reply(self, job_id, text, created, calendar):
        """Antwort im Mailverlauf senden; scheitert das, neu angelegte Kalendereinträge zurücknehmen."""
        try:
            self.reply(job_id, text)
        except Exception:
            for event in created:
                calendar.delete(event["id"])
            created.clear()
            raise

    def offer_reply(self, job_id: str) -> str:
        """Automatische, unverbindliche Antwort auf eine Zusage (Stellenangebot)."""
        data = self.store.snapshot()
        job = get_job(data, job_id)
        incoming = [reply for reply in job.get("replies", []) if reply.get("direction") == "in"]
        if job.get("offer_answered") or not incoming:
            return ""
        text = (termine.salutation(incoming[-1]) + "\n\nvielen Dank für Ihre Zusage – darüber freue ich mich sehr! "
                "Ich melde mich zeitnah bei Ihnen, um die nächsten Schritte und offenen Details zu besprechen."
                f"\n\nMit freundlichen Grüßen\n{data['profile'].get('name', '')}")
        self.reply(job_id, text)
        self.store.change(lambda state: get_job(state, job_id).update(offer_answered=True))
        return "Auf die Zusage geantwortet (Dank, Details folgen)."

    def set_outcome(self, job_id: str, outcome: str):
        if outcome not in postfach.OUTCOMES:
            raise ValueError("Unbekannter Bewerbungsstand.")
        self.store.change(lambda state: get_job(state, job_id).update(outcome=outcome))

    def mark_read(self, job_id: str):
        def update(state):
            for reply in get_job(state, job_id).get("replies", []):
                reply["read"] = True
        self.store.change(update)

    def suggest_reply(self, job_id: str) -> str:
        """KI-Entwurf für die Antwort auf die letzte Nachricht der Firma (nur Vorschlag)."""
        data = self.store.snapshot()
        job = get_job(data, job_id)
        incoming = [reply for reply in job.get("replies", []) if reply.get("direction") == "in"]
        if not incoming:
            raise ValueError("Es gibt noch keine Nachricht der Firma.")
        return reply_draft(incoming[-1], job, data["profile"], data["settings"]["model"], **self._fetch_kwargs())

    def reply(self, job_id: str, text: str, smtp_factory=None):
        """Auf die letzte Antwort der Firma antworten – als echte Antwort im selben Mailverlauf."""
        data = self.store.snapshot()
        job = get_job(data, job_id)
        profile, settings = data["profile"], data["settings"]
        incoming = [reply for reply in job.get("replies", []) if reply.get("direction") == "in"]
        if not incoming:
            raise ValueError("Es gibt noch keine Antwort, auf die du antworten kannst.")
        if not text.strip():
            raise ValueError("Bitte einen Antworttext schreiben.")
        gaps = PLACEHOLDER.findall(text)
        if gaps:
            # Platzhalter aus dem KI-Vorschlag dürfen nie bei der Firma ankommen
            raise ValueError("Bitte zuerst die Platzhalter ausfüllen: " + ", ".join(dict.fromkeys(gaps)))
        last = incoming[-1]
        if not valid_email(last.get("from_addr", "")):
            raise ValueError("Die Antwort hat keine gültige Absenderadresse.")
        message = EmailMessage()
        message["From"] = formataddr((profile["name"], profile["email"]))
        message["To"] = last["from_addr"]
        subject = re.sub(r"[\r\n]", " ", last.get("subject", "") or "Ihre Nachricht")
        message["Subject"] = subject if re.match(r"(?i)(re|aw):", subject) else "Re: " + subject
        message["Date"] = formatdate(localtime=True)
        message["Message-ID"] = make_msgid(domain=profile["email"].split("@", 1)[1])
        if last.get("message_id"):
            message["In-Reply-To"] = last["message_id"]
            message["References"] = (last.get("references", "") + " " + last["message_id"]).strip()
        message.set_content(text.strip())
        self._smtp_send(settings, message, profile["email"], [last["from_addr"]], smtp_factory)
        record = job.get("application_record") or {}
        if record.get("folder") and Path(record["folder"]).is_dir():
            reply_file = Path(record["folder"]) / f"Antwort_{datetime.now():%Y%m%d-%H%M%S}.eml"
            reply_file.write_bytes(bytes(message))
            reply_file.chmod(0o600)

        def update(state):
            current = get_job(state, job_id)
            current.setdefault("replies", []).append(
                {"direction": "out", "from_addr": profile["email"], "to": last["from_addr"],
                 "subject": message["Subject"], "date": now(), "text": text.strip(),
                 "message_id": message["Message-ID"], "read": True})
            state["history"].append({"time": now(), "message": f"Antwort an {current['company']} gesendet."})
        self.store.change(update)

    def _smtp_send(self, settings, message, sender, recipients, smtp_factory=None):
        """Eine einzelne Mail über den eingerichteten SMTP-Server senden (verschlüsselt)."""
        if not settings["smtp_host"].strip() or not settings["smtp_user"].strip() or not self.password:
            raise ValueError("SMTP-Server, Benutzername oder App-Passwort fehlen in den Einstellungen.")
        security = settings.get("smtp_security", "SSL")
        context = ssl.create_default_context()
        factory = smtp_factory or (smtplib.SMTP_SSL if security == "SSL" else smtplib.SMTP)
        kwargs = {"timeout": 30, **({"context": context} if security == "SSL" else {})}
        with factory(settings["smtp_host"], int(settings["smtp_port"]), **kwargs) as smtp:
            if security == "STARTTLS":
                smtp.ehlo()
                smtp.starttls(context=context)
                smtp.ehlo()
            smtp.login(settings["smtp_user"], self.password)
            if smtp.send_message(message, from_addr=sender, to_addrs=recipients):
                raise ValueError("Der Mailserver hat den Empfänger abgewiesen.")

    def remember_password(self, enabled: bool):
        """Schalter „Passwort im Schlüsselbund speichern“: speichern bzw. wieder löschen."""
        from . import schluesselbund
        settings = self.store.snapshot()["settings"]
        if enabled:
            schluesselbund.save(settings["smtp_host"], settings["smtp_user"], self.password)
        else:
            schluesselbund.delete(settings["smtp_host"], settings["smtp_user"])
        self.store.change(lambda state: state["settings"].update(keyring=enabled))

    # --- Freigabe: Ja / Nein -------------------------------------------------------------
    def route(self, job: dict) -> tuple[str, str]:
        """Bewerbungsweg: ("email", Adresse), ("portal", Link zur Anzeige/zum Portal) oder ("", "")."""
        address = job.get("recipient") or (job["email_candidates"][0] if len(job.get("email_candidates", [])) == 1 else "")
        if valid_email(address):
            return "email", address
        if job.get("url"):
            return "portal", job["url"]
        return "", ""

    def queue_preview(self, job_id: str, width: int = 420) -> Path:
        """Kleines Vorschaubild des Anschreibens für die Freigabekarte (zwischengespeichert,
        solange sich Entwurf und Unterlagen nicht ändern)."""
        import pymupdf
        data = self.store.snapshot()
        job = get_job(data, job_id)
        if not job.get("draft", "").strip():
            raise ValueError("Noch kein Anschreiben.")
        key = hashlib.sha256(json.dumps([job["draft"], job["title"], job["company"], job.get("address"),
                                         data["settings"].get("documents", {})], sort_keys=True).encode()).hexdigest()[:16]
        folder = self.store.directory / "Vorschau" / job_id / "karte"
        picture = folder / f"{key}.png"
        if picture.is_file():
            return picture
        if folder.exists():
            shutil.rmtree(folder)
        result = documents.build_package(data, job, folder / "mappe")
        # Seite des Anschreibens: aus den Seitenrollen der Vorlage oder aus den Teilen der Mappe
        roles = result.get("roles") or []
        if "letter" in roles:
            page = roles.index("letter")
        else:
            page = 0
            for title, part in result["parts"]:
                if title == "Anschreiben":
                    break
                page += documents.page_count(part)
            page = min(page, documents.page_count(result["package"]) - 1)
        with pymupdf.open(result["package"]) as document:
            target = document[page]
            target.get_pixmap(matrix=pymupdf.Matrix(width / target.rect.width, width / target.rect.width)).save(picture)
        shutil.rmtree(folder / "mappe", ignore_errors=True)
        return picture

    def mail_preview(self, job_id: str) -> dict:
        """Genau die E-Mail, die „Ja“ senden würde – gebaut wie beim Versand, aber nicht gesendet.
        Rückgabe: {"from", "to", "subject", "body", "attachments": [(Name, Bytes)]}"""
        data = self.store.snapshot()
        job = get_job(data, job_id)
        route, address = self.route(job)
        if route != "email":
            raise ValueError("Für diese Stelle gibt es keine E-Mail-Adresse.")
        preview_job = {**job, "recipient": address, "recipient_confirmed": True}
        # Zwischenspeichern wie das Kartenbild (queue_preview): die Mail mitsamt PDF-Anhängen zu
        # bauen dauert Sekunden. Neu gebaut wird nur, wenn sich Stelle, Profil oder Einstellungen
        # ändern (Zeitstempel wie "mail_checked_at" zählen nicht, sonst wäre alle 30 min alles neu).
        settings = {k: v for k, v in data["settings"].items() if not k.endswith("_at")}
        key = hashlib.sha256(json.dumps([preview_job, data.get("profile"), settings], sort_keys=True,
                                        default=str).encode()).hexdigest()[:16]
        cache = self.store.directory / "Vorschau" / job_id / f"mail-{key}.json"
        if cache.is_file():
            try:
                cached = json.loads(cache.read_text(encoding="utf-8"))
                cached["attachments"] = [tuple(item) for item in cached["attachments"]]
                return cached
            except (OSError, ValueError, KeyError):
                pass
        with tempfile.TemporaryDirectory(prefix="jobpilot-mail-") as folder:
            message = self._message(data, preview_job, Path(folder))
        body = message.get_body(("plain",))
        result = {"from": message["From"], "to": message["To"], "subject": message["Subject"],
                  "body": body.get_content() if body else "",
                  "attachments": [(part.get_filename(), len(part.get_content()))
                                  for part in message.iter_attachments()]}
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            for old in cache.parent.glob("mail-*.json"):     # nur die aktuelle Fassung behalten
                old.unlink(missing_ok=True)
            cache.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass                                             # ohne Cache geht es auch
        return result

    def approve(self, job_id: str, smtp_factory=None) -> dict:
        """"Ja" in der Freigabe. Mit E-Mail-Adresse: sofort senden. Nur Portal: Mappe als PDF
        ablegen und zurückgeben, was die Oberfläche öffnen soll (Portal, Ordner, Text).
        Rückgabe: {"route": "email"|"portal"|"refreshed", "message": …, "url", "files"}"""
        data = self.store.snapshot()
        job = get_job(data, job_id)
        if job["status"] in FINAL_STATES:
            raise ValueError("Für diese Stelle ist bereits eine Bewerbung erfasst.")
        if not job.get("draft", "").strip():
            raise ValueError("Es gibt noch kein Anschreiben für diese Stelle.")
        if firma.is_placeholder(job["company"]):
            self.ensure_company(job_id)          # letzter Versuch, bevor die Freigabe scheitert
            job = self.store.job(job_id)
        firma.require(job)
        if self.refresh_draft(job_id):
            # Vorlage geändert: nie den alten Text abschicken, den neuen aber auch nicht ungesehen –
            # der Nutzer prüft ihn und klickt noch einmal „Ja“
            return {"route": "refreshed", "message": "Deine Vorlage wurde geändert – das Anschreiben ist neu "
                    "erstellt. Bitte kurz prüfen und dann noch einmal „Ja, bewerben“ klicken."}
        if not anschrift.complete(job.get("address")):
            self.ensure_address(job_id)          # letzter Versuch, bevor die Freigabe scheitert
            job = self.store.job(job_id)
        anschrift.require(job)                   # ohne vollständige Anschrift geht nichts raus
        route, target = self.route(job)
        if route == "email":
            self.store.change(lambda state: get_job(state, job_id).update(
                recipient=target, recipient_confirmed=True, draft_approved=True))
            self.send(job_id, smtp_factory=smtp_factory)
            return {"route": "email", "message": f"Bewerbung an {target} gesendet (vom Mailserver angenommen)."}
        if route == "portal":
            files = self.export(job_id)

            def update(state):
                current = get_job(state, job_id)
                current.update(status=PORTAL_STATE, draft_approved=True, export_folder=str(files[0].parent))
                state["history"].append({"time": now(), "message":
                                         f"Freigegeben fürs Portal: {current['title']} bei {current['company']}."})
            self.store.change(update)
            return {"route": "portal", "url": target, "files": files, "text": job["draft"],
                    "message": "Portal und Bewerbungsmappe geöffnet – dort hochladen und absenden, "
                               "danach „Abgeschickt“ klicken."}
        raise ValueError("Weder E-Mail-Adresse noch Bewerbungslink in der Anzeige. "
                         "Bitte unter „Bearbeiten“ eine Adresse eintragen.")

    # --- Bewerbungsunterlagen -----------------------------------------------------------
    def import_document(self, kind: str, source: Path) -> str:
        """Unterlage übernehmen. Eine komplette Bewerbung (kind "application") wird gesondert
        als Designvorlage eingelesen, siehe import_application. Lebenslauf und Anschreiben werden zusätzlich als
        Text gelesen: der Lebenslauf füllt ein leeres Profil, das Anschreiben wird
        zur Vorlage, solange noch die Standardvorlage eingetragen ist. Rückgabe: Meldung."""
        if kind == "application":
            return self.import_application(source)
        stored = documents.store_document(self.store.directory / "Unterlagen", kind, source)
        text = ""
        if kind in ("cv", "letter") and stored.suffix.lower() in documents.TEXT_SUFFIXES:
            try:
                text = import_text(stored)
            except ValueError:
                text = ""   # z. B. eingescanntes PDF: Datei bleibt trotzdem Teil der Mappe
        notes = [f"{documents.KINDS[kind]} übernommen."]

        def update(data):
            docs = {**documents.default_documents(), **data["settings"].get("documents", {})}
            if kind == "certificates":
                docs["certificates"] = docs["certificates"] + [str(stored)]
            else:
                docs[kind] = str(stored)
            data["settings"]["documents"] = docs
            if kind == "cv" and text and not data["profile"]["summary"].strip():
                data["profile"]["summary"] = text
                notes.append("Der Text steht jetzt im Profil – bitte kurz prüfen.")
            if kind == "letter" and text and data["template"].strip() in ("", defaults()["template"].strip()):
                data["template"] = text
                notes.append("Es ist jetzt deine Vorlage. „Mit KI anpassen“ passt es je Stelle an.")
            if kind in ("cv", "letter") and not text:
                notes.append("Kein Text lesbar (eingescannt?) – die Datei wird trotzdem verwendet.")
        self.store.change(update)
        return " ".join(notes)

    def import_application(self, source: Path) -> str:
        """Komplette Bewerbung (PDF/DOCX) als Designvorlage hinterlegen.
        Word wird einmal in PDF umgewandelt: daran erkennt Jobpilot Seitenrollen, alte Firma,
        Stelle und Brieftext, und das ist die "Vorher"-Ansicht der Vorschau."""
        from . import vorlage
        folder = self.store.directory / "Unterlagen"
        stored = documents.store_document(folder, "application", source)
        original = stored if stored.suffix.lower() == ".pdf" else vorlage.to_pdf(stored, folder)
        profile = self.store.snapshot()["profile"]
        info = vorlage.analyze(original, {}, profile)
        notes = ["Komplette Bewerbung übernommen: " + ", ".join(
            f"S. {i + 1} {vorlage.ROLES[role]}" for i, role in enumerate(info["roles"])) + "."]

        def update(data):
            docs = {**documents.default_documents(), **data["settings"].get("documents", {})}
            docs.update(application=str(stored), application_pdf=str(original), application_fields={})
            data["settings"]["documents"] = docs
            # Brieftext wird zur Vorlage für neue Anschreiben (wie beim hochgeladenen Anschreiben)
            # Eine Vorlage ohne Platzhalter ist eine Kopie des Briefs -> durch den neuen Brief ersetzen,
            # damit Korrekturen in der hochgeladenen Datei (z. B. "drei Jahre") auch ankommen.
            # Ein selbst geschriebenes Gerüst mit {firma}/{stelle} bleibt; dann nur ein Hinweis.
            current = data["template"].strip()
            if info["letter_text"] and info["letter_text"].strip() != current:
                if current in ("", defaults()["template"].strip()) or not has_placeholders(current):
                    data["template"] = info["letter_text"]
                    notes.append("Der Brieftext ist jetzt deine Vorlage; vorhandene Entwürfe werden "
                                 "daraus neu erstellt.")
                else:
                    notes.append("Deine Vorlage mit {firma}/{stelle} bleibt – bitte prüfen, ob sie zum "
                                 "neuen Brieftext passt.")
        self.store.change(update)
        return " ".join(notes + info["problems"])

    def application_info(self) -> dict | None:
        """Erkennung der hinterlegten Bewerbung (mit Korrekturen) für die Oberfläche."""
        from . import vorlage
        docs = self.store.snapshot()["settings"].get("documents", {})
        if not docs.get("application_pdf"):
            return None
        return vorlage.analyze(Path(docs["application_pdf"]), docs.get("application_fields", {}),
                               self.store.snapshot()["profile"])

    def set_application_fields(self, company: str, title: str, roles: list[str] | None = None):
        """Korrekturen der Erkennung speichern (leere Felder = automatische Erkennung)."""
        def update(data):
            docs = {**documents.default_documents(), **data["settings"].get("documents", {})}
            fields = {"company": company.strip(), "title": title.strip()}
            if roles:
                fields["roles"] = list(roles)
            docs["application_fields"] = fields
            data["settings"]["documents"] = docs
        self.store.change(update)

    def document_text(self, kind: str) -> str:
        """Text eines hochgeladenen Lebenslaufs/Anschreibens (für "Übernehmen")."""
        path = self.store.snapshot()["settings"].get("documents", {}).get(kind, "")
        if not path:
            raise ValueError(f"Kein {documents.KINDS[kind]} hochgeladen.")
        return import_text(Path(path))

    def remove_document(self, kind: str, index: int | None = None):
        def update(data):
            docs = {**documents.default_documents(), **data["settings"].get("documents", {})}
            if kind == "certificates" and index is not None:
                docs["certificates"] = [c for i, c in enumerate(docs["certificates"]) if i != index]
            elif kind == "application":
                docs.update(application="", application_pdf="", application_fields={})
            else:
                docs[kind] = ""
            data["settings"]["documents"] = docs
        self.store.change(update)

    def country_hints(self, job: dict) -> list[str]:
        """Hinweise nach dem Bewerbungsstandard des Ziellands der Stelle (land.STANDARDS)."""
        documents_ = self.store.setting("documents", {}) or {}
        return land.country_hints(job, documents_)

    def preview(self, job_id: str) -> dict:
        """Angepasste Mappe erzeugen und ihre Seiten als Bilder liefern.
        Rückgabe: {"after": Seiten neu, "before": Seiten der Vorlage (nur mit Designvorlage),
        "marked": neue Seiten mit markierten Änderungen, "warnings": Hinweise, "pdf": Mappe}"""
        from . import vorlage
        self.refresh_draft(job_id)               # Vorschau zeigt immer den Text der aktuellen Vorlage
        data = self.store.snapshot()
        job = get_job(data, job_id)
        folder = self.store.directory / "Vorschau" / job_id
        if folder.exists():
            shutil.rmtree(folder)
        result = documents.build_package(data, job, folder / "mappe")
        preview = {"after": vorlage.render_pages(result["package"], folder, "neu"), "before": [], "marked": [],
                   # Hinweise zum Bewerbungsstandard des Ziellands (z. B. Foto in Österreich) dazu
                   "warnings": result.get("warnings", []) + self.country_hints(job),
                   "pdf": result["package"]}
        if result.get("original"):
            preview["before"] = vorlage.render_pages(result["original"], folder, "alt")
            preview["marked"] = vorlage.render_pages(result["package"], folder, "markiert", marks=result["changes"])
        return preview

    # --- Automatik ----------------------------------------------------------------------
    def auto_reasons(self, data: dict, job: dict) -> list[str]:
        """Gründe gegen einen automatischen Versand (leer = darf automatisch gesendet werden)."""
        settings = data["settings"]
        reasons = eligibility(job, data["search"])
        review = job.get("review")
        if settings.get("send_mode") != "automatic":
            reasons.append("Versandmodus ist „Freigabe“")
        if not settings.get("auto_enabled"):
            reasons.append("Automatik ist ausgeschaltet")
        if not job.get("seen_at") or job["seen_at"] != data.get("last_search"):
            reasons.append("Stelle wurde im letzten Suchlauf nicht bestätigt")
        if not review or review.get("fingerprint") != context_fingerprint(data["profile"], job, data["search"]):
            reasons.append("Aktuelle KI-Bewertung fehlt")
        elif review["score"] < int(settings["min_score"]) or review["gaps"]:
            reasons.append("Passung zu niedrig oder Lücken in der Bewertung")
        if job.get("draft_kind") == "Vorlage":
            if not settings.get("template_confirmed"):
                reasons.append("Vorlage ist nicht für automatischen Versand freigegeben")
            elif job.get("draft") != render_template(data["template"], data["profile"], job):
                reasons.append("Entwurf entspricht nicht mehr der Vorlage")
        elif job.get("draft_kind") == "KI":
            if not settings.get("auto_ai_text"):
                reasons.append("KI-Texte werden nur nach persönlicher Freigabe gesendet")
        else:
            reasons.append("Kein automatisch erstellter Entwurf")
        if not valid_email(job.get("recipient", "")) or not job.get("recipient_confirmed"):
            reasons.append("Keine eindeutige Bewerbungsadresse in der Anzeige")
        if not anschrift.complete(job.get("address")):
            reasons.append("Firmenanschrift unvollständig")
        elif job["address"].get("source") not in anschrift.TRUSTED_SOURCES:
            reasons.append("Firmenanschrift nur aus OpenStreetMap – bitte prüfen")
        return reasons

    def backlog(self) -> int:
        """Stellen aus dem letzten Suchlauf, die noch auf eine KI-Bewertung warten."""
        data = self.store.snapshot()
        return sum(1 for job in data["jobs"]
                   if job["status"] == "Neu" and job.get("seen_at") == data.get("last_search")
                   and not job.get("review"))

    def cycle(self, progress=lambda text: None, search=True):
        """Ein begrenzter Durchlauf; Stoppen wirkt zwischen den einzelnen Schritten.
        search=False: nur weiter bewerten/vorbereiten (Nachlauf, ohne neue Suche).
        Ein Fehler bei einer Stelle wird notiert und übersprungen – er stoppt nicht den Lauf."""
        if search:
            progress(self.search())
        checked = queued = sent = failed = 0
        for snapshot_job in self.store.snapshot()["jobs"]:
            try:
                result = self._cycle_job(snapshot_job["id"], checked, progress)
            except StopIteration:
                break
            except Exception as error:                   # Netzwerk, KI, Layout …: nächste Stelle
                failed += 1
                message = str(error)
                # Fehler merken (mit Kennung von Profil/Vorlage): nach einer Änderung neuer Versuch
                def remember(state, j=snapshot_job["id"], m=message):
                    current = get_job(state, j)
                    current.update(cycle_error=m[:300], cycle_error_key=draft_fingerprint(state, current))
                self.store.change(remember)
                self.store.log(f"Automatik: {snapshot_job['title']} bei {snapshot_job['company']} "
                               f"übersprungen – {message[:200]}")
                continue
            checked += result in ("checked", "checked+queued")
            queued += result in ("queued", "checked+queued")
            sent += result == "sent"
        message = (f"Suchlauf fertig: {checked} geprüft, {queued} zur Freigabe, {sent} gesendet"
                   + (f", {failed} übersprungen" if failed else "") + ".")
        self.store.log(message)
        return message

    def _cycle_job(self, job_id: str, checked: int, progress) -> str:
        """Eine Stelle im Automatiklauf: bewerten, Anschreiben, senden oder zur Freigabe.
        Rückgabe: "", "checked", "queued", "checked+queued" oder "sent"."""
        data = self.store.snapshot()
        settings = data["settings"]
        if not settings.get("auto_enabled"):
            raise StopIteration                  # Automatik wurde ausgeschaltet
        job = get_job(data, job_id)
        if (job["status"] in FINAL_STATES or job["status"] in ("Ignoriert", QUEUE_STATE, PORTAL_STATE)
                or job.get("seen_at") != data.get("last_search") or eligibility(job, data["search"])
                or (job.get("cycle_error") and job.get("cycle_error_key") == draft_fingerprint(data, job))):
            return ""
        review, reviewed = job.get("review"), False
        if not review or review.get("fingerprint") != context_fingerprint(data["profile"], job, data["search"]):
            if checked >= MAX_REVIEWS_PER_CYCLE:
                return ""
            progress("Prüfe: " + job["title"] + " · " + job["company"])
            self.review(job["id"])
            reviewed = True
        data = self.store.snapshot()
        job = get_job(data, job["id"])
        # Filter erneut prüfen: Bei der Bundesagentur steht die Beschreibung (und damit
        # z. B. ein Ausschlussbegriff) erst nach dem Nachladen zur Verfügung
        if eligibility(job, data["search"]) or job["review"]["score"] < int(settings["min_score"]):
            return "checked" if reviewed else ""
        automatic = settings.get("send_mode") == "automatic"
        if not job.get("draft") or (draft_is_stale(data, job) and job.get("draft_kind") != "Manuell"):
            # fehlt oder stammt aus einer älteren Vorlage -> neu schreiben
            # automatisch nur KI-Texte, wenn ausdrücklich erlaubt; sonst die Vorlage
            # Vorlage ohne Platzhalter (z. B. hochgeladenes Anschreiben): immer KI,
            # damit keine alte Firma im Text steht; im Vollautomatik-Modus greift dann die KI-Regel
            use_ai = (settings.get("draft_style") == "ai" or not has_placeholders(data["template"])) and \
                (not automatic or settings.get("auto_ai_text") or not has_placeholders(data["template"]))
            progress("Schreibe Anschreiben: " + job["company"])
            self.prepare(job["id"], ai=use_ai)
        if not anschrift.complete(job.get("address")):
            progress("Suche Anschrift: " + job["company"])
            self.ensure_address(job["id"])       # nichts gefunden: Stelle wartet in der Freigabe
        data = self.store.snapshot()
        job = get_job(data, job["id"])
        if not job.get("recipient") and len(job.get("email_candidates", [])) == 1:
            # genau eine Adresse in der Anzeige: im Automatikmodus als bestätigt übernehmen
            address = job["email_candidates"][0]
            self.store.change(lambda state: get_job(state, job["id"]).update(
                recipient=address, recipient_confirmed=automatic))
        data = self.store.snapshot()
        job = get_job(data, job["id"])
        if automatic and not self.auto_reasons(data, job):
            progress("Versende: " + job["company"])
            try:
                self.send(job["id"], automatic=True)
                return "sent"
            except ValueError as error:
                self.store.log(f"Automatischer Versand an {job['company']} nicht möglich: {error}")
        self.set_status(job["id"], QUEUE_STATE)
        return "checked+queued" if reviewed else "queued"

    # --- Versand und Export -------------------------------------------------------------
    def letter_pdf(self, data: dict, job: dict, folder: Path) -> Path:
        from .letter import render_letter   # Cairo erst laden, wenn wirklich ein PDF entsteht
        path = folder / f"Anschreiben_{file_slug(job)}.pdf"
        return render_letter(path, data["profile"], job, job["draft"])

    def _message(self, data: dict, job: dict, workdir: Path) -> EmailMessage:
        profile = data["profile"]
        if not profile["name"].strip() or not valid_email(profile["email"]):
            raise ValueError("Name und gültige Absenderadresse fehlen im Profil.")
        if not valid_email(job.get("recipient", "")) or not job.get("recipient_confirmed"):
            raise ValueError("Bitte eine Bewerbungsadresse eintragen und bestätigen.")
        if not job.get("draft", "").strip():
            raise ValueError("Das Anschreiben fehlt.")
        firma.require(job)
        if job.get("draft_fingerprint") != draft_fingerprint(data, job):
            raise ValueError("Profil oder Vorlage geändert. Bitte den Entwurf neu erstellen.")
        message = EmailMessage()
        message["From"] = formataddr((profile["name"], profile["email"]))
        message["To"] = job["recipient"]
        from .vorlage import short_title
        message["Subject"] = "Bewerbung als " + re.sub(r"[\r\n]", " ", short_title(job["title"]))
        message["Date"] = formatdate(localtime=True)
        message["Message-ID"] = make_msgid(domain=profile["email"].split("@", 1)[1])
        files = []
        if data["settings"].get("letter_pdf", True):
            message.set_content(cover_mail(profile, job))
            mappe = documents.build_package(data, job, workdir)
            if data["settings"].get("documents", {}).get("package", "single") == "single":
                files.append(mappe["package"])               # eine PDF: Deckblatt … Zeugnisse
            else:                                            # Anschreiben+Deckblatt, Lebenslauf, Zeugnisse
                files += [path for _, path in documents.split_bundles(mappe, workdir / "einzeln",
                                                                       package_stem(data, job),
                                                                       person_stem(data))]
        else:
            message.set_content(job["draft"])
        files += [Path(name) for name in data["settings"]["attachments"]]
        total = 0
        for path in files:
            if not path.is_file():
                raise ValueError(f"Anhang fehlt: {path.name}")
            total += path.stat().st_size
            if total > 15 * 1024 * 1024:
                raise ValueError("Anhänge dürfen zusammen höchstens 15 MB groß sein.")
            mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            main, sub = mime.split("/", 1)
            message.add_attachment(path.read_bytes(), maintype=main, subtype=sub, filename=path.name)
        return message

    def export(self, job_id: str) -> list[Path]:
        """Bewerbung in ~/Coding/Dateien/jobpilot/Bewerbungen ablegen: Anschreiben als Text, die ganze
        Mappe als PDF und zusätzlich einzeln (Anschreiben mit Deckblatt, Lebenslauf, Zeugnisse)."""
        self.refresh_draft(job_id)               # abgeschickte Bewerbungen bleiben unverändert
        data = self.store.snapshot()
        job = get_job(data, job_id)
        if not job.get("draft", "").strip():
            raise ValueError("Bitte zuerst ein Anschreiben erstellen.")
        anschrift.require(job)
        firma.require(job)                       # vor dem Anlegen des Ordners prüfen
        folder = self.store.directory / "Bewerbungen" / folder_name(job)
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        text = folder / f"Anschreiben_{package_stem(data, job)}.txt"
        text.write_text(job["draft"], encoding="utf-8")
        text.chmod(0o600)
        mappe = documents.build_package(data, job, folder / "einzeln")
        package = folder / mappe["package"].name
        shutil.move(mappe["package"], package)
        package.chmod(0o600)
        files = [text, package]
        # zusätzlich getrennt (für Portale mit eigenem Feld je Unterlage)
        files += [path for _, path in documents.split_bundles({**mappe, "package": package}, folder,
                                                               package_stem(data, job), person_stem(data))]
        if mappe.get("docx"):            # Word-Vorlage: angepasste DOCX zum Nachbearbeiten dazulegen
            word = folder / mappe["docx"].name
            shutil.move(mappe["docx"], word)
            files.append(word)
        return files

    def send(self, job_id: str, automatic=False, smtp_factory=None):
        """Ein Versandversuch wird vor SMTP-DATA dauerhaft reserviert."""
        if self.refresh_draft(job_id):
            # Alter Text aus geänderter Vorlage: neu erstellt, aber erst nach Prüfung senden
            raise ValueError("Deine Vorlage wurde geändert – das Anschreiben ist neu erstellt. "
                             "Bitte prüfen und dann erneut senden.")
        with self.send_lock:
            data = self.store.snapshot()
            job = get_job(data, job_id)
            settings = data["settings"]
            if job["status"] in FINAL_STATES:
                raise ValueError("Bereits gesendet oder Versandstatus unklar; keine Wiederholung.")
            duplicate = any(j["id"] != job_id and j["status"] in FINAL_STATES
                            and application_key(j) == application_key(job) for j in data["jobs"])
            if duplicate:
                raise ValueError("Für diese Position und Firma ist bereits ein Versand erfasst.")
            day = datetime.now().astimezone().date().isoformat()
            used = sum(j.get("send_day") == day and j["status"] in FINAL_STATES for j in data["jobs"])
            if used >= int(settings["daily_limit"]):
                raise ValueError("Tageslimit für Bewerbungen erreicht.")
            if automatic:
                blockers = self.auto_reasons(data, job)
                if blockers:
                    raise ValueError("; ".join(blockers))
            elif not job.get("draft_approved"):
                raise ValueError("Bitte den fertigen Entwurf vor dem Versand freigeben.")
            anschrift.require(job)               # ohne vollständige Firmenanschrift kein Versand
            with tempfile.TemporaryDirectory(prefix="jobpilot-") as workdir:
                message = self._message(data, job, Path(workdir))
                self._deliver(data, job, message, day, smtp_factory)
                self.archive(job_id, message)

    def _deliver(self, data, job, message, day, smtp_factory):
        settings = data["settings"]
        job_id = job["id"]
        if not settings["smtp_host"].strip() or not settings["smtp_user"].strip() or not self.password:
            raise ValueError("SMTP-Server, Benutzername oder App-Passwort fehlen in den Einstellungen.")
        security = settings.get("smtp_security", "SSL")
        if security not in ("SSL", "STARTTLS"):
            raise ValueError("Nur verschlüsselter SMTP-Versand wird unterstützt.")
        context = ssl.create_default_context()
        factory = smtp_factory or (smtplib.SMTP_SSL if security == "SSL" else smtplib.SMTP)
        kwargs = {"timeout": 30}
        if security == "SSL":
            kwargs["context"] = context
        # Loginfehler entstehen vor der Reservierung und können gefahrlos korrigiert werden.
        with factory(settings["smtp_host"], int(settings["smtp_port"]), **kwargs) as smtp:
            if security == "STARTTLS":
                smtp.ehlo()
                smtp.starttls(context=context)
                smtp.ehlo()
            smtp.login(settings["smtp_user"], self.password)

            def reserve(state):
                current = get_job(state, job_id)
                if current != job:
                    raise ValueError("Die Stelle wurde während der Verbindung geändert. Bitte erneut prüfen.")
                current.update(status="Versand läuft", send_day=day,
                               message_id=message["Message-ID"], attempt_at=now())
            self.store.change(reserve)
            try:
                refused = smtp.send_message(message, from_addr=data["profile"]["email"], to_addrs=[job["recipient"]])
                if refused:
                    raise ValueError("Der Mailserver hat den Empfänger abgewiesen.")
            except Exception:
                self.store.change(lambda state: get_job(state, job_id).update(status="Versand unklar"))
                raise ValueError("Versand nicht sicher bestätigt. Bitte im Mailkonto prüfen; kein automatischer Neuversand.") from None

            def complete(state):
                get_job(state, job_id).update(status="Gesendet", sent_at=now())
                state["history"].append({"time": now(), "message": f"SMTP hat Bewerbung an {job['company']} angenommen ({job['recipient']})."})
            self.store.change(complete)

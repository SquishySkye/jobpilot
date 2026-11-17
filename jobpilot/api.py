"""Lokale JSON-Schnittstelle zum Jobpilot-Kern – für die Windows-Oberfläche (WinUI 3).

Die Windows-App ist eine native WinUI-3-Oberfläche (C#, Ordner windows/). Die eigentliche Arbeit
(Suche, KI-Bewertung, Anschreiben, Mappe, Versand, Postfach, Assistentin) macht derselbe Python-Kern
wie unter Linux. Die App startet ihn als Hintergrundprozess:

    jobpilot-kern.exe --port 0 --token <zufall> --daten <Ordner>

Er lauscht NUR auf 127.0.0.1, jede Anfrage braucht den Kopf "X-Jobpilot-Token" (sonst 403), damit
keine andere Seite/kein anderes Programm über den Browser Bewerbungen auslösen kann. Den tatsächlich
gewählten Port meldet er als erste Zeile auf stdout: {"port": 51234}.

Alle Antworten sind JSON: {"ok": true, "result": …} oder {"ok": false, "error": "Text für Menschen"}.
Versand passiert – wie unter Linux – nur über /api/approve und /api/send, also nach einem Klick.
"""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import os
from pathlib import Path
import secrets
import sys
import threading
from urllib.parse import parse_qs, urlsplit

from . import __version__, fortschritt, land
from .assistent import Assistent
from .service import FINAL_STATES, QUEUE_STATE, Service
from .sources import AT_REGIONS, OFFER_TYPES, SOURCES
from .storage import Store, get_job

MAX_BODY = 2 * 1024 * 1024
# Felder, die die Oberfläche lesen und schreiben darf (Passwörter/Tokens gehören nicht dazu)
PROFILE_KEYS = ("name", "email", "phone", "street", "city", "country", "summary", "skills")
SEARCH_KEYS = ("terms", "location", "radius", "offer_type", "sources", "at_region", "remote_only",
               "required", "excluded")
SETTINGS_KEYS = ("model", "min_score", "daily_limit", "daily_goal", "send_mode", "draft_style", "letter_pdf",
                 "smtp_host", "smtp_port", "smtp_user", "smtp_security", "imap_host", "imap_port", "mail_check",
                 "interval_minutes", "auto_enabled")


def job_summary(job: dict) -> dict:
    """Kurzfassung einer Stelle für Listen (ohne langen Anzeigentext)."""
    review = job.get("review") or {}
    return {"id": job["id"], "title": job.get("title", ""), "company": job.get("company", ""),
            "location": job.get("location", ""), "source": job.get("source", ""), "status": job.get("status", ""),
            "score": review.get("score"), "salary": land.salary_label(job.get("salary")),
            "created_at": job.get("created_at", ""), "url": job.get("url", ""),
            "outcome": job.get("outcome", ""), "sent_at": job.get("sent_at", "")}


def job_detail(job: dict, documents: dict | None = None) -> dict:
    """Alles, was die Stellenansicht braucht – inkl. Länderformat der Bewerbung und Hinweisen dazu."""
    review = job.get("review") or {}
    country = land.job_country(job)
    return {**job_summary(job), "description": job.get("description", ""),
            "country": land.COUNTRY_NAMES[country], "norm": land.STANDARDS[country]["norm"],
            "hints": land.country_hints(job, documents or {}),
            "description_loaded": job.get("description_loaded", True),
            "review": {key: review.get(key) for key in ("score", "summary", "strengths", "gaps", "model")} if review else None,
            "draft": job.get("draft", ""), "draft_kind": job.get("draft_kind", ""),
            "draft_approved": job.get("draft_approved", False), "recipient": job.get("recipient", ""),
            "email_candidates": job.get("email_candidates", []), "address": job.get("address"),
            "replies": [{key: reply.get(key) for key in ("direction", "from_addr", "subject", "date", "text", "kind", "read")}
                        for reply in job.get("replies", [])]}


class Kern:
    """Hält Store, Service und Assistentin; eine Sperre verhindert zwei gleichzeitige Arbeitsschritte
    (wie self.busy in der GTK-Oberfläche)."""

    def __init__(self, store: Store):
        self.store = store
        self.service = Service(store)
        self.service.recover()
        self.assistent = Assistent(self.service)
        self.work_lock = threading.Lock()

    def busy(self, function, *args, **kwargs):
        if not self.work_lock.acquire(blocking=False):
            raise ValueError("Ein Vorgang läuft bereits. Bitte kurz warten.")
        try:
            return function(*args, **kwargs)
        finally:
            self.work_lock.release()

    # --- Lesen ---------------------------------------------------------------------------------------
    def status(self, _query) -> dict:
        data = self.store.snapshot()
        info = fortschritt.summary(data)
        return {"version": __version__, "busy": self.work_lock.locked(),
                "progress": {key: info[key] for key in ("today", "goal", "limit", "streak", "level", "rank", "xp",
                                                        "level_xp", "level_needed", "total", "answer_rate",
                                                        "limit_reached", "goal_reached", "streak_at_risk")},
                "badges": info["badges"],
                "queue": sum(job["status"] == QUEUE_STATE for job in data["jobs"]),
                "last_search": data.get("last_search", ""),
                "history": data["history"][-15:][::-1],
                "has_password": bool(self.service.password)}

    def jobs(self, query) -> list[dict]:
        data = self.store.snapshot()
        wanted = (query.get("status") or [""])[0]
        text = (query.get("q") or [""])[0].casefold()
        jobs = data["jobs"]
        if wanted == "offen":
            jobs = [job for job in jobs if job["status"] not in FINAL_STATES and job["status"] != "Ignoriert"]
        elif wanted == "beworben":
            jobs = [job for job in jobs if job["status"] in FINAL_STATES]
        elif wanted == "ignoriert":
            jobs = [job for job in jobs if job["status"] == "Ignoriert"]
        if text:
            jobs = [job for job in jobs if text in (job["title"] + " " + job["company"] + " " + job["location"]).casefold()]
        jobs = sorted(jobs, key=lambda job: ((job.get("review") or {}).get("score") or -1, job.get("created_at", "")),
                      reverse=True)
        return [job_summary(job) for job in jobs[:400]]

    def job(self, query) -> dict:
        return job_detail(self.store.job(query["id"][0]), self.store.setting("documents", {}))

    def queue(self, _query) -> list[dict]:
        data = self.store.snapshot()
        result = []
        for job in data["jobs"]:
            if job["status"] != QUEUE_STATE:
                continue
            way, target = self.service.route(job)
            result.append({**job_detail(job, data["settings"].get("documents", {})), "route": way, "route_target": target})
        return result

    def applications(self, _query) -> list[dict]:
        return [job_detail(job) for job in self.service.applications()]

    def settings(self, _query) -> dict:
        data = self.store.snapshot()
        return {"profile": {key: data["profile"].get(key, "") for key in PROFILE_KEYS},
                "search": {key: data["search"].get(key) for key in SEARCH_KEYS},
                "settings": {key: data["settings"].get(key) for key in SETTINGS_KEYS},
                "template": data["template"],
                "choices": {"sources": SOURCES, "regions": AT_REGIONS,
                            "offer_types": {key: value[0] for key, value in OFFER_TYPES.items()},
                            "countries": {"": "Automatisch (aus der PLZ)", **land.COUNTRY_NAMES}}}

    def plan(self, _query) -> dict:
        return self.assistent.tagesplan().as_dict()

    # --- Schreiben / Arbeiten ---------------------------------------------------------------------------
    def save_settings(self, body) -> dict:
        def update(data):
            old_profile = dict(data["profile"])
            for section, keys in (("profile", PROFILE_KEYS), ("search", SEARCH_KEYS), ("settings", SETTINGS_KEYS)):
                values = body.get(section) or {}
                data[section].update({key: values[key] for key in keys if key in values})
            if isinstance(body.get("template"), str):
                data["template"] = body["template"]
            return land.adopt_country(data["search"], old_profile, data["profile"])
        switched = self.store.change(update)
        result = self.settings({})
        result["notice"] = "Wohnland Österreich: Die Österreich-Suche (EURES/AMS) ist jetzt eingeschaltet." if switched else ""
        return result

    def set_password(self, body) -> bool:
        """SMTP/IMAP-Passwort nur im Speicher (die App hält es in der Windows-Anmeldeinformationsverwaltung)."""
        self.service.password = str(body.get("password") or "")
        return True

    def search(self, _body) -> str:
        return self.busy(self.service.search)

    def cycle(self, body) -> str:
        return self.busy(self.service.cycle, search=bool(body.get("search", True))) or "Automatik-Lauf fertig."

    def review(self, body):
        return self.busy(self.service.review, body["id"]) or "Bewertet."

    def prepare(self, body):
        return self.busy(self.service.prepare, body["id"], ai=bool(body.get("ai"))) or "Anschreiben erstellt."

    def save_draft(self, body):
        self.service.save_draft(body["id"], body.get("text"), bool(body.get("approved")),
                                str(body.get("recipient", "")), bool(body.get("recipient_confirmed")))
        return True

    def set_address(self, body):
        self.service.set_address(body["id"], body.get("street", ""), body.get("place", ""))
        return job_detail(self.store.job(body["id"]))

    def find_address(self, body):
        return self.busy(self.service.ensure_address, body["id"], force=True)

    def ignore(self, body):
        self.service.set_status(body["id"], "Ignoriert")
        return True

    def approve(self, body):
        """„Ja, bewerben“ in der Freigabe – der einzige Weg (neben send), auf dem etwas rausgeht."""
        return self.busy(self.service.approve, body["id"])

    def send(self, body):
        return self.busy(self.service.send, body["id"]) or "Gesendet."

    def mark_portal(self, body):
        self.service.mark_portal(body["id"])
        return True

    def export(self, body):
        return [str(path) for path in self.busy(self.service.export, body["id"])]

    def preview(self, body):
        return self.busy(self.service.preview, body["id"])

    def mail_preview(self, body):
        return self.service.mail_preview(body["id"])

    def check_mail(self, _body):
        return self.busy(self.service.check_mail)

    def link(self, body):
        return self.busy(self.service.apply_from_link, str(body.get("url", "")))

    def add_manual(self, body):
        return self.service.add_manual(body.get("title", ""), body.get("company", ""), body.get("location", ""),
                                       body.get("description", ""), body.get("url", ""))

    def ask(self, body):
        return self.assistent.ask(str(body.get("text", ""))).as_dict()

    def interview(self, body):
        return self.assistent.gespraech_ueben(body["id"]).as_dict()

    def follow_up(self, body):
        return self.assistent.nachfassen(body["id"]).as_dict()

    def followed(self, body):
        self.assistent.nachgefasst(body["id"])
        return True

    def import_document(self, body):
        return self.service.import_document(body["kind"], Path(body["path"]))

    def import_cv_text(self, body):
        """Lebenslauf-Datei -> Text fürs Profil (wie „Importieren“ unter Linux)."""
        from .sources import import_text
        return import_text(Path(body["path"]))

    # --- Unterlagen (komplette Bewerbung als Vorlage, Deckblatt, Lebenslauf, Zeugnisse, Foto) -----------
    def documents(self, _query) -> dict:
        """Hinterlegte Unterlagen und – bei kompletter Bewerbung – was Jobpilot darin erkannt hat."""
        from . import documents as docs_module
        docs = {**docs_module.default_documents(), **(self.store.setting("documents", {}) or {})}
        files = {}
        for kind in docs_module.KINDS:
            value = docs.get(kind) or ([] if kind == "certificates" else "")
            paths = value if isinstance(value, list) else [value] if value else []
            # gespeichert als "<art>_<zeit>_<Originalname>": für die Anzeige den Originalnamen zeigen
            files[kind] = [{"name": Path(path).name.split("_", 2)[-1], "path": path} for path in paths]
        info = None
        try:
            found = self.service.application_info()
        except Exception as error:               # beschädigte Datei: anzeigen statt abbrechen
            found = {"problems": [str(error)]}
        if found:
            info = {key: found.get(key) for key in ("pages", "roles", "company", "title", "date", "subject",
                                                     "letter_page", "problems")}
        return {"kinds": docs_module.KINDS, "files": files, "cover_mode": docs.get("cover_mode", "generate"),
                "package": docs.get("package", "single"), "application": info}

    def add_document(self, body):
        return self.service.import_document(body["kind"], Path(body["path"]))

    def remove_document(self, body):
        index = body.get("index")
        self.service.remove_document(body["kind"], int(index) if index is not None else None)
        return True

    def application_fields(self, body):
        """Korrektur der Erkennung (alte Firma/Stelle in der hochgeladenen Bewerbung)."""
        self.service.set_application_fields(str(body.get("company", "")), str(body.get("title", "")))
        return True

    def document_settings(self, body):
        """Deckblatt neu erzeugen oder unverändert beilegen; eine Mappe oder einzelne Dateien."""
        def update(data):
            docs = data["settings"].setdefault("documents", {})
            if body.get("cover_mode") in ("generate", "original"):
                docs["cover_mode"] = body["cover_mode"]
            if body.get("package") in ("single", "separate"):
                docs["package"] = body["package"]
        self.store.change(update)
        return True

    GET = {"status": status, "jobs": jobs, "job": job, "queue": queue, "applications": applications,
           "settings": settings, "plan": plan, "documents": documents}
    POST = {"settings": save_settings, "password": set_password, "search": search, "cycle": cycle, "review": review,
            "prepare": prepare, "draft": save_draft, "address": set_address, "find_address": find_address,
            "ignore": ignore, "approve": approve, "send": send, "portal": mark_portal, "export": export,
            "preview": preview, "mail_preview": mail_preview, "check_mail": check_mail, "link": link,
            "manual": add_manual, "ask": ask, "interview": interview, "follow_up": follow_up,
            "followed": followed, "document": import_document, "cv_text": import_cv_text,
            "remove_document": remove_document, "application_fields": application_fields,
            "document_settings": document_settings}


def make_handler(kern: Kern, token: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = "Jobpilot"

        def log_message(self, *_):           # kein Rauschen auf stdout (dort steht der Port)
            pass

        def reply(self, status: int, payload: dict):
            raw = json.dumps(payload, ensure_ascii=False, default=str).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def handle_call(self, table, argument):
            if not hmac.compare_digest(self.headers.get("X-Jobpilot-Token", ""), token):
                return self.reply(403, {"ok": False, "error": "Kein Zugriff."})
            name = urlsplit(self.path).path.removeprefix("/api/").strip("/")
            function = table.get(name)
            if function is None:
                return self.reply(404, {"ok": False, "error": f"Unbekannt: {name}"})
            try:
                result = function(kern, argument())
            except KeyError as error:
                return self.reply(200, {"ok": False, "error": f"Angabe fehlt: {error}"})
            except Exception as error:       # Fehler für Menschen zurückgeben, Kern läuft weiter
                message = str(error)
                if "11434" in message or "Connection refused" in message:
                    message = "Ollama ist nicht erreichbar. Bitte Ollama starten (ollama.com)."
                return self.reply(200, {"ok": False, "error": message})
            return self.reply(200, {"ok": True, "result": result})

        def do_GET(self):
            self.handle_call(Kern.GET, lambda: parse_qs(urlsplit(self.path).query))

        def read_body(self) -> bytes:
            """Anfrageinhalt lesen – mit Längenangabe ODER in Teilstücken (Transfer-Encoding: chunked).
            .NET (PostAsJsonAsync) sendet ohne Content-Length in Teilstücken; früher kam der Inhalt
            dann leer an und unter Windows ging jedes Speichern verloren."""
            if "chunked" in self.headers.get("Transfer-Encoding", "").casefold():
                data = b""
                while True:
                    size = int(self.rfile.readline().split(b";")[0].strip() or b"0", 16)
                    if size == 0:
                        self.rfile.readline()            # Leerzeile nach dem letzten Stück
                        return data
                    data += self.rfile.read(size)
                    self.rfile.readline()                # Zeilenende nach jedem Stück
                    if len(data) > MAX_BODY:
                        raise ValueError("Anfrage zu groß.")
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                raise ValueError("Anfrage zu groß.")
            return self.rfile.read(length)

        def do_POST(self):
            def body():
                return json.loads(self.read_body() or b"{}")
            self.handle_call(Kern.POST, body)

    return Handler


def serve(store: Store, port: int = 0, token: str = "", announce=print) -> ThreadingHTTPServer:
    """Server starten (blockiert nicht); announce bekommt die Startzeile mit dem Port."""
    token = token or secrets.token_urlsafe(24)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(Kern(store), token))
    server.daemon_threads = True
    announce(json.dumps({"port": server.server_address[1]}))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def default_home() -> Path:
    """Datenordner: unter Windows %LOCALAPPDATA%\\Jobpilot, sonst wie bisher ~/Coding/Dateien/jobpilot."""
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Jobpilot"
    return Path.home() / "Coding/Dateien/jobpilot"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Jobpilot-Kern für die Windows-Oberfläche")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--token", default=os.environ.get("JOBPILOT_TOKEN", ""))
    parser.add_argument("--daten", type=Path, default=None)
    arguments = parser.parse_args(argv)
    if not arguments.token:
        print("--token fehlt", file=sys.stderr)
        return 2
    home = arguments.daten or default_home()
    store = Store(home / "daten", home / "sicherungen")
    server = serve(store, arguments.port, arguments.token, lambda line: print(line, flush=True))
    # Läuft, bis die App stdin schließt (App beendet oder abgestürzt) – so bleibt kein Kern übrig
    try:
        sys.stdin.read()
    except (KeyboardInterrupt, OSError):
        pass
    server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Virtueller Assistent: die Begleiterin versteht Fragen, kennt deinen Stand und schlägt Schritte vor.

Bisher sprach die Begleiterin nur feste Sätze (gui_buehne.py). Dieses Modul macht sie zur
Assistentin – ohne GTK, damit die Linux-Oberfläche UND die Windows-Fassung (über api.py) sie nutzen:

  ask(text)          Frage/Bitte in Alltagssprache -> Antwort + vorgeschlagene Aktionen.
                     Erst feste Regeln (schnell, ohne KI, funktionieren auch ohne Ollama), sonst
                     das lokale Modell mit einem kompakten Lagebild (lagebild()).
  tagesplan()        Was heute ansteht: Freigaben, Serie, beste offene Stellen, Antworten, Termine,
                     Bewerbungen ohne Antwort zum Nachfassen.
  gespraech_ueben()  Typische Fragen fürs Vorstellungsgespräch zu einer Stelle, mit Hinweisen.
  nachfassen()       Höfliche Nachfrage-Mail als ENTWURF (wird nie selbst gesendet).

Grundsatz wie im ganzen Programm: Die Assistentin sendet nichts und bewirbt sich nicht. Aktionen
sind Vorschläge; die Oberfläche zeigt sie als Knöpfe, erst dein Klick führt sie aus. Nur reines
Umschalten von Seiten („zeig mir die Freigabe“) darf die Oberfläche sofort ausführen
(siehe Aktion.sofort).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
import json
import re

from . import fortschritt, land
from .intelligence import generate

FOLLOW_UP_DAYS = 14            # so lange ohne Antwort, dann schlägt sie Nachfassen vor
TOP_JOBS = 6                   # so viele offene Stellen kennt das Lagebild
HISTORY_TURNS = 6              # so viele frühere Wortwechsel bekommt das Modell mit
APPLIED = {"Gesendet", "Beworben (Portal)", "Versand unklar"}
OPEN_STATES = {"Neu", "Geprüft", "Entwurf", "Anzeige geändert"}

# Seiten der Oberfläche (Name im Stack -> Anzeige); Windows benutzt dieselben Namen
PAGES = {"jobs": "Stellen", "queue": "Freigabe", "applications": "Bewerbungen", "progress": "Fortschritt",
         "search": "Suche", "profile": "Profil", "documents": "Unterlagen", "settings": "Einstellungen"}


@dataclass
class Aktion:
    """Vorschlag, den die Oberfläche als Knopf zeigt.

    typ:   page | show_job | search | review | prepare | check_mail | interview | follow_up | followed
    sofort: darf ohne Klick ausgeführt werden (nur Seitenwechsel)."""
    typ: str
    titel: str
    ziel: str = ""                 # Seitenname oder Stellen-ID
    sofort: bool = False


@dataclass
class Antwort:
    text: str
    aktionen: list[Aktion] = field(default_factory=list)
    stimmung: str = "talk"         # Pose der Figur: talk | wave | cheer | think | comfort
    quelle: str = "regel"          # regel | ki | fehler (für Tests und Fehlersuche)

    def as_dict(self) -> dict:
        return asdict(self)


def _today() -> date:
    return datetime.now().astimezone().date()


def _first_name(profile: dict) -> str:
    parts = (profile.get("name") or "").split()
    return parts[0] if parts else ""


def _score(job: dict) -> int:
    return int((job.get("review") or {}).get("score") or 0)


def _short(job: dict) -> str:
    return f"{job.get('title', '').strip()} bei {job.get('company', '').strip()}"


def _sent_day(job: dict) -> date | None:
    stamp = job.get("send_day") or (job.get("application_record") or {}).get("sent_at") or ""
    try:
        return date.fromisoformat(stamp[:10]) if stamp else None
    except ValueError:
        return None


class Assistent:
    def __init__(self, service, generate_text=generate, today=_today):
        self.service = service
        self.store = service.store
        self.generate = generate_text          # Tests setzen hier eine Attrappe ein
        self.today = today
        self.verlauf: list[tuple[str, str]] = []   # (Frage, Antwort) dieser Sitzung, nicht gespeichert

    # --- Lagebild -----------------------------------------------------------------------------------
    def offene_stellen(self, data: dict) -> list[dict]:
        """Bewertete, noch offene Stellen – beste zuerst."""
        jobs = [job for job in data["jobs"] if job.get("status") in OPEN_STATES and job.get("review")]
        return sorted(jobs, key=_score, reverse=True)

    def nachfassen_kandidaten(self, data: dict) -> list[dict]:
        """Abgeschickt vor mindestens FOLLOW_UP_DAYS Tagen, noch keine Antwort, Stand offen."""
        limit = self.today() - timedelta(days=FOLLOW_UP_DAYS)
        result = []
        for job in data["jobs"]:
            day = _sent_day(job)
            answered = any(reply.get("direction") == "in" for reply in job.get("replies", []))
            if (job.get("status") in APPLIED and day and day <= limit and not answered
                    and (job.get("outcome") or "Offen") == "Offen" and not job.get("followed_up")):
                result.append(job)
        return sorted(result, key=lambda job: _sent_day(job) or self.today())

    def termine(self, data: dict) -> list[tuple[datetime, dict]]:
        """Bestätigte Vorstellungsgespräche ab heute, früheste zuerst."""
        result = []
        for job in data["jobs"]:
            interview = job.get("interview") or {}
            slot = interview.get("slot") or []
            if interview.get("status") == "bestätigt" and slot:
                try:
                    start = datetime.fromisoformat(slot[0])
                except ValueError:
                    continue
                if start.date() >= self.today():
                    result.append((start, job))
        return sorted(result, key=lambda item: item[0])

    def lagebild(self, data: dict | None = None) -> dict:
        """Kompakter Stand fürs Sprachmodell (nur das Nötigste, keine Anschreiben/Postfachtexte)."""
        data = data or self.store.snapshot()
        info = fortschritt.summary(data, self.today())
        top = self.offene_stellen(data)[:TOP_JOBS]
        queue = [job for job in data["jobs"] if job.get("status") == "Zur Freigabe"]
        unread = [job for job in data["jobs"]
                  if any(r.get("direction") == "in" and not r.get("read") for r in job.get("replies", []))]
        return {
            "heute": self.today().isoformat(),
            "land": land.COUNTRY_NAMES[land.home_country(data["profile"])],
            "name": _first_name(data["profile"]),
            "suche": {"begriffe": data["search"].get("terms", ""), "ort": data["search"].get("location", "")},
            "fortschritt": {key: info[key] for key in ("today", "goal", "limit", "streak", "level", "rank", "total",
                                                       "answer_rate", "invited")},
            "zur_freigabe": len(queue),
            "ungelesene_antworten": [_short(job) for job in unread[:5]],
            "beste_offene_stellen": [{"nr": index + 1, "stelle": _short(job), "ort": job.get("location", ""),
                                      "passung": _score(job), "gehalt": land.salary_label(job.get("salary"))}
                                     for index, job in enumerate(top)],
            "termine": [{"wann": start.isoformat(timespec="minutes"), "stelle": _short(job)}
                        for start, job in self.termine(data)[:3]],
            "nachfassen": [_short(job) for job in self.nachfassen_kandidaten(data)[:3]],
        }

    # --- Tagesplan -----------------------------------------------------------------------------------
    def tagesplan(self) -> Antwort:
        """Was heute ansteht – fest berechnet (keine KI), damit es schnell und verlässlich ist."""
        data = self.store.snapshot()
        info = fortschritt.summary(data, self.today())
        name = _first_name(data["profile"])
        lines, actions = [], []
        queue = sum(job.get("status") == "Zur Freigabe" for job in data["jobs"])
        upcoming = self.termine(data)
        if upcoming:
            start, job = upcoming[0]
            lines.append(f"Dein nächstes Gespräch: {_short(job)} am {start:%d.%m.} um {start:%H:%M} Uhr.")
            actions.append(Aktion("interview", "Gespräch üben", job["id"]))
        if queue:
            lines.append(f"{queue} fertige Bewerbung{'en warten' if queue != 1 else ' wartet'} auf deine Freigabe.")
            actions.append(Aktion("page", "Zur Freigabe", "queue", sofort=False))
        left = max(0, info["goal"] - info["today"])
        if info["limit_reached"]:
            lines.append("Dein Tageslimit ist erreicht – mehr geht heute nicht raus. Gönn dir eine Pause! ☕")
        elif left:
            lines.append(f"Bis zum Tagesziel fehlen noch {left} Bewerbung{'en' if left != 1 else ''}.")
        else:
            lines.append(f"Tagesziel geschafft – {info['today']} Bewerbungen heute! 🎉")
        if info["streak_at_risk"]:
            lines.append(f"Deine Serie 🔥 {info['streak']} reißt heute, wenn nichts rausgeht.")
        top = [job for job in self.offene_stellen(data) if _score(job) >= int(data["settings"].get("min_score", 75))]
        if top and not info["limit_reached"]:
            best = top[0]
            lines.append(f"Am besten passt gerade: {_short(best)} ({_score(best)}/100).")
            actions.append(Aktion("show_job", "Stelle ansehen", best["id"]))
            actions.append(Aktion("prepare", "Anschreiben vorbereiten", best["id"]))
        unread = sum(any(r.get("direction") == "in" and not r.get("read") for r in job.get("replies", []))
                     for job in data["jobs"])
        if unread:
            lines.append(f"{unread} neue Antwort{'en' if unread != 1 else ''} von Firmen sind da. 📬")
            actions.append(Aktion("page", "Antworten lesen", "applications"))
        follow = self.nachfassen_kandidaten(data)
        if follow:
            job = follow[0]
            days = (self.today() - (_sent_day(job) or self.today())).days
            lines.append(f"Bei {job['company']} kam seit {days} Tagen nichts – nachfassen?")
            actions.append(Aktion("follow_up", "Nachfass-Mail entwerfen", job["id"]))
        if not top and not queue:
            lines.append("Gerade liegt nichts Passendes bereit – soll ich neu suchen?")
            actions.append(Aktion("search", "Jetzt suchen"))
        hello = f"Hier ist dein Plan für heute{', ' + name if name else ''}:"
        mood = "cheer" if info["goal_reached"] else "talk"
        return Antwort("\n".join([hello] + [f"• {line}" for line in lines]), actions[:4], mood)

    # --- Regeln (ohne KI) ----------------------------------------------------------------------------
    def _regel(self, text: str) -> Antwort | None:
        """Häufige Bitten direkt erkennen. None = an das Sprachmodell weitergeben."""
        t = text.casefold().strip()
        data = None

        def has(*words):
            return any(re.search(r"\b" + word, t) for word in words)

        if not t:
            return Antwort("Frag mich einfach etwas – zum Beispiel „Was steht heute an?“ 🐾")
        if has("tagesplan", "was steht", "was soll ich", "was mach ich", "was jetzt", "plan für heute",
               "was gibt'?s neu", "überblick", "ueberblick"):
            return self.tagesplan()
        if has("such", "neue stellen", "neue jobs"):
            if has("nicht", "kein"):
                return None
            return Antwort("Klar, ich starte eine neue Suche mit deinen Suchbegriffen. Das dauert einen Moment.",
                           [Aktion("search", "Jetzt suchen")], "think")
        if has("freigabe", "freigeben"):
            data = self.store.snapshot()
            count = sum(job.get("status") == "Zur Freigabe" for job in data["jobs"])
            text = (f"{count} Bewerbung{'en' if count != 1 else ''} warte{'n' if count != 1 else 't'} auf dich."
                    if count else "In der Freigabe liegt gerade nichts.")
            return Antwort(text, [Aktion("page", "Freigabe öffnen", "queue", sofort=True)])
        if has("postfach", "antwort", "mails?\\b", "e-mails?", "post\\b"):
            return Antwort("Ich schaue im Postfach nach Antworten (nur lesen, ich verschicke nichts).",
                           [Aktion("check_mail", "Postfach prüfen"), Aktion("page", "Bewerbungen", "applications")],
                           "think")
        if has("level", "xp", "serie", "streak", "fortschritt", "wie viele bewerbung", "statistik"):
            data = self.store.snapshot()
            info = fortschritt.summary(data, self.today())
            text = (f"Level {info['level']} ({info['rank']}), {info['total']} Bewerbungen insgesamt, "
                    f"heute {info['today']} von {info['goal']}. Serie: {info['streak']} 🔥")
            if info["total"]:
                text += f" · Antwortquote {info['answer_rate']} %"
            return Antwort(text, [Aktion("page", "Fortschritt", "progress", sofort=True)],
                           "cheer" if info["goal_reached"] else "talk")
        if has("vorstellungsgespr", "interview", "gespräch üben", "gespraech", "üben", "ueben"):
            data = self.store.snapshot()
            target = self._stelle_aus_text(t, data) or next((job for _, job in self.termine(data)), None)
            if target:
                return self.gespraech_ueben(target["id"])
            return Antwort("Für welche Stelle möchtest du üben? Wähl sie unter „Stellen“ aus und frag mich dann.",
                           [Aktion("page", "Stellen", "jobs", sofort=True)])
        if has("nachfass", "nachhak", "nachfrag", "keine antwort", "nichts gehört", "nichts gehoert"):
            data = self.store.snapshot()
            follow = self.nachfassen_kandidaten(data)
            if not follow:
                return Antwort(f"Gerade ist keine Bewerbung länger als {FOLLOW_UP_DAYS} Tage ohne Antwort. 👍")
            names = ", ".join(job["company"] for job in follow[:3])
            return Antwort(f"Seit mehr als {FOLLOW_UP_DAYS} Tagen ohne Antwort: {names}. Ich kann dir eine "
                           "höfliche Nachfrage entwerfen – senden tust du sie selbst.",
                           [Aktion("follow_up", f"Entwurf für {job['company']}", job["id"]) for job in follow[:2]])
        if has("gehalt", "verdien", "lohn", "kollektivvertrag", "\\bkv\\b"):
            data = self.store.snapshot()
            jobs = [job for job in self.offene_stellen(data) if job.get("salary")][:3]
            if not jobs:
                tip = (" In Österreich muss jede Anzeige das Mindestgehalt nennen – ich lese es mit, sobald die "
                       "Beschreibung geladen ist." if land.is_austrian(data["profile"]) else "")
                return Antwort("Bei deinen offenen Stellen steht noch keine Gehaltsangabe." + tip)
            lines = [f"• {_short(job)}: {land.salary_label(job['salary'])}" for job in jobs]
            return Antwort("Gehalt laut Anzeige:\n" + "\n".join(lines),
                           [Aktion("show_job", "Erste ansehen", jobs[0]["id"])])
        if has("hallo", "hi\\b", "hey", "servus", "grüß", "gruess", "moin", "guten (morgen|tag|abend)"):
            data = self.store.snapshot()
            name = _first_name(data["profile"])
            greeting = "Servus" if land.is_austrian(data["profile"]) else "Hallo"
            return Antwort(f"{greeting}{' ' + name if name else ''}! 👋 Frag mich, was heute ansteht, "
                           "oder sag „such neue Stellen“.", stimmung="wave")
        if has("danke"):
            return Antwort("Gern! Ich bin da, wenn du mich brauchst. 🐾", stimmung="cheer")
        return None

    def _stelle_aus_text(self, text: str, data: dict) -> dict | None:
        """Stelle, deren Firma im Text genannt wird (z. B. „Gespräch bei Siemens üben“)."""
        for job in data["jobs"]:
            company = (job.get("company") or "").casefold()
            first = company.split()[0] if company.split() else ""
            if len(first) >= 3 and re.search(r"\b" + re.escape(first) + r"\b", text):
                return job
        return None

    # --- Fragen beantworten ----------------------------------------------------------------------------
    def ask(self, text: str) -> Antwort:
        """Eine Frage/Bitte beantworten; merkt sich die letzten Wortwechsel dieser Sitzung."""
        answer = self._regel(text)
        if answer is None:
            answer = self._ki(text)
        self.verlauf = (self.verlauf + [(text, answer.text)])[-HISTORY_TURNS:]
        return answer

    def _ki(self, text: str) -> Antwort:
        data = self.store.snapshot()
        lage = self.lagebild(data)
        top = self.offene_stellen(data)[:TOP_JOBS]
        system = (
            "Du bist Lobo, die freundliche Bewerbungs-Assistentin in der App Jobpilot. Du duzt, antwortest auf "
            "Deutsch in höchstens 3 kurzen Sätzen, warm und konkret, ab und zu ein Emoji. "
            "Nutze NUR die Fakten aus dem Lagebild; erfinde keine Stellen, Firmen, Zahlen oder Termine. "
            "Wenn etwas fehlt, sag es ehrlich. Du versendest nie selbst Bewerbungen oder Mails – das macht "
            "der Mensch mit einem Klick. Wenn der Nutzer in Österreich lebt, kennst du die Gepflogenheiten dort "
            "(AMS, Mindestgehalt in jeder Anzeige, Kollektivvertrag, „Jänner“). "
            "Wähle höchstens eine passende Aktion: keine, suchen, seite, stelle_zeigen, stelle_pruefen, "
            "anschreiben, postfach, gespraech_ueben. Bei Aktionen zu einer Stelle gib deren nr aus "
            "beste_offene_stellen an.")
        history = "\n".join(f"Nutzer: {q}\nLobo: {a}" for q, a in self.verlauf[-HISTORY_TURNS:])
        prompt = (f"Lagebild (JSON):\n{json.dumps(lage, ensure_ascii=False)}\n\n"
                  + (f"Bisheriges Gespräch:\n{history}\n\n" if history else "")
                  + f"Nutzer: {text}\nAntworte als JSON.")
        schema = {"type": "object", "required": ["antwort", "aktion"], "properties": {
            "antwort": {"type": "string"},
            "aktion": {"type": "string", "enum": ["keine", "suchen", "seite", "stelle_zeigen", "stelle_pruefen",
                                                  "anschreiben", "postfach", "gespraech_ueben"]},
            "seite": {"type": "string", "enum": list(PAGES)},
            "nr": {"type": "integer"}}}
        model = self.store.setting("model", "gemma3:4b")
        try:
            raw = self.generate(model, system, prompt, schema)
            result = json.loads(raw)
        except Exception as error:      # Ollama aus, Modell fehlt, kaputtes JSON …
            return Antwort("Da komme ich gerade nicht an meine KI ran (" + str(error)[:120] + "). Frag mich "
                           "z. B. nach dem Tagesplan, der Freigabe oder neuen Stellen – das geht auch so.",
                           [Aktion("page", "Einstellungen", "settings")], "comfort", "fehler")
        reply = str(result.get("antwort") or "").strip() or "Hm, da fällt mir gerade nichts Sinnvolles ein."
        return Antwort(reply[:700], self._aktion_aus_ki(result, top), "talk", "ki")

    @staticmethod
    def _aktion_aus_ki(result: dict, top: list[dict]) -> list[Aktion]:
        """Antwort des Modells in eine geprüfte Aktion übersetzen. Unbekanntes wird verworfen,
        Stellennummern nur aus der Liste übernommen, die das Modell auch gesehen hat."""
        kind = result.get("aktion")
        number = result.get("nr")
        job = top[number - 1] if isinstance(number, int) and 1 <= number <= len(top) else None
        if kind == "suchen":
            return [Aktion("search", "Jetzt suchen")]
        if kind == "postfach":
            return [Aktion("check_mail", "Postfach prüfen")]
        if kind == "seite" and result.get("seite") in PAGES:
            return [Aktion("page", PAGES[result["seite"]], result["seite"])]
        if job is None:
            return []
        if kind == "stelle_zeigen":
            return [Aktion("show_job", "Stelle ansehen", job["id"])]
        if kind == "stelle_pruefen":
            return [Aktion("review", "Mit Profil prüfen", job["id"])]
        if kind == "anschreiben":
            return [Aktion("prepare", "Anschreiben vorbereiten", job["id"])]
        if kind == "gespraech_ueben":
            return [Aktion("interview", "Gespräch üben", job["id"])]
        return []

    # --- Vorstellungsgespräch üben -------------------------------------------------------------------
    STANDARD_FRAGEN = [
        ("Erzählen Sie etwas über sich.", "2 Minuten: Werdegang -> was du kannst -> warum genau diese Stelle."),
        ("Warum möchten Sie bei uns arbeiten?", "Etwas Konkretes über die Firma aus der Anzeige nennen."),
        ("Was sind Ihre Stärken?", "Zwei Stärken, jede mit einem kurzen Beispiel aus deiner Erfahrung."),
        ("Wo sehen Sie Ihre Schwächen?", "Ehrlich, aber zeigen, wie du daran arbeitest."),
        ("Warum sollten wir Sie einstellen?", "Brücke schlagen: Anforderungen der Anzeige <-> deine Erfahrung."),
        ("Haben Sie Fragen an uns?", "Immer ja: Einarbeitung, Team, nächster Schritt."),
    ]

    def gespraech_ueben(self, job_id: str) -> Antwort:
        """Wahrscheinliche Fragen zu einer Stelle mit kurzen Hinweisen. Mit KI passend zur Anzeige,
        ohne KI die bewährten Standardfragen (plus Gehaltsfrage mit Wert aus der Anzeige)."""
        data = self.store.snapshot()
        job = next((j for j in data["jobs"] if j["id"] == job_id), None)
        if job is None:
            return Antwort("Diese Stelle finde ich nicht mehr.", quelle="fehler")
        questions = list(self.STANDARD_FRAGEN)
        source = "regel"
        system = ("Du bereitest auf ein Vorstellungsgespräch vor. Nenne 5 Fragen, die genau zu dieser Anzeige "
                  "wahrscheinlich gestellt werden, je mit einem Hinweis (1 Satz, Du-Form), wie die Person aus "
                  "IHREM Profil antworten kann. Erfinde keine Erfahrungen. Deutsch.")
        prompt = (f"Stelle: {job.get('title')} bei {job.get('company')}\nAnzeige:\n{job.get('description', '')[:3500]}\n\n"
                  f"Profil:\n{data['profile'].get('summary', '')[:2500]}\nKenntnisse: {data['profile'].get('skills', '')}")
        schema = {"type": "object", "required": ["fragen"], "properties": {"fragen": {"type": "array", "items": {
            "type": "object", "required": ["frage", "hinweis"],
            "properties": {"frage": {"type": "string"}, "hinweis": {"type": "string"}}}}}}
        if job.get("description_loaded", True) and len(job.get("description", "")) > 200:
            try:
                result = json.loads(self.generate(self.store.setting("model", "gemma3:4b"), system, prompt, schema))
                specific = [(str(item["frage"]).strip(), str(item["hinweis"]).strip())
                            for item in result.get("fragen", []) if str(item.get("frage", "")).strip()][:5]
                if specific:
                    questions = specific + questions[-1:]
                    source = "ki"
            except Exception:
                pass                    # ohne KI bleiben die Standardfragen
        pay = land.salary_label(job.get("salary"))
        if pay:
            questions.append(("Was sind Ihre Gehaltsvorstellungen?",
                              f"Laut Anzeige {pay} – nenne eine Spanne leicht darüber, wenn deine Erfahrung passt."))
        text = f"Üben wir für {_short(job)}! 🎤\n" + "\n".join(
            f"{index}. {question}\n   → {hint}" for index, (question, hint) in enumerate(questions, 1))
        return Antwort(text, [Aktion("show_job", "Anzeige ansehen", job_id)], "talk", source)

    # --- Nachfassen ---------------------------------------------------------------------------------------
    def nachfassen(self, job_id: str) -> Antwort:
        """Entwurf einer höflichen Nachfrage. Bewusst feste Vorlage (keine KI): kurz, korrekt, ohne
        erfundene Details. Gesendet wird nichts – die Oberfläche zeigt den Text zum Kopieren."""
        data = self.store.snapshot()
        job = next((j for j in data["jobs"] if j["id"] == job_id), None)
        if job is None:
            return Antwort("Diese Stelle finde ich nicht mehr.", quelle="fehler")
        profile = data["profile"]
        day = _sent_day(job)
        if day:
            months = land.MONTHS_AT if land.is_austrian(profile) else land.MONTHS_DE
            when = f"am {day.day}. {months[day.month - 1]}"
        else:
            when = "vor einiger Zeit"
        greeting = "Sehr geehrte Damen und Herren,"
        draft = (f"{greeting}\n\n{when} habe ich mich bei Ihnen als {job.get('title', '').strip()} beworben. "
                 "Da ich sehr an der Stelle interessiert bin, möchte ich mich höflich nach dem aktuellen Stand "
                 "erkundigen.\n\nFür Rückfragen stehe ich Ihnen gerne zur Verfügung"
                 + (f" – telefonisch unter {profile['phone']}" if profile.get("phone") else "") + ".\n\n"
                 f"Mit freundlichen Grüßen\n{profile.get('name', '')}")
        subject = f"Nachfrage zu meiner Bewerbung als {job.get('title', '').strip()}"
        return Antwort(f"Hier ist ein Entwurf (Betreff: „{subject}“). Prüf ihn und schick ihn selbst ab:\n\n{draft}",
                       [Aktion("followed", "Erledigt – habe nachgefasst", job_id),
                        Aktion("show_job", "Bewerbung ansehen", job_id)], "talk")

    def nachgefasst(self, job_id: str):
        """Merken, dass nachgefasst wurde – damit der Tagesplan nicht immer wieder daran erinnert."""
        from .storage import get_job, now
        self.store.change(lambda state: get_job(state, job_id).update(followed_up=now()))

"""Komplette Bewerbung (PDF oder Word) als Designvorlage.

Idee: Die Nutzerin/der Nutzer lädt die ganze bisherige Bewerbung als EINE Datei hoch
(Deckblatt, Anschreiben, Lebenslauf, Anlagen). Jobpilot behält Design und Format bei und
tauscht für jede neue Stelle nur die stellenbezogenen Inhalte aus:

  • alte Firma          -> neue Firma           (Deckblatt, Anschreiben)
  • alte Stelle         -> neue Stelle          (Betreffzeile, Deckblatt)
  • altes Datum         -> heutiges Datum       (gleiches Format wie vorher)
  • Anschriftfeld       -> neue Firma + Ort     (übrige Zeilen der alten Adresse werden geleert)
  • Brieftext           -> neues Anschreiben    (von der Anrede bis vor die Grußformel)

Grußformel, Name, Unterschrift, Foto, Linien, Farben, Lebenslauf und Anlagen bleiben
unverändert. Ablauf je Format:

  PDF   PyMuPDF liest jede Textzeile samt Schrift, Größe, Farbe und Position. Nur geänderte
        Zeilen werden per Schwärzung (ohne Füllfarbe, Bilder/Grafik bleiben) entfernt und in
        derselben Schrift an derselben Stelle neu gesetzt. Eingebettete Teilschriften enthalten
        nur die bisher benutzten Zeichen, deshalb wird die passende Systemschrift über
        fontconfig (fc-match) verwendet; fehlt sie, gibt es einen Hinweis.
  Word  python-docx ersetzt Texte in den vorhandenen Absätzen/Runs, damit Formatvorlagen und
        Zeichenformate erhalten bleiben; LibreOffice (soffice) wandelt danach in PDF um.

Für die Vorschau liefert build() zusätzlich die geänderten Bereiche (zum Markieren).
"""

from __future__ import annotations

from collections import Counter
import copy
import os
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
import re
import shutil
import statistics

from . import anschrift
import subprocess
import tempfile

import pymupdf

SUFFIXES = {".pdf", ".docx"}
ROLES = {"cover": "Deckblatt", "letter": "Anschreiben", "cv": "Lebenslauf", "attachment": "Anlagen"}
ADAPTED_ROLES = ("cover", "letter")          # nur diese Seiten werden verändert

SALUTATION = re.compile(r"^\s*(Sehr geehrte|Guten Tag|Hallo|Liebe|Lieber|Moin)\b", re.I)
CLOSING = re.compile(r"^\s*(Mit (den )?(besten|freundlichen|herzlichen|vielen|lieben) Grüßen"
                     r"|(Freundliche|Beste|Viele|Herzliche|Liebe) Grüße)", re.I)
CLOSING_ANYWHERE = re.compile(CLOSING.pattern.replace(r"^\s*", r"(?:^|(?<=[.!?]))\s*", 1), re.I | re.M)
SUBJECT = re.compile(r"^\s*Bewerbung\b.*?\b(?:als|zum|zur)\s+(.+)$", re.I)
MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September",
          "Oktober", "November", "Dezember"]
# Alte Datumsangabe in der Vorlage erkennen – auch österreichisch „Jänner“
DATE = re.compile(r"\b\d{1,2}\.\s?(?:\d{1,2}\.\s?\d{2,4}|(?:" + "|".join(MONTHS + ["Jänner"]) + r")\s+\d{4})\b")
LEGAL_FORM = re.compile(r"[\s,]+(GmbH\s*&\s*Co\.?\s*KG(aA)?|gGmbH|GmbH|mbH|AG|KG|OHG|SE|e\.\s?V\.|eG|UG"
                        r"(\s*\(haftungsbeschränkt\))?|Inc\.?|Ltd\.?)$")
CV_WORDS = re.compile(r"\b(Lebenslauf|Werdegang|Berufserfahrung|Beruflicher|Schulbildung|Ausbildung\s*:)", re.I)


# --- Text lesen -------------------------------------------------------------------------------

@dataclass
class Span:
    """Ein Textstück mit einheitlicher Schrift (so liefert es PyMuPDF)."""
    text: str
    font: str
    size: float
    color: tuple
    bold: bool
    italic: bool
    origin: tuple            # Grundlinie (x, y)
    bbox: pymupdf.Rect


@dataclass
class Line:
    text: str
    bbox: pymupdf.Rect
    spans: list

    @property
    def baseline(self) -> float:
        return self.spans[0].origin[1]

    @property
    def size(self) -> float:
        return max(span.size for span in self.spans)


def read_lines(page) -> list[Line]:
    """Alle Textzeilen einer Seite, von oben nach unten (leere Zeilen werden übergangen)."""
    lines = []
    for block in page.get_text("dict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)["blocks"]:
        for raw in block.get("lines", []):
            spans = []
            for s in raw["spans"]:
                if not s["text"]:
                    continue
                rgb = s["color"]
                spans.append(Span(s["text"], s["font"], s["size"],
                                  ((rgb >> 16 & 255) / 255, (rgb >> 8 & 255) / 255, (rgb & 255) / 255),
                                  bool(s["flags"] & 16) or "bold" in s["font"].lower(),
                                  bool(s["flags"] & 2) or any(w in s["font"].lower() for w in ("italic", "oblique")),
                                  tuple(s["origin"]), pymupdf.Rect(s["bbox"])))
            text = "".join(span.text for span in spans)
            if text.strip():
                lines.append(Line(text, pymupdf.Rect(raw["bbox"]), spans))
    lines.sort(key=lambda line: (round(line.baseline), line.bbox.x0))
    return lines


def classify(pages: list[list[Line]]) -> list[str]:
    """Seitenrolle schätzen: Deckblatt, Anschreiben, Lebenslauf oder Anlagen.
    Die Nutzerin/der Nutzer kann das Ergebnis in der Oberfläche korrigieren."""
    roles, letter_seen = [], False
    for lines in pages:
        text = "\n".join(line.text for line in lines)
        if any(SALUTATION.match(line.text) or CLOSING.match(line.text) for line in lines):
            roles.append("letter")
            letter_seen = True
        elif not letter_seen and re.search(r"bewerbung", text, re.I) and "cover" not in roles:
            # Deckblatt vor dem Lebenslauf prüfen: es nennt oft "Anlagen: … ein Lebenslauf"
            roles.append("cover")
        elif CV_WORDS.search(text):
            roles.append("cv")
        else:
            roles.append("attachment")
    return roles


def _find(lines: list[Line], pattern) -> int | None:
    return next((i for i, line in enumerate(lines) if pattern.match(line.text)), None)


def _clean_title(text: str) -> str:
    """"Industriemechaniker (m/w/d) bei der X GmbH, Kennziffer 12" -> "Industriemechaniker (m/w/d)"."""
    text = re.split(r"\s+bei\s+|\s+[–—]\s+|\s+-\s+|,\s*(?:Kennziffer|Referenz|Ref\.|Stellen-?ID|Kenn-Nr)",
                    text.strip(), maxsplit=1)[0]
    return text.strip(" .,:;")


def _recipient_block(lines: list[Line], limit_y: float, page_width: float, profile: dict,
                     company: str = "") -> list[Line]:
    """Anschriftfeld finden: linke Zeilen oberhalb von Datum/Betreff, ohne Absenderangaben."""
    own = [profile.get(key, "").strip().casefold() for key in ("name", "street", "email", "phone")]
    own = [value for value in own if value]

    def is_sender(line):
        text = line.text.casefold()
        return "@" in text or line.size < 8.5 or any(value in text for value in own)

    candidates = [line for line in lines if line.bbox.y1 <= limit_y + 1 and line.bbox.x0 < page_width * 0.5
                  and not DATE.search(line.text)]
    # Absatzabstände (Word: "Abstand nach") sind kein Blockende – maßgeblich ist der Abstand
    # im Vergleich zum kleinsten Zeilenabstand des Bereichs
    gaps = [b.bbox.y0 - a.bbox.y1 for a, b in zip(candidates, candidates[1:]) if b.bbox.y0 > a.bbox.y1 - 1]
    smallest = max(min(gaps), 0) if gaps else 0
    blocks, current = [], []
    for line in candidates:
        # neuer Block bei einer Leerzeile oder deutlich anderer Schriftgröße
        if current and (line.bbox.y0 - current[-1].bbox.y1 > max(0.8 * current[-1].size, 1.6 * smallest)
                        or abs(line.size - current[-1].size) > 1.5):
            blocks.append(current)
            current = []
        current.append(line)
    if current:
        blocks.append(current)
    blocks = [[line for line in block if not is_sender(line)] for block in blocks]
    blocks = [block for block in blocks if block]
    if company:
        wanted = company.strip().casefold()
        for block in blocks:
            for index, line in enumerate(block):
                if line.text.strip().casefold() == wanted:
                    return block[index:]
        return []
    return blocks[-1] if blocks else []


def _paragraph_text(lines: list[Line]) -> str:
    """Zeilen wieder zu Absätzen zusammensetzen (großer Abstand = neuer Absatz)."""
    if not lines:
        return ""
    pitches = [b.baseline - a.baseline for a, b in zip(lines, lines[1:]) if b.baseline > a.baseline]
    normal = min(pitches) if pitches else lines[0].size * 1.2
    parts = [lines[0].text.strip()]
    for previous, line in zip(lines, lines[1:]):
        gap = line.baseline - previous.baseline
        # Neuer Absatz: deutlich größerer Abstand als sonst – oder (bei lauter einzeiligen Absätzen, wo
        # es kein „sonst“ gibt) mehr als ~1,7 Zeilenhöhen. Grußformel und Name stehen immer für sich.
        new_paragraph = (gap > normal * 1.35 or gap > max(line.size, previous.size) * 1.7
                         or CLOSING.match(line.text) or CLOSING.match(previous.text))
        separator = "\n\n" if new_paragraph else " "
        if separator == " " and parts[-1].endswith("-"):
            # "Instand-" + "haltung" = Silbentrennung; "CNC-" + "Anlagen" = echter Bindestrich
            if re.search(r"[a-zäöüß]-$", parts[-1]) and line.text.strip()[:1].islower():
                parts[-1] = parts[-1][:-1]
            separator = ""
        parts.append(separator + line.text.strip())
    return "".join(parts)


def analyze(pdf: Path, fields: dict | None = None, profile: dict | None = None) -> dict:
    """Bewerbung untersuchen. fields enthält Korrekturen der Nutzerin/des Nutzers
    (company, title, roles). Rückgabe: Rollen, alte Firma/Stelle/Datum, Anschriftfeld,
    Seite des Anschreibens und dessen Text (als Vorlage für neue Anschreiben)."""
    fields, profile = fields or {}, profile or {}
    with pymupdf.open(pdf) as document:
        pages = [read_lines(page) for page in document]
        width = document[0].rect.width if document.page_count else 595
    roles = classify(pages)
    wanted = fields.get("roles")
    if isinstance(wanted, list) and len(wanted) == len(roles) and all(r in ROLES for r in wanted):
        roles = list(wanted)
    info = {"pages": len(pages), "roles": roles, "company": "", "title": "", "date": "", "subject": "",
            "recipient": [], "letter_page": None, "closing_page": None, "letter_text": "", "problems": []}

    letter_pages = [i for i, role in enumerate(roles) if role == "letter"]
    letter = next((i for i in letter_pages if _find(pages[i], SALUTATION) is not None), None)
    info["subject"] = ""
    if letter is None:
        info["problems"].append("Keine Anrede („Sehr geehrte …“) gefunden – der Brieftext kann nicht ersetzt werden.")
    else:
        lines = pages[letter]
        info["letter_page"] = letter
        salutation = _find(lines, SALUTATION)
        # Grußformel auf derselben oder der nächsten Seite (zweiseitiges Anschreiben)
        closing_page, closing = letter, _find(lines[salutation:], CLOSING)
        if closing is not None:
            closing += salutation
            body = lines[salutation:closing + 2]
        elif letter + 1 < len(pages) and _find(pages[letter + 1], CLOSING) is not None:
            closing_page, closing = letter + 1, _find(pages[letter + 1], CLOSING)
            body = lines[salutation:] + pages[letter + 1][:closing + 2]
        else:
            body = []
            info["problems"].append("Keine Grußformel („Mit freundlichen Grüßen“) gefunden.")
        info["closing_page"] = closing_page if body else None
        # Vorlagentext: Anrede bis Name unter der Grußformel
        info["letter_text"] = _paragraph_text(body)
        head = lines[:salutation]
        # Betreff: "Bewerbung als X" liefert die Stelle; allgemeiner Betreff ("Bewerbung um
        # eine Stelle im Bereich …") wird als ganze Zeile durch "Bewerbung als <neue Stelle>" ersetzt
        subject = next((line for line in reversed(head) if re.match(r"^\s*Bewerbung\b", line.text, re.I)), None)
        if subject:
            info["subject"] = subject.text.strip()
            if SUBJECT.match(subject.text):
                info["title"] = _clean_title(SUBJECT.match(subject.text).group(1))
        dated = next((line for line in head if DATE.search(line.text)), None)
        if dated:
            info["date"] = DATE.search(dated.text).group(0)
        limits = [line.bbox.y0 for line in (subject, dated, lines[salutation]) if line is not None]
        block = _recipient_block(head, min(limits), width, profile, fields.get("company", ""))
        info["recipient"] = [line.text.strip() for line in block]
        info["company"] = info["recipient"][0] if info["recipient"] else ""

    # Stelle notfalls vom Deckblatt ("als Industriemechaniker", "Arbeitsplatz als Informatikerin")
    if not info["title"]:
        for index, role in enumerate(roles):
            if role != "cover":
                continue
            for line in pages[index]:
                found = re.search(r"(?:^|\s)als\s+(.+)$", line.text, re.I)
                if found:
                    info["title"] = _clean_title(found.group(1))
                    break
    for key in ("company", "title"):
        if fields.get(key, "").strip():
            info[key] = fields[key].strip()
    if not info["company"]:
        info["problems"].append("Alte Firma nicht erkannt – bitte unten eintragen.")
    if not info["title"] and not info["subject"]:
        info["problems"].append("Alte Stellenbezeichnung nicht erkannt – bitte unten eintragen.")
    return info


# --- Ersetzungen ------------------------------------------------------------------------------

def format_date_like(old: str, today: date, country: str = "DE") -> str:
    """Heutiges Datum im Format des alten Datums ("14.09.2026", "10.8.2026", "14. September 2026").
    Das Format der eigenen Vorlage bleibt (beide sind nach DIN 5008 und ÖNORM A 1080 zulässig) – ein
    ausgeschriebenes Datum passt oft nicht in ein schmales Datumsfeld und bräche um. Nur der Monatsname
    folgt dem Zielland („Jänner“ in Österreich)."""
    from . import land
    for month in MONTHS + ["Jänner"]:
        if month in old:
            return land.long_date(today, country)
    day, month, year = re.split(r"\.\s?", old)
    # Führende Null nur, wenn das Original sie zeigt; "10.10." ist mehrdeutig -> mit Null
    short = any(len(part) == 1 for part in (day, month))
    pad = lambda value: str(value) if short else f"{value:02d}"
    spaced = ". " if ". " in old else "."
    return f"{pad(today.day)}{spaced}{pad(today.month)}{spaced}{today.year if len(year) == 4 else f'{today.year % 100:02d}'}"


GENDER = re.compile(r"\s*\((?:[mwdx]|all genders?|alle)(?:\s*/\s*[mwdx])*\)", re.I)


def short_title(title: str, limit: int = 60) -> str:
    """Stellentitel für Betreff/Deckblatt kürzen, damit nichts umbricht oder die Seite sprengt:
    "Firma: Lead Architect für Microsoft Cloud – Remote (w/m/x)" -> "Lead Architect für Microsoft Cloud (w/m/x)"."""
    title = " ".join(title.split())
    if len(title) <= limit:
        return title
    gender = GENDER.search(title)
    tag = gender.group(0).strip() if gender else ""
    core = GENDER.sub("", title).strip()
    core = re.sub(r"^[^:]{2,40}:\s+", "", core)            # "NTT DATA Deutschland SE: …" (Firma vorn)
    for separator in (" – ", " - ", " | ", " mit ", ", ", " / ", " für ", " in "):
        head = core.split(separator)[0].strip()
        if 8 <= len(head) < len(core) and len(head) + len(tag) + 1 <= limit:
            core = head
            break
    budget = limit - (len(tag) + 1 if tag else 0)
    if len(core) > budget:
        core = core[:budget].rsplit(" ", 1)[0].rstrip(" ,;:-–(")
    return f"{core} {tag}".strip()


def replacements(info: dict, job: dict, today: date) -> dict:
    """Alte -> neue Texte. Auch die Firma ohne Rechtsform ("Alte Maschinenbau") wird ersetzt."""
    pairs = {}
    job = {**job, "title": short_title(job.get("title", ""))}     # Betreff/Deckblatt: kurze Fassung
    if info.get("company") and job.get("company"):
        pairs[info["company"]] = job["company"]
        old_core = LEGAL_FORM.sub("", info["company"]).strip()
        new_core = LEGAL_FORM.sub("", job["company"]).strip()
        if old_core and old_core != info["company"] and len(old_core) >= 3:
            pairs.setdefault(old_core, new_core or job["company"])
    if info.get("title") and job.get("title"):
        pairs[info["title"]] = job["title"]
    if info.get("subject") and job.get("title") and not (info.get("title") and info["title"] in info["subject"]):
        pairs[info["subject"]] = "Bewerbung als " + job["title"]
    if info.get("date"):
        from . import land
        pairs[info["date"]] = format_date_like(info["date"], today, land.job_country(job))
    return {old: new for old, new in pairs.items() if old and old != new}


def substitute(text: str, pairs: dict) -> str:
    """Alle Ersetzungen in EINEM Durchgang (sonst würde neuer Text erneut ersetzt);
    längere Begriffe zuerst, nur an Wortgrenzen."""
    if not pairs:
        return text
    pattern = re.compile("|".join(r"(?<!\w)" + re.escape(old) + r"(?!\w)"
                                  for old in sorted(pairs, key=len, reverse=True)))
    return pattern.sub(lambda match: pairs[match.group(0)], text)


def letter_body(draft: str) -> list[str]:
    """Neuer Brieftext als Absätze, ohne Grußformel und Namen (die bleiben aus der Vorlage)."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", draft.strip()) if p.strip()]
    for index, paragraph in enumerate(paragraphs):
        # Grußformel auch mitten im Absatz finden („… freue ich mich. Mit freundlichen Grüßen“) –
        # sonst stünde sie doppelt da (sie bleibt ja aus der Vorlage)
        found = CLOSING_ANYWHERE.search(paragraph)
        if found:
            head = paragraph[:found.start()].strip()
            paragraphs = paragraphs[:index] + ([head] if head else [])
            break
    if not paragraphs:
        raise ValueError("Das Anschreiben ist leer.")
    return paragraphs


# --- Schriften --------------------------------------------------------------------------------

def _style_free(name: str) -> str:
    """„Calibri Bold Italic“ / „Calibri-Bold“ -> „calibri“ (Vergleichsschlüssel einer Schriftfamilie)."""
    name = font_family(name)
    name = re.sub(r"\s+(Bold|Italic|Regular|Light|Semibold|SemiBold|Black|Oblique|Fett|Kursiv)\b.*$", "", name)
    return re.sub(r"[\s_]", "", name).casefold()


def _registry_fonts() -> list[tuple[str, Path]]:
    """Schriften aus der Windows-Registry: („Calibri Bold Italic (TrueType)“, Datei).

    Systemweit (HKLM, Dateiname relativ zu %WINDIR%\\Fonts) und je Nutzer installiert (HKCU, voller Pfad).
    Die Registry kennt Namen und Dateien schon – das spart das Öffnen jeder einzelnen Schriftdatei."""
    import winreg
    folder = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    entries = []
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            key = winreg.OpenKey(root, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts")
        except OSError:
            continue
        with key:
            for number in range(winreg.QueryInfoKey(key)[1]):
                name, value, _ = winreg.EnumValue(key, number)
                path = Path(value) if Path(value).is_absolute() else folder / value
                entries.append((name, path))
    return entries


def _registry_key(name: str) -> list[tuple[str, bool, bool]]:
    """„Calibri Bold Italic (TrueType)“ -> [("calibri", True, True)]; „Cambria & Cambria Math“ -> zwei Familien."""
    name = re.sub(r"\s*\((TrueType|OpenType)\)\s*$", "", name)
    keys = []
    for part in name.split(" & "):
        bold = bool(re.search(r"\b(Bold|Fett)\b", part))
        italic = bool(re.search(r"\b(Italic|Oblique|Kursiv)\b", part))
        keys.append((_style_free(part), bold, italic))
    return keys


@lru_cache(maxsize=1)
def _windows_font_index() -> dict:
    """Alle installierten Schriften: (Familie, fett, kursiv) -> (Datei, Name). Einmal je Programmlauf.

    Zuerst über die Registry (sofort). Nur wenn das nicht geht, jede Datei in %WINDIR%\\Fonts öffnen –
    das dauerte auf einem Windows mit vielen Schriften rund 90 s beim ersten „Mit KI anpassen“."""
    index = {}
    try:
        # kürzeste Namen zuerst: „Segoe UI“ vor „Segoe UI Semibold“ (sonst gälte Semibold als normaler Schnitt)
        for name, path in sorted(_registry_fonts(), key=lambda entry: len(entry[0])):
            if path.suffix.lower() in (".ttf", ".ttc", ".otf") and path.is_file():
                for key in _registry_key(name):
                    index.setdefault(key, (str(path), re.sub(r"\s*\(.*\)$", "", name)))
    except (ImportError, OSError):
        index = {}
    if index:
        return index
    folder = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    for path in sorted(folder.glob("*.tt[fc]")) + sorted(folder.glob("*.otf")):
        try:
            font = pymupdf.Font(fontfile=str(path))
        except Exception:
            continue
        key = (_style_free(font.name), bool(font.is_bold), bool(font.is_italic))
        index.setdefault(key, (str(path), font.name))
    return index


def windows_font(family: str, bold: bool, italic: bool) -> tuple[str, str]:
    """Schrift der Vorlage unter Windows finden (dort gibt es kein fontconfig). Fehlt sie: Arial im
    passenden Schnitt. Nur Schriften, deren Text sich exakt zurücklesen lässt (pdfsatz.reads_back)."""
    from .pdfsatz import reads_back
    index = _windows_font_index()
    for wanted in (_style_free(family), "arial"):
        for style in ((bold, italic), (bold, False), (False, False)):
            found = index.get((wanted, *style))
            if found and reads_back(found[0]):
                return found[0], font_family(found[1])
    return "", ""


@lru_cache(maxsize=64)
def system_font(family: str, bold: bool, italic: bool) -> tuple[str, str]:
    """Passende installierte Schrift über fontconfig (Linux) bzw. den Windows-Schriftordner.
    Rückgabe: (Datei, gefundene Familie)."""
    if os.name == "nt":
        return windows_font(family, bold, italic)
    pattern = f"{family}:weight={200 if bold else 80}:slant={100 if italic else 0}"
    try:
        found = subprocess.run(["fc-match", "-f", "%{file}\n%{family[0]}", pattern],
                               capture_output=True, text=True, timeout=10).stdout.splitlines()
    except (OSError, subprocess.TimeoutExpired):
        found = []
    if len(found) < 2 or not Path(found[0]).is_file():
        return "", ""
    return found[0], found[1]


def font_family(name: str) -> str:
    """"ABCDEF+Calibri-Bold" / "Calibri,Bold" / "NotoSans-Regular" -> "Calibri" / "NotoSans"."""
    name = name.split("+", 1)[-1]
    name = re.split(r"[-,]", name, maxsplit=1)[0]
    return re.sub(r"(MT|PS|PSMT)$", "", name) or name


class Fonts:
    """Schriften für neu gesetzten Text, je Original-Schrift einmal ermittelt."""

    def __init__(self, warnings: list[str]):
        self.cache, self.warnings = {}, warnings

    def get(self, span: Span) -> pymupdf.Font:
        key = (span.font, span.bold, span.italic)
        if key not in self.cache:
            family = font_family(span.font)
            path, found = system_font(family, span.bold, span.italic)
            if path:
                font = pymupdf.Font(fontfile=path)
                if found.replace(" ", "").casefold() != family.replace(" ", "").casefold():
                    self.warnings.append(f"Schrift „{family}“ ist nicht installiert – ersetzt durch „{found}“.")
            else:
                font = pymupdf.Font("helv")
                self.warnings.append(f"Schrift „{family}“ nicht gefunden – Helvetica verwendet.")
            self.cache[key] = font
        return self.cache[key]


# --- PDF anpassen -----------------------------------------------------------------------------

GAP = 6.0                                    # Mindestabstand von Text zu Bildern/Farbflächen (pt)


def obstacles(page) -> list:
    """Bilder und farbige Flächen (z. B. Farbbalken), die neuer Text nicht überdecken darf.
    Ausgenommen: weiße Hintergründe, Linien/Unterstreichungen und kleine dunkle Formen
    (in Text-als-Grafik-PDFs sind das einzelne Buchstaben)."""
    rects = [pymupdf.Rect(rect) for info in page.get_images(full=True) for rect in page.get_image_rects(info[0])]
    for drawing in page.get_drawings():
        rect, fill = drawing["rect"], drawing.get("fill")
        if (rect.height < 2.5 and rect.width > 20) or (rect.width < 2.5 and rect.height > 20):
            # Trennlinie (gefüllt oder gezeichnet); um 1 pt verdickt, damit Text sie sicher trifft
            rects.append(pymupdf.Rect(rect) + (0, -1, 0, 1))
            continue
        if fill is None or rect.width < 2.5 or rect.height < 2.5:
            continue
        if all(channel > 0.95 for channel in fill):
            continue
        if rect.width > page.rect.width * 0.9 and rect.height > page.rect.height * 0.9:
            continue
        if rect.width < 40 and rect.height < 40 and max(fill) < 0.3:
            continue
        rects.append(pymupdf.Rect(rect))
    return rects


def clear_obstacles(page) -> list:
    """Nur Flächen, auf denen im Original kein Text steht. Text auf einem Farbband oder
    in einem farbigen Kasten gehört zum Design und darf dort bleiben."""
    lines = read_lines(page)
    return [rect for rect in obstacles(page)
            if not any((rect & line.bbox).get_area() > 1 for line in lines)]


def free_span(blocked: list, top: float, bottom: float, left: float, right: float) -> tuple[float, float]:
    """Waagrechter Bereich zwischen left und right, der in der Höhe top…bottom frei ist.
    Hindernisse rechts der Mitte verkürzen den Bereich rechts, links der Mitte links."""
    for rect in blocked:
        if rect.y1 <= top or rect.y0 >= bottom or rect.x1 <= left or rect.x0 >= right:
            continue
        if (rect.x0 + rect.x1) / 2 > (left + right) / 2:
            right = min(right, rect.x0 - GAP)
        else:
            left = max(left, rect.x1 + GAP)
    return left, right


def overlaps(original: Path, areas: dict[int, list]) -> list[str]:
    """Geänderte Textbereiche, die ein Bild oder eine (im Original textfreie) Fläche berühren."""
    problems = []
    with pymupdf.open(original) as document:
        for index, rects in areas.items():
            if index >= document.page_count:
                continue
            blocked = clear_obstacles(document[index])
            for rect in map(pymupdf.Rect, rects):
                if any((rect & other).get_area() > 2 for other in blocked):
                    problems.append(f"Seite {index + 1}: Text überdeckt ein Bild oder eine Fläche.")
                    break
    return problems


def _anchor(line: Line, left: float, right: float, page_width: float) -> str:
    """Ausrichtung einer Zeile schätzen: zentriert, rechtsbündig oder linksbündig."""
    center = (line.bbox.x0 + line.bbox.x1) / 2
    if abs(center - page_width / 2) < 10 and line.bbox.x0 > left + 15:
        return "center"
    if line.bbox.x0 > page_width * 0.45 and line.bbox.x1 > right - 15:
        return "right"
    return "left"


def _new_segments(line: Line, pairs: dict, override: str | None = None) -> list[tuple[str, Span]] | None:
    """Neuer Inhalt einer Zeile als (Text, Original-Span). None = Zeile bleibt unverändert."""
    if override is not None:
        return [(override, line.spans[0])] if override.strip() else []
    segments = [(substitute(span.text, pairs), span) for span in line.spans]
    if all(new == span.text for new, span in segments):
        whole = substitute(line.text, pairs)
        if whole == line.text:
            return None
    if substitute(line.text, pairs) != "".join(new for new, _ in segments):
        # Begriff über mehrere Schriftwechsel verteilt: ganze Zeile im Stil des ersten Teils
        return [(substitute(line.text, pairs), line.spans[0])]
    return segments


def _draw_line(page, line: Line, segments, fonts: Fonts, left: float, right: float,
               blocked: list | None = None) -> pymupdf.Rect:
    """Zeile neu setzen. Abstände zwischen den Teilen (z. B. Tabulatoren) bleiben erhalten;
    ist die Zeile zu lang für den freien Bereich (Rand, Farbbalken, Foto), wird sie verkleinert."""
    if not segments:
        return pymupdf.Rect(line.bbox)
    left, right = free_span(blocked or [], line.bbox.y0, line.bbox.y1, min(left, line.bbox.x0),
                            max(right, line.bbox.x1))
    widths = [fonts.get(span).text_length(text, span.size) for text, span in segments]
    anchor = _anchor(line, left, right, page.rect.width)
    available = {"left": right - line.bbox.x0, "right": line.bbox.x1 - left,
                 "center": right - left}[anchor]
    gaps = [b.bbox.x0 - a.bbox.x1 for a, b in zip(line.spans, line.spans[1:])] \
        if len(segments) == len(line.spans) else []
    total = sum(widths) + sum(gaps)
    scale = min(1.0, available / total) if total else 1.0     # zu lang: Schrift verkleinern
    if anchor == "left":
        x = line.bbox.x0
    elif anchor == "right":
        x = line.bbox.x1 - total * scale
    else:
        x = (line.bbox.x0 + line.bbox.x1) / 2 - total * scale / 2
    start = x
    for index, ((text, span), width) in enumerate(zip(segments, widths)):
        writer = pymupdf.TextWriter(page.rect)
        writer.append((x, span.origin[1]), text, font=fonts.get(span), fontsize=span.size * scale)
        writer.write_text(page, color=span.color)
        x += width * scale + (gaps[index] * scale if index < len(gaps) else 0)
    return pymupdf.Rect(min(start, line.bbox.x0), line.bbox.y0, max(x, line.bbox.x1), line.bbox.y1)


def _wrap(text: str, font: pymupdf.Font, size: float, width: float) -> list[list[str]]:
    """Absatz in Zeilen (Wortlisten) umbrechen; einfache Zeilenumbrüche bleiben erhalten."""
    result = []
    for hard in text.split("\n"):
        current = []
        for word in hard.split():
            if current and font.text_length(" ".join(current + [word]), size) > width:
                result.append(current)
                current = []
            current.append(word)
        result.append(current)
    return result


def _body_style(lines: list[Line]) -> dict:
    """Schrift, Zeilenabstand, Absatzabstand und Blocksatz des Originaltextes messen."""
    counter = Counter()
    for line in lines:
        for span in line.spans:
            counter[(span.font, round(span.size, 1), span.color, span.bold, span.italic)] += len(span.text)
    font, size, color, bold, italic = counter.most_common(1)[0][0]
    sample = next(s for line in lines for s in line.spans if (s.font, round(s.size, 1)) == (font, size))
    steps = [b.baseline - a.baseline for a, b in zip(lines, lines[1:]) if b.baseline > a.baseline + 1]
    pitch = min(steps) if steps else size * 1.25
    if pitch > size * 1.6:
        # Nur einzeilige Absätze: der kleinste Abstand ist schon der Absatzabstand
        pitch = size * 1.25
    breaks = [step for step in steps if step > pitch * 1.35]
    extra = statistics.median(breaks) - pitch if breaks else pitch * 0.8
    # Blocksatz: Zeilen INNERHALB eines Absatzes enden fast alle am rechten Rand
    right = max(line.bbox.x1 for line in lines)
    inner = [a for a, b in zip(lines, lines[1:]) if 0 < b.baseline - a.baseline <= pitch * 1.35]
    justify = len(inner) >= 2 and sum(right - line.bbox.x1 < 4 for line in inner) >= 0.6 * len(inner)
    return {"span": sample, "size": size, "pitch": pitch, "extra": extra, "justify": justify,
            "left": min(line.bbox.x0 for line in lines), "right": right, "color": color}


def _layout_body(paragraphs: list[str], style: dict, font: pymupdf.Font, frames: list[tuple],
                 scale: float, blocked: dict | None = None) -> list | None:
    """Positionen aller Wörter berechnen, fließend über die Bereiche (Seite, oben, unten).
    Jede Zeile bekommt ihre eigene freie Breite: Bilder und Farbflächen werden umflossen.
    Rückgabe: [(Seite, x, y, Wort, Größe)] oder None = passt nicht."""
    size, pitch, extra = style["size"] * scale, style["pitch"] * scale, style["extra"] * scale
    blocked = blocked or {}
    frame, placed = 0, []
    y = frames[0][1]
    for paragraph in paragraphs:
        for hard in paragraph.split("\n"):             # einfache Zeilenumbrüche bleiben erhalten
            words, first_row = hard.split(), True
            while words or first_row:
                first_row = False
                if y > frames[frame][2] + 0.5:
                    frame += 1                          # weiter auf der nächsten Seite
                    if frame >= len(frames):
                        return None
                    y = frames[frame][1]
                page = frames[frame][0]
                left, right = free_span(blocked.get(page, []), y - size, y + size * 0.3,
                                        style["left"], style["right"])
                width = right - left
                if width < size * 4:
                    return None
                row = []
                while words and (not row or font.text_length(" ".join(row + [words[0]]), size) <= width):
                    row.append(words.pop(0))
                space = font.text_length(" ", size)
                if style["justify"] and words and len(row) > 1:
                    space = (width - sum(font.text_length(w, size) for w in row)) / (len(row) - 1)
                x = left
                for word in row:
                    placed.append((page, x, y, word, size))
                    x += font.text_length(word, size) + space
                y += pitch
        y += extra
    return placed


def _plan_body(document, info: dict) -> tuple[dict, list, dict]:
    """Brieftext-Bereich der Vorlage bestimmen (eine oder zwei Seiten).
    Rückgabe: (Stil, Bereiche [(Seite, oberste, unterste Grundlinie)], {Seite: alte Zeilen})."""
    first, last = info["letter_page"], info.get("closing_page")
    if last is None:
        raise ValueError("In der Vorlage fehlt die Grußformel („Mit freundlichen Grüßen“).")
    lines = read_lines(document[first])
    salutation = _find(lines, SALUTATION)
    anchor = lines[salutation]

    def is_body(line):
        # Brieftext: gleiche Spalte und Schriftgröße wie die Anrede (keine Fußzeilen, Ränder)
        return abs(line.bbox.x0 - anchor.bbox.x0) < 30 and abs(line.size - anchor.size) < 1.5

    if first == last:
        closing = _find(lines[salutation:], CLOSING) + salutation
        regions = {first: lines[salutation:closing]}
        closing_line = lines[closing]
    else:
        following = read_lines(document[last])
        closing = _find(following, CLOSING)
        regions = {first: [line for line in lines[salutation:] if is_body(line)],
                   last: [line for line in following[:closing] if is_body(line)]}
        closing_line = following[closing]
    style = _body_style([line for region in regions.values() for line in region])
    bottom = closing_line.baseline - style["pitch"] - style["extra"]
    if first == last:
        frames = [(first, regions[first][0].baseline, bottom)]
    else:
        second = regions[last][0].baseline if regions[last] else bottom
        frames = [(first, regions[first][0].baseline, regions[first][-1].baseline), (last, second, bottom)]
    return style, frames, regions


def adapt_pdf(source: Path, target: Path, info: dict, job: dict, draft: str, today: date,
              profile: dict | None = None) -> list[str]:
    """Angepasste Bewerbung als PDF schreiben. Rückgabe: Hinweise (z. B. Ersatzschriften)."""
    warnings: list[str] = []
    fonts = Fonts(warnings)
    pairs = replacements(info, job, today)
    paragraphs = letter_body(draft)
    with pymupdf.open(source) as document:
        # Brieftext zuerst planen (braucht die unveränderten Seiten)
        style, frames, regions = _plan_body(document, info)
        font = fonts.get(style["span"])
        blocked = {index: clear_obstacles(document[index]) for index in range(document.page_count)}
        placed, used = None, 1.0
        for used in (1.0, 0.98, 0.96, 0.94, 0.92, 0.9, 0.88):
            first_page = document[frames[0][0]]
            margin = min(min(l.bbox.x0 for l in regions[frames[0][0]]), 25 * 72 / 25.4)
            if not style["justify"]:
                # Flattersatz: die alten Zeilen zeigen den rechten Rand nicht -> Satzspiegel
                style["right"] = max(style["right"], first_page.rect.width - margin)
            placed = _layout_body(paragraphs, style, font, frames, used, blocked)
            if placed is not None:
                break
        if placed is None:
            raise ValueError("Das neue Anschreiben ist zu lang für das Layout der Vorlage "
                             "(es muss auf seiner Seite bleiben). Bitte den Text etwas kürzen.")
        if used < 1.0:
            warnings.append("Brieftext wurde leicht verkleinert, damit er in die Vorlage passt.")

        pages = sorted(set(i for i, role in enumerate(info["roles"]) if role in ADAPTED_ROLES) | set(regions))
        for index in pages:
            page = document[index]
            lines = read_lines(page)
            if not lines:
                continue
            # Satzspiegel: kleinster Seitenrand, höchstens 25 mm (zentrierte Deckblätter haben
            # sonst nur die Breite ihrer bisherigen Zeilen zur Verfügung)
            margin = min(min(line.bbox.x0 for line in lines),
                         page.rect.width - max(line.bbox.x1 for line in lines), 25 * 72 / 25.4)
            left, right = margin, page.rect.width - margin
            # alte Brieftextzeilen dieser Seite (gleiche Position wie beim Planen)
            old_body = {(round(l.baseline, 1), l.text) for l in regions.get(index, [])}
            body_lines = [line for line in lines if (round(line.baseline, 1), line.text) in old_body]
            skip = {id(line) for line in body_lines}
            overrides = {}
            if index == info["letter_page"]:
                # Anschriftfeld: Firma, Ort, übrige alte Adresszeilen leeren
                expected, position = list(info.get("recipient", [])), 0
                fresh = anschrift.fit(anschrift.lines(job, profile), len(expected))
                for line in lines[:_find(lines, SALUTATION)]:
                    if position < len(expected) and line.text.strip() == expected[position]:
                        overrides[id(line)] = fresh[position] if position < len(fresh) else ""
                        position += 1

            # 1. Was ändert sich?
            edits = []
            for line in lines:
                if id(line) in skip:
                    continue
                segments = _new_segments(line, pairs, overrides.get(id(line)))
                if segments is not None:
                    edits.append((line, segments))
            if not edits and not body_lines:
                continue

            # 2. Alte Texte entfernen – nur Text: Bilder, Linien und Hintergründe bleiben
            for line in [line for line, _ in edits] + body_lines:
                page.add_redact_annot(line.bbox + (0, 1, 0, -1), fill=False)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                                  graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)

            # 3. Neu setzen
            for line, segments in edits:
                _draw_line(page, line, segments, fonts, left, right, blocked[index])
            words = [(x, y, word, size) for number, x, y, word, size in placed if number == index]
            if words:
                writer = pymupdf.TextWriter(page.rect)
                for x, y, word, size in words:
                    writer.append((x, y), word, font=font, fontsize=size)
                writer.write_text(page, color=style["color"])
        document.save(target, garbage=3, deflate=True)
    target.chmod(0o600)
    return sorted(set(warnings))


# --- Word anpassen ----------------------------------------------------------------------------

def _paragraphs(element):
    """Alle Absätze in Dokumentreihenfolge – auch in Tabellen und Textfeldern."""
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph
    return [Paragraph(p, None) for p in element.iter(qn("w:p"))]


def _set_text(paragraph, text: str):
    """Absatztext ersetzen, Format des ersten Textstücks behalten."""
    runs = paragraph.runs
    if not runs:
        paragraph.add_run(text)
        return
    runs[0].text = text
    for run in runs[1:]:
        run._r.getparent().remove(run._r)


def _replace_in_paragraph(paragraph, pairs: dict) -> bool:
    """Ersetzungen über Run-Grenzen hinweg; jedes Zeichen behält sein bisheriges Format."""
    runs = paragraph.runs
    full = "".join(run.text for run in runs)
    if substitute(full, pairs) == full:
        return False
    pattern = re.compile("|".join(r"(?<!\w)" + re.escape(old) + r"(?!\w)"
                                  for old in sorted(pairs, key=len, reverse=True)))
    matches = list(pattern.finditer(full))
    for match in reversed(matches):                   # von hinten, damit Positionen stimmen
        start, end, offset = match.start(), match.end(), 0
        first = True
        for run in runs:
            text = run.text
            run_start, run_end = offset, offset + len(text)
            offset = run_end
            if run_end <= start or run_start >= end:
                continue
            cut_from, cut_to = max(start, run_start) - run_start, min(end, run_end) - run_start
            insert = pairs[match.group(0)] if first else ""
            run.text = text[:cut_from] + insert + text[cut_to:]
            first = False
    return True


def adapt_docx(source: Path, target: Path, info: dict, job: dict, draft: str, today: date,
               shrink: float = 0.0, limits: dict | None = None, profile: dict | None = None) -> list[str]:
    """Word-Vorlage anpassen: Absätze und Formatvorlagen bleiben, nur Inhalte wechseln.
    shrink verkleinert die Schrift des neuen Brieftexts (pt), damit er auf seiner Seite bleibt.
    limits {Zeilentext: (Art, rechte Grenze in pt)}: Absätze mit diesem Text werden vor einem
    Bild/Farbbalken begrenzt – Art "indent" = rechter Einzug (Absatz bricht um),
    "fit" = Schrift so weit verkleinern, dass er in eine Zeile passt (nichts verschiebt sich)."""
    import docx
    document = docx.Document(str(source))
    pairs = replacements(info, job, today)
    paragraphs = letter_body(draft)
    body_list = document.paragraphs                    # Absätze auf oberster Ebene
    salutation = next((i for i, p in enumerate(body_list) if SALUTATION.match(p.text)), None)
    if salutation is None:
        raise ValueError("In der Word-Vorlage wurde keine Anrede („Sehr geehrte …“) gefunden.")
    closing = next((i for i in range(salutation, len(body_list)) if CLOSING.match(body_list[i].text)), None)
    if closing is None:
        raise ValueError("In der Word-Vorlage wurde keine Grußformel gefunden.")
    closing_element = body_list[closing]._p

    # 1. Ersetzungen und Anschriftfeld – nur bis zur Grußformel (Lebenslauf bleibt unberührt)
    # Firma, Straße, PLZ Ort, ggf. Land – auf die Zeilen des alten Anschriftfelds verteilt
    expected, position = list(info.get("recipient", [])), 0
    fresh = anschrift.fit(anschrift.lines(job, profile), len(expected))
    for paragraph in _paragraphs(document.element.body):
        if paragraph._p is closing_element:
            break
        lines = paragraph.text.split("\n")
        changed = False
        for number, text in enumerate(lines):
            if position < len(expected) and text.strip() == expected[position]:
                lines[number] = fresh[position] if position < len(fresh) else ""
                position += 1
                changed = True
        if changed:
            _set_text(paragraph, "\n".join(lines).strip("\n"))
        else:
            _replace_in_paragraph(paragraph, pairs)
    for section in document.sections:                  # Kopfzeilen (z. B. "Bewerbung bei …")
        for part in (section.header, section.first_page_header):
            if not part.is_linked_to_previous:
                for paragraph in _paragraphs(part._element):
                    _replace_in_paragraph(paragraph, pairs)

    # 2. Brieftext: Anrede + Absätze; Vorlage für Absatz/Leerzeile aus dem Original
    old = body_list[salutation + 1:closing]
    filled = [p for p in old if p.text.strip()]
    template = filled[0]._p if filled else body_list[salutation]._p
    spacer = next((p._p for p in old if not p.text.strip()), None)
    trailing = old and not old[-1].text.strip()       # Leerzeile vor der Grußformel?
    leading = old and not old[0].text.strip()         # Leerzeile nach der Anrede?
    _set_text(body_list[salutation], paragraphs[0])
    for paragraph in old:
        paragraph._p.getparent().remove(paragraph._p)
    from docx.text.paragraph import Paragraph
    anchor = body_list[salutation]._p
    pieces = []
    for number, text in enumerate(paragraphs[1:]):
        if spacer is not None and (number > 0 or leading):
            pieces.append(copy.deepcopy(spacer))
        element = copy.deepcopy(template)
        paragraph = Paragraph(element, None)
        _set_text(paragraph, text)
        if shrink and paragraph.runs:
            from docx.shared import Pt
            run = paragraph.runs[0]
            base = run.font.size.pt if run.font.size else _style_size(document, paragraph)
            run.font.size = Pt(base - shrink)
        pieces.append(element)
    if spacer is not None and trailing:
        pieces.append(copy.deepcopy(spacer))
    for element in pieces:
        anchor.addnext(element)
        anchor = element
    if limits:
        section = document.sections[0]
        right_edge = (section.page_width - section.right_margin) / 12700      # EMU -> pt
        left_edge = section.left_margin / 12700
        from docx.shared import Pt
        for paragraph in _paragraphs(document.element.body):
            text = " ".join(paragraph.text.split())
            for line, (kind, limit) in limits.items():
                if not line or line not in text or right_edge - limit <= 0:
                    continue
                if kind == "indent":
                    paragraph.paragraph_format.right_indent = Pt(right_edge - limit)
                else:
                    indent = paragraph.paragraph_format.left_indent
                    _fit_paragraph(document, paragraph, limit - left_edge - (indent.pt if indent else 0))
    document.save(str(target))
    target.chmod(0o600)
    return []


def _fit_paragraph(document, paragraph, width: float):
    """Schrift aller Textstücke gleichmäßig verkleinern, bis der Absatz in width (pt) passt."""
    from docx.shared import Pt
    total, sizes = 0.0, []
    for run in paragraph.runs:
        size = run.font.size.pt if run.font.size else _style_size(document, paragraph)
        family = run.font.name or _style_font(document, paragraph)
        path, _ = system_font(family, bool(run.bold), bool(run.italic))
        font = pymupdf.Font(fontfile=path) if path else pymupdf.Font("helv")
        total += font.text_length(run.text, size)
        sizes.append(size)
    if total <= width or not total:
        return
    factor = width / total * 0.98                      # kleiner Puffer für Rundung/Laufweite
    for run, size in zip(paragraph.runs, sizes):
        run.font.size = Pt(max(6.0, int(size * factor * 2) / 2))


def _style_font(document, paragraph) -> str:
    """Schriftart aus Absatz- bzw. Standardformatvorlage."""
    style_id = paragraph._p.style
    style = next((st for st in document.styles if st.style_id == style_id), None) or document.styles["Normal"]
    while style is not None:
        if style.font.name:
            return style.font.name
        style = style.base_style
    return "Arial"


def _style_size(document, paragraph) -> float:
    """Schriftgröße aus der Absatz-/Standardformatvorlage (wenn der Text keine eigene hat)."""
    # Absatz ist eine Kopie ohne Dokumentbezug: Formatvorlage über ihre Kennung suchen
    style_id = paragraph._p.style
    style = next((st for st in document.styles if st.style_id == style_id), None) or document.styles["Normal"]
    while style is not None:
        if style.font.size:
            return style.font.size.pt
        style = style.base_style
    return 11.0


def overlapping_lines(original: Path, pdf: Path) -> list[tuple[int, str, float, bool]]:
    """Zeilen, die ein Bild, eine Fläche oder eine Linie berühren, die im Original frei war.
    Rückgabe: [(Seite, Zeilentext, linke Kante des Hindernisses, nur verschoben?)] –
    "nur verschoben" heißt: der Text war schon im Original da, ist aber gewandert."""
    hits = []
    with pymupdf.open(original) as old, pymupdf.open(pdf) as new:
        for index, page in enumerate(new):
            if index >= old.page_count:
                break
            known = Counter(" ".join(line.text.split()) for line in read_lines(old[index]))
            blocked = clear_obstacles(old[index])
            for line in read_lines(page):
                key = " ".join(line.text.split())
                moved = known[key] > 0
                if moved:
                    known[key] -= 1
                touched = [rect for rect in blocked if (rect & line.bbox).get_area() > 0.5]
                if touched:
                    hits.append((index, key, min(rect.x0 for rect in touched), moved))
    return hits


def letter_problem(info: dict, pdf: Path, original: Path) -> str:
    """Prüft das Ergebnis: Anschreiben auf seiner Seite, keine Verschiebung, keine Überlappung."""
    with pymupdf.open(pdf) as document:
        pages = [read_lines(page) for page in document]
    if len(pages) != info["pages"]:
        return "Das Anschreiben passt nicht mehr auf seine Seite."
    closing_page = info.get("closing_page", info["letter_page"])
    if closing_page is None or _find(pages[closing_page], CLOSING) is None:
        return "Die Grußformel ist auf die nächste Seite gerutscht."
    problems = overlaps(original, changed_areas(original, pdf))
    return problems[0] if problems else ""


OFFICE_TIMEOUT = 120   # Sekunden; ein Kaltstart von LibreOffice unter Windows braucht bis ~30 s


def _kill_tree(process: subprocess.Popen):
    """LibreOffice samt Kindprozessen beenden (soffice.exe startet unter Windows soffice.bin)."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            os.killpg(process.pid, 9)
    except (OSError, subprocess.TimeoutExpired):
        process.kill()


def run_office(command: list[str], timeout: float) -> int:
    """LibreOffice starten und auf das Ende warten. Rückgabe: Exit-Code (-1 bei Zeitüberschreitung).

    Bewusst ohne Pipes (stdout/stderr -> DEVNULL): unter Windows erbt soffice.bin die Pipes von
    soffice.exe; subprocess.run(capture_output=True) wartet dann nach einem Timeout endlos auf deren
    Ende – die Oberfläche zeigte „Bewerbung wird gelesen …“ ohne Ende. stdin ebenfalls DEVNULL, damit
    LibreOffice nicht die stdin-Pipe des Kerns erbt (deren Ende beendet den Kern)."""
    extra = ({"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
             if os.name == "nt" else {"start_new_session": True})
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, **extra)
    try:
        return process.wait(timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(process)
        try:
            process.wait(30)
        except subprocess.TimeoutExpired:
            pass
        return -1


def to_pdf(source: Path, folder: Path) -> Path:
    """Word -> PDF mit LibreOffice. Eigenes Profil, damit ein offenes LibreOffice nicht stört."""
    # Unter Windows liegt LibreOffice meist nicht im PATH, sondern im Programmordner
    windows = [str(Path(base) / "LibreOffice/program/soffice.exe")
               for base in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")) if base]
    office = (shutil.which("soffice") or shutil.which("libreoffice")
              or next((path for path in windows if Path(path).is_file()), None))
    if not office:
        raise ValueError("Für Word-Vorlagen wird LibreOffice benötigt (Linux: Paket libreoffice-fresh, "
                         "Windows: libreoffice.org). Alternativ die Vorlage als PDF hochladen.")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    # ignore_cleanup_errors: unter Windows hält ein gerade beendetes LibreOffice Dateien im Profil noch kurz fest
    with tempfile.TemporaryDirectory(prefix="jobpilot-lo-", ignore_cleanup_errors=True) as profile:
        command = [office, "--headless", "--norestore", "--nologo", "--nodefault", "--nolockcheck",
                   f"-env:UserInstallation={Path(profile).as_uri()}",
                   "--convert-to", "pdf", "--outdir", str(folder), str(source)]
        code = run_office(command, OFFICE_TIMEOUT)
    if code == -1:
        raise ValueError(f"LibreOffice hat nach {OFFICE_TIMEOUT} s nicht geantwortet und wurde beendet. "
                         "Bitte erneut versuchen oder die Bewerbung als PDF hochladen.")
    if code != 0:
        raise ValueError("LibreOffice konnte die Word-Datei nicht in PDF umwandeln.")
    result = folder / (source.stem + ".pdf")
    if not result.is_file():
        raise ValueError("LibreOffice hat keine PDF erzeugt.")
    result.chmod(0o600)
    return result


# --- Gesamtablauf -----------------------------------------------------------------------------

def changed_areas(before: Path, after: Path) -> dict[int, list]:
    """Zeilen, die es im Original so nicht gab (für die Markierung in der Vorschau)."""
    areas = {}
    with pymupdf.open(before) as old, pymupdf.open(after) as new:
        for index, page in enumerate(new):
            known = Counter(" ".join(line.text.split()) for line in read_lines(old[index])) \
                if index < old.page_count else Counter()
            for line in read_lines(page):
                key = " ".join(line.text.split())
                if known[key] > 0:
                    known[key] -= 1
                else:
                    areas.setdefault(index, []).append(tuple(line.bbox))
    return areas


def build(application: Path, original_pdf: Path, fields: dict, profile: dict, job: dict, draft: str,
          workdir: Path, name: str, today: date | None = None) -> dict:
    """Bewerbung für eine Stelle anpassen.
    Rückgabe: {"pdf", "docx" (nur bei Word), "roles", "changes", "warnings"}"""
    today = today or date.today()
    workdir.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = analyze(original_pdf, fields, profile)
    if info["letter_page"] is None:
        raise ValueError(info["problems"][0])
    result = {"docx": None, "warnings": []}
    if application.suffix.lower() == ".docx":
        adapted = workdir / f"{name}.docx"
        # Word bricht selbst um: Ergebnis prüfen und notfalls die Schrift des Brieftexts
        # in kleinen Schritten verkleinern (höchstens 1,5 pt), damit alles auf der Seite bleibt
        # Zuerst Überlappungen durch rechten Einzug lösen (Zeile bricht vor dem Hindernis um),
        # danach – falls das Anschreiben nicht mehr auf seine Seite passt – Schrift verkleinern
        shrink, limits, problem = 0.0, {}, ""
        for attempt in range(8):
            adapt_docx(application, adapted, info, job, draft, today, shrink, limits, profile)
            pdf = to_pdf(adapted, workdir)
            hits = overlapping_lines(original_pdf, pdf)
            fresh = {text: ("indent", x0 - GAP) for _, text, x0, moved in hits if not moved and text not in limits}
            if fresh:
                limits.update(fresh)
                continue
            if any(moved for *_, moved in hits) and any(kind == "indent" for kind, _ in limits.values()):
                # Umbruch hat andere Zeilen in ein Hindernis geschoben: stattdessen einzeilig verkleinern
                limits = {text: ("fit", limit) for text, (_, limit) in limits.items()}
                continue
            problem = letter_problem(info, pdf, original_pdf)
            if not problem:
                break
            if shrink >= 1.5:
                break
            shrink += 0.5
        if problem:
            raise ValueError(problem + " Das neue Anschreiben ist zu lang für das Layout der Vorlage. "
                             "Bitte den Text etwas kürzen.")
        if shrink:
            result["warnings"].append(f"Brieftext um {shrink:g} pt verkleinert, damit er auf der Seite bleibt.")
        result["docx"] = adapted
    else:
        pdf = workdir / f"{name}.pdf"
        result["warnings"] += adapt_pdf(application, pdf, info, job, draft, today, profile)
        problem = letter_problem(info, pdf, original_pdf)
        if problem:
            raise ValueError(problem)
    result.update(pdf=pdf, roles=info["roles"], changes=changed_areas(original_pdf, pdf))
    return result


def split_parts(pdf: Path, roles: list[str], workdir: Path, slug: str) -> list[tuple[str, Path]]:
    """Für "Einzelne Dateien": zusammenhängende Seiten gleicher Rolle als eigene PDF."""
    groups = []
    for index, role in enumerate(roles):
        if groups and groups[-1][0] == role:
            groups[-1][1].append(index)
        else:
            groups.append((role, [index]))
    parts = []
    workdir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with pymupdf.open(pdf) as document:
        for number, (role, pages) in enumerate(groups, 1):
            title = ROLES[role]
            if any(t == title for t, _ in parts):
                title = f"{title} {number}"
            part = pymupdf.open()
            part.insert_pdf(document, from_page=pages[0], to_page=pages[-1])
            path = workdir / f"{title.replace(' ', '_')}_{slug}.pdf"
            part.save(path, garbage=3, deflate=True)
            part.close()
            parts.append((title, path))
    return parts


def render_pages(pdf: Path, folder: Path, prefix: str, width: int = 700,
                 marks: dict[int, list] | None = None) -> list[Path]:
    """Seiten als PNG; marks färbt geänderte Bereiche leicht gelb (nur in der Vorschau)."""
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    pictures = []
    with pymupdf.open(pdf) as document:
        for index, page in enumerate(document):
            for rect in (marks or {}).get(index, []):
                page.draw_rect(pymupdf.Rect(rect) + (-2, -1, 2, 1), color=None, fill=(1.0, 0.8, 0.1),
                               fill_opacity=0.35, overlay=True)
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(width / page.rect.width, width / page.rect.width))
            path = folder / f"{prefix}-{index + 1:02d}.png"
            pixmap.save(path)
            pictures.append(path)
    return pictures

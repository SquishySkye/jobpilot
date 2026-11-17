"""Länderwissen für Deutschland und Österreich an einer Stelle.

Jobpilot war zuerst rein deutsch. Damit es in Österreich genauso taugt, sammelt dieses Modul alles,
was sich zwischen den Ländern unterscheidet:
  • Wohnland der Bewerberin/des Bewerbers (Einstellung im Profil oder aus der PLZ abgeleitet),
  • Bundesland aus einer österreichischen PLZ (für die EURES-Suche, die nach Regionen filtert),
  • Namen der EURES-Regionen (NUTS 2 = Bundesland, NUTS 3 = Gruppe von Bezirken),
  • Gehaltsangabe aus dem Anzeigentext – in Österreich Pflicht (§ 9 Abs. 2 GlBG: Mindestentgelt
    und ob Überzahlung möglich ist), in Deutschland freiwillig, aber oft vorhanden,
  • Monatsnamen („Jänner“ in Österreich).
Reine Funktionen ohne Netz und ohne GTK, damit sie auch die Windows-Fassung nutzen kann.
"""

from __future__ import annotations

from datetime import date
import re

GERMANY, AUSTRIA = "DE", "AT"
COUNTRY_NAMES = {GERMANY: "Deutschland", AUSTRIA: "Österreich"}

# Bundesländer als NUTS-2-Regionen (so filtert die EURES-Suche)
AT_STATES = {"at13": "Wien", "at12": "Niederösterreich", "at11": "Burgenland", "at31": "Oberösterreich",
             "at32": "Salzburg", "at22": "Steiermark", "at21": "Kärnten", "at33": "Tirol", "at34": "Vorarlberg"}

# NUTS-3-Regionen (Stand 2021). EURES liefert sie in "locationMap" (z. B. "AT224").
AT_NUTS3 = {
    "at111": "Mittelburgenland", "at112": "Nordburgenland", "at113": "Südburgenland",
    "at121": "Mostviertel-Eisenwurzen", "at122": "Niederösterreich-Süd", "at123": "St. Pölten",
    "at124": "Waldviertel", "at125": "Weinviertel", "at126": "Wiener Umland Nord", "at127": "Wiener Umland Süd",
    "at130": "Wien",
    "at211": "Klagenfurt-Villach", "at212": "Oberkärnten", "at213": "Unterkärnten",
    "at221": "Graz", "at222": "Liezen", "at223": "Östliche Obersteiermark", "at224": "Oststeiermark",
    "at225": "West- und Südsteiermark", "at226": "Westliche Obersteiermark",
    "at311": "Innviertel", "at312": "Linz-Wels", "at313": "Mühlviertel", "at314": "Steyr-Kirchdorf",
    "at315": "Traunviertel",
    "at321": "Lungau", "at322": "Pinzgau-Pongau", "at323": "Salzburg und Umgebung",
    "at331": "Außerfern", "at332": "Innsbruck", "at333": "Osttirol", "at334": "Tiroler Oberland",
    "at335": "Tiroler Unterland",
    "at341": "Bludenz-Bregenzer Wald", "at342": "Rheintal-Bodenseegebiet",
}

# Sonderwert der Regionsauswahl: Bundesland aus Ort/PLZ der Suche bzw. des Profils ableiten
AUTO_REGION = "auto"

MONTHS_DE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September",
             "Oktober", "November", "Dezember"]
MONTHS_AT = ["Jänner"] + MONTHS_DE[1:]

_POSTCODE = re.compile(r"^\s*(?:(?P<prefix>D|DE|A|AT)\s?[-–]\s?)?(?P<plz>\d{4,5})\b")


def postcode_country(text: str) -> str:
    """Land aus einer Ortsangabe mit PLZ: 4 Stellen = Österreich, 5 = Deutschland, sonst ""."""
    match = _POSTCODE.match(text or "")
    if not match:
        return ""
    prefix = (match.group("prefix") or "").upper()
    if prefix in ("A", "AT"):
        return AUSTRIA
    if prefix in ("D", "DE"):
        return GERMANY
    return AUSTRIA if len(match.group("plz")) == 4 else GERMANY


def home_country(profile: dict | None) -> str:
    """Wohnland: ausdrückliche Profilangabe ("DE"/"AT") vor der PLZ im Wohnort; Standard Deutschland."""
    profile = profile or {}
    chosen = str(profile.get("country", "") or "").upper()
    if chosen in COUNTRY_NAMES:
        return chosen
    return postcode_country(profile.get("city", "")) or GERMANY


def is_austrian(profile: dict | None) -> bool:
    return home_country(profile) == AUSTRIA


def state_from_postcode(text: str) -> str:
    """Bundesland (NUTS-2-Code) aus einer österreichischen PLZ – Faustregel nach der ersten Ziffer
    bzw. den ersten beiden. Grenzfälle (z. B. 5280 Braunau gehört zu Oberösterreich) sind eingetragen,
    wo sie häufig sind; im Zweifel liefert die Suche lieber etwas mehr als zu wenig."""
    match = _POSTCODE.match(text or "")
    if not match or len(match.group("plz")) != 4:
        return ""
    plz = int(match.group("plz"))
    if 1000 <= plz <= 1239:
        return "at13"                                   # Wien
    if 5200 <= plz <= 5299 or 4000 <= plz <= 4299 or 4400 <= plz <= 4999:
        return "at31"                                   # Oberösterreich (inkl. Innviertel 52xx)
    if 6700 <= plz <= 6999:
        return "at34"                                   # Vorarlberg
    if 9900 <= plz <= 9999 or 6000 <= plz <= 6699:
        return "at33"                                   # Tirol (inkl. Osttirol 99xx)
    if 7000 <= plz <= 7999:
        return "at11"                                   # Burgenland
    if 8000 <= plz <= 8999:
        return "at22"                                   # Steiermark
    if 9000 <= plz <= 9899:
        return "at21"                                   # Kärnten
    if 5000 <= plz <= 5199 or 5300 <= plz <= 5999:
        return "at32"                                   # Salzburg
    if 2000 <= plz <= 3999 or 4300 <= plz <= 4399:
        return "at12"                                   # Niederösterreich
    return ""


# Landeshauptstädte und große Städte ohne PLZ in der Suche ("Graz" statt "8010 Graz")
_CITY_STATES = {"wien": "at13", "graz": "at22", "linz": "at31", "salzburg": "at32", "innsbruck": "at33",
                "klagenfurt": "at21", "villach": "at21", "bregenz": "at34", "dornbirn": "at34",
                "feldkirch": "at34", "eisenstadt": "at11", "st. pölten": "at12", "sankt pölten": "at12",
                "wels": "at31", "steyr": "at31", "leoben": "at22", "wiener neustadt": "at12",
                "kufstein": "at33", "lienz": "at33", "krems": "at12", "baden": "at12"}


def region_for(location: str) -> str:
    """Bundesland zu einer Ortsangabe (PLZ oder bekannte Stadt), sonst ""."""
    by_postcode = state_from_postcode(location)
    if by_postcode:
        return by_postcode
    name = re.sub(r"\s+", " ", (location or "").strip().casefold())
    return _CITY_STATES.get(name, "")


def region_name(code: str) -> str:
    """Lesbarer Name für einen EURES-Regionscode (NUTS 2 oder 3), unbekannte Codes unverändert."""
    key = str(code or "").casefold()
    return AT_NUTS3.get(key) or AT_STATES.get(key) or ("Österreich" if key == "at" else str(code))


def adopt_country(search: dict, old_profile: dict, new_profile: dict) -> bool:
    """Erstmals Österreich als Wohnland: Österreich-Quelle (EURES/AMS) mit automatischer Region
    einschalten – sonst sucht Jobpilot nach dem Umzug weiter nur in Deutschland. Ändert search
    direkt; True = es wurde etwas eingeschaltet (für einen Hinweis in der Oberfläche)."""
    if not is_austrian(new_profile) or is_austrian(old_profile):
        return False
    sources = list(search.get("sources") or [])
    if "eures" in sources:
        return False
    search["sources"] = sources + ["eures"]
    if not search.get("at_region"):
        search["at_region"] = AUTO_REGION
    return True


# --- Bewerbungsstandard je Zielland -------------------------------------------------------------------
# Das Format richtet sich nach dem Land der STELLE (wer sich von Graz nach München bewirbt, schreibt
# deutsch-üblich), nicht nach dem Wohnort. Inhaltliches bleibt unangetastet – nur Form und Hinweise.
STANDARDS = {
    GERMANY: {
        "norm": "DIN 5008",
        "date": "numeric",                 # „Nürnberg, 17.11.2026“ (DIN 5008, in Deutschland üblich)
        "photo": "optional",               # seit dem AGG freiwillig
        "hints": ["Foto ist in Deutschland freiwillig.",
                  "Lebenslauf tabellarisch, max. 2 Seiten, mit Datum und Unterschrift ist üblich."],
    },
    AUSTRIA: {
        "norm": "ÖNORM A 1080",
        "date": "long",                    # „Graz, 17. Jänner 2027“ – ausgeschrieben, österreichischer Monatsname
        "photo": "expected",               # in Österreich erwartet
        "hints": ["In Österreich ist ein Bewerbungsfoto üblich.",
                  "Im Lebenslauf werden Geburtsdatum und Staatsbürgerschaft erwartet.",
                  "Fragt die Anzeige nach der Gehaltsvorstellung: Bezug auf das Mindestentgelt (KV) nehmen."],
    },
}


def job_country(job: dict) -> str:
    """Land der Stelle: Firmenanschrift (PLZ) vor Angabe der Quelle vor Ort der Anzeige; sonst Deutschland."""
    address = job.get("address") or {}
    named = {"deutschland": GERMANY, "germany": GERMANY, "österreich": AUSTRIA, "austria": AUSTRIA}
    if named.get(str(address.get("country", "")).casefold()):
        return named[str(address["country"]).casefold()]
    postcode = str(address.get("postcode", "")).strip()
    if postcode.isdigit() and len(postcode) in (4, 5):
        return AUSTRIA if len(postcode) == 4 else GERMANY
    if str(job.get("country", "")).upper() in COUNTRY_NAMES:
        return str(job["country"]).upper()
    if job.get("source") == "EURES":
        return AUSTRIA
    location = job.get("location", "")
    # Ort mit PLZ, sonst bekannte österreichische Stadt („Graz“, „Wien“ …)
    return postcode_country(location) or (AUSTRIA if region_for(location.split(",")[0]) else GERMANY)


def letter_date(day: date, country: str) -> str:
    """Datum im Briefkopf nach dem Standard des Ziellands."""
    if STANDARDS.get(country, STANDARDS[GERMANY])["date"] == "long":
        return long_date(day, country)
    return day.strftime("%d.%m.%Y")


def country_hints(job: dict, documents: dict) -> list[str]:
    """Hinweise zum Bewerbungsstandard des Ziellands, die zu DIESER Bewerbung passen (für Freigabe/Vorschau).
    Es wird nichts automatisch in den Text geschrieben – nur aufmerksam gemacht."""
    country = job_country(job)
    hints = []
    has_photo = bool(documents.get("photo") or documents.get("cover") or documents.get("application"))
    if STANDARDS[country]["photo"] == "expected" and not has_photo:
        hints.append("In Österreich wird ein Bewerbungsfoto erwartet – unter „Unterlagen“ hochladen.")
    text = (job.get("description") or "").casefold()
    if country == AUSTRIA and "gehaltsvorstellung" in text:
        pay = salary_label(job.get("salary"))
        hints.append("Die Anzeige fragt nach deiner Gehaltsvorstellung" + (f" (laut Anzeige {pay})" if pay else "")
                     + " – im Anschreiben einen Betrag nennen.")
    return hints


def long_date(day: date, country: str = GERMANY) -> str:
    """„17. Jänner 2027“ in Österreich, „17. Januar 2027“ in Deutschland."""
    months = MONTHS_AT if country == AUSTRIA else MONTHS_DE
    return f"{day.day}. {months[day.month - 1]} {day.year}"


# --- Gehalt aus dem Anzeigentext --------------------------------------------------------------------

# Betrag mit Tausenderpunkt und optionalen Cent: "2.696,46", "3000", "45.000"
_AMOUNT = r"\d{1,3}(?:[.\s']\d{3})+(?:,\d{1,2})?|\d{3,6}(?:,\d{1,2})?"
_CURRENCY = r"(?:€|EUR|Euro)"
_SALARY = re.compile(
    rf"(?:(?:{_CURRENCY})\s*(?P<a1>{_AMOUNT})(?:,-|,–)?|(?P<a2>{_AMOUNT})(?:,-|,–)?\s*(?:{_CURRENCY}))"
    rf"(?P<tail>[^.\n]{{0,60}})", re.IGNORECASE)
# Nur Beträge in Gehaltszusammenhang zählen (sonst landen Förderbeträge oder Umsätze im Feld)
_SALARY_CONTEXT = re.compile(r"gehalt|entgelt|lohn|brutto|vergütung|bezahlung|kv\b|kollektivvertrag|"
                             r"verdienst|einkommen|monatlich|jährlich|pro monat|pro jahr|stundenlohn",
                             re.IGNORECASE)


def _amount_value(text: str) -> float:
    cleaned = re.sub(r"[.\s']", "", text).replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def salary(text: str) -> dict | None:
    """Erste Gehaltsangabe einer Anzeige: {"amount", "period", "text", "overpay"} oder None.

    period: "Monat", "Jahr" oder "Stunde" (geschätzt aus dem Text, Standard Monat; über 15.000 € ohne
    Angabe gilt als Jahresgehalt). overpay: Die Anzeige erwähnt Überzahlung/Bereitschaft dazu.
    Es wird nur übernommen, was wörtlich dasteht – nichts geschätzt oder umgerechnet."""
    if not text:
        return None
    for match in _SALARY.finditer(text):
        start = max(0, match.start() - 120)
        around = text[start:match.end()]
        if not _SALARY_CONTEXT.search(around):
            continue
        value = _amount_value(match.group("a1") or match.group("a2"))
        if value < 10:
            continue
        tail = match.group("tail").casefold()
        window = (around + tail).casefold()
        if "stunde" in tail or "/h" in tail or "stundenlohn" in window:
            period = "Stunde"
        elif "jahr" in tail or "p.a" in tail or "jährlich" in window or value > 15000:
            period = "Jahr"
        else:
            period = "Monat"
        sentence_start = text.rfind(".", 0, match.start()) + 1
        snippet = re.sub(r"\s+", " ", text[sentence_start:match.end()]).strip()
        rest = text[match.end():match.end() + 160].casefold()
        overpay = bool(re.search(r"überzahlung|ueberzahlung|überbezahlung", window + rest))
        return {"amount": value, "period": period, "text": snippet[-220:], "overpay": overpay}
    return None


def salary_label(info: dict | None) -> str:
    """Kurzfassung fürs Anzeigen: „ab 2.696 € brutto/Monat (Überzahlung möglich)“."""
    if not info:
        return ""
    whole = f"{int(round(info['amount'])):,}".replace(",", ".")
    label = f"{whole} € brutto/{info['period']}"
    if info.get("overpay"):
        label = "ab " + label + " (Überzahlung möglich)"
    return label

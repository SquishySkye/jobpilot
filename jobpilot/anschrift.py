"""Vollständige Firmenanschrift (Straße + Hausnummer, PLZ, Ort) für das Anschriftfeld.

Eine Bewerbung geht nur mit vollständiger Anschrift raus. Quellen, in dieser Reihenfolge:
  1. Bundesagentur   Adresse des Arbeitsorts aus der Anzeige (strukturierte Felder)
  2. Anzeige         Anschrift im Anzeigentext, wenn sie bei der Firma steht oder zum Ort passt
  3. Impressum       Website der Firma suchen und die Anschrift aus dem Impressum lesen
  4. OpenStreetMap   Firmeneintrag in der Karte – nur als letzter Ausweg (kann veraltet sein),
                     wird deshalb nie automatisch versendet, sondern zur Prüfung vorgelegt
  5. Manuell         von Hand eingetragen (Stelle -> Bewerbung)

Es wird nichts geraten oder von einer KI formuliert: Jede Anschrift steht wörtlich in der
Quelle. Ein Impressum zählt nur, wenn die Seite den Firmennamen nennt – so landet nicht die
Adresse eines Stellenportals oder Branchenbuchs im Brief. Findet sich nichts Eindeutiges,
bleibt die Anschrift leer und die Bewerbung wartet auf einen Eintrag von Hand.
"""

from __future__ import annotations

import base64
from html.parser import HTMLParser
import json
import math
import re
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

# Wie ein normaler Browser auftreten: viele Firmenseiten und die Suche weisen Skripte sonst ab
BROWSER = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0",
           "Accept-Language": "de,en;q=0.5"}
# Websuche ohne Zugangsschlüssel – nur ein Zusatz: DuckDuckGo sperrt Skripte zeitweise, Bing
# liefert ihnen oft unpassende Treffer. Jeder Treffer wird deshalb streng geprüft (_belongs).
BING_URL = "https://www.bing.com/search?"
DUCK_URL = "https://html.duckduckgo.com/html/?"
OSM_URL = "https://nominatim.openstreetmap.org/search?"
OSM_HEADERS = {"User-Agent": "Jobpilot/0.4 (personal job search)"}   # Nominatim verlangt eine Kennung
# Quellen, die wörtlich von der Firma bzw. aus der Anzeige stammen (für den Automatikversand)
TRUSTED_SOURCES = ("Bundesagentur", "Anzeige", "Impressum", "Manuell")
MAX_PAGE_BYTES = 1_500_000
MAX_HOSTS = 6                      # höchstens so viele Websites je Firma ansehen
MAX_PAGES_PER_HOST = 3

# Seiten, die nie die Website der Firma sind (Portale, Verzeichnisse, soziale Netze)
FOREIGN_HOSTS = ("arbeitsagentur", "jobvector", "stepstone", "indeed", "xing", "linkedin", "kununu", "facebook",
                 "instagram", "wikipedia", "northdata", "firmenwissen", "dnb.com", "gelbeseiten", "11880",
                 "meinestadt", "glassdoor", "monster", "karriere.at", "youtube", "google", "europa.eu", "ams.at",
                 "implisense", "wlw.", "yelp", "kimeta", "jooble", "stellenanzeigen", "jobware", "arbeitnow",
                 "duckduckgo", "companyhouse", "unternehmensregister", "bundesanzeiger", "cylex", "golocal",
                 "dasoertliche", "herold.at", "firmenabc", "kompass.com", "twitter", "x.com", "tiktok")
FREEMAIL = ("gmail.", "googlemail.", "web.de", "gmx.", "t-online.", "outlook.", "hotmail.", "yahoo.", "icloud.",
            "freenet.", "posteo.", "mailbox.org", "aon.at", "chello.at", "a1.net", "live.")
# Wörter, die eine Firma nicht kennzeichnen (Rechtsformen, Länder, Füllwörter)
GENERIC = {"gmbh", "mbh", "ag", "kg", "co", "ug", "se", "ohg", "gbr", "ev", "kgaa", "und", "the", "inc", "ltd",
           "gesellschaft", "haftungsbeschränkt", "deutschland", "germany", "österreich", "austria", "group",
           "gruppe", "holding", "international", "europe", "für", "der", "die", "das", "von"}
COUNTRIES = {"deutschland": "Deutschland", "germany": "Deutschland", "österreich": "Österreich",
             "austria": "Österreich", "schweiz": "Schweiz"}

# "80997 München", auch "D-80997 München" oder "A-6020 Innsbruck"
PLZ_CITY = re.compile(r"^(?:(?:D|DE|A|AT)\s?[-–]\s?)?(?P<plz>\d{4,5})\s+"
                      r"(?P<city>[A-ZÄÖÜ][A-Za-zäöüÄÖÜß.\-/ ()]{1,40}?)\s*$")
# "Krauss-Maffei-Strasse 11", "Ridlerstraße 57 und 65", "Am Markt 3a", "Postfach 12 34"
HOUSE = r"\d{1,4}\s?[a-zA-Z]?(?:\s?(?:[-–/+]|und|u\.)\s?\d{1,4}\s?[a-zA-Z]?)?"
STREET = re.compile(r"^(?P<name>[A-ZÄÖÜ][^\d@:;]{2,45}?)[ .](?P<number>" + HOUSE + r")$")
POSTBOX = re.compile(r"^Postfach\s[\d ]{2,12}$")
NOT_A_STREET = re.compile(r"\b(?:Tel|Telefon|Fax|Fon|Mobil|HRB|HRA|FN|UID|USt|Steuer|Nr|Amtsgericht|Seite|Copyright|"
                          r"Stand|Version|Uhr)\b", re.IGNORECASE)


# --- Anschrift als Daten ------------------------------------------------------------------

def make(street: str, postcode: str, city: str, source: str, url: str = "", country: str = "") -> dict:
    return {"street": " ".join(street.split()), "postcode": postcode.strip(), "city": " ".join(city.split()),
            "country": country.strip(), "source": source, "url": url}


def complete(address: dict | None) -> bool:
    """Vollständig = Straße mit Hausnummer (oder Postfach), PLZ und Ort.
    Von Hand eingetragene Anschriften gelten, wie sie sind (z. B. "Industriepark Tor 3" oder
    klein geschrieben) – die strenge Form schützt nur vor Fehlgriffen der automatischen Suche."""
    if not address:
        return False
    street = address.get("street", "").strip()
    by_hand = address.get("source") == "Manuell" and bool(street)
    return bool((by_hand or STREET.match(street) or POSTBOX.match(street))
                and re.fullmatch(r"\d{4,5}", address.get("postcode", "").strip())
                and address.get("city", "").strip())


def problem(job: dict) -> str:
    """Leer, wenn die Anschrift vollständig ist – sonst der Hinweis für die Oberfläche."""
    if complete(job.get("address")):
        return ""
    return ("Die Anschrift der Firma ist nicht vollständig (Straße, Hausnummer, PLZ, Ort). "
            "Bitte unter „Bearbeiten“ eintragen oder dort im Internet suchen lassen.")


def require(job: dict):
    """Vor Versand/Export: ohne vollständige Anschrift geht keine Bewerbung raus."""
    text = problem(job)
    if text:
        raise ValueError(text)


def _home_country(profile: dict | None) -> str:
    """Land der Bewerberin/des Bewerbers: ausdrückliche Angabe im Profil, sonst aus der eigenen PLZ
    (4 Stellen = Österreich). Ohne beides "" – dann wird kein Land ins Anschriftfeld geschrieben."""
    from . import land
    profile = profile or {}
    code = str(profile.get("country", "") or "").upper()
    if code not in land.COUNTRY_NAMES:
        code = land.postcode_country(profile.get("city", ""))
    return land.COUNTRY_NAMES.get(code, "")


def lines(job: dict, profile: dict | None = None) -> list[str]:
    """Zeilen des Anschriftfelds: Firma, Straße, PLZ Ort – das Land nur bei Post ins Ausland.
    Ohne vollständige Anschrift (nur Vorschau/Entwurf): Firma und Ort aus der Anzeige."""
    address = job.get("address")
    if not complete(address):
        return [part for part in (job.get("company", ""), job.get("location", "")) if part]
    result = [job.get("company", ""), address["street"], f"{address['postcode']} {address['city']}"]
    country = address.get("country") or ("Österreich" if len(address["postcode"]) == 4 else "Deutschland")
    home = _home_country(profile)
    if home and country != home:
        # Bestimmungsland bei Post ins Ausland in Großbuchstaben (DIN 5008, Empfehlung der Post/UPU)
        result.append(country.upper())
    return result


def fit(rows: list[str], slots: int) -> list[str]:
    """Anschriftzeilen auf die Zeilenzahl einer Vorlage verteilen. Hat die Vorlage weniger
    Zeilen, rücken die letzten in eine Zeile zusammen – es fällt nie ein Teil weg."""
    if slots <= 0:
        return []
    if len(rows) <= slots:
        return rows + [""] * (slots - len(rows))
    return rows[:slots - 1] + [", ".join(rows[slots - 1:])]


# --- Anschriften in Texten finden ---------------------------------------------------------

def company_tokens(company: str) -> list[str]:
    words = re.findall(r"[0-9a-zäöüß]+", company.casefold())
    return [word for word in words if word not in GENERIC and len(word) >= 2]


def mentions(text: str, company: str) -> bool:
    """Nennt der Text die Firma? Das erste kennzeichnende Wort und die Mehrheit der übrigen."""
    wanted = company_tokens(company)
    if not wanted:
        return False
    found = set(re.findall(r"[0-9a-zäöüß]+", text.casefold()))
    hits = sum(word in found for word in wanted)
    return wanted[0] in found and hits >= max(1, math.ceil(0.6 * len(wanted)))


def _segments(text: str) -> list[str]:
    """Text in Zeilen und Zeilenteile zerlegen ("Musterstr. 1, 12345 Ort" -> zwei Teile)."""
    parts = re.split(r"[\n\r|•·]+|[,:]\s+|\s[–—]\s|\s{3,}", text)
    return [" ".join(part.split()).strip(" ,;") for part in parts if part.strip(" ,;\t")]


def _split_place(text: str) -> tuple[str, str]:
    """"80997 München Deutschland" -> ("80997 München", "Deutschland")."""
    words = text.split()
    if len(words) > 2 and words[-1].casefold() in COUNTRIES:
        return " ".join(words[:-1]), COUNTRIES[words[-1].casefold()]
    return text, ""


def find_all(text: str, company: str = "", austria: bool = False) -> list[dict]:
    """Alle vollständigen Anschriften im Text, jeweils mit "near": steht kurz davor die Firma?
    Vierstellige Postleitzahlen (Österreich) nur mit austria=True – sonst würden Jahreszahlen
    wie "2024 Alle Rechte" als Ort durchgehen."""
    parts = _segments(text)
    wanted = company_tokens(company)
    found = []
    for index, part in enumerate(parts):
        place, country = _split_place(part)
        match = PLZ_CITY.match(place)
        if not match or (len(match.group("plz")) == 4 and not austria):
            continue
        if not country and index + 1 < len(parts) and parts[index + 1].casefold() in COUNTRIES:
            country = COUNTRIES[parts[index + 1].casefold()]
        # Straße: direkt davor, höchstens ein Zusatz dazwischen ("3. Stock", "Gebäude B")
        for back in (1, 2):
            if index - back < 0:
                break
            street = parts[index - back]
            if NOT_A_STREET.search(street) or not (STREET.match(street) or POSTBOX.match(street)):
                continue
            before = " ".join(parts[max(0, index - back - 6):index - back])
            address = make(street, match.group("plz"), match.group("city"), "", country=country)
            address["near"] = bool(wanted) and mentions(before, company)
            if not any(a["street"] == address["street"] and a["postcode"] == address["postcode"] for a in found):
                found.append(address)
            break
    return found


def _place_hint(location: str) -> tuple[str, str]:
    """PLZ und Ort aus der Ortsangabe der Anzeige ("80997 München" -> ("80997", "münchen"))."""
    match = re.search(r"\b(\d{4,5})\b", location or "")
    city = re.sub(r"\b\d{4,5}\b", "", location or "").strip(" ,").casefold()
    return (match.group(1) if match else ""), city


def best(candidates: list[dict], location: str = "") -> dict | None:
    """Passendste Anschrift: gleiche PLZ/gleicher Ort wie die Stelle, dann Nähe zum Firmennamen."""
    if not candidates:
        return None
    postcode, city = _place_hint(location)

    def score(item):
        index, address = item
        return ((4 if postcode and address["postcode"] == postcode else 0)
                + (2 if city and address["city"].casefold() == city else 0)
                + (2 if address.get("near") else 0), -index)
    return max(enumerate(candidates), key=score)[1]


def is_austria(job: dict) -> bool:
    return job.get("source") == "EURES" or bool(re.match(r"\s*\d{4}\s", job.get("location", "") + " "))


def from_ba(entry: dict | None) -> dict | None:
    """Adresse einer BA-Stellenlokation ({"strasse", "hausnummer", "plz", "ort", "land"})."""
    entry = entry or {}
    street = " ".join(part for part in (entry.get("strasse", ""), entry.get("hausnummer", "")) if part)
    country = COUNTRIES.get((entry.get("land") or "").casefold(), "")
    address = make(street, entry.get("plz", "") or "", entry.get("ort", "") or "", "Bundesagentur", country=country)
    return address if complete(address) else None


def from_ad(job: dict) -> dict | None:
    """Anschrift aus dem Anzeigentext – nur wenn sie bei der Firma steht oder zum Ort der Stelle passt."""
    postcode, city = _place_hint(job.get("location", ""))
    fitting = [address for address in find_all(job.get("description", ""), job.get("company", ""), is_austria(job))
               if address["near"] or (postcode and address["postcode"] == postcode)
               or (city and address["city"].casefold() == city)]
    chosen = best(fitting, job.get("location", ""))
    return _clean(chosen, "Anzeige") if chosen else None


def _clean(address: dict, source: str, url: str = "") -> dict:
    return make(address["street"], address["postcode"], address["city"], source, url, address.get("country", ""))


# --- Internet: Website der Firma und ihr Impressum ---------------------------------------

class _Page(HTMLParser):
    """HTML -> Text mit Zeilenumbrüchen an Blockgrenzen, dazu alle Links (Adresse, Linktext)."""
    BLOCK = {"p", "div", "br", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6", "address", "section",
             "article", "footer", "header", "ul", "ol", "table", "dd", "dt", "span"}
    SKIP = {"script", "style", "noscript", "svg", "template"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text, self.links, self.skip, self.href = [], [], 0, None

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "a":
            self.href = [dict(attrs).get("href") or "", ""]
        if tag in self.BLOCK and tag != "span":
            self.text.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag == "a" and self.href:
            self.links.append(tuple(self.href))
            self.href = None
        if tag in self.BLOCK:
            self.text.append("\n" if tag != "span" else " ")

    def handle_data(self, data):
        if not self.skip:
            self.text.append(data)
            if self.href:
                self.href[1] += data


def parse_page(html: str) -> tuple[str, list[tuple[str, str]]]:
    parser = _Page()
    try:
        parser.feed(html)
    except Exception:
        pass                                   # kaputtes HTML: nehmen, was bis dahin gelesen wurde
    return "".join(parser.text).replace("\xa0", " "), parser.links


def fetch_page(url: str, timeout: int = 12, headers: dict | None = None) -> str:
    """Seite als Text laden (nur http/https, begrenzte Größe)."""
    if urlsplit(url).scheme not in ("http", "https"):
        raise ValueError("Nur http/https")
    with urlopen(Request(url, headers=headers or BROWSER), timeout=timeout) as response:
        raw = response.read(MAX_PAGE_BYTES)
        charset = response.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, errors="replace")


def _search_target(href: str) -> str:
    """Zieladresse aus dem Weiterleitungslink eines Suchtreffers (Bing: u=a1<Base64>,
    DuckDuckGo: uddg=<Adresse>); leer, wenn der Link kein Treffer ist."""
    query = parse_qs(urlsplit(href).query)
    packed = query.get("u", [""])[0]
    if "bing.com/ck/" in href and packed.startswith("a1"):
        try:
            data = packed[2:]
            return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
        except ValueError:
            return ""
    return unquote(query.get("uddg", [""])[0])


def search_web(query: str, fetch=fetch_page) -> list[str]:
    """Trefferadressen einer Websuche. Liefert die erste Suchmaschine nichts (gestört oder
    gesperrt), wird die nächste gefragt."""
    for engine, extra in ((DUCK_URL, {"kl": "de-de"}), (BING_URL, {"setlang": "de", "cc": "de"})):
        try:
            _, links = parse_page(fetch(engine + urlencode({"q": query, **extra})))
        except Exception:
            continue
        result = []
        for href, _ in links:
            target = _search_target(href)
            if target.startswith("http") and target not in result:
                result.append(target)
        if result:
            return result
    return []


def osm_lookup(company: str, city: str, fetch=fetch_page) -> tuple[dict | None, str]:
    """Firmeneintrag in OpenStreetMap: (Anschrift oder None, Website oder ""). Nur Einträge,
    deren Name die Firma nennt."""
    params = {"q": f"{company} {city}".strip(), "format": "jsonv2", "addressdetails": 1, "extratags": 1, "limit": 5}
    try:
        entries = json.loads(fetch(OSM_URL + urlencode(params), headers=OSM_HEADERS))
    except Exception:
        return None, ""
    address, website = None, ""
    for entry in entries if isinstance(entries, list) else []:
        if not mentions(entry.get("name") or "", company):
            continue
        tags, parts = entry.get("extratags") or {}, entry.get("address") or {}
        website = website or tags.get("website") or tags.get("contact:website") or ""
        place = parts.get("city") or parts.get("town") or parts.get("village") or parts.get("municipality") or ""
        found = make(f"{parts.get('road', '')} {parts.get('house_number', '')}", parts.get("postcode", ""), place,
                     "OpenStreetMap", country=COUNTRIES.get((parts.get("country") or "").casefold(), ""))
        if address is None and complete(found):
            address = found
    return address, website


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.").casefold()


def _foreign(url: str) -> bool:
    host = _host(url)
    return not host or any(name in host for name in FOREIGN_HOSTS)


IMPRINT = re.compile(r"impress|imprint|legal[-_ ]?notice|rechtliche|anbieterkennzeichnung|offenlegung", re.IGNORECASE)


def imprint_urls(url: str, fetch=fetch_page) -> list[str]:
    """Mögliche Impressumsseiten einer Website: der Treffer selbst, Links mit "Impressum"
    auf der Startseite, zuletzt die übliche Adresse /impressum."""
    found = [url] if IMPRINT.search(urlsplit(url).path) else []
    root = "{0.scheme}://{0.netloc}/".format(urlsplit(url))
    try:
        _, links = parse_page(fetch(root))
    except Exception:
        links = []
    for href, text in links:
        if IMPRINT.search(href) or IMPRINT.search(text):
            target = urljoin(root, href)
            if target.startswith("http") and target not in found:
                found.append(target)
    for usual in (urljoin(root, "impressum"), urljoin(root, "imprint")):
        if usual not in found:
            found.append(usual)
    return found[:MAX_PAGES_PER_HOST]


def guessed_sites(company: str, austria: bool) -> list[str]:
    """Naheliegende Internetadressen aus dem Firmennamen ("Fielmann AG" -> fielmann.de).
    Nur Kandidaten: ob die Seite wirklich der Firma gehört, entscheidet das Impressum."""
    words = [word.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
             for word in company_tokens(company)]
    names = []
    for name in ("".join(words), "-".join(words), words[0] if words and len(words[0]) >= 4 else ""):
        if name and name not in names:
            names.append(name)
    endings = (".at", ".com", ".de") if austria else (".de", ".com")
    return [f"https://www.{name}{ending}/" for name in names for ending in endings][:6]


def _belongs(address: dict, company: str, location: str, page: str, own_site: bool) -> bool:
    """Gehört die Anschrift aus einem Impressum wirklich zu dieser Firma? Ein Firmenname im
    Seitentext reicht nicht (Namen wie "Holzweg" sind auch Straßen oder andere Betriebe):
      • Anschrift liegt am Ort der Stelle (gleiche PLZ oder gleicher Ort), oder
      • der Firmenname steht direkt über der Anschrift UND die Seite ist erkennbar die der
        Firma (aus der Anzeige/Karte bekannt oder Firmenname in der Internetadresse)."""
    postcode, city = _place_hint(location)
    if (postcode and address["postcode"] == postcode) or (city and address["city"].casefold() == city):
        return True
    host = _host(page).replace("-", "")
    in_host = any(len(word) >= 4 and word in host for word in company_tokens(company))
    return bool(address.get("near")) and (own_site or in_host)


def lookup(job: dict, fetch=fetch_page, search=search_web, osm=osm_lookup) -> dict | None:
    """Anschrift aus dem Impressum der Firmen-Website. Kandidaten für die Website: Domain der
    E-Mail-Adressen aus der Anzeige, Link der Anzeige, Website laut OpenStreetMap, dann
    Treffer der Websuche. Lässt sich kein Impressum lesen (z. B. Seite nur mit JavaScript),
    bleibt als letzter Ausweg der Karteneintrag (Quelle "OpenStreetMap").
    Rückgabe: Anschrift mit Quelle und Seitenadresse – oder None."""
    company, location = job.get("company", ""), job.get("location", "")
    if not company_tokens(company):
        return None
    seeds = ["https://" + mail.rsplit("@", 1)[-1] + "/" for mail in job.get("email_candidates", [])
             if "@" in mail and not any(name in mail.rsplit("@", 1)[-1].casefold() for name in FREEMAIL)]
    if job.get("url"):
        seeds.append(job["url"])
    city = _place_hint(location)[1]
    map_address, map_website = osm(company, city, fetch) if osm else (None, "")
    if map_website:
        seeds.append(map_website if "://" in map_website else "https://" + map_website)
    trusted = set(seeds)                       # Seiten aus der Anzeige bzw. dem Karteneintrag der Firma
    try:
        seeds += search(f"{company} {city} Impressum".replace("  ", " "))[:8]
    except Exception:
        pass                                   # Suche gestört: es bleiben die Seiten aus der Anzeige
    guessed = guessed_sites(company, is_austria(job))
    hosts, searched = [], 0
    for seed in seeds + guessed:
        host = _host(seed)
        if _foreign(seed) or host in hosts:
            continue
        # geratene Adressen zählen nicht zur Obergrenze: meist gibt es sie gar nicht (schnell)
        if seed not in guessed:
            if searched >= MAX_HOSTS:
                continue
            searched += 1
        hosts.append(host)
        for page in imprint_urls(seed, fetch):
            try:
                text, _ = parse_page(fetch(page))
            except Exception:
                continue
            if not mentions(text, company):
                continue                       # fremde Seite oder anderes Unternehmen
            chosen = best(find_all(text, company, is_austria(job) or "sterreich" in text), location)
            if chosen and _belongs(chosen, company, location, page, own_site=seed in trusted):
                return _clean(chosen, "Impressum", page)
    return map_address

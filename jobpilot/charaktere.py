"""Charaktere fürs Maskottchen: das gezeichnete Wölfchen oder ein VTuber-Modell (VRM).

VRM-Modelle werden gefunden in
  ~/Coding/Dateien/jobpilot/Charaktere/   (eigener Ordner, "VRM hinzufügen" kopiert hierher)
  ~/VTuber/                               (vorhandene Modelle, z. B. Lobo-Chan = Wolfi.vrm)
Einstellung settings["character"]: "woelfchen" oder "vrm:<Dateipfad>".
Freie Modelle zum Aussuchen: VRoid Hub (nur "Download erlaubt"), BOOTH (Preis 0) – Nutzungs-
bedingungen des jeweiligen Modells beachten (z. B. ob Weitergabe/Veränderung erlaubt ist).
"""

from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
import re
import shutil
import struct

FOLDER = Path.home() / "Coding/Dateien/jobpilot/Charaktere"
EXTRA = [Path.home() / "VTuber"]
WOELFCHEN = "woelfchen"
NAMES = {"wolfi": "Lobo-Chan"}         # bekannte Dateinamen -> Anzeigename
SITES = [("VRoid Hub (kostenlos, Download erlaubt)", "https://hub.vroid.com/en/models?is_downloadable=1"),
         ("BOOTH (kostenlose VRM-Modelle)", "https://booth.pm/en/search/VRM?max_price=0")]


@lru_cache(maxsize=64)
def _meta(path: str, _mtime: float) -> dict:
    """Name, Ersteller und Lizenz aus dem VRM (JSON-Teil der glTF-Datei; VRM 0.x und 1.0)."""
    try:
        with open(path, "rb") as handle:
            magic, _version, _length = struct.unpack("<4sII", handle.read(12))
            size, kind = struct.unpack("<I4s", handle.read(8))
            if magic != b"glTF" or kind != b"JSON":
                return {}
            data = json.loads(handle.read(size))
    except (OSError, ValueError, struct.error):
        return {}
    ext = data.get("extensions", {})
    if "VRMC_vrm" in ext:                                 # VRM 1.0
        meta = ext["VRMC_vrm"].get("meta", {})
        authors = meta.get("authors") or []
        return {"title": meta.get("name", ""), "author": ", ".join(authors),
                "license": meta.get("licenseUrl", ""), "credit": meta.get("creditNotation", "") == "required"}
    meta = ext.get("VRM", {}).get("meta", {})              # VRM 0.x
    license_url = meta.get("otherLicenseUrl") or meta.get("otherPermissionUrl") or ""
    return {"title": meta.get("title", ""), "author": meta.get("author", ""), "license": license_url,
            "credit": "credit=necessary" in license_url}


def meta(path) -> dict:
    path = Path(path)
    try:
        return _meta(str(path), path.stat().st_mtime)
    except OSError:
        return {}


def available() -> list[dict]:
    """[{id, name, kind ("2d"|"vrm"), path}] – Wölfchen zuerst, dann alle VRM-Dateien."""
    result = [{"id": WOELFCHEN, "name": "Wölfchen (gezeichnet)", "kind": "2d", "path": ""}]
    seen = set()
    for folder in [FOLDER, *EXTRA]:
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.vrm"), key=lambda p: p.name.casefold()):
            if path.resolve() in seen:
                continue
            seen.add(path.resolve())
            info = meta(path)
            # Anzeigename: bekannter Name > Titel im Modell (wenn die Datei nur eine Nummer heißt) > Dateiname
            stem_name = path.stem.replace("_", " ")
            name = NAMES.get(path.stem.casefold()) or (info.get("title") if path.stem.isdigit() else "") \
                or stem_name
            result.append({"id": f"vrm:{path}", "name": name, "kind": "vrm", "path": str(path),
                           "author": info.get("author", ""), "credit": info.get("credit", False),
                           "license": info.get("license", "")})
    return result


def current(settings: dict) -> dict:
    """Gewählter Charakter; fehlt die Datei inzwischen, gilt Wölfchen."""
    wanted = settings.get("character", WOELFCHEN)
    return next((c for c in available() if c["id"] == wanted), available()[0])


def add(source: Path) -> dict:
    """VRM-Datei in den Charakter-Ordner kopieren und als Eintrag zurückgeben."""
    source = Path(source)
    if source.suffix.lower() != ".vrm":
        raise ValueError("Bitte eine VRM-Datei (.vrm) wählen – das Format der VTuber-Modelle von VRoid & Co.")
    with source.open("rb") as handle:
        if handle.read(4) != b"glTF":
            raise ValueError("Die Datei ist kein gültiges VRM-Modell (glTF-Binärdatei erwartet).")
    FOLDER.mkdir(parents=True, exist_ok=True)
    # Downloads von VRoid Hub heißen nur nach ihrer Nummer – dann den Titel aus dem Modell nehmen
    title = re.sub(r"[^\w -]+", "", meta(source).get("title", "")).strip()
    name = f"{title}.vrm" if source.stem.isdigit() and title else source.name
    target = FOLDER / name
    if target.exists() and target.resolve() != source.resolve() and target.stat().st_size != source.stat().st_size:
        target = FOLDER / f"{Path(name).stem} ({source.stem}).vrm"   # gleicher Titel, anderes Modell
    if target.resolve() != source.resolve():
        shutil.copy2(source, target)
    return next(c for c in available() if c["path"] == str(target))

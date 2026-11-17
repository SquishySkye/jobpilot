"""Bewerbungsunterlagen: Ablage, Umwandlung und die angepasste Bewerbungsmappe.

Unterlagen (Einstellung settings["documents"]):
  cover         Deckblatt (PDF oder Bild). Standard: pro Stelle neu erzeugen und dabei das Foto
                daraus übernehmen; alternativ unverändert beilegen (cover_mode = "original").
  cv            Lebenslauf (PDF oder Bild) – kommt unverändert in die Mappe; sein Text dient
                als Profil für Bewertung und Anschreiben.
  letter        Anschreiben (PDF, DOCX, TXT) – Grundlage/Vorlage für das Anschreiben.
  certificates  Zeugnisse (PDF oder Bilder) – unverändert, in dieser Reihenfolge.
  photo         Bewerbungsfoto (optional; sonst aus dem Deckblatt gezogen).
  application   Komplette Bewerbung als EINE PDF/DOCX (Designvorlage, siehe vorlage.py).
                Ist sie hinterlegt, ersetzt sie die Einzelteile oben: Design und Format
                bleiben, nur Firma, Stelle, Datum, Anschrift und Brieftext wechseln.
                application_pdf = Original als PDF (bei Word von LibreOffice umgewandelt),
                application_fields = Korrekturen der Erkennung (company, title, roles).

Die Mappe: Deckblatt + angepasstes Anschreiben + Lebenslauf + Zeugnisse als eine PDF
(oder als einzelne Dateien, settings["documents"]["package"] = "separate").
Einzeldateien (split_bundles): "Anschreiben mit Deckblatt", "Lebenslauf", "Zeugnisse" – für
Portale, die die Unterlagen getrennt hochladen lassen. Der Export legt sie immer zusätzlich ab.
Werkzeuge: PyMuPDF für alles rund um fertige PDFs (Seiten zählen, zusammenfügen, Vorschau, Foto
herausziehen) – früher poppler-Programme (pdfinfo, pdfunite, pdftoppm, pdfimages). PyMuPDF spart je
Aufruf einen Prozessstart und läuft auch unter Windows. Anschreiben/Deckblatt setzt letter.py
(Cairo/Pango, sonst pdfsatz.py).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re
import shutil

PDF_SUFFIXES = {".pdf"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}
TEXT_SUFFIXES = {".pdf", ".docx", ".txt", ".md"}
KINDS = {"cover": "Deckblatt", "cv": "Lebenslauf", "letter": "Anschreiben",
         "certificates": "Zeugnisse", "photo": "Bewerbungsfoto", "application": "Komplette Bewerbung"}
ALLOWED = {"cover": PDF_SUFFIXES | IMAGE_SUFFIXES, "cv": PDF_SUFFIXES | IMAGE_SUFFIXES,
           "letter": TEXT_SUFFIXES, "certificates": PDF_SUFFIXES | IMAGE_SUFFIXES, "photo": IMAGE_SUFFIXES,
           "application": {".pdf", ".docx"}}
MAX_FILE = 15 * 1024 * 1024


def default_documents() -> dict:
    return {"cover": "", "cover_mode": "generate", "cv": "", "letter": "", "certificates": [],
            "photo": "", "package": "single",
            "application": "", "application_pdf": "", "application_fields": {}}


def store_document(folder: Path, kind: str, source: Path) -> Path:
    """Unterlage in den privaten Ordner kopieren (Original bleibt, wo es ist)."""
    if kind not in KINDS:
        raise ValueError("Unbekannte Unterlage.")
    suffix = source.suffix.lower()
    if suffix not in ALLOWED[kind]:
        names = ", ".join(sorted(s.lstrip(".").upper() for s in ALLOWED[kind]))
        raise ValueError(f"{KINDS[kind]}: bitte eine dieser Dateiarten verwenden: {names}.")
    if source.stat().st_size > MAX_FILE:
        raise ValueError(f"{KINDS[kind]} ist größer als 15 MB.")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    safe = re.sub(r"[^\w.-]+", "_", source.stem)[:60]
    target = folder / f"{kind}_{datetime.now():%Y%m%d-%H%M%S}_{safe}{suffix}"
    shutil.copy2(source, target)
    target.chmod(0o600)
    return target


def page_count(pdf: Path) -> int:
    import pymupdf
    with pymupdf.open(pdf) as document:
        return document.page_count


def extract_photo(pdf: Path, folder: Path) -> Path | None:
    """Größtes Bild der ersten Seite (meist das Bewerbungsfoto) als PNG herausziehen."""
    import pymupdf
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    for old in folder.glob("deckblatt_bild-*"):
        old.unlink()
    best, best_area = None, 0
    with pymupdf.open(pdf) as document:
        if not document.page_count:
            return None
        for image in document[0].get_images(full=True):
            xref, width, height = image[0], image[2], image[3]
            # Fotos sind eher hochformatig und nicht winzig (Logos/Linien ausschließen)
            if min(width, height) >= 150 and height >= width * 0.8 and width * height > best_area:
                best, best_area = xref, width * height
        if best is None:
            return None
        pixmap = pymupdf.Pixmap(document, best)
        if pixmap.n - pixmap.alpha >= 4:             # CMYK -> RGB, PNG kann kein CMYK
            pixmap = pymupdf.Pixmap(pymupdf.csRGB, pixmap)
        target = folder / "deckblatt_bild-000.png"
        pixmap.save(target)
    return target


def image_to_pdf(image: Path, target: Path) -> Path:
    """Bild (z. B. fotografiertes Zeugnis) als A4-Seite einpassen."""
    from .pdfsatz import image_to_pdf as place
    return place(image, target)


def merge_pdfs(paths: list[Path], target: Path) -> Path:
    """PDFs in dieser Reihenfolge zu einer Datei zusammenfügen (früher pdfunite)."""
    import pymupdf
    result = pymupdf.open()
    for path in paths:
        with pymupdf.open(path) as part:
            result.insert_pdf(part)
    result.save(target, garbage=3, deflate=True)
    result.close()
    return target


def as_pdf(path: Path, workdir: Path) -> Path:
    if not path.is_file():
        raise ValueError(f"Unterlage fehlt: {path.name}")
    if path.suffix.lower() in PDF_SUFFIXES:
        return path
    if path.suffix.lower() in IMAGE_SUFFIXES:
        return image_to_pdf(path, workdir / (path.stem + ".pdf"))
    raise ValueError(f"{path.name} kann nicht in die Mappe eingefügt werden (bitte als PDF hochladen).")


def file_slug(text: str) -> str:
    return re.sub(r"[^\w-]+", "_", text).strip("_")[:50] or "Bewerbung"


def build_package(data: dict, job: dict, workdir: Path) -> dict:
    """Angepasste Bewerbungsmappe für diese Stelle erzeugen.
    Rückgabe: {"package": PDF der ganzen Mappe, "parts": [(Titel, PDF), ...]}
    Mit Designvorlage zusätzlich: "original" (PDF vorher), "changes", "warnings", "docx"."""
    from .letter import render_cover, render_letter
    if not job.get("draft", "").strip():
        raise ValueError("Bitte zuerst ein Anschreiben erstellen.")
    from . import firma
    firma.require(job)                           # Vorschau/Export/Versand nie an „siehe Beschreibung“
    docs = {**default_documents(), **data["settings"].get("documents", {})}
    profile = data["profile"]
    workdir.mkdir(parents=True, exist_ok=True, mode=0o700)
    slug = file_slug(job["company"])
    name = file_slug(profile.get("name", "")) + "_" if profile.get("name") else ""

    if docs["application"]:
        # Komplette Bewerbung als Vorlage: Design bleibt, nur stellenbezogene Inhalte wechseln
        from . import vorlage
        result = vorlage.build(Path(docs["application"]), Path(docs["application_pdf"]),
                               docs["application_fields"], profile, job, job["draft"], workdir,
                               f"Bewerbung_{name}{slug}")
        parts = vorlage.split_parts(result["pdf"], result["roles"], workdir / "teile", slug) \
            if docs["package"] == "separate" else [("Bewerbung", result["pdf"])]
        return {"package": result["pdf"], "parts": parts, "original": Path(docs["application_pdf"]),
                "roles": result["roles"],
                "changes": result["changes"], "warnings": result["warnings"], "docx": result["docx"]}

    # Reihenfolge der Mappe: Deckblatt, Anschreiben, Lebenslauf, Zeugnisse
    later = []
    if docs["cv"]:
        later.append(("Lebenslauf", as_pdf(Path(docs["cv"]), workdir)))
    for index, certificate in enumerate(docs["certificates"], 1):
        # gespeichert als "certificates_<zeit>_<originalname>": Originalnamen anzeigen
        name = Path(certificate).stem.split("_", 2)[-1].replace("_", " ") or f"Zeugnis {index}"
        later.append((name, as_pdf(Path(certificate), workdir)))

    parts = []
    cover_original = docs["cover"] and docs["cover_mode"] == "original"
    if cover_original:
        parts.append(("Deckblatt", as_pdf(Path(docs["cover"]), workdir)))
    elif docs["cover"] or docs["photo"]:
        # Deckblatt auf diese Stelle zuschneiden; Foto: eigenes oder aus dem alten Deckblatt
        photo = Path(docs["photo"]) if docs["photo"] else None
        if photo is None and docs["cover"] and Path(docs["cover"]).suffix.lower() == ".pdf":
            photo = extract_photo(Path(docs["cover"]), workdir / "foto")
        elif photo is None and docs["cover"]:
            photo = Path(docs["cover"])          # Deckblatt war ein Bild: als Foto verwenden
        enclosures = ["Anschreiben"] + [title for title, _ in later]
        parts.append(("Deckblatt", render_cover(workdir / f"Deckblatt_{slug}.pdf", profile, job, photo, enclosures)))
    parts.append(("Anschreiben", render_letter(workdir / f"Anschreiben_{slug}.pdf", profile, job, job["draft"])))
    parts += later

    package = workdir / f"Bewerbung_{name}{slug}.pdf"
    if len(parts) == 1:
        shutil.copy2(parts[0][1], package)
    else:
        merge_pdfs([path for _, path in parts], package)
    return {"package": package, "parts": parts}


# Einzeldateien: Rolle der Seite -> (Datei, Titel); Deckblatt und Anschreiben kommen zusammen
BUNDLES = {"cover": "Anschreiben mit Deckblatt", "letter": "Anschreiben mit Deckblatt",
           "cv": "Lebenslauf", "attachment": "Zeugnisse"}
PART_ROLES = {"Deckblatt": "cover", "Anschreiben": "letter", "Lebenslauf": "cv"}   # sonst: Zeugnis


def page_roles(result: dict) -> list[str]:
    """Rolle jeder Seite der Mappe (cover/letter/cv/attachment). Mit Designvorlage kommt sie aus
    der Seitenerkennung, sonst aus den Einzelteilen (Deckblatt, Anschreiben, Lebenslauf, Zeugnisse)."""
    if result.get("roles"):
        return list(result["roles"])
    roles = []
    for title, path in result["parts"]:
        roles += [PART_ROLES.get(title, "attachment")] * page_count(path)
    return roles


# Dateinamen der Einzeldateien (Titel -> Namensanfang)
BUNDLE_FILES = {"Anschreiben mit Deckblatt": "Anschreiben", "Lebenslauf": "Lebenslauf", "Zeugnisse": "Zeugnisse"}


def split_bundles(result: dict, workdir: Path, stem: str, person: str = "") -> list[tuple[str, Path]]:
    """Mappe in "Anschreiben mit Deckblatt", "Lebenslauf" und "Zeugnisse" aufteilen (je eine PDF,
    Seiten in Originalreihenfolge). Teile ohne Seiten entfallen.
    stem: firmenbezogen, z. B. "Max_Muster_Firma" -> Anschreiben_Max_Muster_Firma.pdf.
    person: für Lebenslauf und Zeugnisse, die für jede Firma gleich sind -> Lebenslauf_Max_Muster.pdf."""
    import pymupdf
    roles = page_roles(result)
    pages: dict[str, list[int]] = {}
    for index, role in enumerate(roles):
        pages.setdefault(BUNDLES.get(role, "Zeugnisse"), []).append(index)
    workdir.mkdir(parents=True, exist_ok=True, mode=0o700)
    bundles = []
    with pymupdf.open(result["package"]) as document:
        if document.page_count != len(roles):
            raise ValueError("Die Seiten der Mappe ließen sich nicht eindeutig zuordnen.")
        for title in dict.fromkeys(BUNDLES.values()):          # feste Reihenfolge, ohne Doppelte
            if title not in pages:
                continue
            part = pymupdf.open()
            for index in pages[title]:
                part.insert_pdf(document, from_page=index, to_page=index)
            own = stem if title == "Anschreiben mit Deckblatt" or not person else person
            path = workdir / f"{BUNDLE_FILES[title]}_{own}.pdf"
            part.save(path, garbage=3, deflate=True)
            part.close()
            path.chmod(0o600)
            bundles.append((title, path))
    return bundles


def render_preview(pdf: Path, folder: Path, width: int = 700) -> list[Path]:
    """Seiten der Mappe als PNG-Bilder für die Vorschau (alte Vorschaubilder werden ersetzt)."""
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    for old in folder.glob("seite-*.png"):
        old.unlink()
    import pymupdf
    pages = []
    with pymupdf.open(pdf) as document:
        for index, page in enumerate(document, 1):
            # Breite wie früher "pdftoppm -scale-to": längere Seite = width Pixel
            zoom = width / max(page.rect.width, page.rect.height)
            path = folder / f"seite-{index}.png"
            page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).save(path)
            pages.append(path)
    return pages

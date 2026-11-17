"""Anschreiben als PDF im Geschäftsbriefformat (angelehnt an DIN 5008, Form B).

Aufbau auf A4 (Maße in mm vom oberen/linken Blattrand):
  Briefkopf      Name groß, darunter Anschrift und Kontakt (ab 15 mm)
  Rücksendezeile kleine Absenderzeile über dem Anschriftfeld (50 mm)
  Anschriftfeld  Firma und Ort (ab 55 mm, passt in Fensterumschläge DL/C6/5)
  Datum          rechtsbündig "Ort, TT.MM.JJJJ" (ab 98 mm)
  Betreff        fett, ohne das Wort "Betreff" (ab 105 mm)
  Text           Anschreiben mit automatischem Seitenumbruch
Gezeichnet wird mit Cairo + Pango (Systemschriften, korrekte Umlaute und Silbentrennung).
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
import re

from . import anschrift, land

# Cairo/Pango (GTK) setzt am schönsten, gibt es aber nur unter Linux. Fehlt es (Windows-Fassung),
# übernehmen die gleichnamigen Funktionen aus pdfsatz.py (PyMuPDF) – siehe Ende der Datei.
try:
    import cairo
    import gi

    gi.require_version("Pango", "1.0")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Pango, PangoCairo  # noqa: E402
    PANGO = True
except (ImportError, ValueError):
    PANGO = False

MM = 72 / 25.4                     # Punkte je Millimeter (PDF rechnet in Punkt)
PAGE_W, PAGE_H = 210 * MM, 297 * MM
LEFT, RIGHT = 25 * MM, 20 * MM     # Ränder nach DIN 5008
TEXT_W = PAGE_W - LEFT - RIGHT
BOTTOM = 25 * MM
FONT = "Noto Sans"


def _layout(context, text, size, bold=False, width=None, align=None):
    layout = PangoCairo.create_layout(context)
    align = Pango.Alignment.LEFT if align is None else align
    description = Pango.FontDescription.from_string(f"{FONT} {'Bold ' if bold else ''}{size}")
    layout.set_font_description(description)
    if width:
        layout.set_width(int(width * Pango.SCALE))
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
    layout.set_alignment(align)
    layout.set_text(text, -1)
    return layout


def _draw(context, layout, x, y):
    context.move_to(x, y)
    PangoCairo.show_layout(context, layout)
    return y + layout.get_pixel_extents()[1].height   # logische Höhe in Punkt


def city_only(city: str) -> str:
    """"80333 München" -> "München" (für die Datumszeile)."""
    return re.sub(r"^\d{4,5}\s+", "", city.strip())


def render_letter(path: Path, profile: dict, job: dict, body: str, today: date | None = None) -> Path:
    """Anschreiben als PDF schreiben. body ist der fertige Text (Anrede bis Grußformel)."""
    today = today or date.today()
    surface = cairo.PDFSurface(str(path), PAGE_W, PAGE_H)
    surface.set_metadata(cairo.PDFMetadata.TITLE, "Bewerbung als " + job["title"])
    surface.set_metadata(cairo.PDFMetadata.AUTHOR, profile.get("name", ""))
    context = cairo.Context(surface)
    context.set_source_rgb(0.1, 0.1, 0.1)

    # Briefkopf: Name und Kontaktzeilen
    y = 15 * MM
    y = _draw(context, _layout(context, profile.get("name", ""), 16, bold=True), LEFT, y)
    contact = [part for part in (profile.get("street", ""), profile.get("city", "")) if part.strip()]
    reach = [part for part in (profile.get("phone", ""), profile.get("email", "")) if part.strip()]
    lines = "  ·  ".join(contact)
    if reach:
        lines += ("\n" if lines else "") + "  ·  ".join(reach)
    if lines:
        _draw(context, _layout(context, lines, 9), LEFT, y + 1 * MM)
    context.set_line_width(0.4)
    context.move_to(LEFT, 40 * MM)
    context.line_to(PAGE_W - RIGHT, 40 * MM)
    context.stroke()

    # Rücksendezeile und Anschriftfeld
    sender = " · ".join(part for part in (profile.get("name", ""), *contact) if part.strip())
    _draw(context, _layout(context, sender, 7, width=85 * MM), LEFT, 50 * MM)
    # Firma, Straße, PLZ Ort (ohne vollständige Anschrift – nur in Entwürfen – Firma und Ort)
    recipient = "\n".join(anschrift.lines(job, profile))
    _draw(context, _layout(context, recipient, 11, width=85 * MM), LEFT, 57 * MM)

    # Datum rechtsbündig, Betreff fett
    place = city_only(profile.get("city", ""))
    # Datum nach dem Standard des Ziellands (land.STANDARDS): Deutschland 17.11.2026, Österreich 17. November 2026
    dated = (place + ", " if place else "") + land.letter_date(today, land.job_country(job))
    _draw(context, _layout(context, dated, 11, width=TEXT_W, align=Pango.Alignment.RIGHT), LEFT, 98 * MM)
    y = _draw(context, _layout(context, "Bewerbung als " + job["title"], 11, bold=True, width=TEXT_W),
              LEFT, 107 * MM)

    # Text zeilenweise setzen, damit lange Anschreiben sauber auf Folgeseiten umbrechen
    body_layout = _layout(context, body.strip(), 11, width=TEXT_W)
    body_layout.set_spacing(int(2 * Pango.SCALE))
    y += 8 * MM
    line_iter = body_layout.get_iter()
    while True:
        line = line_iter.get_line_readonly()
        _, logical = line_iter.get_line_extents()
        height = logical.height / Pango.SCALE + 2
        if y + height > PAGE_H - BOTTOM:
            context.show_page()
            y = 25 * MM
        baseline = y + (line_iter.get_baseline() - logical.y) / Pango.SCALE
        context.move_to(LEFT + logical.x / Pango.SCALE, baseline)
        PangoCairo.show_layout_line(context, line)
        y += height
        if not line_iter.next_line():
            break
    surface.finish()
    return path


# --- Deckblatt ------------------------------------------------------------------------------

ACCENT = (0.11, 0.44, 0.85)        # Akzentfarbe (Blau, passend zum Programmsymbol)


def _image_surface(path: Path):
    """Beliebiges Bild (JPG, PNG …) als Cairo-Fläche laden (über GdkPixbuf -> PNG im Speicher)."""
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
    import io
    pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(path))
    ok, data = pixbuf.save_to_bufferv("png", [], [])
    return cairo.ImageSurface.create_from_png(io.BytesIO(data))


def render_cover(path: Path, profile: dict, job: dict, photo: Path | None, enclosures: list[str]) -> Path:
    """Deckblatt für genau diese Stelle: Titel, Stelle, Firma, Foto, Kontakt, Anlagen."""
    surface = cairo.PDFSurface(str(path), PAGE_W, PAGE_H)
    surface.set_metadata(cairo.PDFMetadata.TITLE, "Deckblatt – Bewerbung als " + job["title"])
    context = cairo.Context(surface)

    # Akzentbalken oben
    context.set_source_rgb(*ACCENT)
    context.rectangle(0, 0, PAGE_W, 12 * MM)
    context.fill()

    context.set_source_rgb(0.1, 0.1, 0.1)
    y = 45 * MM
    y = _draw(context, _layout(context, "Bewerbung", 34, bold=True, width=TEXT_W), LEFT, y)
    context.set_source_rgb(*ACCENT)
    y = _draw(context, _layout(context, "als " + job["title"], 16, bold=True, width=TEXT_W), LEFT, y + 4 * MM)
    context.set_source_rgb(0.3, 0.3, 0.3)
    company = "bei " + job["company"] + (f", {job['location']}" if job.get("location") else "")
    y = _draw(context, _layout(context, company, 13, width=TEXT_W), LEFT, y + 2 * MM)

    # Foto (Hochformat 50 × 65 mm, zugeschnitten auf die Mitte, abgerundete Ecken)
    photo_top = y + 18 * MM
    if photo and Path(photo).is_file():
        image = _image_surface(Path(photo))
        box_w, box_h = 50 * MM, 65 * MM
        scale = max(box_w / image.get_width(), box_h / image.get_height())
        x0 = (PAGE_W - box_w) / 2
        context.save()
        radius = 4 * MM
        context.new_sub_path()
        context.arc(x0 + box_w - radius, photo_top + radius, radius, -1.5708, 0)
        context.arc(x0 + box_w - radius, photo_top + box_h - radius, radius, 0, 1.5708)
        context.arc(x0 + radius, photo_top + box_h - radius, radius, 1.5708, 3.1416)
        context.arc(x0 + radius, photo_top + radius, radius, 3.1416, 4.7124)
        context.close_path()
        context.clip()
        context.translate(x0 + (box_w - image.get_width() * scale) / 2, photo_top + (box_h - image.get_height() * scale) / 2)
        context.scale(scale, scale)
        context.set_source_surface(image, 0, 0)
        context.paint()
        context.restore()

    # Kontaktblock und Anlagen unten
    context.set_source_rgb(0.1, 0.1, 0.1)
    y = 200 * MM
    y = _draw(context, _layout(context, profile.get("name", ""), 18, bold=True, width=TEXT_W), LEFT, y)
    contact = [profile.get(key, "") for key in ("street", "city", "phone", "email")]
    y = _draw(context, _layout(context, "\n".join(part for part in contact if part.strip()), 11, width=TEXT_W), LEFT, y + 2 * MM)
    if enclosures:
        context.set_source_rgb(*ACCENT)
        y = _draw(context, _layout(context, "Anlagen", 11, bold=True), LEFT, y + 8 * MM)
        context.set_source_rgb(0.25, 0.25, 0.25)
        _draw(context, _layout(context, "\n".join("· " + name for name in enclosures), 10, width=TEXT_W), LEFT, y + 1 * MM)
    surface.finish()
    return path


if not PANGO:                                      # ohne GTK: PyMuPDF-Satz verwenden
    from .pdfsatz import render_cover, render_letter  # noqa: F401,F811,E402

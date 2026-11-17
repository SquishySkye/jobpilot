"""Anschreiben und Deckblatt mit PyMuPDF setzen – Ersatz für den Cairo/Pango-Satz (letter.py),
wo es kein GTK gibt (Windows-Fassung, Server). Gleiches Layout wie letter.py: Briefkopf, Rücksendezeile,
Anschriftfeld nach DIN 5008 Form B (passt auch zur ÖNORM A 1080), Datum rechts, Betreff fett, Fließtext
mit Seitenumbruch; Deckblatt mit Akzentbalken, Foto und Anlagenliste.

Schrift: eine echte TrueType-Schrift des Systems (Noto Sans/DejaVu unter Linux, Segoe UI/Arial unter
Windows), damit Umlaute, „“ und € sicher drin sind; nur notfalls die eingebaute Helvetica.
"""

from __future__ import annotations

from datetime import date
from functools import lru_cache
import os
from pathlib import Path

import pymupdf

from . import anschrift, land

MM = 72 / 25.4
PAGE_W, PAGE_H = 210 * MM, 297 * MM
LEFT, RIGHT = 25 * MM, 20 * MM
TEXT_W = PAGE_W - LEFT - RIGHT
BOTTOM = 25 * MM
ACCENT = (0.11, 0.44, 0.85)
INK = (0.1, 0.1, 0.1)
LINE = 1.35                       # Zeilenabstand als Vielfaches der Schriftgröße

_WINDOWS_FONTS = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
FONT_FILES = {
    # Windows: Arial vor Segoe UI. Segoe UI teilt sich die Klammer-Glyphe mit U+FD3E/FD3F; PyMuPDF schrieb
    # dann „﴾m/w/d﴿“ in die Textebene – sichtbar richtig, aber Bewerbermanagementsysteme lesen Unsinn.
    False: ["/usr/share/fonts/noto/NotoSans-Regular.ttf", "/usr/share/fonts/TTF/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", str(_WINDOWS_FONTS / "arial.ttf"),
            str(_WINDOWS_FONTS / "calibri.ttf"), str(_WINDOWS_FONTS / "segoeui.ttf")],
    True: ["/usr/share/fonts/noto/NotoSans-Bold.ttf", "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
           "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", str(_WINDOWS_FONTS / "arialbd.ttf"),
           str(_WINDOWS_FONTS / "calibrib.ttf"), str(_WINDOWS_FONTS / "segoeuib.ttf")],
}


# Zeichen, die in Bewerbungen vorkommen und beim Auslesen der PDF exakt so zurückkommen müssen
ROUNDTRIP = "Elektriker (m/w/d) – „Bewerbung“ 2.800 € ÄÖÜäöüß @ & / [x] {y}"


def reads_back(path: str) -> bool:
    """Schreibt eine Probezeile mit dieser Schrift und liest sie aus der PDF zurück. Nur Schriften, deren
    Textebene stimmt, taugen für Bewerbungen (Bewerbermanagementsysteme lesen den Text, nicht das Bild)."""
    try:
        document = pymupdf.open()
        page = document.new_page()
        writer = pymupdf.TextWriter(page.rect)
        writer.append((50, 100), ROUNDTRIP, font=pymupdf.Font(fontfile=path), fontsize=11)
        writer.write_text(page)
        text = pymupdf.open("pdf", document.tobytes())[0].get_text().strip()
        return text == ROUNDTRIP
    except Exception:
        return False


@lru_cache(maxsize=2)
def _font_file(bold: bool) -> str:
    """Erste vorhandene Schrift, deren Text sich fehlerfrei zurücklesen lässt."""
    return next((path for path in FONT_FILES[bold] if Path(path).is_file() and reads_back(path)), "")


@lru_cache(maxsize=2)
def _font(bold: bool) -> pymupdf.Font:
    path = _font_file(bold)
    return pymupdf.Font(fontfile=path) if path else pymupdf.Font("hebo" if bold else "helv")


class Satz:
    """Kleiner Schriftsetzer: Text umbrechen und zeilenweise auf Seiten schreiben."""

    def __init__(self, title: str, author: str = ""):
        self.document = pymupdf.open()
        self.document.set_metadata({"title": title, "author": author, "creator": "Jobpilot"})
        self.page = self.new_page()

    def new_page(self):
        self.page = self.document.new_page(width=PAGE_W, height=PAGE_H)
        return self.page

    @staticmethod
    def wrap(text: str, size: float, width: float, bold: bool = False) -> list[str]:
        """Absätze an Wortgrenzen umbrechen; zu lange Wörter (z. B. URLs) zeichenweise."""
        font = _font(bold)
        lines = []
        for paragraph in text.split("\n"):
            current = ""
            for word in paragraph.split(" "):
                candidate = word if not current else current + " " + word
                if font.text_length(candidate, fontsize=size) <= width:
                    current = candidate
                    continue
                if current:
                    lines.append(current)
                current = word
                while font.text_length(current, fontsize=size) > width and len(current) > 1:
                    cut = len(current)
                    while cut > 1 and font.text_length(current[:cut], fontsize=size) > width:
                        cut -= 1
                    lines.append(current[:cut])
                    current = current[cut:]
            lines.append(current)
        return lines

    def text(self, text: str, x: float, y: float, size: float, bold=False, width=None, color=INK,
             align_right=False, flow=False) -> float:
        """Text ab Oberkante y schreiben; gibt die Unterkante zurück. flow=True bricht auf neue Seiten um."""
        font = _font(bold)
        writer_lines = self.wrap(text, size, width or (PAGE_W - x - RIGHT), bold)
        height = size * LINE
        for line in writer_lines:
            if flow and y + height > PAGE_H - BOTTOM:
                self.new_page()
                y = 25 * MM
            left = x
            if align_right and width:
                left = x + width - font.text_length(line, fontsize=size)
            writer = pymupdf.TextWriter(self.page.rect, color=color)
            writer.append((left, y + size), line, font=font, fontsize=size)   # Grundlinie ~ Schriftgröße
            writer.write_text(self.page)
            y += height
        return y

    def save(self, path: Path) -> Path:
        self.document.save(path, garbage=3, deflate=True)
        self.document.close()
        return path


def render_letter(path: Path, profile: dict, job: dict, body: str, today: date | None = None) -> Path:
    """Anschreiben als PDF (wie letter.render_letter)."""
    from .letter import city_only
    today = today or date.today()
    satz = Satz("Bewerbung als " + job["title"], profile.get("name", ""))
    y = satz.text(profile.get("name", ""), LEFT, 15 * MM, 16, bold=True)
    contact = [part for part in (profile.get("street", ""), profile.get("city", "")) if part.strip()]
    reach = [part for part in (profile.get("phone", ""), profile.get("email", "")) if part.strip()]
    lines = "  ·  ".join(contact)
    if reach:
        lines += ("\n" if lines else "") + "  ·  ".join(reach)
    if lines:
        satz.text(lines, LEFT, y + 1 * MM, 9)
    satz.page.draw_line((LEFT, 40 * MM), (PAGE_W - RIGHT, 40 * MM), color=INK, width=0.4)
    sender = " · ".join(part for part in (profile.get("name", ""), *contact) if part.strip())
    satz.text(sender, LEFT, 50 * MM, 7, width=85 * MM)
    satz.text("\n".join(anschrift.lines(job, profile)), LEFT, 57 * MM, 11, width=85 * MM)
    place = city_only(profile.get("city", ""))
    satz.text((place + ", " if place else "") + land.letter_date(today, land.job_country(job)), LEFT, 98 * MM, 11,
              width=TEXT_W, align_right=True)
    y = satz.text("Bewerbung als " + job["title"], LEFT, 107 * MM, 11, bold=True, width=TEXT_W)
    satz.text(body.strip(), LEFT, y + 8 * MM, 11, width=TEXT_W, flow=True)
    return satz.save(path)


def render_cover(path: Path, profile: dict, job: dict, photo: Path | None, enclosures: list[str]) -> Path:
    """Deckblatt (wie letter.render_cover)."""
    satz = Satz("Deckblatt – Bewerbung als " + job["title"], profile.get("name", ""))
    page = satz.page
    page.draw_rect(pymupdf.Rect(0, 0, PAGE_W, 12 * MM), color=None, fill=ACCENT)
    y = satz.text("Bewerbung", LEFT, 45 * MM, 34, bold=True, width=TEXT_W)
    y = satz.text("als " + job["title"], LEFT, y + 4 * MM, 16, bold=True, width=TEXT_W, color=ACCENT)
    company = "bei " + job["company"] + (f", {job['location']}" if job.get("location") else "")
    y = satz.text(company, LEFT, y + 2 * MM, 13, width=TEXT_W, color=(0.3, 0.3, 0.3))
    if photo and Path(photo).is_file():
        box_w, box_h = 50 * MM, 65 * MM
        x0, top = (PAGE_W - box_w) / 2, y + 18 * MM
        # Bild als einseitige PDF öffnen und die Mitte im Seitenverhältnis 50:65 ausschneiden
        source = pymupdf.open(str(photo))
        picture = pymupdf.open("pdf", source.convert_to_pdf())
        source.close()
        rect = picture[0].rect
        scale = max(box_w / rect.width, box_h / rect.height)
        clip_w, clip_h = box_w / scale, box_h / scale
        clip = pymupdf.Rect((rect.width - clip_w) / 2, (rect.height - clip_h) / 2,
                            (rect.width + clip_w) / 2, (rect.height + clip_h) / 2)
        page.show_pdf_page(pymupdf.Rect(x0, top, x0 + box_w, top + box_h), picture, 0, clip=clip)
        picture.close()
    y = satz.text(profile.get("name", ""), LEFT, 200 * MM, 18, bold=True, width=TEXT_W)
    contact = [profile.get(key, "") for key in ("street", "city", "phone", "email")]
    y = satz.text("\n".join(part for part in contact if part.strip()), LEFT, y + 2 * MM, 11, width=TEXT_W)
    if enclosures:
        y = satz.text("Anlagen", LEFT, y + 8 * MM, 11, bold=True, color=ACCENT)
        satz.text("\n".join("· " + name for name in enclosures), LEFT, y + 1 * MM, 10, width=TEXT_W,
                  color=(0.25, 0.25, 0.25))
    return satz.save(path)


def image_to_pdf(image: Path, target: Path) -> Path:
    """Bild als A4-Seite einpassen (12 mm Rand, zentriert)."""
    document = pymupdf.open()
    page = document.new_page(width=PAGE_W, height=PAGE_H)
    margin = 12 * MM
    page.insert_image(pymupdf.Rect(margin, margin, PAGE_W - margin, PAGE_H - margin), filename=str(image),
                      keep_proportion=True)
    document.save(target, garbage=3, deflate=True)
    document.close()
    return target

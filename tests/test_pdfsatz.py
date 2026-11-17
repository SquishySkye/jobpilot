"""PyMuPDF-Satz (Windows-Fassung ohne GTK): Anschreiben und Deckblatt entstehen vollständig."""

from pathlib import Path
import tempfile
import unittest

import pymupdf

from jobpilot import pdfsatz

PROFILE = {"name": "Max Muster", "street": "Hauptplatz 1", "city": "8010 Graz", "email": "max@example.at",
           "country": "AT"}
JOB = {"title": "Elektriker/in", "company": "Muster GmbH", "location": "Graz",
       "address": {"street": "Industriestraße 5", "postcode": "80333", "city": "München", "country": "",
                   "source": "Manuell"}}


class PdfSatzTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())

    def text(self, path):
        with pymupdf.open(path) as document:
            return document.page_count, "".join(page.get_text() for page in document)

    def test_letter_has_address_country_and_flows_to_second_page(self):
        body = "Sehr geehrte Damen und Herren,\n\n" + "Ich freue mich über 2.696 € „brutto“. " * 120
        pages, text = self.text(pdfsatz.render_letter(self.folder / "a.pdf", PROFILE, JOB, body))
        self.assertEqual(pages, 2)
        for part in ("Muster GmbH", "Industriestraße 5", "80333 München", "Deutschland", "Graz,",
                     "Bewerbung als Elektriker/in", "2.696 €", "„brutto“"):
            self.assertIn(part, text)

    def test_brackets_read_back_exactly(self):
        """Text der PDF muss exakt stimmen – Windows/Segoe UI lieferte „﴾m/w/d﴿“ (U+FD3E)."""
        job = {**JOB, "title": "Elektriker (m/w/d)"}
        _, text = self.text(pdfsatz.render_letter(self.folder / "k.pdf", PROFILE, job, "Als Elektriker (m/w/d) – „gern“."))
        self.assertIn("Bewerbung als Elektriker (m/w/d)", text)
        self.assertIn("Als Elektriker (m/w/d) – „gern“.", text)
        self.assertNotIn("\ufd3e", text)

    def test_unusable_font_is_skipped(self):
        self.assertFalse(pdfsatz.reads_back(str(self.folder / "gibt-es-nicht.ttf")))

    def test_cover_with_photo(self):
        photo = self.folder / "foto.png"
        pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 300, 400), 0).save(photo)
        path = pdfsatz.render_cover(self.folder / "d.pdf", PROFILE, JOB, photo, ["Anschreiben", "Lebenslauf"])
        pages, text = self.text(path)
        self.assertEqual(pages, 1)
        self.assertIn("Anlagen", text)
        self.assertIn("bei Muster GmbH, Graz", text)


if __name__ == "__main__":
    unittest.main()

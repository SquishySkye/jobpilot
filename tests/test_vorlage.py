"""Komplette Bewerbung als Designvorlage: Erkennung, Anpassung (PDF/Word), Vorher/Nachher-Vorschau."""

from datetime import date
from pathlib import Path
import shutil
import tempfile
import unittest

import pymupdf

from jobpilot import vorlage
from jobpilot.service import Service
from tests.helpers import FakeNet, temp_store

BLUE = (0.12, 0.3, 0.47)
JOB = {"title": "Mechatroniker (m/w/d)", "company": "Neue Technik AG", "location": "Augsburg"}
DRAFT = ("Sehr geehrte Frau Berger,\n\nich bewerbe mich bei der Neue Technik AG als Mechatroniker.\n\n"
         "Seit fünf Jahren warte ich Anlagen.\n\nMit freundlichen Grüßen\nMax Muster")


def sample_pdf(path: Path) -> Path:
    """Dreiseitige Bewerbung: Deckblatt (mit Farbbalken und Foto), Anschreiben, Lebenslauf."""
    document = pymupdf.open()
    cover = document.new_page()
    cover.draw_rect(pymupdf.Rect(0, 0, cover.rect.width, 30), color=None, fill=BLUE)
    photo = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 80), False)
    photo.set_rect(photo.irect, (80, 120, 200))
    cover.insert_image(pymupdf.Rect(250, 300, 340, 420), pixmap=photo)
    cover.insert_text((200, 200), "BEWERBUNG", fontsize=30, color=BLUE)
    cover.insert_text((200, 240), "als Industriemechaniker (m/w/d)", fontsize=14)
    cover.insert_text((200, 262), "bei der Alte Maschinenbau GmbH", fontsize=12)
    cover.insert_text((72, 700), "Anlagen: Anschreiben, Lebenslauf", fontsize=10)   # darf kein Lebenslauf sein

    letter = document.new_page()
    rows = [(72, 60, "Max Muster", 16), (72, 80, "Weg 1 · 90402 Nürnberg · max@example.de", 8),
            (72, 140, "Alte Maschinenbau GmbH", 11), (72, 155, "Industriestraße 5", 11),
            (72, 170, "70173 Stuttgart", 11), (430, 230, "Nürnberg, 14.09.2026", 11),
            (72, 265, "Bewerbung als Industriemechaniker (m/w/d)", 12), (72, 300, "Sehr geehrte Damen und Herren,", 11),
            (72, 328, "die Alte Maschinenbau GmbH steht für Präzision.", 11),
            (72, 356, "Über ein Gespräch freue ich mich.", 11),
            (72, 384, "Mit freundlichen Grüßen", 11), (72, 430, "Max Muster", 11)]
    for x, y, text, size in rows:
        letter.insert_text((x, y), text, fontsize=size)

    cv = document.new_page()
    cv.insert_text((72, 80), "Lebenslauf", fontsize=22, color=BLUE)
    cv.insert_text((72, 120), "2018–2021 Ausbildung, Beispielwerk AG", fontsize=11)
    document.save(path)
    return path


def two_page_letter(path: Path) -> Path:
    """Anschreiben über zwei Seiten, allgemeiner Betreff, Datum ohne führende Null, Ort in eigener Zeile."""
    document = pymupdf.open()
    first = document.new_page()
    first.insert_text((72, 120), "Max Muster, Weg 1, 90402 Nürnberg", fontsize=6)
    for y, text in ((140, "holzweg Gmbh"), (155, "Adamgasse 11"), (170, "6020 Innsbruck"), (185, "Österreich")):
        first.insert_text((72, y), text, fontsize=11)
    first.insert_text((420, 230), "Nürnberg,", fontsize=11)
    first.insert_text((420, 244), "10.8.2026", fontsize=11)
    first.insert_text((72, 280), "Bewerbung um eine Stelle im Bereich Informatik", fontsize=11)
    first.insert_text((72, 310), "Sehr geehrte Damen und Herren,", fontsize=11)
    y = 338
    while y < 760:
        first.insert_text((72, y), "Alter Text über meine Erfahrung mit Servern und Netzwerken.", fontsize=11)
        y += 14
    second = document.new_page()
    second.insert_text((72, 80), "Über eine Einladung freue ich mich.", fontsize=11)
    second.insert_text((72, 108), "Mit freundlichen Grüßen", fontsize=11)
    second.insert_text((72, 150), "Max Muster", fontsize=11)
    document.save(path)
    return path


class VorlageTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="jobpilot-vorlage-"))
        self.pdf = sample_pdf(self.folder / "bewerbung.pdf")

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def test_analyze_finds_roles_and_old_details(self):
        info = vorlage.analyze(self.pdf, {}, {"name": "Max Muster", "email": "max@example.de"})
        self.assertEqual(info["roles"], ["cover", "letter", "cv"])
        self.assertEqual(info["company"], "Alte Maschinenbau GmbH")
        self.assertEqual(info["title"], "Industriemechaniker (m/w/d)")
        self.assertEqual(info["date"], "14.09.2026")
        self.assertEqual(info["recipient"][-1], "70173 Stuttgart")
        self.assertTrue(info["letter_text"].startswith("Sehr geehrte Damen und Herren,"))
        self.assertIn("Mit freundlichen Grüßen", info["letter_text"])

    def test_user_corrections_win(self):
        info = vorlage.analyze(self.pdf, {"title": "Mechaniker", "roles": ["attachment", "letter", "cv"]})
        self.assertEqual(info["title"], "Mechaniker")
        self.assertEqual(info["roles"][0], "attachment")

    def test_pdf_keeps_design_and_replaces_job_details(self):
        result = vorlage.build(self.pdf, self.pdf, {}, {"name": "Max Muster"}, JOB, DRAFT, self.folder / "out",
                               "Bewerbung", date(2026, 10, 7))
        with pymupdf.open(result["pdf"]) as new:
            cover, letter, cv = (page.get_text() for page in new)
            self.assertEqual(len(new[0].get_images()), 1)                 # Foto bleibt
            self.assertTrue(new[0].get_drawings())                        # Farbbalken bleibt
        self.assertIn("Mechatroniker (m/w/d)", cover)
        self.assertIn("Neue Technik", cover)
        self.assertNotIn("Alte Maschinenbau", cover + letter)
        self.assertNotIn("Stuttgart", letter)                             # alte Adresse geleert
        self.assertIn("Augsburg", letter)
        self.assertIn("07.10.2026", letter)
        self.assertIn("Sehr geehrte Frau Berger,", letter)
        self.assertNotIn("Präzision", letter)                             # alter Brieftext weg
        self.assertEqual(letter.count("Mit freundlichen Grüßen"), 1)      # Grußformel nur einmal
        self.assertIn("Beispielwerk AG", cv)                              # Lebenslauf unverändert
        self.assertIn(1, result["changes"])
        self.assertNotIn(2, result["changes"])

    def test_two_page_letter_with_generic_subject(self):
        pdf = two_page_letter(self.folder / "zwei.pdf")
        info = vorlage.analyze(pdf)
        self.assertEqual((info["letter_page"], info["closing_page"]), (0, 1))
        self.assertEqual(info["company"], "holzweg Gmbh")
        self.assertEqual(info["date"], "10.8.2026")
        long_draft = "Sehr geehrte Damen und Herren,\n\n" + "\n\n".join(["Neuer Absatz über Linux und Python. " * 6] * 7)
        result = vorlage.build(pdf, pdf, {}, {}, JOB, long_draft, self.folder / "out", "B", date(2026, 10, 7))
        with pymupdf.open(result["pdf"]) as new:
            first, second = new[0].get_text(), new[1].get_text()
        self.assertIn("Bewerbung als Mechatroniker (m/w/d)", first)      # ganzer Betreff ersetzt
        self.assertIn("7.10.2026", first)                                 # Format wie vorher
        self.assertNotIn("Innsbruck", first)
        self.assertNotIn("Alter Text", first + second)
        self.assertIn("Neuer Absatz", second)                             # fließt auf Seite 2 weiter
        self.assertIn("Mit freundlichen Grüßen", second)

    def test_new_text_flows_around_colored_box(self):
        # Farbfläche rechts im Brieftext-Bereich (z. B. ein Designbalken)
        with pymupdf.open(self.pdf) as document:
            document[1].draw_rect(pymupdf.Rect(420, 320, 560, 420), color=None, fill=BLUE)
            document.save(self.folder / "balken.pdf")
        pdf = self.folder / "balken.pdf"
        draft = "Sehr geehrte Damen und Herren,\n\n" + "Ich arbeite gern mit Servern und Netzwerken. " * 5
        result = vorlage.build(pdf, pdf, {}, {}, JOB, draft, self.folder / "out", "B", date(2026, 10, 7))
        box = pymupdf.Rect(420, 320, 560, 420)
        with pymupdf.open(result["pdf"]) as new:
            words = new[1].get_text("words")
        self.assertTrue(words)
        self.assertFalse([w for w in words if (pymupdf.Rect(w[:4]) & box).get_area() > 0])

    @unittest.skipUnless(shutil.which("soffice"), "LibreOffice fehlt")
    def test_word_letter_stays_on_its_page(self):
        import docx
        document = docx.Document()
        for text in ("Alte Firma GmbH", "Nürnberg, 14.09.2026", "Bewerbung als Admin", "Sehr geehrte Damen und Herren,",
                     "Alter Text.", "Mit freundlichen Grüßen", "Max Muster"):
            document.add_paragraph(text)
        document.paragraphs[-1].runs[0].add_break(docx.enum.text.WD_BREAK.PAGE)
        document.add_paragraph("Lebenslauf")
        source = self.folder / "kurz.docx"
        document.save(source)
        original = vorlage.to_pdf(source, self.folder / "orig")
        long_draft = "Sehr geehrte Damen und Herren,\n\n" + "\n\n".join(["Ein sehr langer Absatz. " * 30] * 8)
        with self.assertRaisesRegex(ValueError, "zu lang"):
            vorlage.build(source, original, {}, {}, JOB, long_draft, self.folder / "out", "B", date(2026, 10, 7))

    def test_too_long_letter_is_refused(self):
        long_draft = "Sehr geehrte Damen und Herren,\n\n" + "\n\n".join(["Ein langer Absatz mit vielen Wörtern. " * 8] * 12)
        with self.assertRaisesRegex(ValueError, "zu lang"):
            vorlage.build(self.pdf, self.pdf, {}, {}, JOB, long_draft, self.folder / "out", "B", date(2026, 10, 7))

    def test_long_titles_are_shortened_for_subject(self):
        title = "NTT DATA Deutschland SE: Lead Cloud Software Architect für Google Cloud Platform (w/m/x)"
        self.assertEqual(vorlage.short_title(title), "Lead Cloud Software Architect (w/m/x)")
        self.assertEqual(vorlage.short_title("Mechatroniker (m/w/d)"), "Mechatroniker (m/w/d)")

    def test_replacements_and_dates(self):
        self.assertEqual(vorlage.format_date_like("14.09.2026", date(2026, 10, 7)), "07.10.2026")
        self.assertEqual(vorlage.format_date_like("3. März 2026", date(2026, 10, 7)), "7. Oktober 2026")
        pairs = vorlage.replacements({"company": "Alte GmbH", "title": "Mechaniker"}, JOB, date(2026, 10, 7))
        # nur ganze Wörter; neuer Text wird nicht erneut ersetzt
        self.assertEqual(vorlage.substitute("Industriemechaniker bei Alte GmbH", pairs),
                         "Industriemechaniker bei Neue Technik AG")
        self.assertEqual(vorlage.letter_body(DRAFT)[-1], "Seit fünf Jahren warte ich Anlagen.")

    @unittest.skipUnless(shutil.which("soffice"), "LibreOffice fehlt")
    def test_word_template_keeps_formatting(self):
        import docx
        from docx.shared import RGBColor
        document = docx.Document()
        for text in ("Alte Maschinenbau GmbH", "70173 Stuttgart", "", "Nürnberg, 14.09.2026", ""):
            document.add_paragraph(text)
        run = document.add_paragraph().add_run("Bewerbung als Industriemechaniker")
        run.bold, run.font.color.rgb = True, RGBColor(0x1F, 0x4E, 0x79)
        for text in ("", "Sehr geehrte Damen und Herren,", "", "Alter Text über die Alte Maschinenbau GmbH.", "",
                     "Mit freundlichen Grüßen", "Max Muster"):
            document.add_paragraph(text)
        source = self.folder / "bewerbung.docx"
        document.save(source)
        original = vorlage.to_pdf(source, self.folder / "orig")
        result = vorlage.build(source, original, {}, {}, JOB, DRAFT, self.folder / "out", "Bewerbung",
                               date(2026, 10, 7))
        adapted = docx.Document(str(result["docx"]))
        texts = [p.text for p in adapted.paragraphs]
        self.assertEqual(texts[5], "Bewerbung als Mechatroniker (m/w/d)")
        self.assertTrue(adapted.paragraphs[5].runs[0].bold)               # Zeichenformat bleibt
        self.assertEqual(texts[0:2], ["Neue Technik AG", "Augsburg"])
        self.assertIn("Nürnberg, 07.10.2026", texts)
        self.assertIn("Seit fünf Jahren warte ich Anlagen.", texts)
        self.assertNotIn("Alter Text über die Alte Maschinenbau GmbH.", texts)
        self.assertEqual(texts[-2:], ["Mit freundlichen Grüßen", "Max Muster"])
        self.assertTrue(result["pdf"].is_file())


class VorlageServiceTests(unittest.TestCase):
    def test_import_preview_before_after(self):
        folder = Path(tempfile.mkdtemp(prefix="jobpilot-vorlage-"))
        store = temp_store()
        service = Service(store, fetch=FakeNet())
        message = service.import_document("application", sample_pdf(folder / "bewerbung.pdf"))
        self.assertIn("S. 2 Anschreiben", message)
        data = store.snapshot()
        self.assertIn("Alte Maschinenbau GmbH", data["template"])     # Brieftext wird Vorlage
        job_id = service.add_manual("Mechatroniker", "Neue Technik AG", "Augsburg", "Linux-Betrieb")
        service.prepare(job_id, ai=True)
        preview = service.preview(job_id)
        self.assertEqual(len(preview["before"]), 3)
        self.assertEqual(len(preview["after"]), 3)
        self.assertEqual(len(preview["marked"]), 3)
        service.set_application_fields("", "Mechaniker")
        self.assertEqual(service.application_info()["title"], "Mechaniker")
        service.remove_document("application")
        self.assertIsNone(service.application_info())
        shutil.rmtree(folder, ignore_errors=True)


class ParagraphTests(unittest.TestCase):
    """Anschreiben mit lauter einzeiligen Absätzen (gleicher Abstand überall): früher wurde daraus EIN Absatz,
    und die Grußformel stand im neuen Brief doppelt."""

    def test_single_line_paragraphs_and_closing(self):
        folder = Path(tempfile.mkdtemp())
        info = vorlage.analyze(sample_pdf(folder / "a.pdf"), {}, {"name": "Max Muster"})
        paragraphs = info["letter_text"].split("\n\n")
        self.assertEqual(paragraphs[0], "Sehr geehrte Damen und Herren,")
        self.assertIn("Mit freundlichen Grüßen", paragraphs)

    def test_closing_inside_paragraph_is_cut(self):
        body = vorlage.letter_body("Sehr geehrte Damen und Herren, ich freue mich. Mit freundlichen Grüßen\n\nMax")
        self.assertEqual(body, ["Sehr geehrte Damen und Herren, ich freue mich."])


if __name__ == "__main__":
    unittest.main()


class WindowsFontTests(unittest.TestCase):
    """Schriftsuche unter Windows über die Registry statt jede Schriftdatei zu öffnen."""

    def test_registry_index(self):
        from unittest import mock
        from jobpilot import vorlage
        with tempfile.TemporaryDirectory() as folder:
            files = {}
            for name in ("segoeuisb.ttf", "segoeui.ttf", "calibriz.ttf", "cambria.ttc"):
                files[name] = Path(folder) / name
                files[name].write_bytes(b"x")
            entries = [("Segoe UI Semibold (TrueType)", files["segoeuisb.ttf"]),
                       ("Segoe UI (TrueType)", files["segoeui.ttf"]),
                       ("Calibri Bold Italic (TrueType)", files["calibriz.ttf"]),
                       ("Cambria & Cambria Math (TrueType)", files["cambria.ttc"]),
                       ("Fehlt (TrueType)", Path(folder) / "fehlt.ttf")]
            vorlage._windows_font_index.cache_clear()
            try:
                with mock.patch.object(vorlage, "_registry_fonts", return_value=entries):
                    index = vorlage._windows_font_index()
            finally:
                vorlage._windows_font_index.cache_clear()
        self.assertEqual(index[("segoeui", False, False)][0], str(files["segoeui.ttf"]))
        self.assertEqual(index[("calibri", True, True)][0], str(files["calibriz.ttf"]))
        self.assertIn(("cambriamath", False, False), index)
        self.assertNotIn(("fehlt", False, False), index)

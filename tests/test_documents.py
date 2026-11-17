"""Bewerbungsunterlagen: Import, angepasste Mappe (Deckblatt mit Foto), Vorschau, Österreich-Quelle."""

from pathlib import Path
import tempfile
import unittest

import cairo

from jobpilot import documents, sources
from jobpilot.letter import PAGE_H, PAGE_W, render_letter
from jobpilot.service import Service
from tests.helpers import FakeNet, temp_store


def sample_files(folder: Path) -> dict:
    """Beispiel-Unterlagen: Deckblatt-PDF mit eingebettetem Foto, Lebenslauf, Anschreiben, Zeugnis-Bild."""
    photo = cairo.ImageSurface(cairo.FORMAT_RGB24, 300, 400)
    context = cairo.Context(photo)
    context.set_source_rgb(0.3, 0.5, 0.8)
    context.paint()
    photo.write_to_png(str(folder / "foto.png"))
    pdf = cairo.PDFSurface(str(folder / "deckblatt.pdf"), PAGE_W, PAGE_H)
    context = cairo.Context(pdf)
    context.translate(200, 200)
    context.set_source_surface(photo, 0, 0)
    context.paint()
    pdf.finish()
    render_letter(folder / "lebenslauf.pdf", {"name": "Max"}, {"title": "Lebenslauf", "company": "", "location": ""},
                  "Seit drei Jahren Betreuung von Linux-Servern.")
    (folder / "motivation.txt").write_text("Sehr geehrte Damen und Herren,\n\nich bewerbe mich bei der Alt GmbH.\n\n"
                                           "Mit freundlichen Grüßen\nMax", encoding="utf-8")
    certificate = cairo.ImageSurface(cairo.FORMAT_RGB24, 600, 850)
    cairo.Context(certificate).paint()
    certificate.write_to_png(str(folder / "Zeugnis_Abschluss.png"))
    return {"cover": folder / "deckblatt.pdf", "cv": folder / "lebenslauf.pdf",
            "letter": folder / "motivation.txt", "certificates": folder / "Zeugnis_Abschluss.png"}


class DocumentTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.files = sample_files(self.folder)
        self.store = temp_store()
        self.service = Service(self.store, fetch=FakeNet())

    def test_import_fills_empty_profile_and_default_template(self):
        self.store.change(lambda d: d["profile"].update(summary=""))
        self.service.import_document("cv", self.files["cv"])
        self.service.import_document("letter", self.files["letter"])
        data = self.store.snapshot()
        self.assertIn("Linux-Servern", data["profile"]["summary"])
        self.assertIn("Alt GmbH", data["template"])
        stored = Path(data["settings"]["documents"]["cv"])
        self.assertTrue(stored.is_file() and stored.parent.name == "Unterlagen")

    def test_existing_profile_is_not_overwritten(self):
        self.service.import_document("cv", self.files["cv"])
        self.assertIn("seit drei Jahren Linux-Server", self.store.snapshot()["profile"]["summary"])

    def test_wrong_file_type_is_rejected(self):
        with self.assertRaises(ValueError):
            self.service.import_document("cv", self.files["letter"])        # TXT ist kein Mappen-Dokument

    def test_package_with_generated_cover_and_preview(self):
        for kind, path in self.files.items():
            self.service.import_document(kind, path)
        job_id = self.service.add_manual("Systemtechniker", "Neue Firma GmbH", "Wien", "Linux-Betrieb")
        with self.assertRaisesRegex(ValueError, "Platzhalter"):
            self.service.prepare(job_id)                 # alte Firma bliebe sonst im Text stehen
        self.service.prepare(job_id, ai=True)
        data = self.store.snapshot()
        job = [j for j in data["jobs"] if j["id"] == job_id][0]
        result = documents.build_package(data, job, self.folder / "mappe")
        titles = [title for title, _ in result["parts"]]
        self.assertEqual(titles[:3], ["Deckblatt", "Anschreiben", "Lebenslauf"])
        self.assertEqual(documents.page_count(result["package"]), 4)    # Deckblatt, Anschreiben, CV, Zeugnis
        # Einzeldateien: Deckblatt+Anschreiben zusammen, Lebenslauf, Zeugnisse
        bundles = documents.split_bundles(result, self.folder / "einzeln", "Max_Neue_Firma_GmbH")
        self.assertEqual([title for title, _ in bundles], ["Anschreiben mit Deckblatt", "Lebenslauf", "Zeugnisse"])
        self.assertEqual([documents.page_count(path) for _, path in bundles], [2, 1, 1])
        self.assertEqual(bundles[1][1].name, "Lebenslauf_Max_Neue_Firma_GmbH.pdf")
        photo = documents.extract_photo(self.files["cover"], self.folder / "foto")
        self.assertIsNotNone(photo)                                       # Foto aus altem Deckblatt
        preview = self.service.preview(job_id)
        pages = preview["after"]
        self.assertEqual(len(pages), 4)
        self.assertEqual(preview["before"], [])          # ohne Designvorlage kein Vorher/Nachher
        self.assertTrue(all(page.stat().st_size > 1000 for page in pages))

    def test_automation_uses_ai_for_uploaded_letter(self):
        self.service.import_document("letter", self.files["letter"])
        self.store.change(lambda d: d["settings"].update(auto_enabled=True))
        self.service.cycle()
        job = self.store.snapshot()["jobs"][0]
        self.assertEqual(job["draft_kind"], "KI")
        self.assertNotIn("Alt GmbH", job["draft"])

    def test_original_cover_mode(self):
        self.service.import_document("cover", self.files["cover"])
        self.store.change(lambda d: d["settings"]["documents"].update(cover_mode="original"))
        job_id = self.service.add_manual("Stelle", "Firma", "Wien", "Linux")
        self.service.prepare(job_id)
        data = self.store.snapshot()
        result = documents.build_package(data, data["jobs"][-1], self.folder / "m2")
        self.assertEqual(result["parts"][0][1].name, Path(data["settings"]["documents"]["cover"]).name)


class AustriaTests(unittest.TestCase):
    def test_eures_search_and_details(self):
        net = FakeNet()
        jobs, scanned, notes = sources.search_jobs({"terms": "Systemtechniker", "sources": ["eures"],
                                                    "at_region": "at13", "pages": 2}, fetch=net)
        self.assertEqual(scanned, 1)
        job = jobs[0]
        self.assertEqual((job["company"], job["location"], job["source"]), ("Alpen IT GmbH", "Wien", "EURES"))
        self.assertIn("jv-details/AT-123", job["url"])
        text, emails = sources.eures_details("AT-123", fetch=net)
        self.assertIn("Linux-Betrieb", text)
        self.assertEqual(emails, ["job@alpen.example"])

    def test_eures_description_loaded_by_service(self):
        store = temp_store(search={"sources": ["eures"]})
        service = Service(store, fetch=FakeNet())
        service.search()
        job_id = store.snapshot()["jobs"][0]["id"]
        service.ensure_description(job_id)
        job = store.snapshot()["jobs"][0]
        self.assertTrue(job["description_loaded"])
        self.assertEqual(job["email_candidates"], ["job@alpen.example"])


if __name__ == "__main__":
    unittest.main()

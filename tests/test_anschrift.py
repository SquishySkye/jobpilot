"""Firmenanschrift: Erkennen in Texten, Prüfung der Zugehörigkeit, Impressum-Suche (ohne Netz)."""

import unittest

from jobpilot import anschrift
from jobpilot.service import Service
from jobpilot.storage import get_job
from tests.helpers import FakeNet, temp_store

IMPRINT = """<html><body><nav><a href="/kontakt">Kontakt</a> <a href="/impressum">Impressum</a></nav>
<h1>Impressum</h1><p>Opal GmbH<br>Opalweg 7<br>90408 Nürnberg</p><p>Tel: 0911 12345<br>HRB 4711</p>
<footer>© 2024 Alle Rechte vorbehalten</footer></body></html>"""
OTHER = "<html><body><h1>Impressum</h1><p>Jugendheim Opal<br>Goethestraße 85<br>34119 Kassel</p></body></html>"


def site(pages):
    """Ersatz für fetch_page: liefert vorbereitete Seiten, alles andere gibt es nicht."""
    def fetch(url, **_):
        if url not in pages:
            raise OSError("404 " + url)
        return pages[url]
    return fetch


class AddressTextTests(unittest.TestCase):
    def test_finds_address_lines_and_single_line(self):
        text, _ = anschrift.parse_page(IMPRINT)
        found = anschrift.find_all(text, "Opal GmbH")
        self.assertEqual([(a["street"], a["postcode"], a["city"]) for a in found], [("Opalweg 7", "90408", "Nürnberg")])
        self.assertTrue(found[0]["near"])
        one = anschrift.find_all("holzweg GmbH | Adamgasse 11, 3. Stock, A-6020 Innsbruck, Österreich", "holzweg", True)
        self.assertEqual((one[0]["street"], one[0]["postcode"], one[0]["country"]), ("Adamgasse 11", "6020", "Österreich"))

    def test_ignores_years_phone_numbers_and_incomplete_addresses(self):
        self.assertEqual(anschrift.find_all("Stand 3\n2024 Alle Rechte\nTel 12\n90408 Nürnberg"), [])
        self.assertFalse(anschrift.complete({"street": "Opalweg", "postcode": "90408", "city": "Nürnberg"}))
        self.assertFalse(anschrift.complete({"street": "Opalweg 7", "postcode": "", "city": "Nürnberg"}))
        self.assertIsNone(anschrift.from_ba({"plz": "90408", "ort": "Nürnberg"}))
        self.assertTrue(anschrift.complete(anschrift.from_ba(
            {"strasse": "Ridlerstraße", "hausnummer": "57 und 65", "plz": "80339", "ort": "München"})))

    def test_lines_for_letter_and_template(self):
        job = {"company": "Opal GmbH", "location": "90408 Nürnberg",
               "address": anschrift.make("Opalweg 7", "90408", "Nürnberg", "Bundesagentur")}
        self.assertEqual(anschrift.lines(job, {"city": "90402 Nürnberg"}), ["Opal GmbH", "Opalweg 7", "90408 Nürnberg"])
        # Bewerbung aus Österreich nach Deutschland: Land als letzte Zeile
        abroad = anschrift.lines(job, {"city": "6020 Innsbruck"})
        self.assertEqual(abroad[-1], "DEUTSCHLAND")
        # Vorlage mit nur zwei Zeilen: nichts fällt weg
        self.assertEqual(anschrift.fit(abroad, 2), ["Opal GmbH", "Opalweg 7, 90408 Nürnberg, DEUTSCHLAND"])
        self.assertEqual(anschrift.fit(abroad[:3], 4), ["Opal GmbH", "Opalweg 7", "90408 Nürnberg", ""])


class LookupTests(unittest.TestCase):
    JOB = {"company": "Opal GmbH", "location": "90408 Nürnberg", "email_candidates": ["jobs@opal.example"], "url": ""}

    def test_reads_imprint_of_company_site(self):
        fetch = site({"https://opal.example/": IMPRINT, "https://opal.example/impressum": IMPRINT})
        found = anschrift.lookup(self.JOB, fetch=fetch, search=lambda query: [], osm=None)
        self.assertEqual((found["street"], found["postcode"], found["city"], found["source"]),
                         ("Opalweg 7", "90408", "Nürnberg", "Impressum"))
        self.assertEqual(found["url"], "https://opal.example/impressum")

    def test_rejects_foreign_page_that_only_mentions_the_name(self):
        # Suchtreffer einer anderen Einrichtung mit ähnlichem Namen an einem anderen Ort
        fetch = site({"https://heim.example/": OTHER, "https://heim.example/impressum": OTHER})
        job = {**self.JOB, "email_candidates": []}
        found = anschrift.lookup(job, fetch=fetch, search=lambda query: ["https://heim.example/"], osm=None)
        self.assertIsNone(found)

    def test_skips_job_portals_and_falls_back_to_map_entry(self):
        fetch = site({})
        map_entry = anschrift.make("Opalweg 7", "90408", "Nürnberg", "OpenStreetMap")
        found = anschrift.lookup({**self.JOB, "email_candidates": [], "url": "https://www.stepstone.de/job/1"},
                                 fetch=fetch, search=lambda query: ["https://www.kununu.com/opal"],
                                 osm=lambda company, city, fetch: (map_entry, ""))
        self.assertEqual(found["source"], "OpenStreetMap")


class ServiceAddressTests(unittest.TestCase):
    def test_address_from_job_board_or_imprint(self):
        store = temp_store()
        service = Service(store, fetch=FakeNet())
        service.search()
        job_id = store.snapshot()["jobs"][0]["id"]
        self.assertEqual(get_job(store.snapshot(), job_id)["address"]["street"], "Opalweg 7")   # aus der BA-Liste
        # Anzeige ohne Straße: Suche im Internet (hier: Impressum der Firma aus der E-Mail-Domain)
        store.change(lambda data: get_job(data, job_id).update(address=None, email_candidates=["hr@opal.example"]))
        service.web = {"fetch": site({"https://opal.example/": IMPRINT, "https://opal.example/impressum": IMPRINT}),
                       "search": lambda query: [], "osm": None}
        service.fetch = lambda url, **_: {"stellenlokationen": [{"adresse": {"plz": "90408", "ort": "Nürnberg"}}]}
        without = job_id
        found = service.ensure_address(without)
        self.assertEqual((found["street"], found["source"]), ("Opalweg 7", "Impressum"))
        self.assertEqual(get_job(store.snapshot(), without)["address"]["postcode"], "90408")


if __name__ == "__main__":
    unittest.main()

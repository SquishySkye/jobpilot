"""Tests: Stelle aus einem Link lesen (link.py) und daraus eine Bewerbung in der Freigabe erzeugen."""

import json
import unittest

from jobpilot import link
from jobpilot.service import QUEUE_STATE, Service
from jobpilot.storage import get_job
from tests.helpers import FakeNet, temp_store

DESCRIPTION = ("<p>Wir suchen eine Fachkraft für den Linux-Betrieb in unserem Rechenzentrum. Du betreust "
               "Server, automatisierst mit Python und arbeitest im Team. Bewerbung an jobs@opal.example</p>")
JSON_LD_PAGE = """<html><head><title>Karriere</title>
<script type="application/ld+json">{"@context": "https://schema.org", "@graph": [
  {"@type": "Organization", "name": "Opal Systeme GmbH"},
  {"@type": "JobPosting", "title": "Linux-Administrator (m/w/d)",
   "hiringOrganization": {"@type": "Organization", "name": "Opal Systeme GmbH"},
   "jobLocation": {"@type": "Place", "address": {"@type": "PostalAddress", "streetAddress": "Hafenstraße 12",
                   "postalCode": "90402", "addressLocality": "Nürnberg", "addressCountry": "DE"}},
   "jobLocationType": "TELECOMMUTE", "description": %s}]}</script></head><body>…</body></html>""" \
    % json.dumps(DESCRIPTION)
PLAIN_PAGE = ("<html><head><title>Linux-Administrator (m/w/d) | Opal Systeme GmbH</title></head><body>"
              "<h1>Linux-Administrator (m/w/d)</h1><p>Opal Systeme GmbH in Nürnberg sucht Verstärkung im "
              "Linux-Betrieb. Du betreust Server, automatisierst mit Python und arbeitest im Team.</p></body></html>")


class LinkTests(unittest.TestCase):
    def test_json_ld_job_posting(self):
        job = link.job_from_url("https://opal.example/jobs/1", fetch_page=lambda url, **_: JSON_LD_PAGE)
        self.assertEqual((job["title"], job["company"], job["location"]),
                         ("Linux-Administrator (m/w/d)", "Opal Systeme GmbH", "90402 Nürnberg"))
        self.assertTrue(job["remote"])
        self.assertEqual(job["address"]["street"], "Hafenstraße 12")       # Anschrift direkt aus der Anzeige
        self.assertIn("Linux-Betrieb", job["description"])
        self.assertNotIn("<p>", job["description"])

    def test_plain_page_uses_title_and_ai_facts_only_if_in_text(self):
        invented = lambda *_: json.dumps({"titel": "Linux-Administrator (m/w/d)", "firma": "Erfundene AG",
                                          "ort": "Nürnberg"})
        job = link.job_from_url("https://opal.example/jobs/2", model="test", generate=invented,
                                fetch_page=lambda url, **_: PLAIN_PAGE)
        self.assertEqual(job["company"], "Opal Systeme GmbH")              # erfundene Firma verworfen
        self.assertEqual(job["location"], "Nürnberg")
        self.assertIn("Linux-Betrieb", job["description"])

    def test_bundesagentur_link_uses_api(self):
        def fetch(url, payload=None, timeout=30, headers=None):
            self.assertIn("/pc/v4/jobdetails/", url)
            return {"stellenangebotsTitel": "Systemtechniker", "firma": "Opal Systeme GmbH",
                    "stellenangebotsBeschreibung": DESCRIPTION,
                    "stellenlokationen": [{"adresse": {"strasse": "Hafenstraße", "hausnummer": "12",
                                                       "plz": "90402", "ort": "Nürnberg"}}]}
        job = link.job_from_url("https://www.arbeitsagentur.de/jobsuche/jobdetail/10001-1000123-S",
                                fetch_page=lambda *_a, **_k: self.fail("keine Webseite laden"), fetch_json=fetch)
        self.assertEqual((job["source"], job["external_id"]), ("Bundesagentur", "10001-1000123-S"))
        self.assertEqual(job["location"], "90402 Nürnberg")

    def test_blocked_page_uses_built_in_browser(self):
        from urllib.error import HTTPError

        def blocked(url, **_):
            raise HTTPError(url, 403, "Forbidden", {}, None)
        opened = []
        job = link.job_from_url("https://de.indeed.example/viewjob?jk=1", fetch_page=blocked,
                                browser=lambda url: opened.append(url) or JSON_LD_PAGE)
        self.assertEqual(opened, ["https://de.indeed.example/viewjob?jk=1"])
        self.assertEqual(job["company"], "Opal Systeme GmbH")
        with self.assertRaisesRegex(ValueError, "sperrt Abrufe"):          # ohne Browser: klare Meldung
            link.job_from_url("https://de.indeed.example/viewjob?jk=1", fetch_page=blocked)
        # JavaScript-Seite: erst der Browser liefert die fertige Anzeige
        job = link.job_from_url("https://spa.example/1", fetch_page=lambda *_a, **_k: "<div id=app></div>",
                                browser=lambda url: JSON_LD_PAGE)
        self.assertEqual(job["title"], "Linux-Administrator (m/w/d)")

    def test_bad_links_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "vollständigen Link"):
            link.job_from_url("opal.example/jobs")
        with self.assertRaisesRegex(ValueError, "erst im Browser"):         # JavaScript-Seite ohne Text
            link.job_from_url("https://spa.example/", fetch_page=lambda *_a, **_k: "<html><div id=app></div></html>")
        with self.assertRaisesRegex(ValueError, "nicht sicher erkennen"):
            link.job_from_url("https://x.example/", fetch_page=lambda *_a, **_k: "<html><p>" + "x " * 150 + "</p></html>")


class ApplyFromLinkTests(unittest.TestCase):
    def test_link_becomes_application_in_queue(self):
        store = temp_store()
        service = Service(store, fetch=FakeNet())
        service.web = {"fetch": lambda url, **_: JSON_LD_PAGE, "search": lambda *_a, **_k: [],
                       "osm": lambda *_a, **_k: None}
        steps = []
        job_id = service.apply_from_link("https://opal.example/jobs/1", steps.append)
        job = get_job(store.snapshot(), job_id)
        self.assertEqual(job["status"], QUEUE_STATE)                        # wartet auf Freigabe, nie gesendet
        self.assertTrue(job["draft"].strip())
        self.assertIsNotNone(job["review"])
        self.assertEqual(job["recipient"], "jobs@opal.example")             # Vorschlag aus der Anzeige …
        self.assertFalse(job["recipient_confirmed"])                         # … aber noch nicht bestätigt
        self.assertEqual(job["source"], "Link")
        self.assertTrue(steps)
        # derselbe Link erneut: keine doppelte Stelle
        self.assertEqual(service.apply_from_link("https://opal.example/jobs/1"), job_id)
        self.assertEqual(sum(j["id"] == job_id for j in store.snapshot()["jobs"]), 1)


if __name__ == "__main__":
    unittest.main()

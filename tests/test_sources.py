"""Stellensuche: Bundesagentur, Arbeitnow, Filter und Ausfalltoleranz."""

import unittest

from jobpilot import sources
from tests.helpers import FakeNet


class SourceTests(unittest.TestCase):
    def test_bundesagentur_search_and_details(self):
        net = FakeNet()
        criteria = {"terms": "Fachinformatiker", "location": "Nürnberg", "radius": 20, "sources": ["ba"],
                    "pages": 2, "excluded": "Nachtschicht"}
        jobs, scanned, notes = sources.search_jobs(criteria, fetch=net)
        self.assertEqual(scanned, 2)
        self.assertEqual([j["company"] for j in jobs], ["Opal GmbH"])   # Ausschlussbegriff greift
        job = jobs[0]
        self.assertEqual(job["location"], "90408 Nürnberg")
        self.assertEqual(job["distance_km"], 4)
        self.assertFalse(job["description_loaded"])
        self.assertIn("jobdetail/10000-1", job["url"])                 # Fallback-Link zur BA
        self.assertIn("umkreis=20", net.calls[0])
        text = sources.ba_details(job["external_id"], fetch=net)
        self.assertIn("jobs@opal.example", text)

    def test_server_matched_sources_skip_local_term_check(self):
        job = sources.make_job("Systemadministrator", "Firma", "Nürnberg", "", source="Bundesagentur")
        criteria = {"terms": "Fachinformatiker", "location": "Fürth"}
        self.assertEqual(sources.eligibility(job, criteria), [])
        self.assertTrue(sources.eligibility(dict(job, source="Arbeitnow"), criteria))

    def test_one_failing_source_does_not_stop_others(self):
        criteria = {"terms": "Python", "location": "", "sources": ["ba", "arbeitnow"], "pages": 1}
        jobs, _, notes = sources.search_jobs(criteria, fetch=FakeNet(fail_ba=True))
        self.assertEqual([j["company"] for j in jobs], ["Remote Ltd"])
        self.assertTrue(any("Fehler" in note for note in notes))

    def test_all_sources_failing_raises(self):
        with self.assertRaises(ValueError):
            sources.search_jobs({"terms": "x", "sources": ["ba"], "pages": 1}, fetch=FakeNet(fail_ba=True))

    def test_word_boundaries(self):
        self.assertFalse(sources.has_term("JavaScript Entwickler", "java"))
        self.assertTrue(sources.has_term("Java-Entwickler", "java"))


if __name__ == "__main__":
    unittest.main()

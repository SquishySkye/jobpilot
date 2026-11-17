"""Firmenname: Platzhalter wie „siehe Beschreibung“ nie im Anschreiben oder in Dateinamen."""

import json
import unittest
from unittest import mock

from jobpilot import firma
from jobpilot.service import Service, folder_name
from jobpilot.storage import get_job
from tests.helpers import FakeNet, temp_store

LOXONE_AD = ("LOXONE\n\nWir suchen ab sofort\n\nDann bist du bei Loxone genau richtig! "
             "Als Head of Software Development bei Loxone führst du ein Team.")


def ai_answer(name):
    """Ersatz für Ollama, der als Firma immer `name` vorschlägt (Jobbörsen-Aufrufe wie FakeNet)."""
    net = FakeNet()

    def fetch(url, payload=None, **kwargs):
        if url.endswith("/api/generate") and "Stellenanzeige" in (payload or {}).get("system", ""):
            return {"done": True, "response": json.dumps({"firma": name, "beleg": ""})}
        return net(url, payload, **kwargs)
    return fetch


class FirmaTests(unittest.TestCase):
    def test_placeholders(self):
        for name in ("siehe Beschreibung", "Siehe Stellenbeschreibung", "", "  ", "anonym", "k.A.", "Arbeitgeber"):
            self.assertTrue(firma.is_placeholder(name), name)
        for name in ("Loxone", "BORA Vertriebs GmbH", "Ocilion IPTV Technologies GmbH", "IVM"):
            self.assertFalse(firma.is_placeholder(name), name)

    def test_name_is_taken_literally_and_prefers_normal_spelling(self):
        self.assertEqual(firma.literal_form("LOXONE", LOXONE_AD), "Loxone")    # nicht die Überschrift in Großbuchstaben
        self.assertEqual(firma.literal_form("Erfundene AG", LOXONE_AD), "")    # steht nicht in der Anzeige
        self.assertEqual(firma.literal_form("Lox", LOXONE_AD), "")             # nur ganze Wörter
        # nur in einer Adresse klein geschrieben: wie ein Name bzw. eine Abkürzung schreiben
        self.assertEqual(firma.literal_form("fronius", "Bewerbung an jobs@fronius.com"), "Fronius")
        self.assertEqual(firma.literal_form("ivm", "Mehr auf www.ivm.at"), "IVM")
        self.assertEqual(firma.literal_form("BORA", "BORA sucht dich. BORA wächst."), "BORA")

    def test_service_replaces_placeholder_from_ad_text(self):
        store = temp_store()
        service = Service(store, fetch=ai_answer("LOXONE"))
        job_id = service.add_manual("Teamlead Software Development", "siehe Beschreibung", "Wien", LOXONE_AD)
        self.assertEqual(service.ensure_company(job_id), "Loxone")
        job = get_job(store.snapshot(), job_id)
        self.assertEqual((job["company"], job["company_raw"], job["company_source"]),
                         ("Loxone", "siehe Beschreibung", "Anzeige"))
        self.assertRegex(folder_name(job), r"^\d{8}-\d{6}_Loxone_Teamlead_Software_Development$")

    def test_works_without_injected_network(self):
        # Normalbetrieb: Service ohne fetch ruft from_text ohne Netzwerk-Parameter auf
        store = temp_store()
        service = Service(store)
        job_id = service.add_manual("Admin", "siehe Beschreibung", "Wien", LOXONE_AD)
        with mock.patch("jobpilot.sources.request_json", ai_answer("Loxone")):
            self.assertEqual(service.ensure_company(job_id), "Loxone")

    def test_without_real_name_nothing_is_written_or_exported(self):
        store = temp_store()
        service = Service(store, fetch=ai_answer("Erfundene AG"))     # KI rät etwas, das nicht im Text steht
        job_id = service.add_manual("Admin", "siehe Beschreibung", "Wien", "Wir suchen Verstärkung im Linux-Team.")
        with self.assertRaisesRegex(ValueError, "Firmenname fehlt"):
            service.prepare(job_id)
        self.assertEqual(get_job(store.snapshot(), job_id)["company"], "siehe Beschreibung")
        service.set_company(job_id, "Alpen IT GmbH")                  # von Hand eingetragen
        service.prepare(job_id)
        job = get_job(store.snapshot(), job_id)
        self.assertIn("Alpen IT GmbH", job["draft"])
        self.assertEqual(job["company_source"], "Manuell")
        with self.assertRaises(ValueError):
            service.set_company(job_id, "siehe Beschreibung")


if __name__ == "__main__":
    unittest.main()

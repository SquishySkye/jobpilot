"""Arbeitsablauf: Freigabe- und Vollautomatik-Modus, Versand, Dublettenschutz, Tageslimit."""

import unittest
from unittest import mock

from jobpilot.service import PORTAL_STATE, QUEUE_STATE, Service, draft_is_stale
from jobpilot.storage import get_job
from tests.helpers import FakeNet, FakeSMTP, temp_store


def service_for(store, net=None):
    service = Service(store, fetch=net or FakeNet())
    service.password = "geheim"
    return service


class ServiceTests(unittest.TestCase):
    def setUp(self):
        FakeSMTP.sent = []

    def test_approval_mode_queues_instead_of_sending(self):
        store = temp_store(settings={"auto_enabled": True, "send_mode": "approval"})
        service = service_for(store)
        message = service.cycle()
        jobs = store.snapshot()["jobs"]
        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job["status"], QUEUE_STATE)
        self.assertTrue(job["draft"])
        self.assertEqual(job["recipient"], "jobs@opal.example")   # vorgeschlagen …
        self.assertFalse(job["recipient_confirmed"])                # … aber nicht bestätigt
        self.assertEqual(FakeSMTP.sent, [])
        self.assertIn("1 zur Freigabe", message)

    def test_automatic_mode_sends_clear_cases_with_pdf(self):
        store = temp_store(settings={"auto_enabled": True, "send_mode": "automatic", "template_confirmed": True})
        service = service_for(store)
        original = service._deliver

        def deliver(data, job, message, day, smtp_factory):
            return original(data, job, message, day, FakeSMTP)
        service._deliver = deliver
        service.cycle()
        job = store.snapshot()["jobs"][0]
        self.assertEqual(job["status"], "Gesendet")
        self.assertEqual(len(FakeSMTP.sent), 1)
        mail = FakeSMTP.sent[0]
        names = [part.get_filename() for part in mail.iter_attachments()]
        self.assertTrue(any(name.endswith(".pdf") for name in names))
        self.assertIn("anbei sende ich Ihnen", mail.get_body().get_content())

    def test_automatic_mode_queues_when_gaps_exist(self):
        store = temp_store(settings={"auto_enabled": True, "send_mode": "automatic", "template_confirmed": True})
        service = service_for(store, FakeNet(gaps=["Kein Abschluss belegt"]))
        service.cycle()
        self.assertEqual(store.snapshot()["jobs"][0]["status"], QUEUE_STATE)
        self.assertEqual(FakeSMTP.sent, [])

    def test_excluded_term_in_loaded_description_stops_automation(self):
        store = temp_store(settings={"auto_enabled": True}, search={"excluded": "Nachtschicht, Linux-Betrieb"})
        service_for(store).cycle()
        self.assertNotEqual(store.snapshot()["jobs"][0]["status"], QUEUE_STATE)

    def test_low_score_is_neither_queued_nor_sent(self):
        store = temp_store(settings={"auto_enabled": True, "min_score": 75})
        service_for(store, FakeNet(score=40)).cycle()
        self.assertEqual(store.snapshot()["jobs"][0]["status"], "Bewertet")

    def test_manual_send_requires_approval_and_blocks_duplicates(self):
        store = temp_store()
        service = service_for(store)
        service.search()
        job_id = store.snapshot()["jobs"][0]["id"]
        service.prepare(job_id)
        store.change(lambda d: get_job(d, job_id).update(recipient="jobs@opal.example", recipient_confirmed=True))
        with self.assertRaises(ValueError):
            service.send(job_id, smtp_factory=FakeSMTP)                   # noch nicht freigegeben
        store.change(lambda d: get_job(d, job_id).update(draft_approved=True))
        service.send(job_id, smtp_factory=FakeSMTP)
        self.assertEqual(len(FakeSMTP.sent), 1)
        with self.assertRaises(ValueError):
            service.send(job_id, smtp_factory=FakeSMTP)                   # kein zweites Mal
        duplicate = service.add_manual("Fachinformatiker Systemintegration (m/w/d)", "Opal GmbH", "Fürth", "Linux")
        with self.assertRaises(ValueError):
            service.mark_portal(duplicate)                                # gleiche Firma + Position

    def test_yes_sends_by_mail_or_opens_portal(self):
        store = temp_store()
        service = service_for(store)
        service.search()
        mail_job = store.snapshot()["jobs"][0]["id"]
        portal_job = service.add_manual("Admin", "Portal GmbH", "Nürnberg", "Linux-Betrieb")
        for job_id in (mail_job, portal_job):
            service.prepare(job_id)
        with self.assertRaisesRegex(ValueError, "Anschrift"):            # ohne Straße keine Freigabe
            service.approve(portal_job)
        service.set_address(portal_job, "Portalweg 3", "90402 Nürnberg")
        store.change(lambda d: get_job(d, mail_job).update(recipient="jobs@opal.example"))
        store.change(lambda d: get_job(d, portal_job).update(recipient="", email_candidates=[],
                                                            url="https://firma.example/karriere"))
        result = service.approve(mail_job, smtp_factory=FakeSMTP)        # mit Adresse: sofort senden
        self.assertEqual(result["route"], "email")
        self.assertEqual(len(FakeSMTP.sent), 1)
        result = service.approve(portal_job)                              # nur Portal: Mappe + Link
        self.assertEqual(result["route"], "portal")
        self.assertEqual(result["url"], "https://firma.example/karriere")
        self.assertTrue(result["files"][1].is_file())
        self.assertEqual(get_job(store.snapshot(), portal_job)["status"], PORTAL_STATE)
        service.mark_portal(portal_job)                                   # "Abgeschickt"
        self.assertEqual(get_job(store.snapshot(), portal_job)["status"], "Beworben (Portal)")

    def test_changed_template_replaces_old_draft_before_yes(self):
        # Fehlerfall des Nutzers: Vorlage auf "drei Jahre" korrigiert, Freigabe enthielt noch
        # Entwürfe mit "vier Jahre" – die dürfen weder gesendet noch exportiert werden
        store = temp_store()
        service = service_for(store)
        service.search()
        job_id = store.snapshot()["jobs"][0]["id"]
        store.change(lambda d: d.update(template="Bei {firma} als {stelle}: vier Jahre Erfahrung."))
        service.prepare(job_id)
        service.set_address(job_id, "Opalweg 1", "90402 Nürnberg")
        store.change(lambda d: get_job(d, job_id).update(recipient="jobs@opal.example", status=QUEUE_STATE))
        store.change(lambda d: d.update(template="Bei {firma} als {stelle}: drei Jahre Erfahrung."))
        result = service.approve(job_id, smtp_factory=FakeSMTP)          # erst neu erstellen, nicht senden
        self.assertEqual(result["route"], "refreshed")
        self.assertEqual(FakeSMTP.sent, [])
        job = get_job(store.snapshot(), job_id)
        self.assertIn("drei Jahre", job["draft"])
        self.assertEqual(job["status"], QUEUE_STATE)
        result = service.approve(job_id, smtp_factory=FakeSMTP)          # zweites "Ja": jetzt senden
        self.assertEqual(result["route"], "email")
        self.assertIn("drei Jahre", FakeSMTP.sent[0].as_string() + job["draft"])

    def test_saving_does_not_mark_old_draft_as_current(self):
        # So kam der alte Text damals durch: Speichern vor dem Senden stempelte ihn als aktuell ab
        store = temp_store()
        service = service_for(store)
        service.search()
        job_id = store.snapshot()["jobs"][0]["id"]
        service.prepare(job_id)
        store.change(lambda d: d.update(template=d["template"] + "\nKorrigierter Satz."))
        service.save_draft(job_id, None, approved=True, recipient="jobs@opal.example", recipient_confirmed=True)
        data = store.snapshot()
        self.assertTrue(draft_is_stale(data, get_job(data, job_id)))     # bleibt veraltet
        service.save_draft(job_id, "Von Hand korrigiert", approved=True, recipient="jobs@opal.example",
                           recipient_confirmed=True)
        data = store.snapshot()
        job = get_job(data, job_id)
        self.assertFalse(draft_is_stale(data, job))                       # echte Änderung zählt
        self.assertEqual(job["draft_kind"], "Manuell")

    def test_new_application_upload_updates_template_and_drafts(self):
        # Korrektur nur in der hochgeladenen Bewerbung: muss trotzdem in den Entwürfen ankommen
        store = temp_store()
        service = service_for(store)
        service.search()
        job_id = store.snapshot()["jobs"][0]["id"]
        store.change(lambda d: d.update(template="Brief: vier Jahre Erfahrung."))
        service.prepare(job_id, ai=True)
        source = store.directory / "Bewerbung.pdf"
        source.write_bytes(b"%PDF-1.4")
        info = {"roles": ["letter"], "letter_text": "Brief: drei Jahre Erfahrung.", "problems": []}
        with mock.patch("jobpilot.vorlage.analyze", return_value=info):
            service.import_application(source)
        data = store.snapshot()
        self.assertEqual(data["template"], "Brief: drei Jahre Erfahrung.")
        self.assertTrue(draft_is_stale(data, get_job(data, job_id)))

    def test_hand_edited_old_draft_is_not_overwritten(self):
        store = temp_store()
        service = service_for(store)
        service.search()
        job_id = store.snapshot()["jobs"][0]["id"]
        service.prepare(job_id)
        store.change(lambda d: get_job(d, job_id).update(draft="Mein eigener Text", draft_kind="Manuell"))
        store.change(lambda d: d.update(template=d["template"] + "\nNeuer Satz."))
        with self.assertRaisesRegex(ValueError, "von Hand"):
            service.preview(job_id)
        self.assertEqual(get_job(store.snapshot(), job_id)["draft"], "Mein eigener Text")

    def test_mail_preview_matches_what_would_be_sent(self):
        store = temp_store()
        service = service_for(store)
        service.search()
        job_id = store.snapshot()["jobs"][0]["id"]
        service.prepare(job_id)
        store.change(lambda d: get_job(d, job_id).update(recipient="jobs@opal.example"))
        mail = service.mail_preview(job_id)
        self.assertEqual(mail["to"], "jobs@opal.example")
        self.assertTrue(mail["subject"].startswith("Bewerbung als "))
        self.assertIn("Mit freundlichen Grüßen", mail["body"])
        self.assertTrue(mail["attachments"] and mail["attachments"][0][0].endswith(".pdf"))
        self.assertEqual(FakeSMTP.sent, [])                               # nichts verschickt

    def test_queue_preview_shows_letter_page(self):
        store = temp_store()
        service = service_for(store)
        service.search()
        job_id = store.snapshot()["jobs"][0]["id"]
        service.prepare(job_id)
        picture = service.queue_preview(job_id)
        self.assertTrue(picture.is_file() and picture.stat().st_size > 1000)
        self.assertEqual(service.queue_preview(job_id), picture)          # zwischengespeichert

    def test_one_failing_job_does_not_stop_the_cycle(self):
        store = temp_store(settings={"auto_enabled": True})
        service = service_for(store)
        service.search()
        second = service.add_manual("Fachinformatiker Admin", "Zweite GmbH", "Nürnberg", "Linux-Betrieb im Team")
        store.change(lambda d: get_job(d, second).update(seen_at=d["last_search"]))
        calls = []
        original = service.review

        def flaky(job_id):                         # erste Bewertung scheitert (z. B. Ollama-Fehler)
            calls.append(job_id)
            if len(calls) == 1:
                raise ValueError("Die KI-Antwort ist unvollständig.")
            return original(job_id)
        service.review = flaky
        message = service.cycle(search=False)              # Nachlauf: Suche ist schon gelaufen
        self.assertIn("1 übersprungen", message)
        self.assertEqual(len(calls), 2)                                    # zweite Stelle trotzdem geprüft
        self.assertIn("übersprungen", store.snapshot()["history"][-2]["message"])

    def test_daily_limit(self):
        store = temp_store(settings={"daily_limit": 1})
        service = service_for(store)
        first = service.add_manual("Stelle A", "Firma A", "Nürnberg", "Linux")
        second = service.add_manual("Stelle B", "Firma B", "Nürnberg", "Linux")
        service.mark_portal(first)
        service.prepare(second)
        store.change(lambda d: get_job(d, second).update(recipient="a@b.de", recipient_confirmed=True,
                                                          draft_approved=True))
        with self.assertRaisesRegex(ValueError, "Tageslimit"):
            service.send(second, smtp_factory=FakeSMTP)

    def test_export_writes_text_and_pdf(self):
        store = temp_store()
        service = service_for(store)
        job_id = service.add_manual("Stelle", "Firma GmbH", "Nürnberg", "Linux")
        service.prepare(job_id)
        with self.assertRaisesRegex(ValueError, "Anschrift"):            # ohne Straße kein Export
            service.export(job_id)
        with self.assertRaisesRegex(ValueError, "PLZ und Ort"):          # ohne PLZ wird abgelehnt
            service.set_address(job_id, "Musterweg 5", "Nürnberg")
        with self.assertRaisesRegex(ValueError, "Straße"):
            service.set_address(job_id, "", "90402 Nürnberg")
        # von Hand gilt die Schreibweise der Nutzerin/des Nutzers (klein, ohne Hausnummer, "D-")
        service.set_address(job_id, "industriepark tor 3 a", "D-90402, Nürnberg")
        self.assertEqual(get_job(store.snapshot(), job_id)["address"]["postcode"], "90402")
        text, pdf, *single = service.export(job_id)
        self.assertTrue(text.read_text().startswith("Sehr geehrte"))
        self.assertEqual(pdf.read_bytes()[:5], b"%PDF-")
        # ohne weitere Unterlagen gibt es als Einzeldatei nur das Anschreiben
        self.assertEqual([path.name for path in single], ["Anschreiben_Max_Muster_Firma_GmbH.pdf"])
        # Ordner: Zeit, Firma, Stellentitel – nie „siehe Beschreibung“
        self.assertRegex(pdf.parent.name, r"^\d{8}-\d{6}_Firma_GmbH_Stelle$")


if __name__ == "__main__":
    unittest.main()

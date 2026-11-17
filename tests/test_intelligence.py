"""KI-Bausteine: Vorlagen-Platzhalter und Prüfung der KI-Belege."""

import json
import unittest

from jobpilot import intelligence
from jobpilot.sources import make_job
from tests.helpers import PROFILE


class IntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.job = make_job("Admin", "Firma", "Nürnberg", "Betrieb von Linux-Servern im Team.")

    def test_template_placeholders(self):
        text = intelligence.render_template("{firma}/{stelle}/{name}/{wohnort}", PROFILE, self.job)
        self.assertEqual(text, "Firma/Admin/Max Muster/90402 Nürnberg")
        with self.assertRaises(ValueError):
            intelligence.render_template("{gehalt}", PROFILE, self.job)

    def test_unverifiable_evidence_is_flagged(self):
        def fake(url, payload=None, timeout=30, headers=None):
            return {"done": True, "response": json.dumps({
                "score": 90, "summary": "ok", "strengths": [], "gaps": [], "uncertainties": [],
                "evidence": [{"profile_quote": "erfundenes Zitat", "job_quote": "Linux-Servern"}]})}
        result = intelligence.review_job(PROFILE, self.job, {}, "gemma3:4b", fetch=fake)
        self.assertEqual(result["evidence"], [])
        self.assertTrue(result["uncertainties"])

    def test_fingerprint_ignores_contact_details(self):
        changed = dict(PROFILE, phone="0000")
        self.assertEqual(intelligence.context_fingerprint(PROFILE, self.job),
                         intelligence.context_fingerprint(changed, self.job))
        self.assertNotEqual(intelligence.context_fingerprint(PROFILE, self.job),
                            intelligence.context_fingerprint(dict(PROFILE, skills="Java"), self.job))


if __name__ == "__main__":
    unittest.main()


LETTER = ("Sehr geehrte Damen und Herren,\n\nmit Interesse habe ich Ihre Anzeige der Alt GmbH gelesen. "
          "Seit drei Jahren betreue ich Linux-Server und automatisiere Abläufe mit Python.\n\n"
          "Über eine Einladung freue ich mich.\n\nMit freundlichen Grüßen\nMax Muster")


class AdaptLetterTests(unittest.TestCase):
    def setUp(self):
        self.job = make_job("Admin", "Neue Firma GmbH", "Nürnberg", "Betrieb von Linux-Servern im Team.")

    def answer(self, *texts):
        """Ersatz für Ollama: liefert der Reihe nach die angegebenen Antworten."""
        replies = list(texts)
        return lambda url, payload=None, **_: {"done": True, "response": replies.pop(0)}

    def test_small_changes_are_accepted_and_old_company_removed(self):
        reply = {"anrede": "Sehr geehrte Frau Berger,", "alte_firma": "Alt GmbH", "alte_stelle": "",
                 "aenderungen": [{"original": "Über eine Einladung freue ich mich.",
                                  "neu": "Über eine Einladung als Admin freue ich mich."}]}
        text = intelligence.adapt_letter(LETTER, PROFILE, self.job, "m", fetch=self.answer(json.dumps(reply)))
        self.assertIn("Neue Firma GmbH", text)
        self.assertNotIn("Alt GmbH", text)
        self.assertTrue(text.startswith("Sehr geehrte Frau Berger,"))
        self.assertIn("Einladung als Admin", text)
        self.assertIn("Seit drei Jahren betreue ich Linux-Server", text)    # Rest unverändert

    def test_invented_or_rewritten_sentences_are_ignored(self):
        reply = {"anrede": "Hallo du,", "alte_firma": "Erfundene AG", "alte_stelle": "",
                 "aenderungen": [{"original": "Diesen Satz gibt es nicht.", "neu": "Egal."},
                                 {"original": "Über eine Einladung freue ich mich.", "neu": "Ich bin super. " * 20}]}
        text = intelligence.adapt_letter(LETTER, PROFILE, self.job, "m", fetch=self.answer(json.dumps(reply)))
        self.assertIn("Über eine Einladung freue ich mich.", text)          # zu langer Ersatz verworfen
        self.assertTrue(text.startswith("Sehr geehrte Damen und Herren,"))   # ungültige Anrede verworfen
        self.assertIn("Neue Firma GmbH", text)                              # Rückfall: Firmenname mit GmbH erkannt
        self.assertNotIn("Alt GmbH", text)

    def test_mere_rewording_is_ignored(self):
        reply = {"anrede": "", "alte_firma": "Alt GmbH", "alte_stelle": "", "aenderungen": [
            {"original": "Über eine Einladung freue ich mich.", "neu": "Über eine Einladung würde ich mich freuen."}]}
        text = intelligence.adapt_letter(LETTER, PROFILE, self.job, "m", fetch=self.answer(json.dumps(reply)))
        self.assertIn("Über eine Einladung freue ich mich.", text)          # kein Bezug zur Stelle: bleibt

    def test_ai_may_not_change_numbers(self):
        # "drei Jahre" aus der Vorlage darf nie zu "vier Jahre" werden, auch wenn der Satz sonst passt
        reply = {"anrede": "", "alte_firma": "Alt GmbH", "alte_stelle": "", "aenderungen": [
            {"original": "Seit drei Jahren betreue ich Linux-Server und automatisiere Abläufe mit Python.",
             "neu": "Seit vier Jahren betreue ich als Admin Linux-Server und automatisiere Abläufe mit Python."}]}
        text = intelligence.adapt_letter(LETTER, PROFILE, self.job, "m", fetch=self.answer(json.dumps(reply)))
        self.assertIn("Seit drei Jahren betreue ich Linux-Server", text)
        self.assertNotIn("vier", text)

    def test_without_ai_letter_still_gets_new_company(self):
        def offline(url, payload=None, **_):
            raise OSError("Ollama aus")
        text = intelligence.adapt_letter(LETTER, PROFILE, self.job, "m", fetch=offline)
        self.assertIn("Neue Firma GmbH", text)
        self.assertNotIn("Alt GmbH", text)


class ReplyDraftTests(unittest.TestCase):
    def test_own_name_salutation_and_comma_are_fixed(self):
        answer = "Sehr geehrte Frau Muster,\n\nvielen Dank für Ihre Rückmeldung.\n\nMit freundlichen Grüßen,\nMax Muster"
        text = intelligence.reply_draft({"kind": "Absage", "text": "Leider nein."}, {"title": "Admin", "company": "X"},
                                        PROFILE, "m", fetch=lambda *a, **k: {"done": True, "response": answer})
        self.assertTrue(text.startswith("Sehr geehrte Damen und Herren,"))
        self.assertIn("Mit freundlichen Grüßen\nMax Muster", text)

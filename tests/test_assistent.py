"""Tests für die Assistentin: Regeln ohne KI, KI-Antworten mit Attrappe, Tagesplan, Nachfassen."""

from datetime import date
import json
import unittest

from jobpilot.assistent import Assistent
from jobpilot.service import Service
from jobpilot.sources import make_job

from .helpers import temp_store

TODAY = date(2026, 11, 17)


def job(title, company, status="Neu", score=None, **extra):
    entry = make_job(title, company, "Nürnberg", "Beschreibung " * 40, source="Manuell")
    entry.update(status=status, **extra)
    if score is not None:
        entry["review"] = {"score": score, "summary": "", "model": "test"}
    return entry


class FakeModel:
    """Ersatz für Ollama: gibt die vorgegebene Antwort zurück und merkt sich den Auftrag."""

    def __init__(self, answer=None, error=None):
        self.answer, self.error, self.calls = answer, error, []

    def __call__(self, model, system, prompt, schema=None):
        self.calls.append(prompt)
        if self.error:
            raise self.error
        return json.dumps(self.answer)


class AssistentTests(unittest.TestCase):
    def make(self, jobs=(), model=None, **changes):
        store = temp_store(**changes)
        store.change(lambda data: data["jobs"].extend(jobs))
        self.model = model or FakeModel({"antwort": "Unbenutzt", "aktion": "keine"})
        return Assistent(Service(store, fetch=lambda *a, **k: {}), self.model, today=lambda: TODAY)

    def test_rules_need_no_model(self):
        helper = self.make([job("Admin", "Queue AG", status="Zur Freigabe")])
        answer = helper.ask("Was wartet in der Freigabe?")
        self.assertIn("1 Bewerbung wartet", answer.text)
        self.assertEqual(answer.aktionen[0].typ, "page")
        self.assertTrue(answer.aktionen[0].sofort)
        self.assertEqual(helper.ask("Bitte such neue Stellen").aktionen[0].typ, "search")
        self.assertEqual(self.model.calls, [])

    def test_free_question_uses_model_with_facts(self):
        model = FakeModel({"antwort": "Die Stelle bei Beta passt am besten.", "aktion": "anschreiben", "nr": 1})
        helper = self.make([job("Dev", "Alpha", score=60), job("Dev", "Beta", score=90)], model)
        answer = helper.ask("Welche Stelle würdest du nehmen?")
        self.assertEqual(answer.quelle, "ki")
        self.assertEqual(answer.aktionen[0].typ, "prepare")
        best = [j for j in helper.store.snapshot()["jobs"] if j["company"] == "Beta"][0]
        self.assertEqual(answer.aktionen[0].ziel, best["id"])
        self.assertIn('"passung": 90', model.calls[0])

    def test_model_numbers_outside_list_are_ignored(self):
        model = FakeModel({"antwort": "Nimm Nummer 9.", "aktion": "stelle_zeigen", "nr": 9})
        helper = self.make([job("Dev", "Alpha", score=60)], model)
        self.assertEqual(helper.ask("Welche passt?").aktionen, [])

    def test_model_failure_gives_friendly_answer(self):
        helper = self.make(model=FakeModel(error=ConnectionError("Ollama aus")))
        answer = helper.ask("Erklär mir die Welt")
        self.assertEqual(answer.quelle, "fehler")
        self.assertIn("Tagesplan", answer.text)

    def test_day_plan_lists_queue_best_job_and_follow_up(self):
        old = job("Support", "Alt GmbH", status="Gesendet", send_day="2026-10-20", outcome="Offen")
        helper = self.make([job("Admin", "Queue AG", status="Zur Freigabe"), job("Dev", "Top AG", score=95), old])
        plan = helper.tagesplan()
        self.assertIn("1 fertige Bewerbung wartet", plan.text)
        self.assertIn("Top AG", plan.text)
        self.assertIn("Alt GmbH", plan.text)
        self.assertIn("follow_up", [a.typ for a in plan.aktionen])

    def test_follow_up_draft_and_marker(self):
        old = job("Support", "Alt GmbH", status="Gesendet", send_day="2026-01-05", outcome="Offen")
        helper = self.make([old], profile={"country": "AT"})
        draft = helper.nachfassen(old["id"])
        self.assertIn("am 5. Jänner", draft.text)
        self.assertIn("Mit freundlichen Grüßen", draft.text)
        self.assertEqual(draft.aktionen[0].typ, "followed")
        helper.nachgefasst(old["id"])
        self.assertEqual(helper.nachfassen_kandidaten(helper.store.snapshot()), [])

    def test_interview_practice_falls_back_to_standard_questions(self):
        target = job("Dev", "Siemens AG", score=80, salary={"amount": 3000.0, "period": "Monat",
                                                            "text": "", "overpay": False})
        helper = self.make([target], FakeModel(error=ValueError("kein Modell")))
        answer = helper.ask("Ich will das Vorstellungsgespräch bei Siemens üben")
        self.assertIn("Erzählen Sie etwas über sich", answer.text)
        self.assertIn("3.000 € brutto/Monat", answer.text)

    def test_salary_question_without_data_mentions_austrian_rule(self):
        helper = self.make(profile={"country": "AT"})
        self.assertIn("Mindestgehalt", helper.ask("Was verdiene ich da?").text)
        self.assertIn("Servus", helper.ask("Hallo!").text)


if __name__ == "__main__":
    unittest.main()

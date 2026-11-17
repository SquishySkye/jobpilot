"""Vorstellungsgespräche automatisch abstimmen: Fakten, freie Zeiten, Entscheidung, ganzer Ablauf."""

from datetime import date, datetime, timedelta
import unittest

from jobpilot import termine
from jobpilot.service import Service
from jobpilot.storage import get_job
from tests.helpers import FakeNet, FakeSMTP, temp_store
from tests.test_postfach import FakeIMAP, mail

ZONE = termine.ZONE
PREFS = dict(termine.DEFAULT_PREFS, travel_mode="fixed", travel_fixed=30)


def weekday_ahead(days: int, hour: int = 10) -> datetime:
    """Nächster Werktag in mindestens `days` Tagen, volle Stunde."""
    day = date.today() + timedelta(days=days)
    while day.weekday() > 4:
        day += timedelta(days=1)
    return datetime(day.year, day.month, day.day, hour, tzinfo=ZONE)


def german(moment: datetime) -> str:
    return f"{moment.day}.{moment.month}.{moment.year} um {moment:%H:%M} Uhr"


class FakeCalendar:
    """Simulierter Google Kalender: merkt sich Einträge, belegte Zeiten frei vorgebbar."""

    def __init__(self, busy=()):
        self.events, self.extra_busy, self.counter = {}, list(busy), 0

    def busy(self, start, end):
        own = [(_e["start"], _e["end"]) for _e in self.events.values()]
        return self.extra_busy + own

    def create(self, summary, start, end, description="", location="", tentative=False):
        self.counter += 1
        event_id = f"e{self.counter}"
        self.events[event_id] = {"summary": summary, "start": start, "end": end, "tentative": tentative,
                                 "description": description}
        return event_id

    def delete(self, event_id):
        self.events.pop(event_id, None)


class LogicTests(unittest.TestCase):
    def test_only_dates_from_the_mail_count(self):
        real, invented = weekday_ahead(10), weekday_ahead(20)
        answer = {"art": "einladung", "termine": [{"start": real.strftime("%Y-%m-%dT%H:%M"), "ende": ""},
                                                  {"start": invented.strftime("%Y-%m-%dT%H:%M"), "ende": ""}],
                  "bitte_vorschlaege": False, "bestaetigter_termin": "", "format": "vor_ort",
                  "adresse": "Hauptstraße 1, Augsburg", "link": "", "ansprechperson": "Frau Berger",
                  "dauer_minuten": 45}
        info = termine.extract({"subject": "Einladung", "text": f"Passt Ihnen der {german(real)}?"}, {}, "m",
                               lambda *a: __import__("json").dumps(answer))
        self.assertEqual([s for s, _ in info["slots"]], [real])               # erfundener Termin verworfen
        self.assertEqual(info["minutes"], 45)

    def test_free_slots_respect_preferences_travel_and_busy(self):
        start = weekday_ahead(3, 0)
        busy = [(start.replace(hour=8), start.replace(hour=11))]
        slots = termine.free_slots(busy, PREFS, travel=30, minutes=60, start_from=start - timedelta(days=1))
        first = slots[0][0]
        self.assertEqual(len({s.date() for s, _ in slots}), 3)               # drei verschiedene Tage
        self.assertTrue(all(s.weekday() < 5 and 9 <= s.hour < 16 for s, _ in slots))
        if first.date() == start.date():                                       # 11 Uhr frei + 2 h Vorlauf
            self.assertGreaterEqual(first.hour, 13)

    def test_decisions(self):
        slot = weekday_ahead(10)
        info = {"art": "einladung", "slots": [(slot, slot + timedelta(hours=1))], "ask": False, "confirmed": None,
                "format": "vor_ort", "address": "", "link": "", "contact": "", "minutes": 0}
        self.assertEqual(termine.decide(info, {}, [], PREFS, 30).action, "accept")
        busy = [(slot - timedelta(minutes=30), slot + timedelta(minutes=10))]   # Anfahrt kollidiert
        plan = termine.decide(info, {}, busy, PREFS, 30)
        self.assertEqual(plan.action, "propose")
        self.assertEqual(len(plan.proposals), 3)
        self.assertEqual(termine.decide(dict(info, art="terminabsage"), {}, [], PREFS, 30).action, "cancel")
        self.assertEqual(termine.decide(info, {"rounds": termine.MAX_ROUNDS}, busy, PREFS, 30).action, "ask_user")
        proposals = [[slot.isoformat(), (slot + timedelta(hours=1)).isoformat()]]
        confirmed = dict(info, art="terminbestaetigung", slots=[], confirmed=slot)
        self.assertEqual(termine.decide(confirmed, {"proposals": proposals}, [], PREFS, 30).action, "confirm")


class ExpiryTests(unittest.TestCase):
    def test_expired_google_token_is_reported_clearly(self):
        from urllib.error import HTTPError

        def http(method, url, **_):
            raise HTTPError(url, 400, "invalid_grant", {}, None)
        calendar = termine.GoogleCalendar("id", "secret", "abgelaufen", http=http)
        with self.assertRaises(termine.CalendarExpired):
            calendar.busy(datetime.now(ZONE), datetime.now(ZONE) + timedelta(days=1))


class FlowTests(unittest.TestCase):
    def setUp(self):
        FakeSMTP.sent = []
        self.net = FakeNet()
        self.store = temp_store(settings={"imap_host": "imap.example", "auto_schedule": True,
                                          "auto_reply_consent": "2026-10-08T00:00:00+02:00",
                                          "confirm_auto_reply": False},
                                profile={"travel_mode": "fixed", "travel_fixed": 30})
        self.service = Service(self.store, fetch=self.net)
        self.service.password = "geheim"
        self.calendar = FakeCalendar()
        self.service.calendar = lambda: self.calendar
        self.service._smtp_send_original = self.service._smtp_send
        self.service._smtp_send = (lambda settings, message, sender, recipients, smtp_factory=None:
                                   self.service._smtp_send_original(settings, message, sender, recipients, FakeSMTP))
        self.service.search()
        self.job_id = self.store.snapshot()["jobs"][0]["id"]
        self.service.prepare(self.job_id)
        self.store.change(lambda d: get_job(d, self.job_id).update(recipient="jobs@opal.example"))
        self.service.approve(self.job_id, smtp_factory=FakeSMTP)
        self.sent_id = get_job(self.store.snapshot(), self.job_id)["message_id"]

    def invite(self, slot, text=None, art="einladung", confirmed=""):
        self.net.extraction = {"art": art, "termine": [] if slot is None else
                               [{"start": slot.strftime("%Y-%m-%dT%H:%M"), "ende": ""}],
                               "bitte_vorschlaege": slot is None, "bestaetigter_termin": confirmed,
                               "format": "vor_ort", "adresse": "", "link": "", "ansprechperson": "",
                               "dauer_minuten": 60}
        body = text or (f"Wir laden Sie zum Vorstellungsgespräch am {german(slot)} ein." if slot else
                        "Wir möchten Sie gern kennenlernen – bitte schlagen Sie Termine vor.")
        imap = FakeIMAP([mail("Laura Berger <l.berger@opal.example>", "Einladung", body, in_reply_to=self.sent_id)])
        return self.service.check_mail(imap_factory=imap, use_ai=False)

    def test_free_slot_is_accepted_and_entered_with_travel(self):
        slot = weekday_ahead(10)
        found = self.invite(slot)
        self.assertIn("zugesagt", found[0]["action"])
        summaries = sorted(event["summary"].split(":")[0] for event in self.calendar.events.values())
        self.assertEqual(summaries, ["Anfahrt", "Rückfahrt", "Vorbereitung", "Vorstellungsgespräch"])
        answer = FakeSMTP.sent[-1]
        self.assertIn("bestätige ich den Termin", answer.get_content())
        self.assertIn("Guten Tag Laura Berger", answer.get_content())

    def test_busy_slot_leads_to_proposals_and_confirmation(self):
        slot = weekday_ahead(10)
        self.calendar.extra_busy = [(slot - timedelta(hours=1), slot + timedelta(hours=2))]
        found = self.invite(slot)
        self.assertIn("vorgeschlagen", found[0]["action"])
        tentative = [e for e in self.calendar.events.values() if e["tentative"]]
        self.assertEqual(len(tentative), 3)
        self.assertIn("folgende Termine vor", FakeSMTP.sent[-1].get_content())
        chosen = tentative[1]["start"]
        found = self.invite(None, text=f"Gern bestätigen wir den {german(chosen)}.", art="terminbestaetigung",
                            confirmed=chosen.strftime("%Y-%m-%dT%H:%M"))
        self.assertIn("eingetragen", found[0]["action"])
        self.assertFalse([e for e in self.calendar.events.values() if e["tentative"]])  # Vormerkungen weg
        self.assertEqual(get_job(self.store.snapshot(), self.job_id)["interview"]["status"], "bestätigt")

    def test_ask_first_then_send_on_approval(self):
        self.store.change(lambda d: d["settings"].update(confirm_auto_reply=True))
        sent_before = len(FakeSMTP.sent)
        found = self.invite(weekday_ahead(10))
        self.assertTrue(found[0]["pending"])
        self.assertEqual(len(FakeSMTP.sent), sent_before)                  # noch nichts gesendet
        self.assertEqual(self.calendar.events, {})                         # und nichts eingetragen
        self.service.approve_pending(self.job_id, calendar=self.calendar)
        self.assertEqual(len(FakeSMTP.sent), sent_before + 1)
        self.assertTrue(self.calendar.events)
        self.assertNotIn("pending_reply", get_job(self.store.snapshot(), self.job_id))

    def test_without_consent_nothing_happens(self):
        self.store.change(lambda d: d["settings"].update(auto_reply_consent=""))
        sent_before = len(FakeSMTP.sent)
        found = self.invite(weekday_ahead(10))
        self.assertEqual(found[0]["action"], "")
        self.assertEqual(len(FakeSMTP.sent), sent_before)
        self.assertEqual(self.calendar.events, {})


if __name__ == "__main__":
    unittest.main()

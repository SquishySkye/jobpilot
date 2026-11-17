"""Tests: Bewerbungsstatistik, XP/Level, Serie, Erfolge und Erinnerung (fortschritt.py)."""

from datetime import date, datetime
import unittest

from jobpilot import fortschritt


def applied(day, route="email", outcome="Offen", replies=()):
    return {"status": "Gesendet" if route == "email" else "Beworben (Portal)", "send_day": day,
            "application_record": {"route": route}, "outcome": outcome, "replies": list(replies)}


class FortschrittTests(unittest.TestCase):
    def test_streak_skips_weekends_and_waits_for_today(self):
        days = {date(2026, 10, 15), date(2026, 10, 16), date(2026, 10, 19)}     # Do, Fr, Mo
        self.assertEqual(fortschritt.streak(days, date(2026, 10, 19)), 3)       # Wochenende unterbricht nicht
        self.assertEqual(fortschritt.streak(days, date(2026, 10, 20)), 3)       # Di: heute noch offen
        self.assertEqual(fortschritt.streak(days, date(2026, 10, 21)), 0)       # Di verpasst
        self.assertEqual(fortschritt.streak(set(), date(2026, 10, 18)), 0)

    def test_levels(self):
        self.assertEqual(fortschritt.level_for(0), (1, 0, 100))
        self.assertEqual(fortschritt.level_for(100), (2, 0, 200))
        self.assertEqual(fortschritt.level_for(350), (3, 50, 300))
        self.assertEqual(fortschritt.rank(5), "Durchstarter")

    def test_summary_xp_goal_and_badges(self):
        reply = {"direction": "in", "kind": "Absage", "date": "2026-10-16T09:00:00+02:00"}
        data = {"settings": {"daily_limit": 5, "daily_goal": 2},
                "jobs": [applied("2026-10-15", outcome="Absage", replies=[reply]),
                         applied("2026-10-19", "portal"), applied("2026-10-19"),
                         {"status": "Zur Freigabe"}]}
        info = fortschritt.summary(data, date(2026, 10, 19))
        # 50 + 10 (Antwort) + 15 (Absage) + 40 + 50 + 30 (Tagesziel am 19.)
        self.assertEqual(info["xp"], 195)
        self.assertEqual((info["today"], info["goal"], info["goal_reached"], info["limit_reached"]), (2, 2, True, False))
        self.assertEqual(info["weeks"][-1]["count"], 2)
        self.assertEqual(info["weeks"][-2]["count"], 1)
        self.assertEqual(info["answer_rate"], 33)
        done = {badge["title"] for badge in info["badges"] if badge["done"]}
        self.assertTrue({"Erste Bewerbung", "Post ist da", "Dickes Fell"} <= done)
        self.assertNotIn("Zehner-Pack", done)

    def test_goal_never_above_limit(self):
        self.assertEqual(fortschritt.daily_goal({"daily_limit": 2, "daily_goal": 5}), 2)
        self.assertEqual(fortschritt.daily_goal({"daily_limit": 4, "daily_goal": 0}), 4)

    def test_reminder(self):
        data = {"settings": {"daily_limit": 3, "daily_goal": 2, "reminder": True, "reminder_hour": 16},
                "jobs": [applied("2026-10-19"), applied("2026-10-20"), {"status": "Zur Freigabe"}]}
        self.assertEqual(fortschritt.reminder(data, datetime(2026, 10, 20, 12)), "")       # zu früh
        text = fortschritt.reminder(data, datetime(2026, 10, 20, 17))
        self.assertIn("Noch 1 Bewerbung", text)
        self.assertIn("1 warten in der Freigabe", text)
        self.assertEqual(fortschritt.reminder(data, datetime(2026, 10, 24, 17)), "")      # Samstag
        data["settings"]["reminded_on"] = "2026-10-20"
        self.assertEqual(fortschritt.reminder(data, datetime(2026, 10, 20, 18)), "")      # schon erinnert
        data["settings"]["reminded_on"] = ""
        self.assertIn("Serie von 2 Tagen läuft heute ab", fortschritt.reminder(
            {**data, "jobs": data["jobs"][:1] + [applied("2026-10-16")]}, datetime(2026, 10, 20, 17)))


if __name__ == "__main__":
    unittest.main()

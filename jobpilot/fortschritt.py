"""Bewerbungsstatistik und "Bewerbungs-Leveling" (wie die Lern-Serie bei Duolingo).

Alles wird aus den gespeicherten Stellen berechnet – es gibt keinen eigenen Punktestand, der
auseinanderlaufen könnte. Gezählt wird jede erfasste Bewerbung (E-Mail gesendet oder über ein
Portal beworben) und jede Antwort darauf.

XP (Erfahrungspunkte):
  Bewerbung per E-Mail 50 · über Portal 40 · Antwort erhalten 10 · Einladung 100 · Zusage 300 ·
  Absage 15 (fürs Dranbleiben) · Tagesziel erreicht 30 je Tag
Level: Level n braucht insgesamt 100 · n·(n−1)/2 XP (Level 2 = 100, Level 3 = 300, Level 4 = 600 …).
Serie: aufeinanderfolgende Werktage (Mo–Fr) mit mindestens einer Bewerbung. Wochenenden
unterbrechen die Serie nicht (eine Bewerbung am Wochenende zählt trotzdem als Tag). Heute zählt,
sobald beworben wurde – vorher ist die Serie noch nicht verloren.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta

XP_EMAIL, XP_PORTAL, XP_REPLY, XP_GOAL = 50, 40, 10, 30
XP_OUTCOME = {"Einladung / Interesse": 100, "Zusage": 300, "Absage": 15}
RANKS = [(1, "Neuling"), (3, "Bewerbungs-Lehrling"), (5, "Durchstarter"), (8, "Profi"),
         (12, "Jobjäger"), (16, "Meister"), (20, "Legende")]
WEEKS = 8                             # so viele Wochen zeigt das Diagramm
APPLIED = {"Gesendet", "Versand läuft", "Versand unklar", "Beworben (Portal)"}   # = service.FINAL_STATES


def _day(job: dict) -> date | None:
    """Tag der Bewerbung (lokal)."""
    if job.get("send_day"):
        try:
            return date.fromisoformat(job["send_day"])
        except ValueError:
            pass
    stamp = job.get("sent_at") or (job.get("application_record") or {}).get("sent_at")
    try:
        return datetime.fromisoformat(stamp).astimezone().date() if stamp else None
    except ValueError:
        return None


def applications(jobs: list[dict]) -> list[dict]:
    return [job for job in jobs if job.get("status") in APPLIED and _day(job)]


def count_on(jobs: list[dict], day: date) -> int:
    """Bewerbungen an diesem Tag – dieselbe Zählung wie das Tageslimit beim Versand."""
    return sum(job.get("status") in APPLIED and job.get("send_day") == day.isoformat() for job in jobs)


def daily_goal(settings: dict) -> int:
    """Tagesziel: eigene Einstellung, höchstens das Tageslimit (0 = so viele wie das Limit)."""
    limit = max(1, int(settings.get("daily_limit", 3)))
    goal = int(settings.get("daily_goal", 0) or limit)
    return max(1, min(goal, limit))


def streak(days: set[date], today: date) -> int:
    """Aktuelle Serie in Werktagen (siehe oben)."""
    count, day = 0, today
    if day not in days:
        day -= timedelta(days=1)            # heute noch offen: Serie zählt bis gestern
    while True:
        if day in days:
            count += 1
        elif day.weekday() < 5:
            break                           # verpasster Werktag beendet die Serie
        day -= timedelta(days=1)
        if count == 0 and (today - day).days > 7:
            break
    return count


def longest_streak(days: set[date]) -> int:
    best = 0
    for day in days:
        best = max(best, streak(days, day))
    return best


def level_for(xp: int) -> tuple[int, int, int]:
    """(Level, XP seit Beginn des Levels, XP bis zum nächsten Level)."""
    level = 1
    while 100 * level * (level + 1) // 2 <= xp:
        level += 1
    start = 100 * level * (level - 1) // 2
    return level, xp - start, 100 * level


def rank(level: int) -> str:
    return [name for minimum, name in RANKS if level >= minimum][-1]


def summary(data: dict, today: date | None = None) -> dict:
    """Alles für die Statistikseite, die Kopfzeile und die Erinnerung."""
    today = today or date.today()
    jobs, settings = data["jobs"], data["settings"]
    applied = applications(jobs)
    per_day = Counter(_day(job) for job in applied)
    goal, limit = daily_goal(settings), max(1, int(settings.get("daily_limit", 3)))

    xp = 0
    for job in applied:
        route = (job.get("application_record") or {}).get("route")
        xp += XP_PORTAL if route == "portal" or job.get("status") == "Beworben (Portal)" else XP_EMAIL
        incoming = [reply for reply in job.get("replies", []) if reply.get("direction") == "in"]
        xp += XP_REPLY * len(incoming)
        xp += XP_OUTCOME.get(job.get("outcome", ""), 0)
    goal_days = sum(count >= goal for count in per_day.values())
    xp += XP_GOAL * goal_days
    level, into, needed = level_for(xp)

    outcomes = Counter(job.get("outcome") or "Offen" for job in applied)
    answered = sum(any(r.get("direction") == "in" for r in job.get("replies", [])) for job in applied)
    monday = today - timedelta(days=today.weekday())
    weeks = []
    for back in range(WEEKS - 1, -1, -1):
        start = monday - timedelta(weeks=back)
        weeks.append({"start": start, "count": sum(n for day, n in per_day.items()
                                                    if start <= day < start + timedelta(days=7))})
    days = set(per_day)
    current = streak(days, today)
    # Tag der ersten Absage (aus den eingegangenen Antworten) – für den Erfolg "Dickes Fell"
    no_days = [datetime.fromisoformat(reply["date"]).date() for job in applied for reply in job.get("replies", [])
               if reply.get("direction") == "in" and reply.get("kind") == "Absage" and reply.get("date")]
    first_no = min(no_days) if no_days else None
    today_count = count_on(jobs, today)
    total = len(applied)
    invited = outcomes.get("Einladung / Interesse", 0) + outcomes.get("Zusage", 0)
    badges = [
        ("Erste Bewerbung", "Die erste Bewerbung ist raus", total >= 1),
        ("Zehner-Pack", "10 Bewerbungen", total >= 10),
        ("Fleißig", "25 Bewerbungen", total >= 25),
        ("Unaufhaltsam", "50 Bewerbungen", total >= 50),
        ("Am Ball", "3 Werktage in Folge", longest_streak(days) >= 3),
        ("Wochenheld", "5 Werktage in Folge", longest_streak(days) >= 5),
        ("Eiserne Serie", "10 Werktage in Folge", longest_streak(days) >= 10),
        ("Ziel erreicht", "Tagesziel 5-mal geschafft", goal_days >= 5),
        ("Post ist da", "Erste Antwort einer Firma", answered >= 1),
        ("Kennenlernen", "Erste Einladung", invited >= 1),
        ("Geschafft!", "Eine Zusage", outcomes.get("Zusage", 0) >= 1),
        ("Dickes Fell", "Nach einer Absage weiter beworben",
         bool(first_no) and any(day > first_no for day in days)),
    ]
    return {"total": total, "today": today_count, "goal": goal, "limit": limit,
            "limit_reached": today_count >= limit, "goal_reached": today_count >= goal,
            "streak": current, "best_streak": longest_streak(days), "streak_at_risk":
                current > 0 and today not in days and today.weekday() < 5,
            "xp": xp, "level": level, "level_xp": into, "level_needed": needed, "rank": rank(level),
            "weeks": weeks, "outcomes": dict(outcomes), "answered": answered,
            "answer_rate": round(100 * answered / total) if total else 0, "invited": invited,
            "email": sum((j.get("application_record") or {}).get("route") != "portal"
                         and j.get("status") != "Beworben (Portal)" for j in applied),
            "badges": [{"title": t, "text": d, "done": bool(ok)} for t, d, ok in badges]}


def reminder(data: dict, now: datetime | None = None) -> str:
    """Erinnerungstext, wenn sie jetzt fällig ist, sonst "". Fällig: an Werktagen ab der
    eingestellten Uhrzeit, wenn das Tagesziel noch nicht erreicht ist und heute noch nicht erinnert
    wurde. Der Aufrufer merkt sich den Tag (settings["reminded_on"])."""
    now = now or datetime.now()
    settings = data["settings"]
    today = now.date()
    if (not settings.get("reminder", True) or today.weekday() >= 5
            or now.hour < int(settings.get("reminder_hour", 16))
            or settings.get("reminded_on") == today.isoformat()):
        return ""
    info = summary(data, today)
    if info["goal_reached"]:
        return ""
    missing = info["goal"] - info["today"]
    waiting = sum(job.get("status") == "Zur Freigabe" for job in data["jobs"])
    text = (f"Noch {missing} Bewerbung{'en' if missing != 1 else ''} bis zu deinem Tagesziel "
            f"({info['today']}/{info['goal']}).")
    if info["streak_at_risk"]:
        text += f" Deine Serie von {info['streak']} Tag{'en' if info['streak'] != 1 else ''} läuft heute ab!"
    text += f" {waiting} warten in der Freigabe." if waiting else " Starte eine Suche für neue Stellen."
    return text

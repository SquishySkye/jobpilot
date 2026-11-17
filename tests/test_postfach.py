"""Bewerbungsarchiv und Antworten im Postfach: Zuordnung, Einordnung, Antworten senden."""

from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
import unittest

from jobpilot import postfach
from jobpilot.storage import get_job
from tests.helpers import FakeNet, FakeSMTP, temp_store
from jobpilot.service import Service


def mail(sender, subject, text, in_reply_to="", html=False):
    """Eingehende Testmail als Rohdaten."""
    message = EmailMessage()
    message["From"] = sender
    message["To"] = "max@example.de"
    message["Subject"] = subject
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain="firma.example")
    if in_reply_to:
        message["In-Reply-To"] = in_reply_to
    if html:
        message.set_content(f"<html><body><p>{text}</p><script>x()</script></body></html>", subtype="html")
    else:
        message.set_content(text)
    return bytes(message)


class FakeIMAP:
    """Simuliertes Postfach: merkt sich, ob schreibgeschützt geöffnet und nur mit PEEK gelesen wurde.
    messages = Liste (nur Posteingang) oder {Ordner: Liste}; dazu Ordner wie bei web.de."""

    FLAGS = {"INBOX": r"\HasNoChildren", "Gesendet": r"\Sent \NoInferiors", "Spam": r"\Junk",
             "Papierkorb": r"\Trash", "Unbekannt": r"\HasNoChildren", "Entwurf": r"\Drafts"}

    def __init__(self, messages):
        self.folders = messages if isinstance(messages, dict) else {"INBOX": messages}
        self.readonly, self.fetched, self.opened, self.current = None, [], [], []

    def __call__(self, host, port):
        return self

    def login(self, user, password):
        self.user = user

    def list(self):
        return "OK", [f'({self.FLAGS.get(name, "")}) "/" {name}'.encode() for name in self.folders]

    def select(self, mailbox, readonly=False):
        self.readonly = readonly
        self.opened.append(mailbox)
        self.current = self.folders.get(mailbox, [])
        return "OK", [str(len(self.current)).encode()]

    def search(self, charset, *criteria):
        return "OK", [" ".join(str(i + 1) for i in range(len(self.current))).encode()]

    def fetch(self, numbers, spec):
        self.fetched.append(spec)
        numbers = numbers.decode() if isinstance(numbers, bytes) else str(numbers)
        parts = []
        for number in numbers.split(","):
            parts += [(f"{number} (BODY[] {{1}}".encode(), self.current[int(number) - 1]), b")"]
        return "OK", parts

    def logout(self):
        pass


class PostfachTests(unittest.TestCase):
    def test_parse_html_and_rules(self):
        parsed = postfach.parse(mail("HR <hr@firma.example>", "Ihre Bewerbung",
                                     "Leider müssen wir Ihnen mitteilen …", html=True))
        self.assertEqual(parsed["from_addr"], "hr@firma.example")
        self.assertIn("Leider", parsed["text"])
        self.assertNotIn("x()", parsed["text"])                             # Skripte entfernt
        self.assertEqual(postfach.classify_rules(parsed), "absage")

    def test_matching_rules(self):
        job = {"company": "Neue Technik AG", "recipient": "jobs@neue-technik.example", "message_id": "<a@b>"}
        thread = postfach.parse(mail("x@other.example", "Re: Bewerbung", "Danke", in_reply_to="<a@b>"))
        domain = postfach.parse(mail("hr@neue-technik.example", "Termin", "Hallo"))
        portal = postfach.parse(mail("noreply@portal.example", "Ihre Bewerbung bei Neue Technik", "Eingang"))
        other = postfach.parse(mail("news@shop.example", "Angebot", "Rabatt"))
        self.assertEqual(postfach.match(thread, job, "max@example.de"), "thread")
        self.assertEqual(postfach.match(domain, job, "max@example.de"), "domain")
        self.assertEqual(postfach.match(portal, job, "max@example.de"), "name")
        self.assertEqual(postfach.match(other, job, "max@example.de"), "")
        freemail = {**job, "recipient": "chef@web.de"}                       # Freemailer: Domain zählt nicht
        self.assertEqual(postfach.match(postfach.parse(mail("x@web.de", "Hi", "x")), freemail, "max@example.de"), "")

    def test_outcome_only_moves_forward(self):
        self.assertEqual(postfach.next_outcome("Offen", "eingang"), "Eingangsbestätigung")
        self.assertEqual(postfach.next_outcome("Einladung / Interesse", "eingang"), "Einladung / Interesse")
        self.assertEqual(postfach.next_outcome("Einladung / Interesse", "absage"), "Absage")
        self.assertEqual(postfach.next_outcome("Absage", "eingang"), "Absage")
        self.assertEqual(postfach.guess_imap_host("smtp.web.de"), "imap.web.de")


class ArchiveAndRepliesTests(unittest.TestCase):
    def setUp(self):
        FakeSMTP.sent = []
        self.store = temp_store(settings={"imap_host": "imap.example"})
        self.service = Service(self.store, fetch=FakeNet())
        self.service.password = "geheim"
        self.service.search()
        self.job_id = self.store.snapshot()["jobs"][0]["id"]
        self.service.prepare(self.job_id)
        self.store.change(lambda d: get_job(d, self.job_id).update(recipient="jobs@opal.example"))
        self.service.approve(self.job_id, smtp_factory=FakeSMTP)

    def test_sent_application_is_archived(self):
        job = get_job(self.store.snapshot(), self.job_id)
        record = job["application_record"]
        files = [Path(path) for path in record["files"]]
        self.assertTrue(all(path.is_file() for path in files))
        self.assertTrue(any(path.suffix == ".eml" for path in files))
        self.assertTrue(any(path.suffix == ".pdf" for path in files))       # die gesendete Mappe
        self.assertEqual(job["outcome"], "Offen")
        self.assertEqual(self.service.applications()[0]["id"], self.job_id)

    def test_reply_in_other_folder_is_found(self):
        """web.de: Antworten von Bewerbungsportalen landen im Ordner "Unbekannt" – auch dort suchen,
        aber nie in Gesendet/Papierkorb/Entwürfe; Werbung wird nur per Kopfzeile angesehen."""
        own = mail("ich@example.de", "Bewerbung", "Meine Bewerbung")
        imap = FakeIMAP({"INBOX": [mail("news@shop.example", "Rabatt", "Kaufen!")],
                         "Unbekannt": [mail("Deine Bewerbung bei Opal Systeme <candidate-x@career.opal-sys.example>",
                                            "Deine Bewerbung", "Danke, wir haben deine Unterlagen erhalten.")],
                         "Gesendet": [own], "Papierkorb": [own], "Entwurf": [own]})
        self.store.change(lambda state: get_job(state, self.job_id).update(company="Opal Systeme GmbH"))
        found = self.service.check_mail(imap_factory=imap, use_ai=False)
        self.assertEqual([item["kind"] for item in found], ["Eingangsbestätigung"])
        self.assertEqual(imap.opened, ["INBOX", "Unbekannt"])
        self.assertEqual(sum("BODY.PEEK[]" in spec for spec in imap.fetched), 1)  # Werbung nicht ganz geladen
        self.assertTrue(all("PEEK" in spec for spec in imap.fetched))


    def test_reply_is_found_classified_and_answerable(self):
        sent_id = get_job(self.store.snapshot(), self.job_id)["message_id"]
        imap = FakeIMAP([mail("HR <hr@opal.example>", "AW: Bewerbung", "Leider haben wir uns anders entschieden.",
                              in_reply_to=sent_id),
                         mail("news@shop.example", "Rabatt", "Kaufen!")])
        found = self.service.check_mail(imap_factory=imap, use_ai=False)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["kind"], "Absage")
        self.assertTrue(imap.readonly)                                      # schreibgeschützt geöffnet
        self.assertTrue(all("PEEK" in spec for spec in imap.fetched))      # Mails bleiben ungelesen
        job = get_job(self.store.snapshot(), self.job_id)
        self.assertEqual(job["outcome"], "Absage")
        self.assertFalse(job["replies"][-1]["read"])
        self.assertEqual(self.service.check_mail(imap_factory=imap, use_ai=False), [])   # keine Doppelten

        draft = self.service.suggest_reply(self.job_id)                    # KI-Entwurf (Test-KI)
        self.assertTrue(draft.strip())
        with self.assertRaisesRegex(ValueError, "Platzhalter"):            # [ … ] darf nie rausgehen
            self.service.reply(self.job_id, "Gern am [Terminvorschlag 1].", smtp_factory=FakeSMTP)
        self.assertEqual(len(FakeSMTP.sent), 1)                             # nur die Bewerbung selbst
        self.service.reply(self.job_id, "Vielen Dank für Ihre Rückmeldung.", smtp_factory=FakeSMTP)
        answer = FakeSMTP.sent[-1]
        self.assertEqual(answer["To"], "hr@opal.example")
        self.assertTrue(answer["Subject"].startswith("AW:"))
        self.assertIn("<", answer["In-Reply-To"])
        self.assertEqual(get_job(self.store.snapshot(), self.job_id)["replies"][-1]["direction"], "out")


class ImapDateTests(unittest.TestCase):
    def test_month_names_stay_english_in_german_locale(self):
        import locale
        from datetime import date
        old = locale.setlocale(locale.LC_TIME)
        try:
            try:
                locale.setlocale(locale.LC_TIME, "de_DE.UTF-8")      # wie in der GTK-Oberfläche
            except locale.Error:
                pass                                                  # Sprache nicht installiert
            self.assertEqual(postfach.imap_date(date(2026, 10, 3)), "03-Oct-2026")
            self.assertEqual(postfach.imap_date(date(2026, 3, 13)), "13-Mar-2026")
        finally:
            locale.setlocale(locale.LC_TIME, old)


if __name__ == "__main__":
    unittest.main()

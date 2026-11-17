"""Lokale Schnittstelle für die Windows-Oberfläche: Zugriffsschutz, Lesen, Speichern, Assistentin."""

import json
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jobpilot import api
from jobpilot.sources import make_job

from .helpers import temp_store

TOKEN = "geheim-123"


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.store = temp_store()
        job = make_job("Elektriker/in", "Muster GmbH", "Graz", "Mindestentgelt 2.500 EUR brutto pro Monat.")
        job["status"] = "Zur Freigabe"
        self.job_id = job["id"]
        self.store.change(lambda data: data["jobs"].append(job))
        lines = []
        self.server = api.serve(self.store, 0, TOKEN, lines.append)
        self.port = json.loads(lines[0])["port"]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def call(self, name, body=None, token=TOKEN):
        data = None if body is None else json.dumps(body).encode()
        request = Request(f"http://127.0.0.1:{self.port}/api/{name}", data=data,
                          headers={"X-Jobpilot-Token": token, "Content-Type": "application/json"})
        with urlopen(request, timeout=10) as response:
            return json.loads(response.read())

    def test_wrong_token_is_rejected(self):
        with self.assertRaises(HTTPError) as caught:
            self.call("status", token="falsch")
        self.assertEqual(caught.exception.code, 403)
        caught.exception.close()

    def test_status_jobs_and_detail(self):
        status = self.call("status")["result"]
        self.assertEqual(status["queue"], 1)
        jobs = self.call("jobs?status=offen")["result"]
        self.assertEqual(jobs[0]["salary"], "2.500 € brutto/Monat")
        detail = self.call(f"job?id={self.job_id}")["result"]
        self.assertIn("Mindestentgelt", detail["description"])

    def test_settings_only_allowed_fields(self):
        result = self.call("settings", {"profile": {"country": "AT", "password": "nein"},
                                        "settings": {"min_score": 60}})["result"]
        self.assertEqual(result["profile"]["country"], "AT")
        self.assertNotIn("password", self.store.snapshot()["profile"])
        self.assertEqual(self.store.setting("min_score"), 60)

    def test_chunked_body_is_read(self):
        """So sendet die Windows-App (.NET): ohne Content-Length, in Teilstücken."""
        import http.client
        body = json.dumps({"search": {"terms": "Elektriker, Monteur"}}).encode()
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.putrequest("POST", "/api/settings")
        connection.putheader("X-Jobpilot-Token", TOKEN)
        connection.putheader("Content-Type", "application/json")
        connection.putheader("Transfer-Encoding", "chunked")
        connection.endheaders()
        for piece in (body[:10], body[10:]):
            connection.send(f"{len(piece):x}\r\n".encode() + piece + b"\r\n")
        connection.send(b"0\r\n\r\n")
        answer = json.loads(connection.getresponse().read())
        connection.close()
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(self.store.snapshot()["search"]["terms"], "Elektriker, Monteur")

    def test_documents_upload_list_remove(self):
        import pymupdf, tempfile
        from pathlib import Path
        folder = Path(tempfile.mkdtemp())
        cv = folder / "Mein Lebenslauf.pdf"
        document = pymupdf.open()
        document.new_page().insert_text((72, 72), "Lebenslauf")
        document.save(cv)
        self.assertTrue(self.call("document", {"kind": "cv", "path": str(cv)})["ok"])
        listed = self.call("documents")["result"]
        self.assertEqual(listed["files"]["cv"][0]["name"], "Mein_Lebenslauf.pdf")
        self.assertIsNone(listed["application"])
        self.call("document_settings", {"package": "separate"})
        self.assertEqual(self.call("documents")["result"]["package"], "separate")
        self.call("remove_document", {"kind": "cv"})
        self.assertEqual(self.call("documents")["result"]["files"]["cv"], [])

    def test_job_detail_shows_target_country_format(self):
        detail = self.call(f"job?id={self.job_id}")["result"]
        self.assertEqual((detail["country"], detail["norm"]), ("Österreich", "ÖNORM A 1080"))
        self.assertTrue(any("Bewerbungsfoto" in hint for hint in detail["hints"]))

    def test_moving_to_austria_turns_on_austrian_search(self):
        result = self.call("settings", {"profile": {"country": "AT"}})["result"]
        self.assertIn("Österreich-Suche", result["notice"])
        self.assertIn("eures", result["search"]["sources"])
        self.assertEqual(result["search"]["at_region"], "auto")
        self.assertEqual(self.call("settings", {"profile": {"country": "AT"}})["result"]["notice"], "")

    def test_assistant_and_errors_are_json(self):
        answer = self.call("ask", {"text": "Was ist in der Freigabe?"})["result"]
        self.assertIn("1 Bewerbung", answer["text"])
        self.assertFalse(self.call("job?id=fehlt")["ok"])
        self.assertIn("Angabe fehlt", self.call("ignore", {})["error"])


if __name__ == "__main__":
    unittest.main()

"""Tests für das Länderwissen (Österreich/Deutschland) und die EURES-Anbindung."""

from datetime import date, datetime
import unittest

from jobpilot import anschrift, land, sources, termine



class CountryTests(unittest.TestCase):
    def test_home_country_prefers_profile_choice(self):
        self.assertEqual(land.home_country({"country": "AT", "city": "80333 München"}), "AT")
        self.assertEqual(land.home_country({"city": "1010 Wien"}), "AT")
        self.assertEqual(land.home_country({"city": "A-6020 Innsbruck"}), "AT")
        self.assertEqual(land.home_country({"city": "80331 München"}), "DE")
        self.assertEqual(land.home_country({}), "DE")

    def test_state_from_postcode(self):
        cases = {"1100 Wien": "at13", "8010 Graz": "at22", "5280 Braunau": "at31", "5020 Salzburg": "at32",
                 "6020 Innsbruck": "at33", "6850 Dornbirn": "at34", "9900 Lienz": "at33", "9020 Klagenfurt": "at21",
                 "7000 Eisenstadt": "at11", "3100 St. Pölten": "at12", "4020 Linz": "at31", "80333 München": ""}
        for text, code in cases.items():
            self.assertEqual(land.state_from_postcode(text), code, text)
        self.assertEqual(land.region_for("Graz"), "at22")
        self.assertEqual(land.region_for("Hintertupfing"), "")

    def test_region_names(self):
        self.assertEqual(land.region_name("AT224"), "Oststeiermark")
        self.assertEqual(land.region_name("at13"), "Wien")
        self.assertEqual(land.region_name("XY1"), "XY1")

    def test_long_date_uses_jaenner_in_austria(self):
        self.assertEqual(land.long_date(date(2027, 1, 4), "AT"), "4. Jänner 2027")
        self.assertEqual(land.long_date(date(2027, 1, 4), "DE"), "4. Januar 2027")


class StandardTests(unittest.TestCase):
    """Format der Bewerbung nach dem Land der STELLE, nicht nach dem Wohnort."""

    def test_job_country_prefers_company_address(self):
        vienna = {"address": {"postcode": "1060", "city": "Wien"}, "source": "Bundesagentur"}
        self.assertEqual(land.job_country(vienna), "AT")
        self.assertEqual(land.job_country({"address": {"postcode": "80331"}, "source": "EURES"}), "DE")
        self.assertEqual(land.job_country({"source": "EURES"}), "AT")
        self.assertEqual(land.job_country({"location": "8010 Graz"}), "AT")
        self.assertEqual(land.job_country({"location": "Berlin"}), "DE")
        self.assertEqual(land.job_country({"location": "Graz"}), "AT")

    def test_letter_date_by_target_country(self):
        self.assertEqual(land.letter_date(date(2027, 1, 4), "AT"), "4. Jänner 2027")
        self.assertEqual(land.letter_date(date(2027, 1, 4), "DE"), "04.01.2027")

    def test_template_date_follows_target_country(self):
        from jobpilot import vorlage
        # Format der eigenen Vorlage bleibt (schmale Datumsfelder), nur der Monatsname folgt dem Zielland
        self.assertEqual(vorlage.format_date_like("14.09.2026", date(2027, 1, 4), "AT"), "04.01.2027")
        self.assertEqual(vorlage.format_date_like("14. September 2026", date(2027, 1, 4), "AT"), "4. Jänner 2027")
        self.assertEqual(vorlage.format_date_like("14.09.2026", date(2027, 1, 4), "DE"), "04.01.2027")
        self.assertEqual(vorlage.format_date_like("14. Jänner 2026", date(2027, 3, 4), "DE"), "4. März 2027")

    def test_hints_for_austria(self):
        job = {"source": "EURES", "description": "Bitte Gehaltsvorstellung angeben.",
               "salary": {"amount": 2800.0, "period": "Monat", "overpay": False}}
        hints = land.country_hints(job, {})
        self.assertTrue(any("Bewerbungsfoto" in hint for hint in hints))
        self.assertTrue(any("2.800 € brutto/Monat" in hint for hint in hints))
        self.assertEqual(land.country_hints(job, {"photo": "/foto.jpg"})[0].startswith("Die Anzeige"), True)
        self.assertEqual(land.country_hints({"location": "München"}, {}), [])


class SalaryTests(unittest.TestCase):
    def test_austrian_minimum_salary(self):
        text = ("Bewerben Sie sich jetzt. Das Mindestentgelt für die Stelle als Elektriker/in beträgt "
                "2.696,46 EUR brutto pro Monat auf Basis Vollzeitbeschäftigung. Bereitschaft zur Überzahlung.")
        info = land.salary(text)
        self.assertEqual(info["amount"], 2696.46)
        self.assertEqual(info["period"], "Monat")
        self.assertTrue(info["overpay"])
        self.assertEqual(land.salary_label(info), "ab 2.696 € brutto/Monat (Überzahlung möglich)")

    def test_yearly_salary_and_euro_sign_first(self):
        info = land.salary("Wir bieten ein Jahresgehalt von € 48.000 brutto.")
        self.assertEqual((info["amount"], info["period"]), (48000.0, "Jahr"))

    def test_amount_without_salary_context_is_ignored(self):
        self.assertIsNone(land.salary("Wir haben 2019 einen Umsatz von 3.000.000 EUR erzielt."))
        self.assertIsNone(land.salary(""))


class EuresTests(unittest.TestCase):
    """Antworten im Format, das EURES am 17.11.2026 live geliefert hat."""

    search_answer = {"numberRecords": 2, "jvs": [
        {"id": "A1", "title": "Elektriker/in", "description": "Kurztext", "creationDate": 1794865506331,
         "locationMap": {"AT": ["AT224"]}, "employer": {"name": "Muster GmbH"}, "positionScheduleCodes": ["fulltime"]},
        {"id": "A2", "title": "Elektriker/in", "description": "Kurztext", "creationDate": 1794865506331,
         "locationMap": {"AT": ["AT221"]}, "employer": {"name": "Andere GmbH"}},
    ]}

    def fetch(self, url, payload=None, headers=None):
        self.requests.append(payload)
        return self.search_answer

    def setUp(self):
        self.requests = []

    def test_search_maps_regions_and_dates(self):
        jobs, scanned = sources.search_eures({"terms": "elektriker", "at_region": "", "pages": 1}, self.fetch)
        self.assertEqual(scanned, 2)
        first = next(job for job in jobs if job["external_id"] == "A1")
        self.assertEqual(first["location"], "Oststeiermark")
        self.assertEqual(first["created_at"], "2026-11-16")   # 22:45 Wiener Zeit
        self.assertEqual(first["country"], "AT")
        self.assertEqual(self.requests[0]["locationCodes"], ["at"])

    def test_fine_region_filters_after_search(self):
        jobs, _ = sources.search_eures({"terms": "elektriker", "at_region": "at221", "pages": 1}, self.fetch)
        self.assertEqual([job["company"] for job in jobs], ["Andere GmbH"])
        self.assertEqual(self.requests[0]["locationCodes"], ["at22"])     # gesucht wird im Bundesland

    def test_auto_region_uses_location_then_home(self):
        self.assertEqual(sources.eures_region({"at_region": "auto", "location": "8010 Graz"}), "at22")
        self.assertEqual(sources.eures_region({"at_region": "auto", "location": "", "home": "6020 Innsbruck"}), "at33")
        self.assertEqual(sources.eures_region({"at_region": "auto", "location": "Berlin"}), "")

    def test_detail_reads_contacts_and_address(self):
        detail = {"jvProfiles": {"de": {
            "description": "<p>Mindestentgelt 2.500 EUR brutto pro Monat.</p>",
            "locations": [{"countryCode": "at", "postalCode": "8200", "cityName": "Gleisdorf",
                           "addressLines": ["Sparkassenplatz 1"]}],
            "personContacts": [{"communications": {"emails": [{"uri": "office@firma.at"}]}}]}}}
        info = sources.eures_detail("A1", lambda url, payload=None, headers=None: detail)
        self.assertEqual(info["emails"], ["office@firma.at"])
        self.assertEqual(info["address"]["postcode"], "8200")
        self.assertEqual(info["address"]["source"], "EURES")
        self.assertEqual(info["city"], "8200 Gleisdorf")


class AddressFieldTests(unittest.TestCase):
    job = {"company": "Muster GmbH", "address": {"street": "Hauptstraße 1", "postcode": "80333", "city": "München",
                                                 "country": "", "source": "Bundesagentur"}}

    def test_country_line_only_abroad(self):
        self.assertEqual(anschrift.lines(self.job, {"country": "AT"})[-1], "DEUTSCHLAND")   # DIN 5008: Bestimmungsland in Großbuchstaben
        self.assertEqual(anschrift.lines(self.job, {"city": "80331 München"})[-1], "80333 München")
        self.assertEqual(anschrift.lines(self.job, {})[-1], "80333 München")


class AppointmentTests(unittest.TestCase):
    def test_jaenner_is_recognised_and_written(self):
        moment = datetime(2027, 1, 4, 10, 0, tzinfo=termine.ZONE)
        self.assertTrue(termine.mentioned(moment, "Passt Ihnen der 4. Jänner?"))
        self.assertIn("4. Jänner 2027", termine.when(moment, austrian=True))
        self.assertIn("4. Januar 2027", termine.when(moment))


if __name__ == "__main__":
    unittest.main()

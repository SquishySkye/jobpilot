# Jobpilot

Lokale Linux-Desktopanwendung (GTK 4 / libadwaita) für Jobsuche, KI-Profilabgleich,
Bewerbungsanschreiben als PDF und E-Mail-Versand. Oberfläche und Texte sind auf Deutsch.

## Start

```bash
./start.sh
```

**Autostart** (Einstellungen → *Programmstart*, Standard an): Jobpilot legt
`~/.config/autostart/de.skye.Jobpilot.desktop` an und startet bei der Anmeldung **im
Hintergrund** (ohne Fenster), damit Antworten und Termine geprüft werden. Ein Klick auf Jobpilot
in der Programmsuche holt das Fenster der laufenden Instanz nach vorn. Im Hintergrundbetrieb
versteckt Schließen nur das Fenster; ganz beenden mit **Strg+Q** oder *Jobpilot beenden*.
Schalter aus = Eintrag wird entfernt (fremde Dateien gleichen Namens bleiben unberührt).

In die Programmsuche (Symbol + Starter, einmalig):

```bash
./tools/install_desktop.sh
```

Voraussetzungen: Python 3.11+, PyGObject, GTK 4.12+, libadwaita 1.5+, pycairo (für PDFs)
und ein laufender Ollama-Dienst mit einem Textmodell (hier vorhanden: `gemma3:4b`,
`gemma3:12b` – das größere schreibt bessere Texte, ist aber langsamer). Für PDF-Import
wird `pdftotext` verwendet. Für die Designvorlage (komplette Bewerbung) werden die
Systempakete `python-pymupdf`, `python-docx` und – nur für Word-Dateien – `libreoffice-fresh`
benötigt. Es werden keine Python-Pakete aus dem Internet installiert.

## Seiten

| Seite | Inhalt |
|---|---|
| **Stellen** | Trefferliste mit Status-/Textfilter und KI-Passung; rechts Reiter *Anzeige*, *Bewertung*, *Bewerbung*, *Vorschau* |
| **Freigabe** | Von der Automatik vorbereitete Bewerbungen: *Freigeben & senden*, *Portal öffnen*, *Beworben*, *Ablehnen* |
| **Suche** | Suchbegriffe, Ort + Umkreis (km), Angebotsart, Quellen, Pflicht-/Ausschlussbegriffe |
| **Profil** | Name, E-Mail, Telefon, Anschrift (Briefkopf), Lebenslauf/Erfahrung, Kenntnisse |
| **Vorlage** | Musteranschreiben mit Platzhaltern |
| **Unterlagen** | Deckblatt, Lebenslauf, Anschreiben, Zeugnisse, Foto hochladen; Aufbau der Mappe |
| **Einstellungen** | Automatik, Versandmodus, KI-Modell, E-Mail-Konto, PDF, Anhänge |
| **Verlauf** | Suchläufe und Bewerbungen (Ortszeit) |

## Einrichtung

1. **Profil:** Kontaktdaten und Anschrift (erscheinen im PDF-Briefkopf), Lebenslauf als
   PDF mit Text, DOCX, TXT oder Markdown importieren und den Text prüfen.
2. **Suche:** Berufe/Suchbegriffe (Komma = Alternativen), Ort oder PLZ mit Umkreis.
3. **Vorlage:** Eigenes Muster von der Anrede bis zum Gruß. Briefkopf, Datum und Betreff
   setzt das PDF selbst. Platzhalter: `{firma}`, `{stelle}`, `{ort}`, `{name}`, `{email}`,
   `{telefon}`, `{strasse}`, `{wohnort}`, `{profil}`, `{skills}`, `{datum}`.
4. **Einstellungen:** SMTP-Zugang (SSL meist Port 465, STARTTLS meist 587; App-Passwort,
   kein OAuth), Lebenslauf/Zeugnisse als Anhänge.
5. **Jetzt suchen**, eine Stelle wählen, **Mit Profil prüfen**, dann unter *Bewerbung*
   **Aus Vorlage** oder **Mit KI anpassen**, Text prüfen, **PDF ansehen**, Adresse
   bestätigen, Text freigeben und **Bewerbung senden** – oder über die Originalanzeige
   im Portal bewerben und **Über Portal beworben** wählen.

## Bewerbungsunterlagen und Mappe

### Komplette Bewerbung als Designvorlage (empfohlen)

Unter **Unterlagen → Komplette Bewerbung als Vorlage** lädst du deine ganze bisherige
Bewerbung als **eine** PDF- oder Word-Datei hoch. Jobpilot erkennt die Seiten (Deckblatt,
Anschreiben, Lebenslauf, Anlagen) und die alten Angaben und tauscht pro Stelle nur aus:

- alte Firma → neue Firma (auch ohne Rechtsform, z. B. „Alte Maschinenbau“)
- alte Stelle → neue Stelle; ein allgemeiner Betreff („Bewerbung um eine Stelle im Bereich …“)
  wird zu „Bewerbung als <neue Stelle>“
- Datum → heute, im gleichen Format („14.09.2026“, „7.10.2026“, „7. Oktober 2026“)
- Anschriftfeld → neue Firma und Ort (übrige alte Adresszeilen werden geleert)
- Brieftext von der Anrede bis vor die Grußformel → neues Anschreiben (auch über zwei Seiten)

Design, Schriften, Farben, Foto, Linien, Grußformel, Unterschrift, Lebenslauf und Anlagen
bleiben unverändert. Unter **Erkennung prüfen** kannst du alte Firma, alte Stelle und die
Rolle jeder Seite korrigieren. Der Reiter **Vorschau** zeigt dann Seite für Seite
**Vorher | Nachher**, Änderungen auf Wunsch gelb markiert (nur in der Vorschau).

Technik: PDFs werden mit PyMuPDF bearbeitet – nur geänderte Zeilen werden entfernt und in
gleicher Schrift, Größe, Farbe und Position neu gesetzt (Blocksatz und Zeilenabstand wie im
Original). Eingebettete Schriften sind meist Teilmengen, daher wird die gleichnamige
Systemschrift genutzt; fehlt sie (z. B. Calibri), nennt die Vorschau die Ersatzschrift.
Word-Dateien werden mit python-docx in den bestehenden Absätzen geändert (Formatvorlagen
bleiben) und mit LibreOffice in PDF umgewandelt; beim Export liegt die angepasste DOCX bei.
Passt ein längerer Text nicht in die Vorlage, wird er leicht verkleinert (bis 88 %), sonst
erscheint ein Hinweis zum Kürzen.

### Einzelne Unterlagen

Ohne Designvorlage lädst du unter **Unterlagen** die einzelnen Teile hoch (Kopien landen in
`~/Coding/Dateien/jobpilot/Unterlagen`):

| Unterlage | Dateien | Was Jobpilot daraus macht |
|---|---|---|
| Deckblatt | PDF oder Bild | Pro Stelle neu erstellt („Bewerbung als … bei …“, Kontakt, Anlagen) mit dem **Foto aus deinem Deckblatt**; alternativ unverändert |
| Lebenslauf | PDF (oder Bild) | Unverändert in die Mappe; sein Text füllt ein leeres Profil (Grundlage für Bewertung und Anschreiben) |
| Anschreiben | PDF, DOCX, TXT | Wird zur Vorlage: **Mit KI anpassen** behält Aufbau, Ton und Fakten und ersetzt Firma, Stelle und Bezug |
| Zeugnisse | PDF oder Bilder | Unverändert, in der angegebenen Reihenfolge |
| Foto | Bild | Optional, sonst aus dem Deckblatt |

Die **Bewerbungsmappe** besteht aus Deckblatt, angepasstem Anschreiben, Lebenslauf und
Zeugnissen und wird als eine PDF versendet (oder als einzelne Dateien). Der Reiter
**Vorschau** zeigt alle Seiten der Mappe genau so, wie sie verschickt würde.

Eine Vorlage ohne die Platzhalter `{firma}` und `{stelle}` (z. B. ein hochgeladenes
Anschreiben) wird nie per **Aus Vorlage** verwendet – sonst bliebe die alte Firma
im Text. Die Automatik formuliert dann mit der KI; im Vollautomatik-Modus landen solche
Texte wegen der KI-Regel zur Freigabe.

## Quellen

- **Bundesagentur für Arbeit** (Jobsuche-API, öffentlicher Schlüssel `jobboerse-jobsuche`):
  größte deutsche Stellenbörse, echte Umkreissuche, Angebotsart Arbeit/Ausbildung/
  Praktikum/Selbstständigkeit. Die Beschreibung wird erst beim Prüfen/Anschreiben
  nachgeladen. E-Mail-Kontakte liefert die BA nicht – nur, wenn sie im Anzeigentext stehen.
- **Österreich (EURES):** offizielle Stellensuche der EU, in die das AMS seine Stellen
  einspeist (Antwortformat am 17.11.2026 live bestätigt). Region: ganz Österreich, ein Bundesland,
  eine engere Region (NUTS 3, z. B. „Oststeiermark“) oder **Automatisch** – dann nimmt Jobpilot das
  Bundesland aus Ort/PLZ der Suche bzw. aus dem Wohnort. EURES nennt oft die Kontakt-Mail und
  manchmal die Anschrift des Arbeitsorts; beides wird übernommen. Die direkte AMS-Suche („alle jobs“)
  verlangt eine Anmeldung und wird deshalb nicht verwendet – AMS-Anzeigen lassen sich aber per
  **Bewerbung aus Link** übernehmen.
- **Arbeitnow:** internationale, oft englischsprachige Tech-Stellen; Ort nur als Textfilter.
- Fällt eine Quelle aus, liefern die anderen trotzdem Ergebnisse.
- Weitere Stellen lassen sich mit **Stelle von Hand hinzufügen** einfügen.

## Österreich

Unter **Profil → Land** „Österreich“ wählen (oder „Automatisch“: 4-stellige PLZ = Österreich).
Beim ersten Umstellen schaltet Jobpilot die Österreich-Suche mit automatischer Region ein. Außerdem:

- **Gehalt:** In Österreich muss jede Anzeige das Mindestentgelt nennen (§ 9 GlBG). Jobpilot liest
  die Angabe wörtlich aus dem Text („ab 2.696 € brutto/Monat (Überzahlung möglich)“) und zeigt sie
  in Liste, Stellenansicht und Freigabe; die Assistentin nutzt sie bei der Gehaltsfrage im Gesprächstraining.
- **Anschriftfeld:** Das Land steht nur bei Post ins Ausland, in Großbuchstaben (DIN 5008/Post):
  Graz → München: „DEUTSCHLAND“.
- **Termine:** Antworten an Firmen schreiben „Jänner“; „Jänner“ in Einladungen wird erkannt.
- Vierstellige PLZ, österreichische Impressen und `.at`-Seiten werden bei der Anschriftsuche berücksichtigt.

## Bewerbungsformat nach Zielland

Das Format richtet sich nach dem **Land der Stelle** (Firmenanschrift, sonst Anzeige), nicht nach dem
Wohnort – wer sich von Graz nach München bewirbt, schreibt deutsch-üblich (`land.STANDARDS`):

| | Deutschland (DIN 5008) | Österreich (ÖNORM A 1080) |
|---|---|---|
| Datum (erzeugtes Anschreiben) | Nürnberg, 17.11.2026 | Graz, 17. Jänner 2027 |
| Datum (eigene Vorlage) | Format der Vorlage bleibt | Format bleibt, Monatsname österreichisch |
| Land im Anschriftfeld | nur bei Auslandspost, GROSSBUCHSTABEN | ebenso |
| Foto | freiwillig | erwartet – Hinweis, wenn keins hinterlegt ist |
| Hinweise | – | Geburtsdatum/Staatsbürgerschaft im Lebenslauf; Gehaltsvorstellung, wenn die Anzeige fragt |

Die **komplette eigene Bewerbung** (Unterlagen → Komplette Bewerbung, PDF oder Word) bleibt im Design
unverändert; je Stelle wechseln Firma, Stelle, Datum, Anschrift und Brieftext. Hinweise zum Land stehen
auf der Freigabekarte und in der Vorschau. Inhalt wird nie automatisch ergänzt.

## Assistentin (Lobo)

Die Begleiterin ist jetzt eine Assistentin: Knopf oben rechts (Sprechblase) oder **Strg+K**.
Der Kern (`jobpilot/assistent.py`) ist ohne GTK und wird von Linux und Windows gleich benutzt.

- **Tagesplan** (ohne KI, sofort): nächstes Gespräch, Freigaben, Tagesziel/Serie, beste offene Stelle,
  neue Antworten, Bewerbungen ohne Antwort seit 14 Tagen.
- **Häufige Bitten** erkennt sie ohne KI („such neue Stellen“, „was ist in der Freigabe?“, „mein Level“,
  „Gehalt“, „nachfassen“). Alles andere beantwortet das lokale Ollama-Modell mit einem kompakten
  Lagebild – nur mit diesen Fakten, ohne Erfindungen.
- **Vorstellungsgespräch üben:** wahrscheinliche Fragen zur Anzeige mit Hinweisen aus deinem Profil
  (ohne KI die bewährten Standardfragen), plus Gehaltsfrage mit dem Wert aus der Anzeige.
- **Nachfassen:** höfliche Nachfrage-Mail als Entwurf zum Kopieren; „Erledigt“ merkt es sich.
- Vorschläge erscheinen als Knöpfe. Ausgeführt wird erst nach deinem Klick (nur Seitenwechsel sofort),
  **gesendet wird von der Assistentin nie etwas**. Die Figur spricht die Antwort mit.

## Windows-Fassung (WinUI 3)

Ordner `windows/`: native Windows-11-Oberfläche (WinUI 3, Mica, Navigation links) in C#. Die Arbeit
macht derselbe Python-Kern wie unter Linux, als `kern\jobpilot-kern.exe` neben der App (PyInstaller).
Die App startet ihn selbst und spricht über `127.0.0.1` mit einem Zufallsschlüssel je Start
(`jobpilot/api.py`); schließt die App, beendet sich der Kern.

- Seiten: Assistentin (Chat, Tagesplan, Fortschritt), Stellen, Freigabe, Bewerbungen, Suche, Profil,
  Unterlagen (komplette Bewerbung als Vorlage, Deckblatt, Lebenslauf, Zeugnisse, Foto), Einstellungen.
  Schriften der eigenen Vorlage sucht Jobpilot unter Windows in `C:\Windows\Fonts`. Daten unter `%LOCALAPPDATA%\Jobpilot`, Mail-Passwort in der
  Windows-Anmeldeinformationsverwaltung.
- PDFs setzt unter Windows PyMuPDF (`jobpilot/pdfsatz.py`, gleiches Layout), Word-Vorlagen brauchen
  LibreOffice. KI: [Ollama für Windows](https://ollama.com), dann `ollama pull gemma3:4b`.
- Gebaut wird per GitHub Actions (`.github/workflows/windows.yml`): Kern-Tests unter Windows,
  Kern bauen und prüfen, **Bewerbungstest** (`windows/tools/bewerbung-test.py`: komplette Mappen DE/AT in
  beide Richtungen und mit eigener Vorlage, PDF-Inhalt geprüft), App bauen, Starttest, **Oberflächentest**
  (`windows/tools/ui-test.ps1`: eintragen → speichern → Neustart → noch da, Chat, echte Suche). Ein Tag `v*` legt eine ZIP als
  Release an. Nicht dabei (nur Linux): 3D-Figur auf der Bühne, Desktop-Maskottchen, Google-Kalender-Knopf.

## Anschrift der Firma

Im Anschriftfeld steht immer die vollständige Anschrift (Firma, Straße mit Hausnummer, PLZ Ort;
das Land nur bei Post ins Ausland). Ohne vollständige Anschrift wird nichts gesendet oder
exportiert – „Ja, bewerben“ ist dann gesperrt. Quellen in dieser Reihenfolge (`jobpilot/anschrift.py`):

1. **Bundesagentur** – Adresse des Arbeitsorts aus der Anzeige.
2. **Anzeigentext** – wenn die Anschrift bei der Firma steht oder zum Ort der Stelle passt.
3. **Impressum** – Website der Firma (E-Mail-Domain, Link der Anzeige, OpenStreetMap, Websuche,
   naheliegende Adresse aus dem Firmennamen). Eine Anschrift zählt nur, wenn die Seite die Firma
   nennt und die Anschrift am Ort der Stelle liegt oder direkt unter dem Firmennamen auf der
   erkennbar eigenen Seite der Firma steht. Kann auch der Hauptsitz statt des Arbeitsorts sein.
4. **OpenStreetMap** – letzter Ausweg; wird nie automatisch versendet, nur zur Prüfung vorgelegt.
5. **Von Hand** – unter Stelle → Bewerbung → „Anschrift der Firma“ (dort auch „Im Internet suchen“).

Die Quelle steht auf jeder Freigabekarte. Es wird nichts geraten: Findet sich nichts Eindeutiges,
bleibt die Anschrift leer und die Stelle wartet auf deinen Eintrag.

## Automatik und Versandmodi

Der Schalter *Automatik aktiv* startet wiederkehrende Suchläufe, solange die Anwendung
geöffnet ist (beim Programmstart immer aus). Pro Lauf werden höchstens 25 Stellen neu
von der KI bewertet; warten danach noch Stellen, folgt nach einer Minute ein Nachlauf ohne
neue Suche. Scheitert eine einzelne Stelle (KI-Fehler, Layout passt nicht …), wird sie im
Verlauf vermerkt und übersprungen – der Lauf geht weiter. Nach einer Änderung an Profil oder
Vorlage wird sie erneut versucht. Überlange Stellentitel werden für Betreff und Deckblatt
gekürzt (z. B. ohne vorangestellten Firmennamen). Stellen ab der Mindestpassung bekommen ein Anschreiben
(Vorlage oder KI, je nach Einstellung). Dann gilt der **Versandmodus**:

- **Freigabe (Standard):** Alles landet unter *Freigabe*. Jede Stelle erscheint dort als Karte mit
  Kurzfassung (KI-Einschätzung, Stärken, Lücken), Bewerbungsweg und einem Vorschaubild des
  Anschreibens (Klick = ganze Bewerbung). **Ja, bewerben**:
  - mit E-Mail-Adresse in der Anzeige → wird sofort per Mail gesendet (SMTP nötig). Unter
    **E-Mail ansehen** steht vorher genau diese Mail: Absender, Empfänger, Betreff, Text, Anhänge;
  - nur Firmenportal → Jobpilot legt die fertige Mappe ab, öffnet Portal und Ordner und legt den
    Anschreibentext in die Zwischenablage. Hochladen/Absenden im Portal machst du selbst (jedes
    Portal ist anders, oft mit Login/Captcha); danach **Abgeschickt** klicken.

  **Nein** blendet die Stelle aus.
- **Vollautomatisch:** Gesendet wird ohne Rückfrage nur, wenn
  - die Stelle im aktuellen Suchlauf vorkommt und alle Filter erfüllt (auch nach Nachladen der Beschreibung),
  - eine aktuelle KI-Bewertung die Mindestpassung erreicht und **keine Lücken** meldet,
  - genau **eine** E-Mail-Adresse im Anzeigentext steht,
  - das Anschreiben aus der für Vollautomatik freigegebenen Vorlage stammt
    (KI-Texte nur mit der Einstellung *KI-Texte vollautomatisch senden*),
  - SMTP eingerichtet, Anhänge lesbar und das Tageslimit nicht erreicht ist.

  Alles andere landet ebenfalls unter *Freigabe*.

### Vorhandenes Anschreiben nur anpassen

Ist ein echtes Anschreiben hinterlegt (ohne Platzhalter, z. B. aus der Designvorlage), ändert
**Mit KI anpassen** nur das Nötige: Firma, Stelle, Anrede und höchstens ein bis zwei Sätze mit
Bezug zur Anzeige. Jobpilot prüft danach: mindestens 60 % der Wörter unverändert, höchstens
8 % länger, keine alte Firma/Stelle. Mit Designvorlage wird zusätzlich das Layout geprüft:
das Anschreiben bleibt auf seiner Seite, neuer Text überdeckt keine Bilder, Farbflächen oder
Linien (PDF: Text umfließt sie; Word: rechter Einzug oder einzeilig verkleinert). Passt es
nicht, wird die Schrift leicht verkleinert und sonst die KI um eine kürzere Fassung gebeten.

Die KI bekommt keine Zugangsdaten und kann weder Einstellungen noch Empfänger ändern.
Ihre Punktzahl ist eine Einschätzung; Belege werden gegen die Originaltexte geprüft.

## Bewerbungen und Antworten

Jede abgeschickte Bewerbung bleibt unter **Bewerbungen** gespeichert: Stellendaten und Anzeige,
die komplette gesendete Mail (`Bewerbung.eml`) und die Mappe als PDF in
`~/Coding/Dateien/jobpilot/Bewerbungen/<Datum>_<Firma>/` (Portal-Bewerbungen: der Ordner aus
„Ja, bewerben“, eingetragen bei **Abgeschickt**).

Beim Start und danach alle 30 Minuten sucht Jobpilot im Postfach nach Antworten (IMAP,
Einstellungen → *Antworten im Postfach*). Es liest **nur**: Der Posteingang wird
schreibgeschützt geöffnet, Mails bleiben ungelesen, nichts wird verschoben oder gelöscht.
Zugeordnet wird über die Antwort-Kennung (In-Reply-To), die Domain der Bewerbungsadresse oder
Firmenname + „Bewerbung“ (Portale). Die lokale KI bestimmt die Art – Eingangsbestätigung,
Rückfrage, Einladung/Interesse, Zusage, Absage – mit Stichwort-Regeln als Rückfall (eindeutige
Absage-Wörter haben Vorrang). Der **Stand** der Bewerbung folgt automatisch (nur vorwärts;
Zusage/Absage endgültig) und ist jederzeit von Hand änderbar. Neue Antworten melden sich als
Desktop-Benachrichtigung; unter der Bewerbung steht der ganze Verlauf, und **Antwort senden**
antwortet im selben Mailverlauf (In-Reply-To/References). **KI-Vorschlag** schreibt einen Antwortentwurf
passend zur Art der Nachricht (Einladung: Zusage mit `[Terminvorschlag 1]` …, Absage: kurzer Dank).
Unbekanntes setzt die KI als `[Platzhalter]` ein; solange einer im Text steht, wird nicht gesendet.

Damit die Prüfung beim Start ohne Eingabe läuft, kann das App-Passwort im System-Schlüsselbund
(GNOME Keyring, verschlüsselt) gespeichert werden – nur per Schalter, nie in einer Datei;
Ausschalten löscht den Eintrag. Ein aufgedecktes Passwort wird automatisch wieder verdeckt, sobald
das Feld verlassen, die Seite gewechselt oder das Fenster verlassen wird. Bei web.de/GMX muss im Postfach der IMAP-Zugriff erlaubt sein.

## Vorstellungsgespräche automatisch abstimmen

Optional (Einstellungen → *Google Kalender und automatische Antworten*). Beim ersten Einschalten
fragt Jobpilot nach deiner ausdrücklichen **Einwilligung**, dass in deinem Namen geantwortet wird
(gespeichert mit Datum; ohne sie passiert nie etwas automatisch).

Kommt eine Einladung, liest die lokale KI nur Fakten heraus (Termine, Format, Adresse, Link,
Ansprechperson, Dauer). Ein Termin zählt nur, wenn sein Datum wörtlich in der Mail steht. Dann:

- ein genannter Termin ist frei – inklusive Vorbereitung, Hin-/Rückfahrt und Puffer → zusagen und
  fest eintragen (Gespräch + „Vorbereitung“ + „Anfahrt“/„Rückfahrt“ als eigene Einträge),
- keiner frei oder „bitte Vorschläge“ → drei freie Zeiten nach deinen Vorlieben (Profil →
  *Vorstellungsgespräche*: Tage, Uhrzeit, Dauer, Vorbereitung, Puffer, Mindestvorlauf, Anreise)
  vorschlagen und als **„Vorgemerkt“** (gelb, vorläufig) eintragen,
- die Firma bestätigt einen Vorschlag → fest eintragen (grün), andere Vormerkungen löschen, kurz bestätigen,
- neue Termine der Firma → nächste Runde; Absage → eigene Einträge entfernen.

Nach vier Runden oder bei Unklarem handelt Jobpilot nicht mehr selbst, sondern benachrichtigt dich.
Antworten sind feste, höfliche Vorlagen (keine frei formulierten KI-Texte in deinem Namen).
Optional: auf **Zusagen** automatisch kurz danken („ich melde mich zu den Details“).

**Vor jeder automatischen Antwort nachfragen** (Standard: an): Jobpilot plant nur und fragt per
Benachrichtigung („Senden“ / „Nicht senden“, auch unter der Bewerbung mit Vorschau des Texts).
Erst nach „Senden“ wird – mit frisch geprüftem Kalender – geantwortet und eingetragen.

Fahrzeit: OpenStreetMap (Nominatim-Adresssuche, OSRM-Route) von deiner Profiladresse zur Firma;
Bus & Bahn geschätzt (Auto × 1,6 + 15 min); online/telefonisch: 0; ohne Adresse der feste Wert.

### Google Kalender verbinden (einmalig, ca. 5 Minuten)

1. <https://console.cloud.google.com/> → neues Projekt (z. B. „Jobpilot“).
2. *APIs & Dienste → Bibliothek* → **Google Calendar API** aktivieren.
3. *OAuth-Zustimmungsbildschirm*: Typ „Extern“, App-Name „Jobpilot“, deine Mail als
   Support-Adresse; unter *Testnutzer* deine Google-Adresse eintragen.
4. *Anmeldedaten → Anmeldedaten erstellen → OAuth-Client-ID* → Anwendungstyp **Desktop-App**.
5. Client-ID und Client-Secret in Jobpilot eintragen → **Mit Google verbinden** → im Browser
   anmelden und zulassen (Hinweis „Google hat diese App nicht überprüft“ → *Weiter*: es ist deine eigene).

Berechtigungen: nur Termine anlegen/ändern/löschen (`calendar.events`) und Belegt-Zeiten sehen
(`calendar.freebusy`). Das dauerhafte Token liegt im System-Schlüsselbund; **Trennen** löscht es.

## Versand

- Standard: Anschreiben als **PDF** (Briefformat nach DIN 5008, Form B) im Anhang mit kurzer
  Begleitmail; abschaltbar (dann steht das Anschreiben im Mailtext). Anhänge zusammen max. 15 MB.
- Ein Versandjournal blockiert doppelte Bewerbungen bei derselben Firma und Position
  (auch über Portal markierte). Nach einem Verbindungsabbruch bleibt **Versand unklar** –
  kein automatischer Neuversuch, bitte das Mailkonto prüfen.
- **Gesendet** heißt: dein Mailserver hat die Mail angenommen – keine Empfangsbestätigung.
- Portale (Workday, Indeed, Firmen-Webseiten …) werden über **Originalanzeige** manuell bedient.

## Daten und Sicherungen

- Profil, Anzeigen, Entwürfe, Verlauf: `~/Coding/Dateien/jobpilot/state.json` (private Rechte)
- Exporte (TXT + PDF): `~/Coding/Dateien/jobpilot/Bewerbungen/<Zeit>_<Firma>/`
- Sicherung nach `~/Coding/Backups/jobpilot/data` vor dem Speichern, höchstens alle 2 Minuten
  (die neuesten 100) – früher bei jeder Änderung, was bei einem Suchlauf Dutzende Kopien des ganzen
  Zustands in Sekunden schrieb.

## Leistung (0.5)

- Suchquellen laufen parallel statt nacheinander.
- BA-Details (Beschreibung + Anschrift) werden einmal statt zweimal geladen und zwischengespeichert.
- Einzelne Stellen werden gelesen, ohne den ganzen Zustand zu kopieren (`Store.job`).
- PDF-Arbeiten (Seiten zählen, zusammenfügen, Vorschau, Foto) per PyMuPDF statt je ein poppler-Prozess.
- Ältere Datenstände (Version 1) werden beim Start automatisch übernommen.
- SMTP-Passwörter bleiben nur im Arbeitsspeicher oder kommen aus `JOBPILOT_SMTP_PASSWORD`.

## Entwicklung und Prüfungen

```bash
python3 -m unittest discover -s tests -t . -v   # 62 Tests, ohne Netzwerk und ohne echte Mails
./start.sh --check-services                      # Bundesagentur, Arbeitnow und Ollama lesend prüfen
./start.sh --smoke                               # Oberfläche kurz mit leeren Wegwerf-Daten öffnen
```

Vor Änderungen an bestehenden Projektdateien: `python3 tools/backup.py relativer/dateiname.py`.

| Modul | Aufgabe |
|---|---|
| `sources.py` | Bundesagentur, Arbeitnow, Filter, Dokumentimport |
| `intelligence.py` | Ollama-Bewertung, Vorlagen, KI-Anschreiben |
| `service.py` | Ablauf, Automatik, Freigabe, Versand, Export |
| `letter.py` | PDF-Anschreiben und Deckblatt (Cairo/Pango) |
| `documents.py` | Unterlagen, Foto aus Deckblatt, Mappe (pdfunite), Vorschau (pdftoppm) |
| `termine.py` | Gesprächstermine: Fakten lesen, Kalender (Google), Fahrzeit, Vorschläge, Antworten |
| `postfach.py` | Antworten per IMAP (nur lesend) finden, zuordnen, einordnen |
| `schluesselbund.py` | App-Passwort optional im System-Schlüsselbund |
| `vorlage.py` | Komplette Bewerbung als Designvorlage: Erkennung, Anpassung (PDF/Word), Vorher/Nachher |
| `storage.py` | Daten, Migration, Sicherungen |
| `gui.py` | Oberfläche |

Schnittstellen: [Bundesagentur Jobsuche](https://jobsuche.api.bund.dev/),
[Arbeitnow](https://www.arbeitnow.com/blog/job-board-api),
[Ollama Generate](https://docs.ollama.com/api/generate).

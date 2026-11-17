"""Native GTK-4/libadwaita-Oberfläche. Netzwerk- und KI-Arbeit läuft außerhalb des GUI-Threads.

Seiten (linke Leiste):
  Stellen        Trefferliste mit Filter; rechts Anzeige, Bewertung und Bewerbung in Reitern
  Freigabe       von der Automatik vorbereitete Bewerbungen – senden, Portal, ablehnen
  Suche          Suchbegriffe, Ort + Umkreis, Quellen, Filter
  Profil         Kontaktdaten (Briefkopf), Lebenslauf, Kenntnisse
  Vorlage        Musteranschreiben mit Platzhaltern
  Einstellungen  KI, Versandmodus, Automatik, E-Mail-Konto, Anhänge
  Verlauf        Suchläufe und Bewerbungen
"""

from __future__ import annotations

from pathlib import Path
import threading
import re
import time
from urllib.parse import urlsplit

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from .intelligence import context_fingerprint, keyword_review  # noqa: E402
from . import anschrift, firma, land, postfach, termine  # noqa: E402
from .storage import now  # noqa: E402
from .service import FINAL_STATES, PORTAL_STATE, QUEUE_STATE, Service, valid_email  # noqa: E402
from .sources import AT_REGIONS, OFFER_TYPES, SOURCES, import_text, request_json, tokens  # noqa: E402
from .storage import Store, get_job, local_time  # noqa: E402
from . import fortschritt  # noqa: E402
from .gui_fortschritt import FortschrittMixin  # noqa: E402
from .gui_assistent import AssistentMixin  # noqa: E402
from .gui_woelfchen import Woelfchen  # noqa: E402
from . import charaktere  # noqa: E402

# Filter der Trefferliste: (Anzeigename, Prüffunktion für den Status)
STATUS_FILTERS = [
    ("Offene Stellen", lambda s: s not in FINAL_STATES and s != "Ignoriert"),
    ("Zur Freigabe", lambda s: s in (QUEUE_STATE, PORTAL_STATE)),
    ("Neu", lambda s: s in ("Neu", "Anzeige geändert")),
    ("Bewertet / Entwurf", lambda s: s in ("Bewertet", "Entwurf")),
    ("Beworben", lambda s: s in FINAL_STATES),
    ("Ignoriert", lambda s: s == "Ignoriert"),
    ("Alle", lambda s: True),
]
SEND_MODES = [("approval", "Freigabe – ich bestätige jede Bewerbung"),
              ("automatic", "Vollautomatisch – eindeutige Fälle selbst senden")]
DRAFT_STYLES = [("template", "Vorlage mit Platzhaltern"), ("ai", "KI formuliert individuell")]
COVER_MODES = [("generate", "Für jede Stelle neu erstellen (mit Foto)"), ("original", "Mein Deckblatt unverändert")]
PACKAGE_MODES = [("single", "Eine PDF (Bewerbungsmappe)"),
                 ("separate", "Einzeln: Anschreiben mit Deckblatt, Lebenslauf, Zeugnisse")]
DOC_TITLES = {"cover": "Deckblatt", "cv": "Lebenslauf", "letter": "Anschreiben", "photo": "Bewerbungsfoto",
              "application": "Komplette Bewerbung (PDF oder Word)"}
# Seitenrollen einer kompletten Bewerbung (Schlüssel wie in vorlage.ROLES)
# Farbe des Bewerbungsstands in Listen und Verlauf
OUTCOME_CSS = {"Zusage": "success", "Einladung / Interesse": "success", "Absage": "error",
               "Rückfrage": "warning", "Eingangsbestätigung": "accent", "Offen": "dim-label"}
TRAVEL_MODES = [("auto", "Auto (Fahrzeit berechnen)"), ("oepnv", "Bus & Bahn (geschätzt)"),
                ("rad", "Fahrrad"), ("fixed", "Fester Wert")]
PAGE_ROLES = [("cover", "Deckblatt – wird angepasst"), ("letter", "Anschreiben – wird angepasst"),
              ("cv", "Lebenslauf – bleibt unverändert"), ("attachment", "Anlage – bleibt unverändert")]


# --- kleine Bausteine ------------------------------------------------------------------------

def label(text, css=None, wrap=True, xalign=0):
    widget = Gtk.Label(label=text, xalign=xalign, wrap=wrap)
    for name in ([css] if isinstance(css, str) else css or []):
        widget.add_css_class(name)
    return widget


def vbox(spacing=12, margin=0):
    widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    for side in ("start", "end", "top", "bottom"):
        getattr(widget, "set_margin_" + side)(margin)
    return widget


def hbox(spacing=8):
    return Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=spacing)


def button(text, callback, css=None, icon=None, tooltip=None):
    widget = Gtk.Button()
    if icon:
        content = Adw.ButtonContent(icon_name=icon, label=text) if text else None
        if content:
            widget.set_child(content)
        else:
            widget.set_icon_name(icon)
    else:
        widget.set_label(text)
    widget.connect("clicked", callback)
    for name in ([css] if isinstance(css, str) else css or []):
        widget.add_css_class(name)
    if tooltip:
        widget.set_tooltip_text(tooltip)
    return widget


def text_view(height=150, editable=True):
    """Mehrzeiliges Textfeld in einer Karte. Rückgabe: (Rahmen, TextView)."""
    view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, editable=editable)
    for side in ("left", "right", "top", "bottom"):
        getattr(view, f"set_{side}_margin")(12)
    scroll = Gtk.ScrolledWindow(min_content_height=height, vexpand=True)
    scroll.set_child(view)
    scroll.add_css_class("card")
    return scroll, view


def text_value(widget):
    buffer = widget.get_buffer()
    return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)


def set_text(widget, text):
    widget.get_buffer().set_text(text)


def shorten(text, limit):
    """Text auf limit Zeichen kürzen, am Wortende, mit "…"."""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + " …"


# Wohnland im Profil ("" = aus der PLZ ableiten, siehe land.home_country)
COUNTRY_CHOICES = [("", "Automatisch (aus der PLZ)"), ("DE", "Deutschland"), ("AT", "Österreich")]


def combo_row(title, options, subtitle=None):
    row = Adw.ComboRow(title=title, model=Gtk.StringList.new([name for _, name in options]))
    if subtitle:
        row.set_subtitle(subtitle)
    return row


def address_note(job):
    """Eine Zeile zur Firmenanschrift: Anschrift mit Quelle oder der Hinweis, dass sie fehlt."""
    address = job.get("address")
    if not anschrift.complete(address):
        return "Anschrift der Firma fehlt – unter „Bearbeiten“ eintragen oder im Internet suchen lassen"
    source = {"Bundesagentur": "aus der Anzeige der Bundesagentur", "Anzeige": "aus dem Anzeigentext",
              "Impressum": "aus dem Impressum " + urlsplit(address.get("url", "")).netloc,
              "OpenStreetMap": "aus OpenStreetMap – bitte prüfen", "Manuell": "von dir eingetragen"}
    return (f"{address['street']}, {address['postcode']} {address['city']} "
            f"({source.get(address.get('source'), address.get('source', ''))})")


def score_css(score, minimum):
    if score >= minimum:
        return "success"
    return "warning" if score >= 50 else "error"


class Window(FortschrittMixin, AssistentMixin, Adw.ApplicationWindow):
    def __init__(self, application, store):
        super().__init__(application=application, title="Jobpilot", default_width=1320, default_height=880)
        self.store = store
        self.service = Service(store)
        self.service.recover()
        self.busy = False
        self.current_id = None
        self.next_cycle = 0
        self.rows = {}               # Formularfelder: Schlüssel -> Adw-Zeile
        self.job_ids = []
        self.draft_dirty = False     # ungespeicherte Änderungen im Anschreiben
        self.loading_draft = False
        self.connect("close-request", self.on_close)

        # Grundgerüst: Kopfzeile, Seitenleiste links, Inhalt rechts, Statuszeile unten
        self.toast = Adw.ToastOverlay()
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title="Jobpilot", subtitle="Suchen · Prüfen · Bewerben"))
        self.spinner = Gtk.Spinner()
        header.pack_end(self.spinner)
        self.build_today_pill(header)             # "Heute 2/3 · 🔥 4" (gui_fortschritt.py)
        self.build_assistant(header)              # Chat mit der Assistentin (gui_assistent.py)
        header.pack_start(button("Jetzt suchen", self.search, "suggested-action", "system-search-symbolic",
                                 "Alle gewählten Quellen mit den Sucheinstellungen abfragen"))
        toolbar.add_top_bar(header)
        self.toast.set_child(toolbar)
        self.set_content(self.toast)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, hexpand=True, vexpand=True)
        sidebar = vbox(6, 12)
        sidebar.set_size_request(190, -1)
        nav = Gtk.StackSidebar(stack=self.stack, vexpand=True)
        sidebar.append(nav)
        sidebar.append(label("Profil und Texte bleiben lokal.\nKI läuft über Ollama auf diesem PC.", ["dim-label", "caption"]))
        body = hbox(0)
        body.append(sidebar)
        body.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        body.append(self.stack)

        self.status = label("Bereit", ["dim-label", "caption"])
        for side in ("start", "end", "top", "bottom"):
            getattr(self.status, "set_margin_" + side)(8)
        content = vbox(0)
        content.append(body)
        content.append(Gtk.Separator())
        content.append(self.status)
        toolbar.set_content(self.build_busy_cover(content))
        # VTuber-Charakter lebt im Hintergrund des Inhalts (hinter dem Seiten-Stack, gui_buehne.py)
        body.remove(self.stack)
        body.append(self.woelfchen.wrap_content(self.stack))

        self.build_jobs()
        self.build_queue()
        self.build_applications()
        self.build_progress()                     # Statistik + Leveling
        self.build_search()
        self.build_profile()
        self.build_template()
        self.build_documents()
        self.build_settings()
        self.build_history()
        self.load_form()
        self.pending_queue_previews = None
        # Vorschauen, die im Hintergrundbetrieb aufgeschoben wurden, beim Öffnen nachholen
        self.connect("notify::visible", lambda *_: (self.get_visible() and self.pending_queue_previews
                                                    and self.load_queue_previews(self.pending_queue_previews)))
        self.refresh()
        self.sync_autostart()
        GLib.timeout_add_seconds(5, lambda: self.tick() and False)   # erste Postfachprüfung gleich
        GLib.timeout_add_seconds(15, self.tick)
        # Postfach kurz nach dem Start nach Antworten durchsuchen (nur mit gespeichertem Passwort)
        self.next_mail_check = time.monotonic() + 5
        self.mail_checking = False
        self.stack.connect("notify::visible-child", lambda *_: (self.hide_password(), self.woelfchen.page_changed()))
        # Klick irgendwo außerhalb des Passwortfelds (auch auf leere Flächen, die keinen Fokus
        # annehmen) verdeckt es ebenfalls; CAPTURE: wir sehen jeden Klick, ohne ihn abzufangen
        outside = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        outside.connect("pressed", self.on_window_click)
        self.add_controller(outside)
        self.connect("notify::is-active", lambda *_: self.is_active() or self.hide_password())
        action = Gio.SimpleAction.new("show-queue", None)          # Erinnerung -> Freigabe
        action.connect("activate", lambda *_: (self.present(), self.stack.set_visible_child_name("queue")))
        application.add_action(action)
        action = Gio.SimpleAction.new("show-applications", None)
        action.connect("activate", lambda *_: (self.present(), self.stack.set_visible_child_name("applications")))
        application.add_action(action)
        for name, handler in (("reply-approve", self.approve_pending), ("reply-reject", self.reject_pending)):
            reply_action = Gio.SimpleAction.new(name, GLib.VariantType.new("s"))
            reply_action.connect("activate", lambda _a, value, h=handler: (self.present(), h(value.get_string())))
            application.add_action(reply_action)

    # --- Hilfen ---------------------------------------------------------------------------
    def build_busy_cover(self, content):
        """Ladeanzeige über dem ganzen Inhalt: Solange ein Vorgang läuft (work), liegt eine
        abgedunkelte Fläche mit Ladesymbol und aktuellem Schritt darüber und fängt alle Klicks ab –
        sonst wirkt es, als reagiere das Programm nicht. Läuft die Automatik, kann man sie dort anhalten."""
        css = Gtk.CssProvider()
        # dunkle, halbdurchsichtige Fläche; Karte im OSD-Stil (dunkel, helle Schrift – in hell/dunkel lesbar)
        css.load_from_string(".jobpilot-busy { background-color: rgba(0, 0, 0, 0.55); }"
                             ".jobpilot-busy-card { padding: 28px 40px; border-radius: 18px; "
                             "background-color: rgba(30, 30, 34, 0.96); }")
        Gtk.StyleContext.add_provider_for_display(self.get_display(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        overlay = Gtk.Overlay()
        overlay.set_child(content)
        self.busy_cover = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, halign=Gtk.Align.FILL,
                                  valign=Gtk.Align.FILL, hexpand=True, vexpand=True, visible=False)
        self.busy_cover.add_css_class("jobpilot-busy")
        # Klicks auf die Fläche schlucken, damit darunter nichts ausgelöst wird
        self.busy_cover.add_controller(Gtk.GestureClick())
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, halign=Gtk.Align.CENTER,
                       valign=Gtk.Align.CENTER, vexpand=True)
        card.add_css_class("jobpilot-busy-card")
        card.add_css_class("osd")
        self.busy_spinner = Gtk.Spinner(width_request=48, height_request=48, halign=Gtk.Align.CENTER)
        card.append(self.busy_spinner)
        self.busy_label = label("Wird bearbeitet …", "title-4", xalign=0.5)
        self.busy_label.set_max_width_chars(48)
        card.append(self.busy_label)
        card.append(label("Bitte kurz warten – solange ist nichts anderes klickbar.", ["dim-label", "caption"],
                          xalign=0.5))
        self.busy_stop = button("Automatik anhalten", lambda _: self.auto.set_active(False), "pill",
                                "media-playback-stop-symbolic")
        self.busy_stop.set_halign(Gtk.Align.CENTER)
        card.append(self.busy_stop)
        self.busy_cover.append(card)
        # Wölfchen lebt unter der Ladeanzeige (gui_woelfchen.py); nimmt keine Klicks an
        self.woelfchen = Woelfchen(self)
        overlay.add_overlay(self.woelfchen.widget())
        overlay.add_overlay(self.busy_cover)
        # der aktuelle Schritt steht in der Statuszeile – in der Ladeanzeige mitschreiben
        self.status.connect("notify::label", lambda widget, _: self.busy_label.set_text(widget.get_label()))
        return overlay

    def set_busy(self, busy: bool):
        self.busy = busy
        self.woelfchen.set_busy(busy)
        self.busy_cover.set_visible(busy)
        self.busy_spinner.set_spinning(busy)
        self.busy_stop.set_visible(busy and self.auto.get_active())
        if busy:
            self.spinner.start()
        else:
            self.spinner.stop()

    def notify(self, message):
        self.status.set_text(message)
        self.toast.add_toast(Adw.Toast(title=GLib.markup_escape_text(message[:180]), timeout=6))

    # Zusatzhinweise zu häufigen Fehlern: was man tun kann
    ERROR_HINTS = {
        "Tageslimit": "Das Limit stellst du unter „Einstellungen“ → „Höchstens Bewerbungen pro Tag“ ein. Auch „Über "
                      "Portal beworben“ zählt mit. Morgen geht es sonst automatisch weiter.",
        "Anschrift": "Öffne die Stelle (Reiter „Bewerbung“) und trag die Anschrift ein oder lass sie über "
                     "„Im Internet suchen“ finden.",
    }

    def error(self, error, dialog=False):
        """Fehler melden: als Hinweis unten – nach einem Klick (dialog=True) zusätzlich als Fenster,
        damit klar ist, warum nichts passiert ist."""
        message = str(error)
        if "11434" in message or "Connection refused" in message:
            message = "Ollama ist nicht erreichbar. Bitte den lokalen Ollama-Dienst starten."
        self.notify(message)
        if dialog and self.get_visible():
            hint = next((text for key, text in self.ERROR_HINTS.items() if key in message), "")
            alert = Adw.AlertDialog(heading="Das hat nicht geklappt",
                                    body=message + ("\n\n" + hint if hint else ""))
            alert.add_response("ok", "OK")
            alert.present(self)

    def work(self, task, done=None):
        """Aufgabe im Hintergrund ausführen; danach Oberfläche aktualisieren."""
        if self.busy:
            self.notify("Ein Vorgang läuft bereits. Bitte kurz warten.")
            return
        self.set_busy(True)
        self.status.set_text("Wird bearbeitet …")

        def worker():
            try:
                result, failure = task(), None
            except Exception as error:
                result, failure = None, error
            GLib.idle_add(finish, result, failure)

        def finish(result, failure):
            self.set_busy(False)
            self.refresh()
            if failure:
                self.error(failure, dialog=True)       # nach einem Klick: deutlich, nicht nur am Rand
            elif done:
                done(result)
            else:
                self.notify(str(result) if result else "Fertig.")
            return False
        threading.Thread(target=worker, daemon=True).start()

    def choose_file(self, title, callback):
        dialog = Gtk.FileDialog(title=title)

        def selected(dialog, result):
            try:
                file = dialog.open_finish(result)
                if file and file.get_path():
                    callback(Path(file.get_path()))
            except GLib.Error:
                pass  # abgebrochener Dateidialog
            except Exception as error:
                self.error(error)
        dialog.open(self, None, selected)

    def open_path(self, path):
        Gtk.FileLauncher.new(Gio.File.new_for_path(str(path))).launch(self, None, None, None)

    def form_page(self, name, title, icon, description):
        """Formularseite im libadwaita-Stil (scrollt selbst)."""
        page = Adw.PreferencesPage(title=title, icon_name=icon, description=description)
        self.stack.add_titled(page, name, title)
        return page

    def entry_row(self, group, key, title, subtitle=None):
        row = Adw.EntryRow(title=title)
        if subtitle:
            row.set_tooltip_text(subtitle)
        group.add(row)
        self.rows[key] = row
        return row

    # --- Seite: Stellen -------------------------------------------------------------------
    def build_jobs(self):
        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL, position=430,
                          shrink_start_child=False, shrink_end_child=False)
        self.stack.add_titled(paned, "jobs", "Stellen")

        # links: Filter + Liste
        left = vbox(8, 12)
        filters = hbox(6)
        self.status_filter = Gtk.DropDown.new_from_strings([name for name, _ in STATUS_FILTERS])
        self.status_filter.connect("notify::selected", lambda *_: self.refresh_jobs())
        self.text_filter = Gtk.SearchEntry(placeholder_text="Titel, Firma, Ort …", hexpand=True)
        self.text_filter.connect("search-changed", lambda *_: self.refresh_jobs())
        filters.append(self.status_filter)
        filters.append(self.text_filter)
        left.append(filters)
        self.count = label("", ["dim-label", "caption"])
        left.append(self.count)
        self.jobs_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.jobs_list.add_css_class("navigation-sidebar")
        self.jobs_list.connect("row-selected", self.select_job)
        self.jobs_list.set_placeholder(label("Noch keine Treffer.\nOben „Jetzt suchen“ wählen.", "dim-label", xalign=0.5))
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(self.jobs_list)
        left.append(scroll)
        self.link_button = button("Bewerbung aus Link", self.link_dialog, "flat", "insert-link-symbolic")
        left.append(self.link_button)
        left.append(button("Stelle von Hand hinzufügen", self.manual_dialog, "flat", "list-add-symbolic"))
        paned.set_start_child(left)

        # rechts: Kopf mit Aktionen, darunter Reiter
        right = vbox(10, 16)
        self.job_title = label("Wähle links eine Stelle aus", "title-2")
        self.job_meta = label("", "dim-label")
        right.append(self.job_title)
        right.append(self.job_meta)
        actions = hbox(6)
        actions.append(button("Originalanzeige", self.open_job, None, "web-browser-symbolic",
                              "Anzeige im Browser öffnen (dort ggf. über das Portal bewerben)"))
        actions.append(button("Mit Profil prüfen", lambda _: self.job_action(self.service.review), None,
                              "starred-symbolic", "Lokale KI bewertet, wie gut die Stelle zu deinem Profil passt"))
        actions.append(button("Ignorieren", self.ignore, "flat", "edit-delete-symbolic", "Stelle ausblenden"))
        right.append(actions)

        self.detail_stack = Adw.ViewStack(vexpand=True)
        switcher = Adw.ViewSwitcher(stack=self.detail_stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        right.append(switcher)
        right.append(self.detail_stack)

        frame, self.ad_view = text_view(300, editable=False)
        self.detail_stack.add_titled_with_icon(frame, "ad", "Anzeige", "document-open-symbolic")
        frame, self.review_view = text_view(300, editable=False)
        self.detail_stack.add_titled_with_icon(frame, "review", "Bewertung", "starred-symbolic")
        self.detail_stack.add_titled_with_icon(self.build_application_tab(), "apply", "Bewerbung", "mail-send-symbolic")
        self.detail_stack.add_titled_with_icon(self.build_preview_tab(), "preview", "Vorschau", "view-paged-symbolic")
        # Vorschau erst erzeugen, wenn der Reiter geöffnet wird (dauert ein paar Sekunden)
        self.detail_stack.connect("notify::visible-child-name", lambda *_: self.maybe_preview())
        self.preview_for = None
        paned.set_end_child(right)

    def build_application_tab(self):
        page = vbox(10)
        row = hbox(6)
        row.append(button("Aus Vorlage", lambda _: self.job_action(self.service.prepare), None,
                          "document-new-symbolic", "Platzhalter der Vorlage ausfüllen"))
        row.append(button("Mit KI anpassen", lambda _: self.job_action(lambda job: self.service.prepare(job, ai=True)),
                          None, "document-edit-symbolic", "Die KI passt deine Vorlage individuell an die Anzeige an"))
        row.append(button("PDF ansehen", self.preview_pdf, None, "x-office-document-symbolic",
                          "Anschreiben als PDF erzeugen und öffnen"))
        page.append(row)
        frame, self.draft = text_view(260)
        self.draft.get_buffer().connect("changed", self.on_draft_changed)
        page.append(frame)

        # Anschrift der Firma fürs Anschriftfeld: muss vollständig sein, sonst kein Versand
        self.address_group = Adw.PreferencesGroup(title="Firma und Anschrift")
        search_address = button("Im Internet suchen", lambda _: self.job_action(
            lambda job: self.service.ensure_address(job, force=True)), "flat", "system-search-symbolic",
            "Website der Firma suchen und die Anschrift aus dem Impressum übernehmen")
        self.address_group.set_header_suffix(search_address)
        # Firmenname fürs Anschriftfeld, Betreff und Dateinamen (EURES nennt oft nur „siehe Beschreibung“)
        self.company_row = Adw.EntryRow(title="Firma")
        self.address_group.add(self.company_row)
        self.address_street = Adw.EntryRow(title="Straße und Hausnummer")
        self.address_group.add(self.address_street)
        self.address_place = Adw.EntryRow(title="PLZ und Ort")
        self.address_group.add(self.address_place)
        for row in (self.company_row, self.address_street, self.address_place):
            # Eingabe zählt als ungespeicherte Änderung: sonst überschreibt die nächste
            # Aktualisierung (z. B. durch die laufende Automatik) das Getippte wieder
            row.connect("changed", self.on_draft_changed)
        page.append(self.address_group)

        # Adressen aus der Anzeige als Vorschläge (Klick übernimmt sie ins Feld darunter)
        self.candidates = hbox(6)
        page.append(self.candidates)
        group = Adw.PreferencesGroup(title="Versand")
        self.recipient = Adw.EntryRow(title="Bewerbungsadresse (E-Mail)")
        group.add(self.recipient)
        self.confirm_recipient = Adw.SwitchRow(title="Adresse geprüft",
                                               subtitle="Das ist der richtige Bewerbungskontakt aus der Anzeige")
        group.add(self.confirm_recipient)
        self.approve_draft = Adw.SwitchRow(title="Text freigegeben", subtitle="Ich habe das Anschreiben gelesen und geprüft")
        group.add(self.approve_draft)
        page.append(group)

        actions = hbox(6)
        actions.append(button("Speichern", self.save_draft, None, "document-save-symbolic"))
        actions.append(button("Exportieren", self.export, None, "folder-download-symbolic",
                              "Anschreiben als TXT und PDF in ~/Coding/Dateien/jobpilot/Bewerbungen ablegen"))
        actions.append(button("Über Portal beworben", self.mark_portal, None, "emblem-ok-symbolic",
                              "Du hast dich über die Webseite/das Portal beworben – als erledigt festhalten"))
        actions.append(button("Bewerbung senden", self.send, "suggested-action", "mail-send-symbolic",
                              "Per E-Mail senden (Anschreiben als PDF + Anhänge)"))
        page.append(actions)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(page)
        return scroll

    # --- Seite: Freigabe ------------------------------------------------------------------
    def build_queue(self):
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.queue_box = vbox(12, 24)
        scroll.set_child(Adw.Clamp(maximum_size=900, child=self.queue_box))
        self.queue_page = self.stack.add_titled(scroll, "queue", "Freigabe")

    def refresh_queue(self, data):
        """Freigabe: je Stelle Kurzfassung + Vorschau des Anschreibens, dann Ja oder Nein."""
        while child := self.queue_box.get_first_child():
            self.queue_box.remove(child)
        queued = [job for job in data["jobs"] if job["status"] == QUEUE_STATE]
        queued.sort(key=lambda j: -(j.get("review") or {}).get("score", 0))
        portal = [job for job in data["jobs"] if job["status"] == PORTAL_STATE]
        count = len(queued) + len(portal)
        self.queue_page.set_title(f"Freigabe ({count})" if count else "Freigabe")
        self.queue_box.append(label("Zur Freigabe", "title-1"))
        self.queue_box.append(self.limit_banner(data))     # Tageslimit im Blick (gui_fortschritt.py)
        settings = data["settings"]
        steps = ("So läuft es: Jobpilot sucht regelmäßig nach Stellen, prüft sie mit der KI gegen dein Profil "
                 "und passt dein Anschreiben an. Passende Stellen landen hier. Du siehst eine Kurzfassung und die "
                 "Bewerbung – „Ja“ bewirbt dich, „Nein“ blendet die Stelle aus. Mit E-Mail-Adresse wird direkt "
                 "gesendet; bei Firmenportalen öffnet Jobpilot das Portal und die fertige PDF zum Hochladen.")
        self.queue_box.append(label(steps, "dim-label"))
        if not settings.get("auto_enabled"):
            hint = hbox(8)
            hint.append(label("Die automatische Suche ist ausgeschaltet.", ["warning"]))
            # Einschalten = sofort ein Suchlauf (suchen, prüfen, Anschreiben), danach regelmäßig
            hint.append(button("Automatik starten", lambda _: self.auto.set_active(True), "suggested-action",
                               "media-playback-start-symbolic"))
            self.queue_box.append(hint)

        if portal:
            self.queue_box.append(label("Im Portal abschließen", "title-4"))
            for job in portal:
                self.queue_box.append(self.portal_card(job))
        if not queued:
            if not portal:
                self.queue_box.append(Adw.StatusPage(icon_name="mail-send-symbolic", title="Nichts zu entscheiden",
                                                     description="Neue passende Stellen erscheinen hier."))
            return
        self.queue_box.append(label("Neue Bewerbungen", "title-4"))
        minimum = int(settings["min_score"])
        self.queue_previews, self.queue_mails = {}, {}
        self.queue_yes_buttons = []              # "Ja"-Knöpfe – Wölfchen zeigt auf den ersten sichtbaren
        self.queue_cards = []                    # … oder (weggescrollt) auf die Karte selbst
        for job in queued:
            card = self.queue_card(job, minimum)
            self.queue_cards.append(card)
            self.queue_box.append(card)
        self.load_queue_previews([job["id"] for job in queued])

    def queue_card(self, job, minimum):
        """Karte: links Kurzfassung und Knöpfe, rechts kleines Bild des Anschreibens."""
        card = hbox(16)
        card.add_css_class("card")
        for side in ("start", "end", "top", "bottom"):
            getattr(card, "set_margin_" + side)(0)
        text = vbox(6, 16)
        text.set_hexpand(True)
        top = hbox(8)
        title = label(job["title"], "title-4", xalign=0)
        title.set_hexpand(True)
        top.append(title)
        score = (job.get("review") or {}).get("score")
        if score is not None:
            top.append(label(f"{score}/100", ["caption-heading", score_css(score, minimum)], wrap=False))
        text.append(top)
        distance = f" · {job['distance_km']} km" if job.get("distance_km") not in (None, "") else ""
        text.append(label(f"{job['company']} · {job['location']}{distance}", "dim-label"))
        # Zuerst: worum geht es in der Stelle? (KI-Kurzbeschreibung, sonst Anfang der Anzeige)
        review = job.get("review") or {}
        about = review.get("job_summary") or " ".join(job.get("description", "").split())
        if about:
            text.append(label(shorten(about, 300), "body"))
        # Darunter knapp die Einschätzung: passt weil … / fehlt …
        if review.get("strengths"):
            text.append(label("✓ " + shorten(" · ".join(review["strengths"][:2]), 220), ["caption", "success"]))
        if review.get("gaps"):
            text.append(label("⚠ " + shorten("; ".join(review["gaps"][:2]), 220), ["caption", "warning"]))
        # Anschrift fürs Anschriftfeld samt Quelle – fehlt sie, ist „Ja“ gesperrt
        complete = anschrift.complete(job.get("address"))
        text.append(label(("📍 " if complete else "⚠ ") + address_note(job), ["caption", "dim-label" if complete else "error"]))
        # Format nach dem Land der Stelle (DIN 5008 / ÖNORM A 1080) und passende Hinweise
        country = land.job_country(job)
        text.append(label(f"🗎 Format: {land.COUNTRY_NAMES[country]} ({land.STANDARDS[country]['norm']})",
                          ["caption", "dim-label"]))
        for hint in self.service.country_hints(job):
            text.append(label("💡 " + hint, ["caption", "warning"]))
        way, target = self.service.route(job)
        text.append(label({"email": f"✉ Wird per E-Mail an {target} gesendet",
                           "portal": "🌐 Über das Bewerbungsportal der Firma – Jobpilot öffnet Portal und fertige PDF",
                           "": "Kein Bewerbungsweg in der Anzeige – bitte unter „Bearbeiten“ ergänzen"}[way],
                          ["caption", "accent" if way else "error"]))
        job_id = job["id"]
        if way == "email":
            # Aufklappbare Vorschau der E-Mail, genau wie sie gesendet würde (füllt sich im Hintergrund)
            expander = Gtk.Expander(label="E-Mail ansehen")
            mail_box = vbox(4)
            mail_box.set_margin_top(6)
            mail_box.append(label("E-Mail wird vorbereitet …", ["caption", "dim-label"]))
            expander.set_child(mail_box)
            text.append(expander)
            self.queue_mails[job_id] = mail_box
        actions = hbox(8)
        actions.set_margin_top(6)
        yes = button("Ja, bewerben", lambda _, j=job_id: self.approve(j), ["suggested-action", "pill"],
                     "emblem-ok-symbolic")
        yes.set_sensitive(bool(way) and complete)
        if yes.get_sensitive():
            self.queue_yes_buttons.append(yes)
        actions.append(yes)
        actions.append(button("Nein", lambda _, j=job_id: self.ignore(None, j), ["destructive-action", "pill"],
                              "window-close-symbolic", "Nicht bewerben, Stelle ausblenden"))
        actions.append(button("Bearbeiten", lambda _, j=job_id: self.show_in_jobs(j, "apply"), "flat",
                              "document-edit-symbolic", "Anschreiben oder Adresse ändern"))
        if job.get("url"):
            actions.append(button("", lambda _, j=job_id: self.open_job(None, j), "flat", "web-browser-symbolic",
                                  "Originalanzeige öffnen"))
        text.append(actions)
        card.append(text)

        # Vorschau des Anschreibens (wird im Hintergrund erzeugt); Klick = große Vorschau
        picture = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, can_shrink=True)
        picture.set_size_request(190, 269)
        picture.set_hexpand(False)                  # immer gleich groß, egal wie lang der Text links ist
        picture.set_valign(Gtk.Align.START)
        picture.set_margin_top(12)
        picture.set_margin_bottom(12)
        picture.set_margin_end(12)
        picture.add_css_class("card")
        picture.set_cursor_from_name("pointer")
        click = Gtk.GestureClick()
        click.connect("released", lambda *_, j=job_id: self.show_in_jobs(j, "preview"))
        picture.add_controller(click)
        picture.set_tooltip_text("Ganze Bewerbung ansehen")
        self.queue_previews[job_id] = picture
        card.append(picture)
        return card

    def portal_card(self, job):
        """Stelle mit „Ja“, die noch im Firmenportal abgeschickt werden muss."""
        card = vbox(6, 16)
        card.add_css_class("card")
        card.append(label(f"{job['title']} · {job['company']}", "heading"))
        card.append(label("Im Portal die Bewerbungsmappe (PDF) hochladen und absenden. "
                          "Das Anschreiben liegt als Text in der Zwischenablage.", ["caption", "dim-label"]))
        actions = hbox(8)
        job_id = job["id"]
        actions.append(button("Abgeschickt", lambda _, j=job_id: self.mark_portal(None, j),
                              ["suggested-action", "pill"], "emblem-ok-symbolic",
                              "Im Portal abgeschickt – als beworben festhalten"))
        actions.append(button("Portal öffnen", lambda _, j=job_id: self.open_job(None, j), "flat",
                              "web-browser-symbolic"))
        if job.get("export_folder"):
            actions.append(button("Mappe öffnen", lambda _, f=job["export_folder"]: self.open_path(f), "flat",
                                  "folder-documents-symbolic"))
        actions.append(button("Doch nicht", lambda _, j=job_id: self.ignore(None, j), "flat",
                              "window-close-symbolic"))
        card.append(actions)
        return card

    def load_queue_previews(self, job_ids):
        """Vorschaubilder nacheinander in einem Hintergrund-Thread erzeugen.

        Nur bei sichtbarem Fenster: Im Hintergrundbetrieb (Autostart, Fenster geschlossen) hat
        Jobpilot sonst ständig für alle Stellen der Freigabe PDF-Mappen gebaut, ohne dass jemand
        hinsah – dauerhaft rund die Hälfte eines CPU-Kerns. Beim Öffnen wird nachgeholt."""
        import threading
        token = object()
        self.queue_token = token
        if not self.get_visible():
            self.pending_queue_previews = list(job_ids)
            return
        self.pending_queue_previews = None

        def worker():
            for job_id in job_ids:
                if self.queue_token is not token:
                    return                              # Liste wurde inzwischen neu aufgebaut
                # Stellen, die schon vor der Anschrift-Prüfung in der Freigabe lagen: Anschrift
                # einmal nachholen (je Stelle nur ein Versuch) und die Karte danach neu aufbauen
                try:
                    job = get_job(self.store.snapshot(), job_id)
                    if (not anschrift.complete(job.get("address")) and not job.get("address_searched")
                            and self.service.ensure_address(job_id)):
                        GLib.idle_add(lambda: self.refresh() and False)
                        return
                except Exception:                        # Netz gestört: Karte zeigt den Hinweis
                    pass
                try:
                    path = self.service.queue_preview(job_id)
                    GLib.idle_add(show, job_id, path)
                except Exception:                        # z. B. Text zu lang: Karte bleibt ohne Bild
                    pass
                if job_id in self.queue_mails:
                    try:
                        mail = self.service.mail_preview(job_id)
                    except Exception as error:           # z. B. Profil ohne Absenderadresse
                        mail = {"error": str(error)}
                    GLib.idle_add(show_mail, job_id, mail)

        def show(job_id, path):
            picture = self.queue_previews.get(job_id)
            if picture is not None and self.queue_token is token:
                picture.set_filename(str(path))
            return False
        def show_mail(job_id, mail):
            box = self.queue_mails.get(job_id)
            if box is None or self.queue_token is not token:
                return False
            while child := box.get_first_child():
                box.remove(child)
            if "error" in mail:
                box.append(label("Vorschau nicht möglich: " + mail["error"], ["caption", "error"]))
                return False
            for name, value in (("Von", mail["from"]), ("An", mail["to"]), ("Betreff", mail["subject"])):
                box.append(label(f"{name}: {value}", "caption"))
            body = label(mail["body"], "caption")
            body.set_selectable(True)
            body.set_margin_top(4)
            body.set_margin_bottom(4)
            frame = Gtk.Frame(child=body)
            body.set_margin_start(8)
            body.set_margin_end(8)
            box.append(frame)
            for name, size in mail["attachments"]:
                box.append(label(f"📎 {name} ({size / 1024 / 1024:.1f} MB)", ["caption", "dim-label"]))
            return False
        threading.Thread(target=worker, daemon=True).start()

    # --- Seite: Bewerbungen ---------------------------------------------------------------
    def build_applications(self):
        """Alle abgeschickten Bewerbungen: Daten, Unterlagen, Mailverlauf, Antworten."""
        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL, position=380)
        left = vbox(8, 12)
        self.applications_info = label("", ["dim-label", "caption"])
        left.append(self.applications_info)
        self.applications_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.applications_list.add_css_class("navigation-sidebar")
        self.applications_list.connect("row-selected", self.select_application)
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(self.applications_list)
        left.append(scroll)
        left.append(button("Jetzt nach Antworten suchen", lambda _: self.check_mail(manual=True), "flat",
                           "mail-message-new-symbolic"))
        paned.set_start_child(left)
        self.application_detail = vbox(12, 20)
        detail_scroll = Gtk.ScrolledWindow(vexpand=True, hexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        # links ausgerichtet (nicht mittig), damit kein großer Leerraum neben der Liste entsteht
        detail_scroll.set_child(Adw.Clamp(maximum_size=860, child=self.application_detail, halign=Gtk.Align.START))
        paned.set_end_child(detail_scroll)
        self.applications_page = self.stack.add_titled(paned, "applications", "Bewerbungen")
        self.application_ids, self.application_current = [], None

    def refresh_applications(self, data):
        done = sorted([job for job in data["jobs"] if job["status"] in FINAL_STATES],
                      key=lambda job: job.get("sent_at", ""), reverse=True)
        unread = sum(1 for job in done for reply in job.get("replies", [])
                     if reply.get("direction") == "in" and not reply.get("read"))
        self.applications_page.set_title(f"Bewerbungen ({unread} neu)" if unread else "Bewerbungen")
        checked = data["settings"].get("mail_checked_at", "")
        self.applications_info.set_text(f"{len(done)} Bewerbungen · Postfach zuletzt geprüft: "
                                        + (local_time(checked) if checked else "noch nie"))
        self.application_ids = [job["id"] for job in done]
        self.applications_list.remove_all()
        for index, job in enumerate(done):
            item = vbox(3, 8)
            top = hbox(6)
            title = label(job["title"], "heading")
            title.set_hexpand(True)
            title.set_lines(2)
            top.append(title)
            outcome = job.get("outcome") or "Offen"
            top.append(label(outcome, ["caption-heading", OUTCOME_CSS.get(outcome, "dim-label")], wrap=False))
            item.append(top)
            new = sum(1 for reply in job.get("replies", []) if reply.get("direction") == "in" and not reply.get("read"))
            sent = local_time(job["sent_at"]) if job.get("sent_at") else ""
            item.append(label(f"{job['company']} · {sent}" + (f"  ● {new} neue Antwort" if new else ""),
                              ["caption", "accent" if new else "dim-label"]))
            self.applications_list.append(item)
            if job["id"] == self.application_current:
                self.applications_list.select_row(self.applications_list.get_row_at_index(index))
        if not done:
            while child := self.application_detail.get_first_child():
                self.application_detail.remove(child)
            self.application_detail.append(Adw.StatusPage(
                icon_name="mail-send-symbolic", title="Noch keine Bewerbungen",
                description="Sobald du dich beworben hast, stehen hier alle Daten, Unterlagen und Antworten."))

    def select_application(self, _, row):
        if row is None or row.get_index() >= len(self.application_ids):
            return
        job_id = self.application_ids[row.get_index()]
        self.application_current = job_id
        job = get_job(self.store.snapshot(), job_id)
        if any(reply.get("direction") == "in" and not reply.get("read") for reply in job.get("replies", [])):
            self.service.mark_read(job_id)
            GLib.idle_add(lambda: self.refresh_applications(self.store.snapshot()) and False)
        self.show_application(job_id)

    def show_application(self, job_id):
        box = self.application_detail
        while child := box.get_first_child():
            box.remove(child)
        job = get_job(self.store.snapshot(), job_id)
        record = job.get("application_record") or {}
        box.append(label(job["title"], "title-2"))
        box.append(label(f"{job['company']} · {job['location']} · {job['source']}", "dim-label"))
        way = (f"per E-Mail an {record.get('to') or job.get('recipient', '')}" if job["status"] != "Beworben (Portal)"
               else "über das Bewerbungsportal")
        box.append(label(f"Beworben am {local_time(job['sent_at']) if job.get('sent_at') else '–'} {way}", "body"))

        # Bewerbungsstand: automatisch aus den Antworten, jederzeit änderbar
        row = hbox(8)
        row.append(label("Stand:", "heading", wrap=False))
        outcome = Gtk.DropDown.new_from_strings(postfach.OUTCOMES)
        current = job.get("outcome") or "Offen"
        outcome.set_selected(postfach.OUTCOMES.index(current) if current in postfach.OUTCOMES else 0)
        outcome.connect("notify::selected", lambda widget, _p: self.service.set_outcome(
            job_id, postfach.OUTCOMES[widget.get_selected()]) or self.refresh_applications(self.store.snapshot()))
        row.append(outcome)
        box.append(row)

        actions = hbox(8)
        if record.get("folder"):
            actions.append(button("Unterlagen-Ordner", lambda _: self.open_path(record["folder"]), None,
                                  "folder-documents-symbolic"))
            pdf = next((path for path in record.get("files", []) if path.endswith(".pdf")), "")
            if pdf:
                actions.append(button("Gesendete Mappe", lambda _: self.open_path(pdf), "flat",
                                      "x-office-document-symbolic"))
        if job.get("url"):
            actions.append(button("Anzeige", lambda _: self.open_job(None, job_id), "flat", "web-browser-symbolic"))
        box.append(actions)
        if not record:
            box.append(label("Vor dieser Version gesendet: keine archivierte Kopie vorhanden.", ["caption", "dim-label"]))

        pending = job.get("pending_reply")
        if pending:
            card = vbox(6, 14)
            card.add_css_class("card")
            card.append(label("Soll Jobpilot antworten?", "heading"))
            card.append(label(pending["summary"], "body"))
            if pending.get("text"):
                preview = Gtk.Expander(label="Geplante Antwort ansehen")
                text = label(pending["text"], "caption")
                text.set_selectable(True)
                preview.set_child(text)
                card.append(preview)
            buttons = hbox(8)
            buttons.append(button("Senden", lambda _: self.approve_pending(job_id), ["suggested-action", "pill"],
                                  "mail-send-symbolic"))
            buttons.append(button("Nicht senden", lambda _: self.reject_pending(job_id), "flat",
                                  "window-close-symbolic"))
            card.append(buttons)
            box.append(card)
        interview = job.get("interview") or {}
        if interview.get("status") in ("vorgeschlagen", "bestätigt", "abgesagt"):
            events = [e for e in interview.get("events", []) if e.get("kind") == "gespräch"]
            times = "; ".join(termine.when(termine._parse_time(e["start"])) for e in events)
            text = {"vorgeschlagen": f"Gespräch: Termine vorgeschlagen (vorgemerkt) – {times}",
                    "bestätigt": f"Gespräch: fest eingetragen – {times}",
                    "abgesagt": "Gespräch: abgesagt"}[interview["status"]]
            box.append(label("📅 " + text, ["body", "accent"]))

        details = Gtk.Expander(label="Stellenanzeige")
        ad = label(job.get("description", "") or "Keine Beschreibung gespeichert.", "caption")
        ad.set_selectable(True)
        details.set_child(ad)
        box.append(details)

        # Verlauf: gesendete Bewerbung, Antworten der Firma, eigene Antworten
        box.append(label("Verlauf", "title-4"))
        replies = job.get("replies", [])
        if not replies:
            box.append(label("Noch keine Nachrichten gespeichert.", ["caption", "dim-label"]))
        for reply in replies:
            card = vbox(4, 12)
            card.add_css_class("card")
            incoming = reply.get("direction") == "in"
            head = hbox(8)
            who = (f"↘ {reply.get('from_name') or reply.get('from_addr', '')}" if incoming
                   else f"↗ Du an {reply.get('to', '')}")
            head_label = label(who, "heading")
            head_label.set_hexpand(True)
            head.append(head_label)
            if incoming and reply.get("kind"):
                head.append(label(reply["kind"], ["caption-heading", OUTCOME_CSS.get(reply["kind"], "accent")],
                                  wrap=False))
            card.append(head)
            card.append(label(f"{reply.get('subject', '')} · {local_time(reply['date']) if reply.get('date') else ''}",
                              ["caption", "dim-label"]))
            if incoming and reply.get("summary"):
                card.append(label(reply["summary"], "body"))
            full = Gtk.Expander(label="Ganze Nachricht")
            text = label(reply.get("text", ""), "caption")
            text.set_selectable(True)
            full.set_child(text)
            card.append(full)
            box.append(card)

        # Antworten direkt aus der App (als Antwort im selben Mailverlauf)
        if any(reply.get("direction") == "in" for reply in replies):
            box.append(label("Antworten", "title-4"))
            frame, answer = text_view(200)
            frame.set_vexpand(False)                  # festes Eingabefeld statt ganzer Resthöhe
            box.append(frame)
            box.append(label("Tipp: „KI-Vorschlag“ schreibt einen Entwurf. Angaben in [eckigen Klammern] "
                             "musst du selbst ausfüllen – vorher wird nicht gesendet.", ["caption", "dim-label"]))
            row = hbox(8)
            row.append(button("KI-Vorschlag", lambda _: self.suggest_reply(job_id, answer), None,
                              "starred-symbolic", "Antwortentwurf von der lokalen KI (ersetzt den Text im Feld)"))
            row.append(button("Antwort senden", lambda _: self.send_reply(job_id, text_value(answer)),
                              ["suggested-action", "pill"], "mail-send-symbolic"))
            box.append(row)

    def suggest_reply(self, job_id, view):
        """KI-Entwurf ins Antwortfeld schreiben (vorhandener Text wird nur nach Rückfrage ersetzt)."""
        def done(text):
            set_text(view, text)
            gaps = len(set(re.findall(r"\[[^\]\n]{2,60}\]", text)))
            self.notify("Entwurf eingefügt – bitte prüfen" + (f" und {gaps} Platzhalter ausfüllen." if gaps else "."))
        if text_value(view).strip():
            dialog = Adw.AlertDialog(heading="Text ersetzen?",
                                     body="Im Antwortfeld steht schon Text. Durch den KI-Vorschlag ersetzen?")
            dialog.add_response("cancel", "Abbrechen")
            dialog.add_response("replace", "Ersetzen")
            dialog.set_response_appearance("replace", Adw.ResponseAppearance.DESTRUCTIVE)
            dialog.connect("response", lambda _d, response: response == "replace" and self.work(
                lambda: self.service.suggest_reply(job_id), done))
            dialog.present(self)
            return
        self.work(lambda: self.service.suggest_reply(job_id), done)

    def send_reply(self, job_id, text):
        def done(_):
            self.show_application(job_id)
            self.notify("Antwort gesendet (vom Mailserver angenommen).")
        self.work(lambda: self.service.reply(job_id, text), done)

    def on_window_click(self, _gesture, _count, x, y):
        target = self.pick(x, y, Gtk.PickFlags.DEFAULT)
        if target is None or not (target == self.password or target.is_ancestor(self.password)):
            self.hide_password()

    def hide_password(self):
        """Passwort verdecken (das Augen-Symbol im Feld folgt automatisch)."""
        self.password.get_delegate().set_visibility(False)

    def show_calendar_status(self, settings):
        connected = settings.get("google_connected")
        self.calendar_row.set_subtitle("Verbunden" if connected else "Nicht verbunden")
        self.calendar_button.set_label("Trennen" if connected else "Mit Google verbinden")

    def connect_calendar(self):
        if self.store.section("settings").get("google_connected"):
            self.service.disconnect_calendar()
            self.load_form()
            self.notify("Google Kalender getrennt; automatische Terminabstimmung ist aus.")
            return
        if not self.save_form(False):
            return
        self.notify("Browser öffnet sich – bitte bei Google anmelden und Zugriff erlauben.")

        def done(_):
            self.load_form()
            self.notify("Google Kalender verbunden.")
        self.work(self.service.connect_calendar, done)

    def toggle_auto_reply(self, row, _param, key):
        """Einschalten nur mit ausdrücklicher Einwilligung: die KI antwortet in deinem Namen."""
        if getattr(self, "loading_switches", False):
            return
        if not row.get_active():
            self.store.change(lambda data: data["settings"].update({key: False}))
            return
        settings = self.store.section("settings")
        if key == "auto_schedule" and not settings.get("google_connected"):
            self.loading_switches = True
            row.set_active(False)
            self.loading_switches = False
            self.notify("Bitte zuerst den Google Kalender verbinden.")
            return

        def enable():
            self.store.change(lambda data: data["settings"].update({key: True}))
            self.notify("Eingeschaltet." + (" Vor jeder Antwort fragt Jobpilot nach."
                                            if self.confirm_auto.get_active() else ""))
        if settings.get("auto_reply_consent"):
            enable()
            return
        dialog = Adw.AlertDialog(
            heading="Antworten in deinem Namen erlauben?",
            body="Jobpilot und die lokale KI dürfen dann in deinem Namen auf Nachrichten von Firmen antworten: "
                 "Gesprächstermine zusagen, freie Termine vorschlagen, Bestätigungen senden, auf Zusagen kurz "
                 "danken – und dazu Termine in deinen Google Kalender eintragen und wieder entfernen.\n\n"
                 "Die Antworten sind feste, höfliche Vorlagen; Termine werden nur aus der Mail übernommen, wenn "
                 "das Datum dort wörtlich steht. Mit „Vor jeder automatischen Antwort nachfragen“ (Standard) "
                 "wird nichts ohne dein „Senden“ verschickt. Du kannst die Einwilligung jederzeit widerrufen, "
                 "indem du die Schalter ausschaltest.")
        dialog.add_response("no", "Nicht erlauben")
        dialog.add_response("yes", "Ich stimme zu")
        dialog.set_response_appearance("yes", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_close_response("no")

        def answered(_dialog, response):
            if response == "yes":
                self.store.change(lambda data: data["settings"].update(auto_reply_consent=now()))
                enable()
            else:
                self.loading_switches = True
                row.set_active(False)
                self.loading_switches = False
        dialog.connect("response", answered)
        dialog.present(self)

    def approve_pending(self, job_id):
        def done(note):
            self.refresh()
            if self.application_current == job_id:
                self.show_application(job_id)
            self.notify(note or "Erledigt.")
        self.work(lambda: self.service.approve_pending(job_id), done)

    def reject_pending(self, job_id):
        self.service.reject_pending(job_id)
        self.refresh()
        if self.application_current == job_id:
            self.show_application(job_id)
        self.notify("Verworfen – es wurde nichts gesendet.")

    def toggle_keyring(self, row, _param):
        if getattr(self, "loading_keyring", False):
            return
        try:
            if row.get_active():
                if not self.save_form(False):
                    raise ValueError("Bitte zuerst die Einstellungen korrigieren.")
                self.service.remember_password(True)
                self.notify("App-Passwort im Schlüsselbund gespeichert – Jobpilot prüft jetzt beim Start dein Postfach.")
            else:
                self.service.remember_password(False)
                self.notify("App-Passwort aus dem Schlüsselbund gelöscht.")
        except Exception as error:
            self.loading_keyring = True
            row.set_active(not row.get_active())
            self.loading_keyring = False
            self.error(error)

    def check_mail(self, manual=False):
        """Postfach im Hintergrund prüfen (eigener Thread, blockiert andere Vorgänge nicht).
        Neue Antworten: Desktop-Benachrichtigung + Hinweis in der App."""
        if self.mail_checking:
            return
        if not self.service.password:
            if manual:
                self.notify("Für die Postfachprüfung fehlt das App-Passwort (Einstellungen → E-Mail-Konto).")
            return
        self.mail_checking = True
        if manual:
            self.status.set_text("Suche Antworten im Postfach …")
        import threading

        def worker():
            try:
                result, failure = self.service.check_mail(), None
            except Exception as error:
                result, failure = [], error
            GLib.idle_add(finish, result, failure)

        def finish(found, failure):
            self.mail_checking = False
            self.refresh()
            if failure:
                self.status.set_text(f"Postfachprüfung fehlgeschlagen: {failure}")
                if manual:
                    self.error(failure)
                return False
            for item in found:
                note = Gio.Notification.new(f"Antwort von {item['company']}")
                note.set_body(f"{item['kind']}: {item['summary']}"
                              + (f"\n{item['action']}" if item.get("action") else ""))
                note.set_default_action("app.show-applications")
                if item.get("pending"):
                    # Frage: soll Jobpilot antworten? Knöpfe direkt in der Benachrichtigung
                    note.set_title(f"{item['company']}: Antworten?")
                    note.add_button_with_target_value("Senden", "app.reply-approve", GLib.Variant("s", item["job_id"]))
                    note.add_button_with_target_value("Nicht senden", "app.reply-reject",
                                                      GLib.Variant("s", item["job_id"]))
                self.get_application().send_notification(f"reply-{item['job_id']}", note)
            if found:
                self.notify(f"{len(found)} neue Antwort(en) auf deine Bewerbungen – siehe „Bewerbungen“.")
                self.mascot_for_replies(found)     # Wölfchen läuft herein (gui_fortschritt.py)
            elif manual:
                self.notify("Keine neuen Antworten.")
            return False
        threading.Thread(target=worker, daemon=True).start()

    # --- Seite: Suche ---------------------------------------------------------------------
    def build_search(self):
        page = self.form_page("search", "Suche", "system-search-symbolic",
                              "Was, wo und wie gesucht wird. Kommas trennen alternative Suchbegriffe.")
        group = Adw.PreferencesGroup(title="Was und wo")
        page.add(group)
        self.entry_row(group, "terms", "Berufe oder Suchbegriffe (mit Komma trennen)")
        self.entry_row(group, "location", "Ort oder PLZ (leer = überall)",
                       "Deutschland: Umkreissuche · Österreich: bei „Automatisch“ das Bundesland dazu")
        self.radius = Adw.SpinRow.new_with_range(0, 200, 5)
        self.radius.set_title("Umkreis in km")
        self.radius.set_subtitle("Nur Bundesagentur; Arbeitnow vergleicht den Ort als Text")
        group.add(self.radius)
        self.offer_type = combo_row("Angebotsart", [(k, v[0]) for k, v in OFFER_TYPES.items()])
        group.add(self.offer_type)
        self.remote = Adw.SwitchRow(title="Nur Stellen mit Homeoffice/Remote")
        group.add(self.remote)

        group = Adw.PreferencesGroup(title="Quellen")
        page.add(group)
        self.source_rows = {}
        subtitles = {"ba": "Deutschland – größte Stellenbörse, mit Umkreissuche um Ort/PLZ",
                     "eures": "Österreich – offizielle EU-Stellensuche, enthält die Stellen des AMS",
                     "arbeitnow": "International, oft englischsprachig/Tech"}
        for key, name in SOURCES.items():
            row = Adw.SwitchRow(title=name, subtitle=subtitles.get(key, ""))
            group.add(row)
            self.source_rows[key] = row
        self.at_region = combo_row("Region (Österreich)", list(AT_REGIONS.items()),
                                   "Bundesland oder engere Region; „Automatisch“ nimmt sie aus Ort/PLZ")
        group.add(self.at_region)

        group = Adw.PreferencesGroup(title="Filter")
        page.add(group)
        self.entry_row(group, "required", "Diese Begriffe müssen vorkommen (optional)")
        self.entry_row(group, "excluded", "Diese Begriffe ausschließen (optional)")
        group = Adw.PreferencesGroup()
        page.add(group)
        group.add(button("Speichern und suchen", self.search, ["suggested-action", "pill"]))

    # --- Seite: Profil --------------------------------------------------------------------
    def build_profile(self):
        page = self.form_page("profile", "Profil", "avatar-default-symbolic",
                              "Deine Angaben sind die Grundlage für Bewertung, Anschreiben und Briefkopf.")
        group = Adw.PreferencesGroup(title="Kontakt (Briefkopf)")
        page.add(group)
        self.entry_row(group, "name", "Vollständiger Name")
        self.entry_row(group, "email", "E-Mail (auch Absender der Bewerbungen)")
        self.entry_row(group, "phone", "Telefon (optional)")
        self.entry_row(group, "street", "Straße und Hausnummer")
        self.entry_row(group, "city", "PLZ und Wohnort")
        # Wohnland: steuert Anschriftfeld (Land nur bei Post ins Ausland), Monatsnamen („Jänner“)
        # und welche Quellen die Suche vorschlägt. "Automatisch" leitet es aus der PLZ ab.
        self.country = combo_row("Land", COUNTRY_CHOICES, "Automatisch: 4-stellige PLZ = Österreich")
        group.add(self.country)

        group = Adw.PreferencesGroup(title="Erfahrung, Ausbildung und Qualifikationen",
                                     description="Nach einem Import den erkannten Text prüfen. Nur diese Angaben verwendet die KI.")
        page.add(group)
        frame, self.profile_text = text_view(260)
        group.add(frame)
        group.add(button("Lebenslauf importieren (PDF, DOCX, TXT)", lambda _: self.choose_file(
            "Lebenslauf öffnen", lambda path: set_text(self.profile_text, import_text(path))), "flat",
            "document-open-symbolic"))
        group = Adw.PreferencesGroup()
        page.add(group)
        self.entry_row(group, "skills", "Kenntnisse (mit Komma trennen)")

        # Vorlieben für Vorstellungsgespräche (für Terminvorschläge der Automatik)
        group = Adw.PreferencesGroup(
            title="Vorstellungsgespräche",
            description="Wann dir Gespräche am liebsten sind. Jobpilot rechnet Vorbereitung, Fahrt und Puffer "
                        "mit ein und schlägt nur Zeiten vor, die dazu in deinem Kalender frei sind.")
        page.add(group)
        days = hbox(4)
        days.set_margin_top(6)
        days.set_margin_bottom(6)
        self.day_toggles = []
        for index, name in enumerate(["Mo", "Di", "Mi", "Do", "Fr", "Sa"]):
            toggle = Gtk.ToggleButton(label=name)
            days.append(toggle)
            self.day_toggles.append(toggle)
        day_row = Adw.ActionRow(title="Bevorzugte Tage")
        day_row.add_suffix(days)
        group.add(day_row)
        self.pref_rows = {}
        for key, title, low, high, step in (("interview_from", "Frühestens ab (Uhr)", 6, 20, 1),
                                            ("interview_to", "Spätestens enden bis (Uhr)", 8, 22, 1),
                                            ("interview_minutes", "Übliche Gesprächsdauer (Minuten)", 15, 240, 15),
                                            ("prep_minutes", "Vorbereitungszeit davor (Minuten)", 0, 240, 15),
                                            ("buffer_minutes", "Puffer vor/nach Terminen (Minuten)", 0, 120, 5),
                                            ("notice_hours", "Mindestvorlauf (Stunden)", 0, 168, 12),
                                            ("travel_fixed", "Fahrzeit ohne Adresse/fest (Minuten)", 0, 240, 5)):
            row = Adw.SpinRow.new_with_range(low, high, step)
            row.set_title(title)
            group.add(row)
            self.pref_rows[key] = row
        self.travel_mode = combo_row("Anreise", TRAVEL_MODES,
                                     "Fahrzeit über OpenStreetMap von deiner Adresse zur Firma; online/telefonisch: 0")
        group.add(self.travel_mode)

        group = Adw.PreferencesGroup()
        page.add(group)
        group.add(button("Profil speichern", lambda _: self.save_form(), ["suggested-action", "pill"]))

    # --- Seite: Vorlage -------------------------------------------------------------------
    def build_template(self):
        page = self.form_page("template", "Vorlage", "document-edit-symbolic",
                              "Dein Musteranschreiben von der Anrede bis zum Gruß. Briefkopf, Datum und Betreff setzt das PDF selbst.")
        group = Adw.PreferencesGroup(
            description="Platzhalter: {firma} {stelle} {ort} {name} {email} {telefon} {strasse} {wohnort} "
                        "{profil} {skills} {datum}. Alte Firmen-/Stellennamen durch Platzhalter ersetzen.")
        page.add(group)
        frame, self.template = text_view(420)
        group.add(frame)
        group.add(button("Musterbewerbung importieren", lambda _: self.choose_file(
            "Musterbewerbung öffnen", lambda path: set_text(self.template, import_text(path))), "flat",
            "document-open-symbolic"))
        group = Adw.PreferencesGroup()
        page.add(group)
        self.template_confirmed = Adw.SwitchRow(
            title="Für den Vollautomatik-Modus freigeben",
            subtitle="Die Vorlage darf mit ausgefüllten Platzhaltern ohne Rückfrage versendet werden")
        group.add(self.template_confirmed)
        group = Adw.PreferencesGroup()
        page.add(group)
        group.add(button("Vorlage speichern", lambda _: self.save_form(), ["suggested-action", "pill"]))

    # --- Seite: Einstellungen -------------------------------------------------------------
    def build_settings(self):
        page = self.form_page("settings", "Einstellungen", "emblem-system-symbolic",
                              "Lokale KI, Automatik, E-Mail-Versand und Anhänge.")
        group = Adw.PreferencesGroup(title="Automatik")
        page.add(group)
        self.auto = Adw.SwitchRow(title="Automatik aktiv",
                                  subtitle="Sucht regelmäßig, solange Jobpilot geöffnet ist (beim Start immer aus)")
        self.auto.connect("notify::active", self.toggle_auto)
        group.add(self.auto)
        self.send_mode = combo_row("Versandmodus", SEND_MODES)
        self.send_mode.set_tooltip_text("Freigabe: alles landet unter „Freigabe“. Vollautomatisch: nur eindeutige Fälle "
                                        "(Passung ≥ Mindestwert, keine Lücken, genau eine E-Mail-Adresse) werden gesendet.")
        group.add(self.send_mode)
        self.draft_style = combo_row("Anschreiben erstellen mit", DRAFT_STYLES)
        group.add(self.draft_style)
        self.auto_ai_text = Adw.SwitchRow(title="KI-Texte vollautomatisch senden",
                                          subtitle="Sonst werden KI-formulierte Anschreiben immer zur Freigabe vorgelegt")
        group.add(self.auto_ai_text)
        self.min_score = Adw.SpinRow.new_with_range(0, 100, 5)
        self.min_score.set_title("Mindestpassung")
        group.add(self.min_score)
        self.daily_limit = Adw.SpinRow.new_with_range(1, 20, 1)
        self.daily_limit.set_title("Höchstens Bewerbungen pro Tag")
        group.add(self.daily_limit)
        # Leveling: Tagesziel (zählt für Serie/XP, höchstens das Limit) und Erinnerung
        self.daily_goal = Adw.SpinRow.new_with_range(1, 20, 1)
        self.daily_goal.set_title("Tagesziel (Bewerbungen pro Tag)")
        self.daily_goal.set_subtitle("Für XP und Erinnerung; höchstens so viele wie das Tageslimit")
        group.add(self.daily_goal)
        self.reminder = Adw.SwitchRow(title="An offene Bewerbungen erinnern",
                                      subtitle="Werktags eine Benachrichtigung, wenn das Tagesziel noch offen ist")
        group.add(self.reminder)
        self.reminder_hour = Adw.SpinRow.new_with_range(8, 21, 1)
        self.reminder_hour.set_title("Erinnern ab (Uhr)")
        group.add(self.reminder_hour)
        self.mascot_switch = Adw.SwitchRow(title="Maskottchen auf dem Desktop",
                                           subtitle="Ein kleiner Wolf läuft herein und erinnert bzw. informiert "
                                                    "(Antworten, Level, Tagesziel)")
        test = Gtk.Button(label="Testen", valign=Gtk.Align.CENTER)
        test.add_css_class("flat")
        test.connect("clicked", lambda _: self.mascot(
            {"title": "Hallo, ich bin Wölfchen! 🐺", "mood": "remind", "timeout": 20,
             "text": "Ich erinnere dich an dein Tagesziel und sag dir Bescheid, wenn Firmen antworten.",
             "buttons": [["progress", "Fortschritt"], ["ok", "Hallo!"]]}, force=True)
            or self.notify("Das Maskottchen braucht eine Wayland-Sitzung mit gtk4-layer-shell."))
        self.mascot_switch.add_suffix(test)
        group.add(self.mascot_switch)
        self.mascot_app = Adw.SwitchRow(title="Maskottchen im Programm",
                                        subtitle="Läuft unten im Fenster herum, zeigt auf Wichtiges, hängt ab "
                                                 "oder schläft – nimmt nie einen Klick weg")
        group.add(self.mascot_app)
        self.build_character_group(page)
        self.interval = Adw.SpinRow.new_with_range(30, 1440, 30)
        self.interval.set_title("Suchintervall in Minuten")
        group.add(self.interval)

        group = Adw.PreferencesGroup(title="Programmstart")
        page.add(group)
        self.autostart = Adw.SwitchRow(title="Beim Anmelden automatisch starten",
                                       subtitle="Damit Antworten und Termine auch ohne Öffnen geprüft werden")
        group.add(self.autostart)
        self.start_hidden = Adw.SwitchRow(
            title="Im Hintergrund starten und weiterlaufen",
            subtitle="Ohne Fenster starten; Schließen versteckt nur. Ganz beenden: Strg+Q oder „Beenden“")
        group.add(self.start_hidden)
        group.add(button("Jobpilot beenden", lambda _: self.quit_app(), "flat", "application-exit-symbolic"))

        group = Adw.PreferencesGroup(title="Lokale KI (Ollama)")
        page.add(group)
        self.entry_row(group, "model", "Modell (z. B. gemma3:4b oder gemma3:12b)")
        group.add(button("Installierte Modelle anzeigen", lambda _: self.work(
            lambda: "Installiert: " + ", ".join(item["name"] for item in request_json("http://127.0.0.1:11434/api/tags")["models"])),
            "flat"))

        group = Adw.PreferencesGroup(title="E-Mail-Konto")
        page.add(group)
        self.entry_row(group, "smtp_host", "SMTP-Server")
        self.smtp_port = Adw.SpinRow.new_with_range(1, 65535, 1)
        self.smtp_port.set_title("SMTP-Port")
        self.smtp_port.set_subtitle("465 für SSL, meist 587 für STARTTLS")
        group.add(self.smtp_port)
        self.security = combo_row("Verschlüsselung", [("SSL", "SSL"), ("STARTTLS", "STARTTLS")])
        group.add(self.security)
        self.entry_row(group, "smtp_user", "Benutzername")
        self.password = Adw.PasswordEntryRow(title="App-Passwort (nur für diese Sitzung)")
        # Aufgedecktes Passwort automatisch wieder verdecken, sobald das Feld verlassen wird
        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda *_: self.hide_password())
        self.password.add_controller(focus)
        group.add(self.password)
        self.letter_pdf = Adw.SwitchRow(title="Unterlagen als PDF anhängen",
                                        subtitle="Mappe aus Deckblatt, Anschreiben, Lebenslauf, Zeugnissen + kurze Begleitmail; "
                                                 "aus = nur das Anschreiben im Mailtext")
        group.add(self.letter_pdf)

        group = Adw.PreferencesGroup(
            title="Antworten im Postfach",
            description="Jobpilot liest nur (Mails bleiben ungelesen, nichts wird gelöscht) und ordnet Antworten "
                        "deinen Bewerbungen zu. Bei web.de/GMX muss im Postfach „IMAP-Zugriff“ erlaubt sein.")
        page.add(group)
        self.entry_row(group, "imap_host", "IMAP-Server (leer = aus SMTP abgeleitet, z. B. imap.web.de)")
        self.imap_port = Adw.SpinRow.new_with_range(1, 65535, 1)
        self.imap_port.set_title("IMAP-Port")
        self.imap_port.set_subtitle("993 für SSL")
        group.add(self.imap_port)
        self.mail_check = Adw.SwitchRow(title="Beim Start und alle 30 Minuten nach Antworten suchen")
        group.add(self.mail_check)
        self.keyring = Adw.SwitchRow(
            title="App-Passwort im Schlüsselbund speichern",
            subtitle="Verschlüsselt im System-Schlüsselbund, nie in einer Datei. Nötig, damit Jobpilot beim "
                     "Start ohne Eingabe prüfen kann. Ausschalten löscht es wieder.")
        self.keyring.connect("notify::active", self.toggle_keyring)
        group.add(self.keyring)
        group.add(button("Jetzt nach Antworten suchen", lambda _: self.check_mail(manual=True), "flat",
                         "mail-message-new-symbolic"))

        group = Adw.PreferencesGroup(
            title="Google Kalender und automatische Antworten",
            description="Einmalig in der Google Cloud Console eine OAuth-Client-ID vom Typ „Desktop-App“ anlegen "
                        "(Anleitung in der README). Jobpilot darf nur Termine eintragen/ändern und deine "
                        "Belegt-Zeiten sehen; das Zugangs-Token liegt im Schlüsselbund.")
        page.add(group)
        self.entry_row(group, "google_client_id", "Client-ID")
        secret = Adw.PasswordEntryRow(title="Client-Secret")
        group.add(secret)
        self.rows["google_client_secret"] = secret
        self.calendar_row = Adw.ActionRow(title="Kalender")
        self.calendar_button = button("Mit Google verbinden", lambda _: self.connect_calendar(), "suggested-action",
                                      "x-office-calendar-symbolic")
        self.calendar_row.add_suffix(self.calendar_button)
        group.add(self.calendar_row)
        self.auto_schedule = Adw.SwitchRow(
            title="Gesprächstermine automatisch abstimmen",
            subtitle="Einladungen lesen, Kalender prüfen, zusagen oder freie Termine vorschlagen, eintragen")
        self.auto_schedule.connect("notify::active", self.toggle_auto_reply, "auto_schedule")
        group.add(self.auto_schedule)
        self.auto_offer = Adw.SwitchRow(title="Auf Zusagen automatisch antworten",
                                        subtitle="Kurzer Dank und „ich melde mich zu den Details“ – nichts Verbindliches")
        self.auto_offer.connect("notify::active", self.toggle_auto_reply, "auto_offer_reply")
        group.add(self.auto_offer)
        self.confirm_auto = Adw.SwitchRow(
            title="Vor jeder automatischen Antwort nachfragen",
            subtitle="Benachrichtigung mit „Senden“/„Nicht senden“; erst danach wird geantwortet und eingetragen")
        group.add(self.confirm_auto)

        group = Adw.PreferencesGroup()
        page.add(group)
        group.add(button("Einstellungen speichern", lambda _: self.save_form(), ["suggested-action", "pill"]))

    # --- Seite: Unterlagen ----------------------------------------------------------------
    def build_character_group(self, page):
        """Charakter des Maskottchens: gezeichnetes Wölfchen oder ein VTuber-Modell (VRM)."""
        group = Adw.PreferencesGroup(title="Charakter",
                                     description="VTuber-Modelle (.vrm) aus ~/VTuber und dem Charakter-Ordner. "
                                                 "Kostenlose Modelle gibt es z. B. bei VRoid Hub und BOOTH – "
                                                 "bitte die Nutzungsbedingungen des Modells beachten.")
        page.add(group)
        self.character_row = Adw.ComboRow(title="Maskottchen")
        self.character_row.connect("notify::selected", self.on_character_selected)
        group.add(self.character_row)
        row = Adw.ActionRow(title="Weitere Charaktere")
        for text, handler in (("VRM hinzufügen …", self.add_character),
                              ("Ordner öffnen", lambda _: (charaktere.FOLDER.mkdir(parents=True, exist_ok=True),
                                                           self.open_path(charaktere.FOLDER))),
                              ("Modelle finden", lambda _: [Gtk.UriLauncher.new(url).launch(self, None, None, None)
                                                            for _name, url in charaktere.SITES])):
            widget = Gtk.Button(label=text, valign=Gtk.Align.CENTER)
            widget.add_css_class("flat")
            widget.connect("clicked", handler)
            row.add_suffix(widget)
        group.add(row)

    def refresh_characters(self):
        """Auswahlliste neu füllen (z. B. nach "VRM hinzufügen") und gewählten Eintrag markieren."""
        self.characters = charaktere.available()
        chosen = charaktere.current(self.store.section("settings"))["id"]
        self.loading_characters = True
        # Ersteller mit anzeigen (bei vielen Modellen Pflicht laut Lizenz, z. B. "credit=necessary")
        self.character_row.set_model(Gtk.StringList.new(
            [c["name"] + (f" – von {c['author']}" if c.get("author") else "") for c in self.characters]))
        self.character_row.set_selected(next(i for i, c in enumerate(self.characters) if c["id"] == chosen))
        self.loading_characters = False
        self.woelfchen.set_character(self.characters[self.character_row.get_selected()])

    def on_character_selected(self, row, _param):
        if getattr(self, "loading_characters", False) or not getattr(self, "characters", None):
            return
        character = self.characters[row.get_selected()]
        self.store.change(lambda data: data["settings"].update(character=character["id"]))
        self.woelfchen.set_character(character)            # sofort wechseln
        self.notify(f"Maskottchen: {character['name']}")

    def add_character(self, _):
        def chosen(path):
            character = charaktere.add(path)
            self.store.change(lambda data: data["settings"].update(character=character["id"]))
            self.refresh_characters()
            self.notify(f"{character['name']} ist dabei!")
        self.choose_file("VTuber-Modell (.vrm) wählen", chosen)

    def build_documents(self):
        page = self.form_page("documents", "Unterlagen", "folder-documents-symbolic",
                              "Deine Bewerbung. Jobpilot passt sie für jede Stelle an – am besten als komplette Datei "
                              "in deinem eigenen Design, sonst aus einzelnen Unterlagen.")
        self.doc_rows = {}
        self.build_application_group(page)
        group = Adw.PreferencesGroup(title="Oder: einzelne Unterlagen",
                                     description="Werden nur verwendet, wenn oben keine komplette Bewerbung hinterlegt ist.")
        page.add(group)
        tips = {"cover": "PDF oder Bild. Das Foto daraus kommt auf das neue Deckblatt.",
                "cv": "PDF (oder Bild). Kommt unverändert in die Mappe; der Text dient als Profil.",
                "letter": "PDF, DOCX oder TXT. Dein bisheriges Anschreiben – Jobpilot passt es je Stelle nur an (Firma, Stelle, Bezug).",
                "photo": "Optional – sonst wird das Foto aus dem Deckblatt verwendet."}
        for kind in ("cover", "cv", "letter", "photo"):
            row = Adw.ActionRow(title=DOC_TITLES[kind], subtitle=tips[kind])
            row.add_suffix(button("", lambda _, k=kind: self.choose_file(DOC_TITLES[k] + " auswählen",
                                  lambda path, k=k: self.upload_document(k, path)), "flat", "document-open-symbolic",
                                  "Hochladen / ersetzen"))
            row.add_suffix(button("", lambda _, k=kind: self.open_document(k), "flat", "document-open-recent-symbolic",
                                  "Öffnen"))
            row.add_suffix(button("", lambda _, k=kind: self.remove_document(k), "flat", "user-trash-symbolic", "Entfernen"))
            group.add(row)
            self.doc_rows[kind] = row
        self.photo_preview = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
        self.photo_preview.set_size_request(72, 92)
        self.doc_rows["photo"].add_prefix(self.photo_preview)

        group = Adw.PreferencesGroup(title="Zeugnisse und Nachweise",
                                     description="In dieser Reihenfolge hinten an die Mappe (PDF oder Bilder).")
        page.add(group)
        self.certificate_group = group
        self.certificate_rows = []
        group.set_header_suffix(button("Hinzufügen", lambda _: self.choose_file(
            "Zeugnis auswählen", lambda path: self.upload_document("certificates", path)), "flat", "list-add-symbolic"))

        group = Adw.PreferencesGroup(title="Aufbau der Mappe")
        page.add(group)
        self.cover_mode = combo_row("Deckblatt", COVER_MODES)
        group.add(self.cover_mode)
        self.package_mode = combo_row("Versand als", PACKAGE_MODES)
        group.add(self.package_mode)
        row = hbox(6)
        row.append(button("Lebenslauf-Text ins Profil", lambda _: self.adopt_text("cv"), "flat", "avatar-default-symbolic",
                          "Ersetzt den Profiltext durch den Text des Lebenslaufs"))
        row.append(button("Anschreiben als Vorlage", lambda _: self.adopt_text("letter"), "flat",
                          "document-edit-symbolic", "Ersetzt die Vorlage durch den Text des Anschreibens"))
        group.add(row)

        group = Adw.PreferencesGroup(title="Weitere Anhänge", description="Werden zusätzlich an jede Mail gehängt (z. B. Portfolio).")
        page.add(group)
        self.attachments = []
        self.attachment_label = label("Keine weiteren Anhänge", "dim-label")
        group.add(self.attachment_label)
        row = hbox(6)
        row.append(button("Datei hinzufügen", lambda _: self.choose_file("Anhang auswählen", self.add_attachment),
                          None, "list-add-symbolic"))
        row.append(button("Liste leeren", self.clear_attachments, "flat"))
        group.add(row)
        group = Adw.PreferencesGroup()
        page.add(group)
        group.add(button("Speichern", lambda _: self.save_form(), ["suggested-action", "pill"]))

    def build_application_group(self, page):
        """Komplette Bewerbung als Designvorlage: Upload, erkannte Seiten und alte Angaben."""
        group = Adw.PreferencesGroup(
            title="Komplette Bewerbung als Vorlage",
            description="Lade deine ganze Bewerbung als eine PDF- oder Word-Datei hoch. Design und Format bleiben "
                        "erhalten – für jede Stelle werden nur Firma, Stelle, Datum, Anschrift und Brieftext "
                        "ausgetauscht. Die Vorschau zeigt Vorher und Nachher.")
        page.add(group)
        row = Adw.ActionRow(title=DOC_TITLES["application"], subtitle="Noch nicht hochgeladen")
        row.add_suffix(button("", lambda _: self.choose_file("Komplette Bewerbung auswählen",
                              lambda path: self.upload_document("application", path)), "flat",
                              "document-open-symbolic", "Hochladen / ersetzen"))
        row.add_suffix(button("", lambda _: self.open_document("application"), "flat",
                              "document-open-recent-symbolic", "Öffnen"))
        row.add_suffix(button("", lambda _: self.remove_document("application"), "flat", "user-trash-symbolic",
                              "Entfernen"))
        group.add(row)
        self.doc_rows["application"] = row
        self.application_status = label("", ["caption", "dim-label"])
        self.application_status.set_margin_top(6)
        group.add(self.application_status)

        # Erkennung prüfen/korrigieren: diese Texte werden in der Vorlage ersetzt
        self.application_group = Adw.PreferencesGroup(
            title="Erkennung prüfen",
            description="Diese alten Angaben werden ersetzt. Leer lassen = automatisch erkannt.")
        page.add(self.application_group)
        self.old_company = Adw.EntryRow(title="Alte Firma (erste Zeile des Anschriftfelds)")
        self.old_title = Adw.EntryRow(title="Alte Stellenbezeichnung")
        self.application_group.add(self.old_company)
        self.application_group.add(self.old_title)
        self.role_rows = []
        self.application_group.set_header_suffix(button("Übernehmen", lambda _: self.save_application_fields(),
                                                         "flat", "object-select-symbolic"))
        self.application_key = None

    def refresh_application(self, docs):
        """Erkannte Seiten und Angaben anzeigen (nur neu einlesen, wenn sich etwas geändert hat)."""
        key = (docs.get("application_pdf", ""), repr(docs.get("application_fields", {})))
        if key == self.application_key:
            return
        self.application_key = key
        for row in self.role_rows:
            self.application_group.remove(row)
        self.role_rows = []
        try:
            info = self.service.application_info()
        except Exception as error:          # z. B. Datei gelöscht oder beschädigt
            info = None
            self.application_status.set_text(f"Vorlage nicht lesbar: {error}")
        self.application_group.set_visible(info is not None)
        if info is None:
            if not docs.get("application"):
                self.application_status.set_text("Ohne Vorlage baut Jobpilot die Mappe aus den Einzelteilen unten.")
            return
        fields = docs.get("application_fields", {})
        self.old_company.set_text(fields.get("company") or info["company"])
        self.old_title.set_text(fields.get("title") or info["title"])
        keys = [k for k, _ in PAGE_ROLES]
        for index, role in enumerate(info["roles"]):
            row = combo_row(f"Seite {index + 1}", PAGE_ROLES)
            row.set_selected(keys.index(role))
            self.application_group.add(row)
            self.role_rows.append(row)
        status = [f"{info['pages']} Seiten erkannt. Ersetzt wird: " + ", ".join(
            part for part in (info["company"] and f"„{info['company']}“", info["title"] and f"„{info['title']}“",
                              info["date"] and f"Datum {info['date']}", "Anschriftfeld und Brieftext") if part)]
        status += info["problems"]
        self.application_status.set_text("\n".join(status))

    def save_application_fields(self):
        keys = [k for k, _ in PAGE_ROLES]
        roles = [keys[row.get_selected()] for row in self.role_rows]
        if roles and "letter" not in roles:
            self.notify("Mindestens eine Seite muss das Anschreiben sein.")
            return
        self.service.set_application_fields(self.old_company.get_text(), self.old_title.get_text(), roles)
        self.preview_for = None
        self.refresh()
        self.notify("Erkennung gespeichert – die Vorschau wird neu erstellt.")

    def refresh_documents(self, data):
        docs = data["settings"].get("documents", {})
        for kind, row in self.doc_rows.items():
            path = docs.get(kind, "")
            row.set_subtitle(Path(path).name.split("_", 2)[-1] if path else "Noch nicht hochgeladen")
        self.refresh_application(docs)
        photo = docs.get("photo", "")
        self.photo_preview.set_filename(photo if photo else None)
        if not photo and docs.get("cover"):
            self.doc_rows["photo"].set_subtitle("Wird automatisch aus deinem Deckblatt übernommen")
        for row in self.certificate_rows:
            self.certificate_group.remove(row)
        self.certificate_rows = []
        for index, path in enumerate(docs.get("certificates", [])):
            row = Adw.ActionRow(title=Path(path).name.split("_", 2)[-1])
            row.add_suffix(button("", lambda _, i=index: self.remove_document("certificates", i), "flat",
                                  "user-trash-symbolic", "Entfernen"))
            self.certificate_group.add(row)
            self.certificate_rows.append(row)

    def upload_document(self, kind, path):
        if kind == "application":
            # Word wird mit LibreOffice umgewandelt (ein paar Sekunden): im Hintergrund
            def done(message):
                self.load_form()
                self.preview_for = None
                self.refresh()
                self.notify(message)
            self.work(lambda: self.service.import_document(kind, path), done)
            return
        try:
            message = self.service.import_document(kind, path)
            self.load_form()          # Profil/Vorlage können sich geändert haben
            self.preview_for = None
            self.refresh()
            self.notify(message)
        except Exception as error:
            self.error(error)

    def remove_document(self, kind, index=None):
        self.service.remove_document(kind, index)
        self.preview_for = None
        self.refresh()

    def open_document(self, kind):
        path = self.store.section("settings").get("documents", {}).get(kind, "")
        if path:
            self.open_path(path)
        else:
            self.notify("Noch nicht hochgeladen.")

    def adopt_text(self, kind):
        try:
            text = self.service.document_text(kind)
        except Exception as error:
            self.error(error)
            return
        if kind == "cv":
            set_text(self.profile_text, text)
            self.notify("Lebenslauf-Text ins Profil übernommen – bitte prüfen und speichern.")
        else:
            set_text(self.template, text)
            self.notify("Anschreiben als Vorlage übernommen – bitte prüfen und speichern.")

    # --- Reiter: Vorschau -----------------------------------------------------------------
    def build_preview_tab(self):
        box = vbox(8)
        top = hbox(8)
        self.preview_info = label("Die Vorschau zeigt die komplette Mappe für diese Stelle.", "dim-label")
        self.preview_info.set_hexpand(True)
        top.append(self.preview_info)
        # Nur mit Designvorlage: Vorher/Nachher nebeneinander, Änderungen gelb markieren
        self.compare_toggle = Gtk.ToggleButton(label="Vorher / Nachher", active=True)
        self.compare_toggle.connect("toggled", lambda *_: self.show_preview())
        self.marks_toggle = Gtk.ToggleButton(label="Änderungen markieren", active=True)
        self.marks_toggle.connect("toggled", lambda *_: self.show_preview())
        for toggle in (self.compare_toggle, self.marks_toggle):
            toggle.add_css_class("flat")
            toggle.set_visible(False)
            top.append(toggle)
        self.preview_result = None
        top.append(button("Aktualisieren", lambda _: self.make_preview(force=True), None, "view-refresh-symbolic"))
        top.append(button("Als PDF öffnen", self.preview_pdf, "flat", "x-office-document-symbolic"))
        box.append(top)
        self.preview_pages = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                                         min_children_per_line=1, max_children_per_line=3,
                                         column_spacing=16, row_spacing=16)
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(self.preview_pages)
        box.append(scroll)
        return box

    def maybe_preview(self):
        if self.detail_stack.get_visible_child_name() == "preview" and self.current_id and self.preview_for != self.current_id:
            self.make_preview()

    def make_preview(self, force=False):
        if not self.current_id:
            return
        if self.draft_dirty and not self.save_draft(quiet=True):
            return
        job_id = self.current_id
        self.preview_info.set_text("Vorschau wird erstellt …")

        def done(result):
            self.preview_for = job_id
            self.preview_result = result
            self.show_preview()
        self.work(lambda: self.service.preview(job_id), done)

    def show_preview(self):
        """Vorschaubilder anzeigen: normal alle Seiten, mit Vorlage Seite für Seite Vorher | Nachher."""
        result = self.preview_result
        self.preview_pages.remove_all()
        if not result:
            return
        compare_possible = bool(result["before"])
        for toggle in (self.compare_toggle, self.marks_toggle):
            toggle.set_visible(compare_possible)
        compare = compare_possible and self.compare_toggle.get_active()
        after = result["marked"] if compare_possible and self.marks_toggle.get_active() else result["after"]

        def picture(path, caption=None):
            box = vbox(4)
            if caption:
                box.append(label(caption, ["caption-heading", "dim-label"]))
            image = Gtk.Picture.new_for_filename(str(path))
            image.set_can_shrink(True)
            image.set_size_request(320, 452)
            image.add_css_class("card")
            box.append(image)
            return box

        self.preview_pages.set_max_children_per_line(2 if compare else 3)
        for index, page in enumerate(after):
            if compare:
                pair = hbox(12)
                if index < len(result["before"]):
                    pair.append(picture(result["before"][index], f"Seite {index + 1} · Vorher"))
                pair.append(picture(page, f"Seite {index + 1} · Nachher"))
                self.preview_pages.append(pair)
            else:
                self.preview_pages.append(picture(page))
        text = f"{len(after)} Seiten – so sieht die angepasste Bewerbung für diese Stelle aus."
        if compare_possible and self.marks_toggle.get_active():
            text += " Gelb = geändert (nur in der Vorschau)."
        if result["warnings"]:
            text += "\n" + " ".join(result["warnings"])
        self.preview_info.set_text(text)

    def build_history(self):
        page = self.form_page("history", "Verlauf", "document-open-recent-symbolic",
                              "„Gesendet“ heißt: dein Mailserver hat die Bewerbung angenommen – keine Empfangsbestätigung der Firma.")
        group = Adw.PreferencesGroup()
        page.add(group)
        frame, self.history_text = text_view(520, editable=False)
        group.add(frame)

    # --- Formular laden/speichern ---------------------------------------------------------
    def load_form(self):
        data = self.store.snapshot()
        for group in ("profile", "search", "settings"):
            for key, value in data[group].items():
                if key in self.rows:
                    self.rows[key].set_text(str(value))
        set_text(self.profile_text, data["profile"]["summary"])
        set_text(self.template, data["template"])
        search, settings = data["search"], data["settings"]
        self.radius.set_value(int(search.get("radius", 25)))
        self.offer_type.set_selected(list(OFFER_TYPES).index(search.get("offer_type", "arbeit")))
        self.remote.set_active(search["remote_only"])
        region = search.get("at_region", "")
        self.at_region.set_selected(list(AT_REGIONS).index(region) if region in AT_REGIONS else 0)
        country = data["profile"].get("country", "")
        self.country.set_selected([k for k, _ in COUNTRY_CHOICES].index(country)
                                  if country in dict(COUNTRY_CHOICES) else 0)
        for key, row in self.source_rows.items():
            row.set_active(key in search.get("sources", []))
        self.template_confirmed.set_active(settings["template_confirmed"])
        self.send_mode.set_selected([k for k, _ in SEND_MODES].index(settings.get("send_mode", "approval")))
        self.draft_style.set_selected([k for k, _ in DRAFT_STYLES].index(settings.get("draft_style", "template")))
        self.auto_ai_text.set_active(settings.get("auto_ai_text", False))
        self.min_score.set_value(int(settings["min_score"]))
        self.daily_limit.set_value(int(settings["daily_limit"]))
        self.daily_goal.set_value(int(settings.get("daily_goal", 3)))
        self.reminder.set_active(bool(settings.get("reminder", True)))
        self.reminder_hour.set_value(int(settings.get("reminder_hour", 16)))
        self.mascot_switch.set_active(bool(settings.get("mascot", True)))
        self.mascot_app.set_active(bool(settings.get("mascot_app", True)))
        self.refresh_characters()
        self.interval.set_value(int(settings["interval_minutes"]))
        self.smtp_port.set_value(int(settings["smtp_port"]))
        self.security.set_selected(0 if settings["smtp_security"] == "SSL" else 1)
        self.letter_pdf.set_active(settings.get("letter_pdf", True))
        docs = settings.get("documents", {})
        self.cover_mode.set_selected(0 if docs.get("cover_mode", "generate") == "generate" else 1)
        self.package_mode.set_selected(0 if docs.get("package", "single") == "single" else 1)
        self.attachments = list(settings["attachments"])
        self.show_attachments()
        self.password.set_text(self.service.password)
        profile = data["profile"]
        for index, toggle in enumerate(self.day_toggles):
            toggle.set_active(index in profile.get("interview_days", [0, 1, 2, 3, 4]))
        defaults_ = termine.DEFAULT_PREFS
        for key, row in self.pref_rows.items():
            row.set_value(int(profile.get(key, defaults_[key])))
        self.travel_mode.set_selected([k for k, _ in TRAVEL_MODES].index(profile.get("travel_mode", "auto")))
        for key in ("google_client_id", "google_client_secret"):
            self.rows[key].set_text(settings.get(key, ""))
        self.loading_switches = True              # Schalter setzen, ohne Einwilligungsdialog
        self.auto_schedule.set_active(settings.get("auto_schedule", False))
        self.auto_offer.set_active(settings.get("auto_offer_reply", False))
        self.confirm_auto.set_active(settings.get("confirm_auto_reply", True))
        self.autostart.set_active(settings.get("autostart", True))
        self.start_hidden.set_active(settings.get("start_hidden", True))
        self.loading_switches = False
        self.show_calendar_status(settings)
        self.imap_port.set_value(int(settings.get("imap_port", 993)))
        self.mail_check.set_active(settings.get("mail_check", True))
        self.loading_keyring = True                 # Schalter setzen, ohne zu speichern/löschen
        self.keyring.set_active(settings.get("keyring", False))
        self.loading_keyring = False

    def save_form(self, notify=True):
        try:
            values = {key: row.get_text().strip() for key, row in self.rows.items()}
            if values["email"] and not valid_email(values["email"]):
                raise ValueError("Bitte eine gültige E-Mail-Adresse im Profil eintragen.")
            template = text_value(self.template)
            profile = {key: values[key] for key in ("name", "email", "phone", "street", "city", "skills")}
            profile["summary"] = text_value(self.profile_text)
            # Gesprächs-Vorlieben
            profile["interview_days"] = [i for i, toggle in enumerate(self.day_toggles) if toggle.get_active()]
            if not profile["interview_days"]:
                raise ValueError("Bitte mindestens einen bevorzugten Tag für Gespräche wählen.")
            profile.update({key: int(row.get_value()) for key, row in self.pref_rows.items()})
            if profile["interview_to"] <= profile["interview_from"]:
                raise ValueError("Die Uhrzeit „bis“ muss nach „ab“ liegen.")
            profile["travel_mode"] = TRAVEL_MODES[self.travel_mode.get_selected()][0]
            profile["country"] = COUNTRY_CHOICES[self.country.get_selected()][0]
            sources = [key for key, row in self.source_rows.items() if row.get_active()]
            region = list(AT_REGIONS)[self.at_region.get_selected()]
            # Erstmals Österreich als Wohnland: Österreich-Quelle mit automatischer Region einschalten,
            # sonst sucht Jobpilot nur in Deutschland weiter
            wanted = {"sources": sources, "at_region": region}
            if land.adopt_country(wanted, self.store.section("profile"), profile):
                sources, region = wanted["sources"], wanted["at_region"]
                self.source_rows["eures"].set_active(True)
                self.at_region.set_selected(list(AT_REGIONS).index(region))
                self.notify("Wohnland Österreich: Die Österreich-Suche (EURES/AMS) ist jetzt eingeschaltet.")
            if not sources:
                raise ValueError("Bitte mindestens eine Quelle für die Suche einschalten.")

            def update(data):
                data["profile"].update(profile)        # zusammenführen: nichts geht verloren
                for key in ("terms", "location", "required", "excluded"):
                    data["search"][key] = values[key]
                data["search"].update(remote_only=self.remote.get_active(), pages=3, sources=sources,
                                      radius=int(self.radius.get_value()),
                                      offer_type=list(OFFER_TYPES)[self.offer_type.get_selected()],
                                      at_region=region)
                data["template"] = template
                data["settings"].update(
                    model=values["model"], smtp_host=values["smtp_host"], smtp_user=values["smtp_user"],
                    imap_host=values["imap_host"], imap_port=int(self.imap_port.get_value()),
                    mail_check=self.mail_check.get_active(),
                    google_client_id=values["google_client_id"], google_client_secret=values["google_client_secret"],
                    confirm_auto_reply=self.confirm_auto.get_active(),
                    autostart=self.autostart.get_active(), start_hidden=self.start_hidden.get_active(),
                    smtp_port=int(self.smtp_port.get_value()),
                    smtp_security="SSL" if self.security.get_selected() == 0 else "STARTTLS",
                    min_score=int(self.min_score.get_value()), daily_limit=int(self.daily_limit.get_value()),
                    daily_goal=int(self.daily_goal.get_value()), reminder=self.reminder.get_active(),
                    reminder_hour=int(self.reminder_hour.get_value()), mascot=self.mascot_switch.get_active(),
                    mascot_app=self.mascot_app.get_active(),
                    interval_minutes=int(self.interval.get_value()),
                    send_mode=SEND_MODES[self.send_mode.get_selected()][0],
                    draft_style=DRAFT_STYLES[self.draft_style.get_selected()][0],
                    auto_ai_text=self.auto_ai_text.get_active(), letter_pdf=self.letter_pdf.get_active(),
                    template_confirmed=self.template_confirmed.get_active(), attachments=list(self.attachments))
                # Dateipfade der Unterlagen bleiben, nur die Auswahl zum Aufbau wird gespeichert
                data["settings"].setdefault("documents", {}).update(
                    cover_mode=COVER_MODES[self.cover_mode.get_selected()][0],
                    package=PACKAGE_MODES[self.package_mode.get_selected()][0])
            self.store.change(update)
            self.sync_autostart()
            self.service.password = self.password.get_text()
            if notify:
                self.notify("Gespeichert.")
            return True
        except Exception as error:
            self.error(error)
            return False

    # --- Anzeige aktualisieren ------------------------------------------------------------
    def refresh(self):
        data = self.store.snapshot()
        self.refresh_documents(data)
        self.refresh_jobs(data)
        self.refresh_queue(data)
        self.refresh_applications(data)
        self.refresh_progress(data)
        lines = [local_time(entry["time"]) + "  ·  " + entry["message"] for entry in reversed(data["history"][-300:])]
        set_text(self.history_text, "\n\n".join(lines) or "Hier erscheinen Suchläufe und Bewerbungen.")

    def refresh_jobs(self, data=None):
        data = data or self.store.snapshot()
        keep = self.status_filter.get_selected()
        wanted = STATUS_FILTERS[keep][1]
        query = self.text_filter.get_text().casefold().strip()
        minimum = int(data["settings"]["min_score"])
        jobs = [j for j in data["jobs"] if wanted(j["status"])
                and (not query or query in f"{j['title']} {j['company']} {j['location']}".casefold())]
        jobs.sort(key=lambda j: (-(j.get("review") or {}).get("score", -1), j["title"]))
        self.job_ids = [job["id"] for job in jobs]
        self.jobs_list.remove_all()
        total_sent = sum(j["status"] in FINAL_STATES for j in data["jobs"])
        self.count.set_text(f"{len(jobs)} von {len(data['jobs'])} Stellen · {total_sent} Bewerbungen erfasst")
        for index, job in enumerate(jobs):
            item = vbox(3, 8)
            top = hbox(6)
            title = label(job["title"], "heading")
            title.set_hexpand(True)
            title.set_lines(2)
            top.append(title)
            review = job.get("review")
            if review:
                stale = review.get("fingerprint") != context_fingerprint(data["profile"], job)
                text = f"{review['score']}" + (" ⟳" if stale else "")
                badge = label(text, ["caption-heading", score_css(review["score"], minimum)], wrap=False)
                badge.set_tooltip_text("KI-Passung" + (" (veraltet – neu prüfen)" if stale else ""))
                top.append(badge)
            item.append(top)
            distance = f" · {job['distance_km']} km" if job.get("distance_km") not in (None, "") else ""
            item.append(label(f"{job['company']} · {job['location']}{distance}", ["dim-label", "caption"]))
            item.append(label(f"{job['status']} · {job['source']}", ["caption", "accent" if job["status"] == QUEUE_STATE else "dim-label"]))
            self.jobs_list.append(item)
            if job["id"] == self.current_id:
                self.jobs_list.select_row(self.jobs_list.get_row_at_index(index))
        if self.current_id:
            try:
                self.show_job(self.current_id, data)
            except ValueError:
                self.current_id = None

    def select_job(self, _, row):
        if row is None or row.get_index() >= len(self.job_ids):
            return
        job_id = self.job_ids[row.get_index()]
        if job_id == self.current_id:
            return
        if self.draft_dirty and self.current_id:
            self.save_draft(quiet=True)   # Wechsel der Stelle: Änderungen nicht verlieren
        self.current_id = job_id
        self.draft_dirty = False
        self.show_job(job_id)
        self.preview_pages.remove_all()
        self.preview_result = None
        self.preview_info.set_text("Die Vorschau zeigt die komplette Mappe für diese Stelle.")
        self.maybe_preview()

    def show_job(self, job_id, data=None):
        data = data or self.store.snapshot()
        job = get_job(data, job_id)
        self.job_title.set_text(job["title"])
        distance = f" · {job['distance_km']} km entfernt" if job.get("distance_km") not in (None, "") else ""
        pay = land.salary_label(job.get("salary"))
        pay = f" · {pay}" if pay else ""
        self.job_meta.set_text(f"{job['company']} · {job['location']}{distance}{pay} · {job['source']} · {job['status']}")
        ad = job["description"] if job.get("description_loaded", True) else \
            "Die Beschreibung wird beim Prüfen oder Erstellen des Anschreibens geladen.\nOder „Originalanzeige“ öffnen."
        if job["email_candidates"]:
            ad = "E-Mail-Adressen in der Anzeige: " + ", ".join(job["email_candidates"]) + "\n\n" + ad
        set_text(self.ad_view, ad)

        sections = [keyword_review(data["profile"], job)]
        review = job.get("review")
        if review:
            sections += [f"KI-PASSUNG: {review['score']}/100 · Modell {review['model']}", review["summary"]]
            for key, title in (("strengths", "Passt zu dir"), ("gaps", "Lücken"), ("uncertainties", "Offene Punkte")):
                sections.append(title + ":\n" + ("\n".join("• " + value for value in review[key]) or "Keine genannt"))
            for evidence in review["evidence"]:
                sections.append("Beleg im Profil: „" + evidence["profile_quote"] + "“\nBeleg in der Anzeige: „" + evidence["job_quote"] + "“")
        else:
            sections.append("Noch keine KI-Bewertung. Oben „Mit Profil prüfen“ wählen.")
        set_text(self.review_view, "\n\n".join(sections))

        # Anschreiben nur laden, wenn keine ungespeicherten Änderungen darin stehen
        if not self.draft_dirty:
            self.loading_draft = True
            set_text(self.draft, job["draft"])
            self.loading_draft = False
            self.recipient.set_text(job["recipient"])
            self.confirm_recipient.set_active(job["recipient_confirmed"])
            self.approve_draft.set_active(job["draft_approved"])
            address = job.get("address") or {}
            self.loading_draft = True            # Befüllen ist keine Eingabe
            self.company_row.set_text("" if firma.is_placeholder(job["company"]) else job["company"])
            self.address_street.set_text(address.get("street", ""))
            self.address_place.set_text(" ".join(part for part in (address.get("postcode", ""), address.get("city", "")) if part))
            self.loading_draft = False
        self.address_group.set_description(firma.problem(job) or address_note(job))
        while child := self.candidates.get_first_child():
            self.candidates.remove(child)
        if job["email_candidates"]:
            self.candidates.append(label("In der Anzeige gefunden:", ["dim-label", "caption"], wrap=False))
        for address in job["email_candidates"]:
            self.candidates.append(button(address, lambda _, a=address: self.recipient.set_text(a), "flat",
                                          "mail-unread-symbolic", "Diese Adresse übernehmen"))

    def on_draft_changed(self, _buffer):
        if not self.loading_draft:
            self.draft_dirty = True

    def show_in_jobs(self, job_id, tab="ad"):
        self.status_filter.set_selected(len(STATUS_FILTERS) - 1)   # "Alle", damit die Stelle sichtbar ist
        self.current_id = job_id
        self.draft_dirty = False
        self.stack.set_visible_child_name("jobs")
        self.detail_stack.set_visible_child_name(tab)
        self.refresh_jobs()

    # --- Aktionen -------------------------------------------------------------------------
    def search(self, _):
        if self.save_form(False):
            self.work(self.service.search)

    def job_action(self, action):
        if not self.current_id:
            self.notify("Bitte zuerst eine Stelle auswählen.")
        elif self.save_form(False):
            job_id = self.current_id
            self.draft_dirty = False
            self.work(lambda: action(job_id))

    def save_draft(self, _=None, quiet=False):
        if not self.current_id:
            self.notify("Bitte zuerst eine Stelle auswählen.")
            return False
        job_id = self.current_id
        try:
            # Text nur übergeben, wenn er im Editor wirklich bearbeitet wurde: Sonst könnte ein noch
            # angezeigter alter Entwurf einen inzwischen neu erstellten überschreiben
            self.service.save_draft(job_id, text_value(self.draft) if self.draft_dirty else None,
                                    approved=self.approve_draft.get_active(),
                                    recipient=self.recipient.get_text().strip(),
                                    recipient_confirmed=self.confirm_recipient.get_active())
            # Firmenname nur schreiben, wenn er im Formular geändert wurde
            company = self.company_row.get_text().strip()
            current = get_job(self.store.snapshot(), job_id)["company"]
            if company and company != current:
                self.service.set_company(job_id, company)
            # Anschrift nur schreiben, wenn sie im Formular geändert wurde (Quelle wird dann "Manuell")
            street, place = self.address_street.get_text().strip(), self.address_place.get_text().strip()
            old = get_job(self.store.snapshot(), job_id).get("address") or {}
            if (street, place) != (old.get("street", ""), f"{old.get('postcode', '')} {old.get('city', '')}".strip()):
                self.service.set_address(job_id, street, place)
            self.draft_dirty = False
            if not quiet:
                self.notify("Entwurf gespeichert.")
            return True
        except Exception as error:
            self.error(error)
            return False

    def ready_for_export(self) -> bool:
        """Vor Export/PDF den Entwurf speichern – außer bei schon abgeschickten Bewerbungen: Die bleiben
        unverändert, lassen sich aber trotzdem exportieren (z. B. Dateien fürs Firmenportal)."""
        if self.current_id and get_job(self.store.snapshot(), self.current_id)["status"] in FINAL_STATES:
            return True
        return self.save_draft(quiet=True)

    def preview_pdf(self, _):
        if self.ready_for_export():
            job_id = self.current_id
            self.work(lambda: self.service.export(job_id), lambda files: self.open_path(files[1]))

    def export(self, _):
        """Bewerbung exportieren (dauert mit Word-Vorlage einige Sekunden) und den Ordner öffnen."""
        if self.ready_for_export():
            job_id = self.current_id

            def done(files):
                self.open_path(files[0].parent)
                self.notify("Gespeichert in " + str(files[0].parent))
            self.work(lambda: self.service.export(job_id), done)

    def send(self, _):
        if self.save_form(False) and self.save_draft(quiet=True):
            job_id = self.current_id
            before = fortschritt.summary(self.store.snapshot())
            self.work(lambda: self.service.send(job_id),
                      lambda _: (self.notify("Dein Mailserver hat die Bewerbung angenommen."),
                                 self.progress_feedback(before)))

    def approve(self, job_id):
        """„Ja“ in der Freigabe: per E-Mail senden oder Portal + fertige Mappe öffnen."""
        def done(result):
            if result["route"] == "refreshed":
                # neu erstelltes Anschreiben direkt in der Vorschau zeigen, statt es ungesehen zu senden
                self.refresh()
                self.notify(result["message"])
                self.preview_for = None                # alte Vorschau verwerfen
                self.show_in_jobs(job_id, "preview")
                return
            if result["route"] == "portal":
                Gtk.UriLauncher.new(result["url"]).launch(self, None, None, None)
                self.open_path(result["files"][1].parent)
                self.get_clipboard().set(result["text"])   # Anschreiben für Textfelder im Portal
            self.refresh()
            self.notify(result["message"])
            self.progress_feedback(before)             # +XP, Tagesziel, Limit, Level, Erfolge
        before = fortschritt.summary(self.store.snapshot())
        self.work(lambda: self.service.approve(job_id), done)

    def mark_portal(self, _, job_id=None):
        """Bewerbung als "über das Firmenportal abgeschickt" festhalten. Vom Knopf an der Stelle aus
        (ohne job_id) wird vorher nachgefragt: Jobpilot verschickt dabei selbst nichts – das war
        missverständlich. Der Knopf "Abgeschickt" in der Freigabe (mit job_id) fragt nicht."""
        confirm = job_id is None
        job_id = job_id or self.current_id
        if not job_id:
            return

        def mark():
            before = fortschritt.summary(self.store.snapshot())
            try:
                self.service.mark_portal(job_id)
                self.notify("Als „Über Portal beworben“ festgehalten.")
                self.progress_feedback(before)
            except Exception as error:
                self.error(error, dialog=True)
            self.refresh()
        if not confirm:
            mark()
            return
        company = get_job(self.store.snapshot(), job_id)["company"]
        dialog = Adw.AlertDialog(
            heading="Schon im Portal abgeschickt?",
            body=f"Jobpilot verschickt hierbei nichts. Der Knopf hält nur fest, dass du dich bei {company} "
                 "selbst über deren Bewerbungsportal beworben hast (damit die Stelle nicht doppelt auftaucht "
                 "und Antworten zugeordnet werden).\n\nNoch nicht abgeschickt? Dann unter „Bewerbung“ "
                 "„Exportieren“ wählen und die Dateien (Anschreiben mit Deckblatt, Lebenslauf, Zeugnisse) "
                 "im Portal der Firma hochladen.")
        dialog.add_response("no", "Abbrechen")
        dialog.add_response("yes", "Ja, schon abgeschickt")
        dialog.set_response_appearance("yes", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_close_response("no")
        dialog.connect("response", lambda _d, response: mark() if response == "yes" else None)
        dialog.present(self)

    def ignore(self, _, job_id=None):
        job_id = job_id or self.current_id
        if not job_id:
            return
        try:
            self.service.set_status(job_id, "Ignoriert")
        except Exception as error:
            self.error(error)
        self.refresh()

    def open_job(self, _, job_id=None):
        job_id = job_id or self.current_id
        if not job_id:
            return
        url = get_job(self.store.snapshot(), job_id)["url"]
        if url:
            Gtk.UriLauncher.new(url).launch(self, None, None)
        else:
            self.notify("Für diese Stelle ist kein Link hinterlegt.")

    def add_attachment(self, path):
        if str(path) not in self.attachments:
            self.attachments.append(str(path))
        self.show_attachments()

    def clear_attachments(self, _):
        self.attachments = []
        self.show_attachments()

    def show_attachments(self):
        self.attachment_label.set_text("\n".join(Path(a).name for a in self.attachments) or "Keine weiteren Anhänge")

    def toggle_auto(self, row, _param):
        if row.get_active():
            if not self.save_form(False):
                row.set_active(False)
                return
            self.store.change(lambda data: data["settings"].update(auto_enabled=True))
            self.next_cycle = 0
            mode = "Vollautomatisch" if self.store.section("settings")["send_mode"] == "automatic" else "Freigabe"
            self.notify(f"Automatik aktiv ({mode}). Der erste Suchlauf startet gleich.")
        else:
            self.store.change(lambda data: data["settings"].update(auto_enabled=False))
            self.notify("Automatik gestoppt. Ein bereits begonnener Mailversand wird abgeschlossen.")

    def tick(self):
        """Automatik-Takt: Suche im eingestellten Abstand. Warten danach noch Stellen auf ihre
        Bewertung (je Lauf höchstens 25), geht es nach einer Minute ohne neue Suche weiter.
        Außerdem: Erinnerung ans Tagesziel (höchstens einmal am Tag)."""
        try:
            self.check_reminder()
        except Exception as error:                 # Erinnerung darf den Takt nie stoppen
            self.status.set_text(f"Erinnerung fehlgeschlagen: {error}")
        if (self.store.section("settings").get("mail_check", True)
                and time.monotonic() >= getattr(self, "next_mail_check", float("inf"))):
            self.next_mail_check = time.monotonic() + 30 * 60
            self.check_mail()
        if not self.auto.get_active() or self.busy:
            return True
        now = time.monotonic()
        progress = lambda text: GLib.idle_add(self.status.set_text, text)
        if now >= self.next_cycle:
            self.next_cycle = now + self.store.section("settings")["interval_minutes"] * 60
            self.next_followup = now + 60
            self.work(lambda: self.service.cycle(progress))
        elif now >= getattr(self, "next_followup", float("inf")) and self.service.backlog():
            self.next_followup = now + 60
            self.work(lambda: self.service.cycle(progress, search=False))
        return True

    def link_dialog(self, _):
        """Link einer Stellenanzeige eingeben -> Jobpilot liest sie, schreibt die Bewerbung und legt sie
        in "Freigabe" (gesendet wird erst nach deinem „Ja, bewerben“)."""
        dialog = Adw.Dialog(title="Bewerbung aus Link", content_width=560)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        content = vbox(12, 18)
        content.append(label("Link zur Stellenanzeige einfügen – Karriereseite der Firma, Jobbörse oder "
                             "Arbeitsagentur. Jobpilot liest die Anzeige, prüft die Passung, schreibt das "
                             "Anschreiben, sucht die Firmenanschrift und legt alles unter „Freigabe“ ab.",
                             "dim-label"))
        group = Adw.PreferencesGroup()
        entry = Adw.EntryRow(title="Link (https://…)")
        group.add(entry)
        content.append(group)
        clipboard = self.get_clipboard()

        def paste(board, result):                      # Link aus der Zwischenablage vorschlagen
            try:
                text = board.read_text_finish(result) or ""
            except GLib.Error:
                return                                 # Zwischenablage leer oder kein Text
            if re.match(r"https?://\S+$", text.strip()) and not entry.get_text():
                entry.set_text(text.strip())
        clipboard.read_text_async(None, paste)

        def start(*_):
            url = entry.get_text().strip()
            if not url:
                return
            dialog.close()
            progress = lambda text: GLib.idle_add(self.status.set_text, text)

            def done(job_id):
                # direkt zur Stelle mit allen Infos (Anzeige, Bewertung, Bewerbung, Vorschau)
                self.text_filter.set_text("")
                self.show_in_jobs(job_id, "apply")
                job = get_job(self.store.snapshot(), job_id)
                self.notify(f"Bewerbung für {job['company']} ist fertig – prüfen und unter „Bewerbung“ "
                            f"freigeben (sie steht auch in „Freigabe“).")
            if getattr(self, "browser", None) is None:  # eingebauter Browser für gesperrte Jobbörsen
                from .browser import Browser
                self.browser = Browser(self.store.directory, self)
            self.work(lambda: self.service.apply_from_link(url, progress, self.browser.fetch), done)
        entry.connect("entry-activated", start)
        content.append(button("Bewerbung erstellen", start, ["suggested-action", "pill"]))
        view.set_content(content)
        dialog.set_child(view)
        dialog.present(self)

    def manual_dialog(self, _):
        dialog = Adw.Dialog(title="Stellenanzeige hinzufügen", content_width=650, content_height=680)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        content = vbox(12, 18)
        group = Adw.PreferencesGroup()
        inputs = {}
        for key, title in (("title", "Stellentitel"), ("company", "Unternehmen"), ("location", "Ort"), ("url", "Link (optional)")):
            inputs[key] = Adw.EntryRow(title=title)
            group.add(inputs[key])
        remote = Adw.SwitchRow(title="Remote/Homeoffice ausdrücklich angegeben")
        group.add(remote)
        content.append(group)
        content.append(label("Stellenbeschreibung einfügen", "heading"))
        frame, description = text_view(220)
        content.append(frame)

        def add(_):
            try:
                self.current_id = self.service.add_manual(**{key: row.get_text() for key, row in inputs.items()},
                                                          description=text_value(description), remote=remote.get_active())
                dialog.close()
                self.refresh()
            except Exception as error:
                self.error(error)
        content.append(button("Stelle hinzufügen", add, ["suggested-action", "pill"]))
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(content)
        view.set_content(scroll)
        dialog.set_child(view)
        dialog.present(self)

    def sync_autostart(self):
        """Autostart-Eintrag an die Einstellung anpassen (Fehler dabei nur melden)."""
        from . import autostart
        if self.store.directory != Path.home() / "Coding/Dateien/jobpilot":
            return                                # Test-/Probedaten: echten Autostart nicht anfassen
        settings = self.store.section("settings")
        try:
            autostart.sync(settings.get("autostart", True), settings.get("start_hidden", True))
        except OSError as error:
            self.status.set_text(f"Autostart konnte nicht eingerichtet werden: {error}")

    def quit_app(self):
        """Wirklich beenden (Strg+Q / Knopf „Beenden“) – außer mitten in einem Versand."""
        if self.busy:
            self.notify("Ein Vorgang läuft noch. Bitte nach dessen Abschluss beenden.")
            return
        self.quitting = True
        if self.draft_dirty and self.current_id:
            self.save_draft(quiet=True)
        self.get_application().quit()

    def on_close(self, _):
        # Hintergrundbetrieb: Schließen versteckt nur das Fenster, Jobpilot prüft weiter
        if self.store.section("settings").get("start_hidden", True) and not getattr(self, "quitting", False):
            if self.draft_dirty and self.current_id:
                self.save_draft(quiet=True)
            self.set_visible(False)
            if not getattr(self, "told_background", False):
                self.told_background = True
                note = Gio.Notification.new("Jobpilot läuft im Hintergrund weiter")
                note.set_body("Antworten und Termine werden weiter geprüft. Ganz beenden: Strg+Q im Fenster.")
                self.get_application().send_notification("background", note)
            return True
        # Nicht mitten im SMTP-Versuch beenden; die Ergebnisjournalisierung muss fertig werden.
        if self.busy:
            if self.auto.get_active():
                self.auto.set_active(False)
            self.notify("Ein Vorgang läuft noch. Bitte nach dessen Abschluss schließen.")
            return True
        if self.draft_dirty and self.current_id:
            self.save_draft(quiet=True)
        if self.auto.get_active():
            self.auto.set_active(False)
        return False


class Application(Adw.Application):
    def __init__(self, store=None, smoke=False, hidden=False):
        super().__init__(application_id="de.skye.Jobpilot", flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.store = store or Store()
        self.window = None
        self.smoke = smoke
        self.hidden = hidden          # Autostart: erstes Fenster nicht zeigen

    def do_activate(self):
        if self.window is None:
            self.window = Window(self, self.store)
            # Strg+Q beendet wirklich (Schließen versteckt im Hintergrundbetrieb nur das Fenster)
            quit_action = Gio.SimpleAction.new("quit", None)
            quit_action.connect("activate", lambda *_: self.window.quit_app())
            self.add_action(quit_action)
            self.set_accels_for_action("app.quit", ["<Control>q"])
            if self.hidden:
                self.hidden = False
                self.hold()             # ohne Fenster weiterlaufen (Postfach, Termine, Automatik)
                return
        self.window.present()
        if self.smoke:
            GLib.timeout_add_seconds(2, self.quit)

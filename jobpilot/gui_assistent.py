"""Chat mit der Assistentin (Linux/GTK): Knopf in der Kopfzeile öffnet ein Gesprächsfenster.

Die Logik steckt in assistent.py (ohne GTK, auch für Windows). Hier nur die Oberfläche:
  • Verlauf mit Sprechblasen, Eingabezeile und Schnellwahl („Tagesplan“, „Neue Stellen“ …),
  • Aktionen der Antwort als Knöpfe – ausgeführt wird erst nach Klick (außer Seitenwechsel),
  • die Begleiterin (Wölfchen/VRM-Figur) spricht den Anfang der Antwort mit.
Antworten der KI dauern ein paar Sekunden; sie laufen in einem Thread, die Oberfläche bleibt bedienbar.
"""

from __future__ import annotations

import threading

from gi.repository import Gdk, GLib, Gtk

from .assistent import Assistent

QUICK = [("Tagesplan", "Was steht heute an?"), ("Neue Stellen", "Such neue Stellen"),
         ("Gespräch üben", "Vorstellungsgespräch üben"), ("Nachfassen", "Wo sollte ich nachfassen?")]
SPEAK_CHARS = 160          # so viel der Antwort spricht die Figur in ihrer Sprechblase
# Eigene Fragen in Akzentfarbe rechts, Antworten als Karte links (Farben aus dem libadwaita-Thema)
CSS = """
.chat-mine { background: @accent_bg_color; color: @accent_fg_color; border-radius: 14px; }
.chat-lobo { background: @card_bg_color; border-radius: 14px; }
"""


class AssistentMixin:
    """Wird in Window eingemischt; erwartet self.service, self.stack, self.woelfchen, self.work …"""

    def build_assistant(self, header):
        self.assistent = Assistent(self.service)
        provider = Gtk.CssProvider()
        provider.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.assistant_thinking = False
        popover = Gtk.Popover(has_arrow=True)
        popover.set_size_request(420, 520)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for side in ("start", "end", "top", "bottom"):
            getattr(box, "set_margin_" + side)(10)
        title = Gtk.Label(label="Lobo – deine Assistentin", xalign=0)
        title.add_css_class("heading")
        box.append(title)

        self.chat_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.chat_scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.chat_scroll.set_child(self.chat_list)
        box.append(self.chat_scroll)

        chips = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=4)
        for name, question in QUICK:
            chip = Gtk.Button(label=name)
            chip.add_css_class("pill")
            chip.add_css_class("flat")
            chip.connect("clicked", lambda _, q=question: self.ask_assistant(q))
            chips.append(chip)
        box.append(chips)

        row = Gtk.Box(spacing=6)
        self.chat_entry = Gtk.Entry(hexpand=True, placeholder_text="Frag mich etwas … (Enter)")
        self.chat_entry.connect("activate", lambda entry: self.ask_assistant(entry.get_text()))
        send = Gtk.Button(icon_name="go-up-symbolic", tooltip_text="Fragen")
        send.add_css_class("suggested-action")
        send.add_css_class("circular")
        send.connect("clicked", lambda _: self.ask_assistant(self.chat_entry.get_text()))
        row.append(self.chat_entry)
        row.append(send)
        box.append(row)
        popover.set_child(box)
        popover.connect("show", lambda _: (self.chat_entry.grab_focus(), self._greet_once()))

        self.assistant_button = Gtk.MenuButton(icon_name="user-available-symbolic", popover=popover,
                                               tooltip_text="Assistentin fragen (Strg+K)")
        header.pack_end(self.assistant_button)
        # Strg+K öffnet den Chat von überall
        shortcut = Gtk.ShortcutController(scope=Gtk.ShortcutScope.GLOBAL)
        shortcut.add_shortcut(Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string("<Control>k"),
                                           action=Gtk.CallbackAction.new(lambda *_: (self.assistant_button.popup(), True)[1])))
        self.add_controller(shortcut)
        self.assistant_greeted = False

    def _greet_once(self):
        """Beim ersten Öffnen gleich den Tagesplan zeigen – ohne KI, also sofort da."""
        if not self.assistant_greeted:
            self.assistant_greeted = True
            self._show_answer(self.assistent.tagesplan())

    # --- Gespräch -----------------------------------------------------------------------------------
    def _bubble(self, text, mine):
        label = Gtk.Label(label=text, wrap=True, xalign=0, selectable=True, max_width_chars=44)
        label.set_wrap_mode(2)                     # Pango.WrapMode.WORD_CHAR
        frame = Gtk.Box()
        frame.append(label)
        for side in ("start", "end", "top", "bottom"):
            getattr(label, "set_margin_" + side)(8)
        frame.add_css_class("chat-mine" if mine else "chat-lobo")
        frame.set_halign(Gtk.Align.END if mine else Gtk.Align.START)
        self.chat_list.append(frame)
        GLib.idle_add(self._scroll_down)
        return frame

    def _scroll_down(self):
        adjustment = self.chat_scroll.get_vadjustment()
        adjustment.set_value(adjustment.get_upper())
        return False

    def ask_assistant(self, text):
        text = (text or "").strip()
        if not text or self.assistant_thinking:
            return
        self.chat_entry.set_text("")
        self._bubble(text, True)
        self._run_assistant(lambda: self.assistent.ask(text))

    def _run_assistant(self, task):
        """Antwort im Hintergrund holen (KI braucht ein paar Sekunden), dann anzeigen."""
        self.assistant_thinking = True
        waiting = self._bubble("…", False)

        def worker():
            try:
                answer, failure = task(), None
            except Exception as error:       # darf die Oberfläche nie mitreißen
                answer, failure = None, error
            GLib.idle_add(done, answer, failure)

        def done(answer, failure):
            self.assistant_thinking = False
            self.chat_list.remove(waiting)
            if failure:
                self._bubble(f"Ups, da ging etwas schief: {failure}", False)
            else:
                self._show_answer(answer)
            return False
        threading.Thread(target=worker, daemon=True).start()

    def _show_answer(self, answer):
        self._bubble(answer.text, False)
        if answer.aktionen:
            buttons = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=3)
            for action in answer.aktionen:
                knopf = Gtk.Button(label=action.titel)
                knopf.add_css_class("pill")
                knopf.connect("clicked", lambda _, a=action: self.run_assistant_action(a))
                buttons.append(knopf)
            self.chat_list.append(buttons)
        if answer.aktionen and answer.aktionen[0].sofort:
            self.run_assistant_action(answer.aktionen[0])
        # Kopieren für Entwürfe (Nachfass-Mail): Text steht nach der Leerzeile
        if "Entwurf" in answer.text and "\n\n" in answer.text:
            draft = answer.text.split("\n\n", 1)[1]
            copy = Gtk.Button(label="Entwurf kopieren", halign=Gtk.Align.START)
            copy.add_css_class("flat")
            copy.connect("clicked", lambda _: (Gdk.Display.get_default().get_clipboard().set(draft),
                                               self.notify("Entwurf in der Zwischenablage.")))
            self.chat_list.append(copy)
        self._speak(answer)

    def _speak(self, answer):
        """Die Figur spricht mit: erste Zeile(n) der Antwort in ihrer Sprechblase/ihrem Dialogfeld."""
        text = answer.text.split("\n")[0]
        if len(text) > SPEAK_CHARS:
            text = text[:SPEAK_CHARS].rsplit(" ", 1)[0] + " …"
        try:
            buehne = self.woelfchen.buehne
            if buehne.active:
                pose = {"cheer": "cheer", "wave": "wave"}.get(answer.stimmung, "talk")
                buehne.start([(text, None, pose)], force=True, cheer=pose == "cheer")
            else:
                self.woelfchen.say(text, 5.0)
        except Exception:
            pass                                    # ohne Figur bleibt der Chat

    # --- Aktionen ------------------------------------------------------------------------------------
    def run_assistant_action(self, action):
        """Vorschlag der Assistentin ausführen. Gesendet wird hier nie etwas: „prepare“ schreibt nur
        einen Entwurf, Versand bleibt bei Freigabe/„Bewerbung senden“."""
        kind, target = action.typ, action.ziel
        if kind == "page":
            self.stack.set_visible_child_name(target)
        elif kind == "show_job":
            self.show_in_jobs(target)
        elif kind == "search":
            self.search(None)
        elif kind == "review":
            self.show_in_jobs(target, "review")
            self.work(lambda: self.service.review(target))
        elif kind == "prepare":
            self.show_in_jobs(target, "apply")
            self.work(lambda: self.service.prepare(target))
        elif kind == "check_mail":
            self.check_mail(manual=True)
        elif kind == "interview":
            self._run_assistant(lambda: self.assistent.gespraech_ueben(target))
        elif kind == "follow_up":
            self._run_assistant(lambda: self.assistent.nachfassen(target))
        elif kind == "followed":
            # erst wenn du es bestätigst: Tagesplan erinnert danach nicht mehr an diese Bewerbung
            self.assistent.nachgefasst(target)
            self.notify("Vermerkt: nachgefasst.")

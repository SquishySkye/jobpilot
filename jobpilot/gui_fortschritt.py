"""Oberfläche für Statistik und Bewerbungs-Leveling (Daten: fortschritt.py).

FortschrittMixin ergänzt das Hauptfenster (gui.Window) um:
  • Seite "Fortschritt": Level + XP-Balken, Serie, Tagesziel, Bewerbungen je Woche (Diagramm),
    Antworten nach Ergebnis, Erfolge.
  • Kopfzeilen-Anzeige "Heute x/Limit · Serie" – rot, sobald das Tageslimit erreicht ist.
  • Hinweis in der Freigabe, wenn das Limit erreicht ist bzw. nur noch wenige gehen.
  • Rückmeldung nach jeder Bewerbung (+XP, Level-Aufstieg, neuer Erfolg, Limit).
  • Erinnerung am Nachmittag, wenn das Tagesziel noch offen ist – durch das Maskottchen
    (maskottchen.py: Wolfswelpe läuft über den Desktop), sonst als Desktop-Benachrichtigung.
  • Maskottchen auch bei Antworten von Firmen, Level-Aufstieg, neuen Erfolgen, Tagesziel.
"""

from __future__ import annotations

import math

from gi.repository import Adw, Gio, GLib, Gtk

from . import fortschritt

CSS = """
.jp-card { padding: 16px 18px; }
.jp-stat-number { font-size: 26pt; font-weight: 800; }
.jp-level { font-size: 34pt; font-weight: 800; }
.jp-badge { padding: 12px; border-radius: 12px; }
.jp-badge-off { opacity: 0.45; }
.jp-today { padding: 2px 10px; border-radius: 999px; font-weight: 700; }
.jp-limit { background-color: alpha(@error_color, 0.2); color: @error_color; }
"""


def _widgets():
    from .gui import button, hbox, label, vbox   # erst hier: gui importiert dieses Modul
    return button, hbox, label, vbox


class WeekChart(Gtk.DrawingArea):
    """Bewerbungen je Woche als schmale Säulen (eine Reihe -> keine Legende; Werte beim Darüberfahren).
    Säulen mit abgerundeten Enden am oberen Rand, schwaches Raster, Beschriftung in Textfarbe."""

    def __init__(self):
        super().__init__(content_height=170, hexpand=True, has_tooltip=True)
        self.weeks = []
        self.set_draw_func(self.draw)
        self.connect("query-tooltip", self.tooltip)

    def set_weeks(self, weeks):
        self.weeks = weeks
        self.queue_draw()

    def _layout(self, width, height):
        left, bottom, top = 28, 22, 18
        count = max(1, len(self.weeks))
        slot = (width - left) / count
        return left, bottom, top, slot, min(28, slot * 0.5)

    def draw(self, _area, cr, width, height):
        if not self.weeks:
            return
        ink = self.get_color()
        accent = Adw.StyleManager.get_default().get_accent_color_rgba()
        left, bottom, top, slot, bar = self._layout(width, height)
        peak = max(3, max(week["count"] for week in self.weeks))
        step = max(1, math.ceil(peak / 3))
        peak = step * 3
        plot = height - bottom - top
        cr.select_font_face("sans")
        cr.set_font_size(10)
        for tick in range(0, peak + 1, step):          # zartes Raster + Werte links
            y = top + plot - plot * tick / peak
            cr.set_source_rgba(ink.red, ink.green, ink.blue, 0.12)
            cr.set_line_width(1)
            cr.move_to(left, round(y) + 0.5)
            cr.line_to(width, round(y) + 0.5)
            cr.stroke()
            cr.set_source_rgba(ink.red, ink.green, ink.blue, 0.6)
            cr.move_to(2, y + 3)
            cr.show_text(str(tick))
        for index, week in enumerate(self.weeks):
            x = left + slot * index + (slot - bar) / 2
            h = plot * week["count"] / peak
            if h > 0:                                   # Säule, oben rund, unten am Boden
                r = min(4, bar / 2, h)
                y = top + plot - h
                cr.set_source_rgba(accent.red, accent.green, accent.blue, 1.0)
                cr.new_path()
                cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
                cr.arc(x + bar - r, y + r, r, 1.5 * math.pi, 2 * math.pi)
                cr.line_to(x + bar, top + plot)
                cr.line_to(x, top + plot)
                cr.close_path()
                cr.fill()
            current = index == len(self.weeks) - 1
            if current and week["count"]:              # nur die aktuelle Woche direkt beschriften
                cr.set_source_rgba(ink.red, ink.green, ink.blue, 0.9)
                text = str(week["count"])
                extents = cr.text_extents(text)
                cr.move_to(x + bar / 2 - extents.width / 2, top + plot - h - 5)
                cr.show_text(text)
            cr.set_source_rgba(ink.red, ink.green, ink.blue, 0.9 if current else 0.6)
            text = "diese" if current else week["start"].strftime("%d.%m.")
            extents = cr.text_extents(text)
            cr.move_to(x + bar / 2 - extents.width / 2, height - 6)
            cr.show_text(text)

    def tooltip(self, _area, x, _y, _keyboard, tip):
        if not self.weeks:
            return False
        left, _bottom, _top, slot, _bar = self._layout(self.get_width(), self.get_height())
        index = int((x - left) // slot)
        if not 0 <= index < len(self.weeks):
            return False
        week = self.weeks[index]
        n = week["count"]
        tip.set_text(f"Woche ab {week['start']:%d.%m.%Y}: {n} Bewerbung{'en' if n != 1 else ''}")
        return True


class FortschrittMixin:
    # --- Aufbau -------------------------------------------------------------------------------
    def build_progress(self):
        button, hbox, label, vbox = _widgets()
        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(self.get_display(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.progress_box = vbox(16, 24)
        scroll.set_child(Adw.Clamp(maximum_size=900, child=self.progress_box))
        self.progress_page = self.stack.add_titled(scroll, "progress", "Fortschritt")

        # Level-Karte
        card = vbox(8)
        card.add_css_class("card")
        card.add_css_class("jp-card")   # Innenabstand
        top = hbox(16)
        self.level_number = label("1", "jp-level", wrap=False)
        top.append(self.level_number)
        texts = vbox(2)
        texts.set_valign(Gtk.Align.CENTER)
        self.level_rank = label("", "title-2")
        self.level_xp = label("", "dim-label")
        texts.append(self.level_rank)
        texts.append(self.level_xp)
        top.append(texts)
        card.append(top)
        self.level_bar = Gtk.ProgressBar()
        card.append(self.level_bar)
        self.progress_box.append(card)

        # drei Kennzahlen: Serie, Heute, Gesamt
        tiles = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, homogeneous=True)
        self.tile_values = {}
        for key, title in (("streak", "Serie"), ("today", "Heute"), ("total", "Bewerbungen gesamt")):
            tile = vbox(4)
            tile.add_css_class("card")
            tile.add_css_class("jp-card")   # Innenabstand
            tile.append(label(title, ["caption-heading", "dim-label"]))
            value = label("0", "jp-stat-number", wrap=False)
            note = label("", ["caption", "dim-label"])
            tile.append(value)
            tile.append(note)
            if key == "today":
                self.today_bar = Gtk.ProgressBar()
                tile.append(self.today_bar)
            self.tile_values[key] = (value, note)
            tiles.append(tile)
        self.progress_box.append(tiles)

        # Diagramm
        chart_card = vbox(6)
        chart_card.add_css_class("card")
        chart_card.add_css_class("jp-card")   # Innenabstand
        chart_card.append(label("Bewerbungen pro Woche", "heading"))
        chart_card.append(label(f"Die letzten {fortschritt.WEEKS} Wochen", ["caption", "dim-label"]))
        self.week_chart = WeekChart()
        chart_card.append(self.week_chart)
        self.progress_box.append(chart_card)

        # Antworten
        answers = vbox(8)
        answers.add_css_class("card")
        answers.add_css_class("jp-card")   # Innenabstand
        answers.append(label("Antworten der Firmen", "heading"))
        self.answer_info = label("", ["caption", "dim-label"])
        answers.append(self.answer_info)
        self.answer_rows = vbox(6)
        answers.append(self.answer_rows)
        self.progress_box.append(answers)

        # Erfolge
        self.progress_box.append(label("Erfolge", "title-3"))
        self.badge_box = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=4,
                                     min_children_per_line=2, homogeneous=True, column_spacing=10, row_spacing=10)
        self.progress_box.append(self.badge_box)
        self.progress_box.append(label(
            "XP: Bewerbung per E-Mail 50 · über Portal 40 · Antwort 10 · Einladung 100 · Zusage 300 · "
            "Absage 15 (fürs Dranbleiben) · Tagesziel geschafft 30. Die Serie zählt Werktage – "
            "Wochenenden unterbrechen sie nicht.", ["caption", "dim-label"]))

    def build_today_pill(self, header):
        """Kleine Anzeige in der Kopfzeile: "Heute 2/3" (+ Serie); Klick öffnet "Fortschritt"."""
        self.today_pill = Gtk.Button()
        self.today_pill.add_css_class("flat")
        self.today_label = Gtk.Label()
        self.today_label.add_css_class("jp-today")
        self.today_pill.set_child(self.today_label)
        self.today_pill.connect("clicked", lambda _: self.stack.set_visible_child_name("progress"))
        header.pack_end(self.today_pill)

    # --- Aktualisieren ------------------------------------------------------------------------
    def refresh_progress(self, data):
        _button, hbox, label, vbox = _widgets()
        info = fortschritt.summary(data)
        self.progress_info = info
        # Kopfzeile
        fire = f"  ·  🔥 {info['streak']}" if info["streak"] else ""
        self.today_label.set_text(f"Heute {info['today']}/{info['limit']}{fire}")
        if info["limit_reached"]:
            self.today_label.add_css_class("jp-limit")
            self.today_pill.set_tooltip_text("Tageslimit erreicht – neue Bewerbungen ab morgen "
                                             "(oder Limit unter „Einstellungen“ erhöhen).")
        else:
            self.today_label.remove_css_class("jp-limit")
            left = info["limit"] - info["today"]
            self.today_pill.set_tooltip_text(f"Heute noch {left} Bewerbung{'en' if left != 1 else ''} möglich · "
                                             f"Tagesziel {info['goal']} · Level {info['level']}")
        # Level
        self.level_number.set_text(str(info["level"]))
        self.level_rank.set_text(info["rank"])
        self.level_xp.set_text(f"{info['xp']} XP · noch {info['level_needed'] - info['level_xp']} XP bis Level "
                               f"{info['level'] + 1}")
        self.level_bar.set_fraction(info["level_xp"] / info["level_needed"])
        # Kennzahlen
        days = info["streak"]
        value, note = self.tile_values["streak"]
        value.set_text(f"🔥 {days}")
        note.set_text(("Läuft heute ab – heute bewerben!" if info["streak_at_risk"] else
                       f"Werktage in Folge · Rekord {info['best_streak']}") if days else "Heute bewerben und starten")
        value, note = self.tile_values["today"]
        value.set_text(f"{info['today']}/{info['goal']}")
        note.set_text("Tagesziel geschafft! 🎉" if info["goal_reached"] else
                      f"Tagesziel · Limit {info['limit']}" + (" erreicht" if info["limit_reached"] else ""))
        self.today_bar.set_fraction(min(1.0, info["today"] / info["goal"]))
        value, note = self.tile_values["total"]
        value.set_text(str(info["total"]))
        note.set_text(f"{info['email']} per E-Mail · {info['total'] - info['email']} über Portale")
        self.week_chart.set_weeks(info["weeks"])
        # Antworten: Anzahl je Ergebnis (Beschriftung trägt die Bedeutung, nicht die Farbe)
        self.answer_info.set_text(f"{info['answered']} von {info['total']} Bewerbungen beantwortet "
                                  f"({info['answer_rate']} %) · {info['invited']} Einladung(en)/Zusage(n)")
        while child := self.answer_rows.get_first_child():
            self.answer_rows.remove(child)
        total = max(1, info["total"])
        from .postfach import OUTCOMES
        for outcome in OUTCOMES:
            count = info["outcomes"].get(outcome, 0)
            row = hbox(10)
            name = label(outcome, None, wrap=False)
            name.set_size_request(190, -1)
            row.append(name)
            bar = Gtk.LevelBar(min_value=0, max_value=total, value=count, hexpand=True, valign=Gtk.Align.CENTER)
            for offset in ("low", "high", "full"):
                bar.remove_offset_value(offset)          # keine Ampelfarben – nur Menge
            row.append(bar)
            row.append(label(str(count), "numeric", wrap=False))
            self.answer_rows.append(row)
        # Erfolge
        self.badge_box.remove_all()
        for badge in info["badges"]:
            box = vbox(4)
            box.add_css_class("card")
            box.add_css_class("jp-badge")
            if not badge["done"]:
                box.add_css_class("jp-badge-off")
            box.append(label(("🏆 " if badge["done"] else "🔒 ") + badge["title"], "heading"))
            box.append(label(badge["text"], ["caption", "dim-label"]))
            self.badge_box.append(box)

    def limit_banner(self, data):
        """Hinweis oben in der Freigabe (oder None)."""
        _button, _hbox, label, _vbox = _widgets()
        info = fortschritt.summary(data)
        if info["limit_reached"]:
            banner = Adw.Banner(title=f"Tageslimit erreicht ({info['today']}/{info['limit']}) – „Ja, bewerben“ "
                                      "geht wieder ab morgen.", button_label="Limit ändern", revealed=True)
            banner.connect("button-clicked", lambda _: self.stack.set_visible_child_name("settings"))
            return banner
        left = info["limit"] - info["today"]
        text = (f"Heute {info['today']}/{info['limit']} · noch {left} möglich · Tagesziel {info['goal']}"
                + ("  ✓" if info["goal_reached"] else ""))
        return label(text, ["caption-heading", "warning" if left <= 1 else "dim-label"])

    # --- Rückmeldung und Erinnerung -----------------------------------------------------------
    def progress_feedback(self, before: dict | None):
        """Nach einer Bewerbung: "+50 XP · Heute 3/3 – Tageslimit erreicht" + Level/Erfolge."""
        if before is None:
            return
        after = fortschritt.summary(self.store.snapshot())
        parts = []
        if after["xp"] > before["xp"]:
            parts.append(f"+{after['xp'] - before['xp']} XP")
        parts.append(f"Heute {after['today']}/{after['limit']}")
        if after["limit_reached"]:
            parts.append("Tageslimit erreicht – morgen geht es weiter")
        elif after["goal_reached"] and not before["goal_reached"]:
            parts.append("Tagesziel geschafft! 🎉")
        if after["level"] > before["level"]:
            parts.append(f"Level {after['level']} erreicht: {after['rank']}! ⭐")
        new = [b["title"] for b, old in zip(after["badges"], before["badges"]) if b["done"] and not old["done"]]
        if new:
            parts.append("Neuer Erfolg: " + ", ".join(new) + " 🏆")
        self.notify(" · ".join(parts))
        self.woelfchen.cheer(" · ".join(parts[:2]) + " 🎉")   # Wölfchen im Fenster freut sich mit
        self.mascot_for_progress(before, after)

    def check_reminder(self):
        """Aus dem Takt (tick): Erinnerung senden, wenn fällig – höchstens einmal am Tag."""
        data = self.store.snapshot()
        text = fortschritt.reminder(data)
        if not text:
            return
        from datetime import date
        self.store.change(lambda state: state["settings"].update(reminded_on=date.today().isoformat()))
        if self.mascot({"title": "Zeit für deine Bewerbungen! 🐺", "text": text, "mood": "remind",
                        "buttons": [["queue", "Zur Freigabe"], ["later", "In 1 Std."]]}):
            return
        note = Gio.Notification.new("Zeit für deine Bewerbungen")
        note.set_body(text)
        note.set_default_action("app.show-queue")
        self.get_application().send_notification("reminder", note)

    # --- Maskottchen ----------------------------------------------------------------------------
    def mascot(self, spec: dict, force: bool = False) -> bool:
        """Maskottchen zeigen (eins nach dem anderen). False, wenn ausgeschaltet oder nicht möglich –
        dann meldet der Aufrufer auf anderem Weg. Knöpfe: queue, applications, progress, later, ok."""
        if not force and not self.store.section("settings").get("mascot", True):
            return False
        from . import charaktere, maskottchen
        character = charaktere.current(self.store.section("settings"))
        if character["kind"] == "vrm" and "vrm" not in spec:
            spec = {**spec, "vrm": character["path"]}      # VTuber-Modell statt gezeichnetem Welpen
        queue = self.__dict__.setdefault("_mascot_queue", [])
        if self.__dict__.get("_mascot_running"):
            queue.append(spec)                         # läuft schon eins: danach zeigen
            return True

        def finished(choice):
            GLib.idle_add(self._mascot_done, choice)
        if maskottchen.show(spec, finished) is None:
            return False
        self._mascot_running = True
        return True

    def _mascot_done(self, choice):
        self._mascot_running = False
        pages = {"queue": "queue", "applications": "applications", "progress": "progress"}
        if choice in pages:
            self.present()
            self.stack.set_visible_child_name(pages[choice])
        elif choice == "later":                       # in einer Stunde noch einmal erinnern
            GLib.timeout_add_seconds(3600, lambda: (self.store.change(
                lambda state: state["settings"].update(reminded_on="")), False)[1])
        queue = self.__dict__.get("_mascot_queue", [])
        if queue:
            self.mascot(queue.pop(0), force=True)
        return False

    def mascot_for_replies(self, found: list[dict]):
        """Neue Antworten: Einladung/Zusage feiern, Absage trösten, sonst kurz informieren."""
        if not found:
            return
        kinds = [item["kind"] for item in found]
        good = [item for item in found if item["kind"] in ("Einladung / Interesse", "Zusage")]
        if good:
            item = good[0]
            mood, title = "celebrate", ("Eine Zusage!! 🎉" if item["kind"] == "Zusage" else "Du wirst eingeladen! 🎉")
            text = item["summary"]
        elif all(kind == "Absage" for kind in kinds):
            mood, title = "comfort", "Kopf hoch 🐾"
            names = ", ".join(sorted({item["company"] for item in found}))
            text = (f"{names} hat abgesagt. Das gehört dazu – jede Bewerbung bringt dich näher ans Ziel. "
                    "Für dein Dranbleiben gibt es trotzdem XP!")
        else:
            mood, title = "happy", "Post für dich! ✉️"
            text = "\n".join(f"• {item['company']}: {item['kind']}" for item in found[:4])
        self.mascot({"title": title, "text": text, "mood": mood,
                     "buttons": [["applications", "Ansehen"], ["ok", "Okay"]]})

    def mascot_for_progress(self, before: dict, after: dict):
        """Meilensteine nach einer Bewerbung: Level, neuer Erfolg, Tagesziel."""
        new = [b["title"] for b, old in zip(after["badges"], before["badges"]) if b["done"] and not old["done"]]
        if after["level"] > before["level"]:
            spec = {"title": f"Level {after['level']}! ⭐", "mood": "celebrate",
                    "text": f"Du bist jetzt „{after['rank']}“. Weiter so!"}
        elif new:
            spec = {"title": "Neuer Erfolg! 🏆", "mood": "celebrate", "text": ", ".join(new)}
        elif after["goal_reached"] and not before["goal_reached"]:
            spec = {"title": "Tagesziel geschafft! 🎉", "mood": "happy",
                    "text": f"{after['today']} Bewerbungen heute · Serie 🔥 {after['streak']}"}
        else:
            return
        self.mascot({**spec, "timeout": 12, "buttons": [["progress", "Fortschritt"], ["ok", "Super!"]]})

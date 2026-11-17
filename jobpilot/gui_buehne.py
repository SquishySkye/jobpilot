"""Charakter-Bühne: VTuber-Charakter (VRM) im Hintergrund der Oberfläche, der ab und zu nach vorn kommt.

Gewünscht (Nutzerin/Nutzer): Sie lebt im Hintergrund der UI – steht groß hinter den Karten und
Listen des Inhaltsbereichs, schaut dem Mauszeiger und den Menüelementen nach – und erscheint immer
mal wieder vorn in der UI, aber nur mit dem Oberkörper, zeigt auf Dinge und erklärt sie.
Vorbilder: Charaktermenü aus Zenless Zone Zero (Figur hinter dem Menü), Begrüßung aus MiSide.

Ebenen (von hinten nach vorn) im Overlay um den Seiten-Stack:
  1. WebKit-Ansicht mit der 3D-Figur (vrm_view.py, web/js/stage.js) – liegt HINTER dem Stack.
     Der Stack hat keinen eigenen Hintergrund, die Figur scheint also zwischen den Karten durch.
  2. der Seiten-Stack (Inhalt)
  3. Gtk.Picture mit Gtk.WidgetPaintable der WebKit-Ansicht: dasselbe Bild noch einmal VOR dem
     Inhalt – nur sichtbar, während sie vorn auftritt (eine Figur, ein Modell, keine zweite Ladung).
  4. Zeichenfläche für das Dialogfeld (Namensschild, Text tippt sich auf) und Herzchen.

Ablauf:
  Hintergrund   groß und gedämpft rechts im Inhalt (Oberkörper), Blick folgt Maus/Menüelement,
                Kopf zur Ladeanzeige
  Auftritt      läuft (hinter der UI) neben das Ziel, tritt dort nach vorn (weicher Übergang an
                derselben Stelle), zeigt mit dem Zeigefinger darauf, erklärt es in 1–2 Sätzen,
                tritt zurück und läuft wieder an ihren Platz – nie ein Sprung/Teleport.
                Steht sie vorn im Weg (Maus über ihr auf einem Bedienelement), geht sie zur Seite.
  Weggehen      ab und zu läuft sie seitlich hinaus, ist eine Weile weg und kommt zurück.
                Anlässe: Begrüßung beim Start/Öffnen, Seitenwechsel (manchmal), ab und zu von
                selbst, nach einer Bewerbung (Jubeln)
Den Bildtakt liefert Woelfchen (gui_woelfchen.py): tick(now, visible) einmal je Bild.
"""

from __future__ import annotations

from datetime import datetime
import math
import random
import time

from gi.repository import Adw, GLib, Graphene, Gtk, Pango, PangoCairo

BACK_OPACITY = 0.72                  # Hintergrund: etwas gedämpft, damit Text davor lesbar bleibt
AWAY_GAP = (240, 600)                # so oft geht sie mal weg (s)
AWAY_TIME = (60, 200)                # so lange bleibt sie weg (s)
FADE = 0.45                          # Übergang hinten <-> vorn an derselben Stelle (s)
SHOW_GAP = (60, 150)                 # Abstand der Auftritte von selbst (s)
PAGE_CHANCE = 0.5                    # Chance auf einen Erklär-Auftritt nach einem Seitenwechsel
MIN_GAP = 20                         # frühestens so lange nach dem letzten Auftritt (s)
AWAY = 120                           # so lange war das Fenster zu -> beim Öffnen neu begrüßen (s)
HOVER_LOOK = 0.25                    # so lange über einem Element, bis sie hinschaut (s)
MOUSE_LOOK = 3.0                     # so lange nach der letzten Mausbewegung folgt ihr Blick der Maus (s)
TYPE_SPEED = 55                      # Zeichen/s beim Aufbauen des Dialogtexts
GLANCE = 1.1                         # beim Zeigen: so lange schaut sie aufs Ziel, dann zu dir (s)
# Was als "Menüelement" zählt (darauf schaut sie); von innen nach außen gesucht
INTERESTING = (Gtk.Button, Gtk.ListBoxRow, Gtk.Switch, Gtk.DropDown, Gtk.Text, Gtk.TextView,
               Gtk.CheckButton, Gtk.Scale)

# Erklärungen je Seite: (Attribut am Fenster, Text). Listen-Attribute: erstes sichtbares Element.
EXPLAIN = {
    "jobs": [("jobs_list", "Das sind alle Stellen, die wir gefunden haben. Die Zahl rechts zeigt, wie gut "
                           "sie zu dir passt – je höher, desto besser."),
             ("status_filter", "Hier filterst du: offene, beworbene oder ignorierte Stellen."),
             ("link_button", "Du hast selbst eine Stelle im Netz gefunden? Link hier rein – ich bereite die "
                             "Bewerbung vor."),
             ("detail_stack", "Hier siehst du zur gewählten Stelle die Anzeige, meine Bewertung und deine "
                              "Bewerbung.")],
    "queue": [("queue_cards", "Jede Karte ist eine fertige Bewerbung: Grün ist, was passt, Gelb, was dir "
                              "noch fehlt, Rot, was vorher zu klären ist."),
              ("queue_yes_buttons", "Mit „Ja, bewerben“ geht sie raus – per Mail oder ich öffne dir das Portal. "
                                    "„Nein“ blendet die Stelle aus.")],
    "progress": [("level_bar", "Für jede Bewerbung gibt's XP. Der Balken zeigt, wie weit es bis zum nächsten "
                               "Level ist. ⭐")],
    "applications": [("applications_list", "Hier sind alle Bewerbungen. Antworten der Firmen aus deinem "
                                           "Postfach ordne ich automatisch zu. 📬")],
    "*": [("today_pill", "Hier oben siehst du immer, wie viele Bewerbungen heute raus sind – und deine "
                         "Serie 🔥.")],
}
SMALL_TALK = ["Ich schau nur kurz vorbei! 🐾", "Na, wie läuft's?", "Brauchst du eine Pause? ☕",
              "Du schaffst das!", "Weiter so – ich bin stolz auf dich."]
PET_LINES = ["Hihi! 🐾", "Das kitzelt!", "Wuff!", "Hey, nicht pieksen! 😆"]


class Buehne:
    def __init__(self, window, woelfchen):
        self.window, self.w = window, woelfchen
        self.view, self.character, self.box = None, None, None
        self.layer = Gtk.Overlay(hexpand=True, vexpand=True)
        self.placeholder = Gtk.Box(hexpand=True, vexpand=True)
        self.layer.set_child(self.placeholder)
        self.front = Gtk.Picture(can_target=False, can_shrink=True, hexpand=True, vexpand=True,
                                 content_fit=Gtk.ContentFit.FILL, opacity=0.0)
        # versteckt, bis ein Dialogfeld/Herzchen zu zeichnen ist (siehe tick)
        self.area = Gtk.DrawingArea(can_target=False, hexpand=True, vexpand=True, visible=False)
        self.area.set_draw_func(self.draw)
        self.stack = None
        # Mit Charakter: Karten/Listen im Inhalt leicht durchscheinend, damit sie gedämpft dahinter
        # zu sehen ist (sonst verdecken die Karten sie fast ganz); Text bleibt gut lesbar
        css = Gtk.CssProvider()
        css.load_from_string(
            # Karten = leichte Unterlage für den Text; Textfelder/Ansichten darin ohne eigene Fläche
            # (sonst lagen zwei dunkle Flächen übereinander, z. B. beim Anzeigetext, und sie
            # verschwand ganz dahinter)
            ".jobpilot-stage .card, .jobpilot-stage .boxed-list { background-color: alpha(@card_bg_color, 0.62); }"
            ".jobpilot-stage textview, .jobpilot-stage textview text { background-color: transparent; }"
            ".jobpilot-stage .view { background-color: alpha(@view_bg_color, 0.5); }")
        Gtk.StyleContext.add_provider_for_display(window.get_display(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        # Die 3D-Figur (WebKit-Prozesse) wird im Hintergrundbetrieb erst beim ersten Öffnen
        # geladen. Wieder entladen bringt nichts: WebKit behält seine Prozesse ohnehin.
        self.wanted = None                   # gewählter Charakter, auch wenn noch nicht geladen
        window.connect("notify::visible", self.on_window_visible)
        self.reset_state()

    def wrap(self, stack):
        """Seiten-Stack in die Ebenen einhängen (Figur dahinter, Auftritts-Bild davor)."""
        self.stack = stack
        self.layer.add_overlay(stack)
        self.layer.set_measure_overlay(stack, True)     # Mindestgröße kommt vom Inhalt
        self.layer.add_overlay(self.front)
        self.layer.add_overlay(self.area)
        return self.layer

    def reset_state(self):
        now = time.monotonic()
        self.show = None                     # laufender Auftritt vorn (dict) oder None
        self.next_show = now + random.uniform(*SHOW_GAP)
        self.last_show = now
        self.dialog = None                   # {"text", "t0", "until"} – nur vorn
        self.hovered, self.hover_since = None, 0.0
        self.mouse, self.mouse_time = None, 0.0
        self.petting, self.busy, self.greeted = False, False, False
        self.hidden_since = None
        self.explained = set()               # schon erklärte Elemente (nicht dauernd dasselbe)
        self.page_timer = None
        self.away = None                     # Weggehen: {"phase": leave|gone|return, "until"}
        self.x, self.walk_to, self.facing = None, None, -1     # Figurmitte (px), Laufziel, Richtung
        self.layer_k, self.layer_goal = 0.0, 0.0               # 0 = hinter der UI, 1 = davor
        self.last_tick, self.last_make_way = 0.0, 0.0
        self.dialog_pos, self.dialog_drawn = None, 0.0         # geglätteter Platz des Dialogfelds
        self.next_away = now + random.uniform(*AWAY_GAP)
        self.last_state = None                           # zuletzt gesendeter Zustand (send_state)

    # --- Charakter -----------------------------------------------------------------------------
    @property
    def active(self) -> bool:
        return self.view is not None

    def on_window_visible(self, *_):
        if self.window.get_visible() and self.wanted is not None and self.view is None:
            self.set_character(self.wanted)

    def set_character(self, character):
        self.wanted = character if character["kind"] == "vrm" else None
        if self.wanted is not None and not self.window.get_visible():
            # Versteckt (Hintergrundbetrieb): erst beim Zeigen laden, siehe on_window_visible
            self.layer.add_css_class("jobpilot-stage")
            return
        if self.view is not None:
            self.front.set_paintable(None)
            self.layer.set_child(self.placeholder)
            self.view.forget()
            self.view, self.box = None, None
        self.character = character if character["kind"] == "vrm" else None
        if self.character is None:
            self.layer.remove_css_class("jobpilot-stage")
            return
        self.layer.add_css_class("jobpilot-stage")
        from .vrm_view import VrmView
        self.view = VrmView(character["path"], 400, self.on_message)
        self.view.set_opacity(0.0)                       # bis zum ersten Bild unsichtbar
        self.layer.set_child(self.view)                  # Hauptinhalt = hinterste Ebene
        # Vorder-Bild schließt tick() erst an, wenn sie nach vorn tritt
        self.reset_state()

    def on_message(self, message):
        if message.get("type") == "box":
            self.box = message
        elif message.get("type") == "ready" and not self.greeted:
            self.greeted = True
            GLib.timeout_add(600, lambda: (self.greet(), False)[1])
        elif message.get("type") == "error":
            self.window.status.set_text("Charakter ließ sich nicht laden – zurück zu Wölfchen.")
            from . import charaktere
            self.w.set_character(charaktere.available()[0])

    # --- Auftritte planen ------------------------------------------------------------------------
    def greet(self, again=False):
        """Begrüßung wie im MiSide-Menü: vorn auftauchen, winken, mit Namen und Tageszeit grüßen,
        dann kurz den Stand des Tages."""
        name = (self.window.store.section("profile").get("name") or "").split()
        name = f", {name[0]}" if name else ""
        hour = datetime.now().hour
        if again:
            hello = random.choice([f"Da bist du ja wieder{name}! 👋", "Willkommen zurück! Ich hab auf dich gewartet. 🐾"])
        elif hour < 5 or hour >= 23:
            hello = f"Noch wach{name}? Na gut – ich leiste dir Gesellschaft. 🌙"
        else:
            greeting = "Guten Morgen" if hour < 11 else "Hallo" if hour < 17 else "Guten Abend"
            hello = f"{greeting}{name}! Schön, dass du da bist! 👋"
        lines = [(hello, None, "wave")] + [(text, None, "talk") for text in self.day_summary()]
        self.start(lines, force=True)

    def day_summary(self):
        info = getattr(self.window, "progress_info", None) or {}
        page = getattr(self.window, "queue_page", None)
        waiting = int("".join(c for c in (page.get_title() if page else "") if c.isdigit()) or 0)
        lines = []
        if info.get("limit_reached"):
            lines.append("Dein Tageslimit ist schon erreicht – richtig stark! 🎉")
        elif info.get("goal_reached"):
            lines.append(f"Tagesziel geschafft – heute schon {info['today']} Bewerbungen! 🎉")
        elif info.get("today"):
            lines.append(f"Heute schon {info['today']} von {info.get('goal', 0)} geschafft. Weiter so!")
        elif waiting:
            lines.append(f"{waiting} Bewerbungen warten in der Freigabe auf dich.")
        if info.get("streak_at_risk"):
            lines.append(f"Und deine Serie 🔥 {info.get('streak')} läuft heute ab – lass sie nicht reißen!")
        return lines[:2]

    def target(self, name):
        """Fenster-Attribut -> sichtbares Widget (bei Listen das erste sichtbare)."""
        value = getattr(self.window, name, None)
        for widget in (value if isinstance(value, list) else [value]):
            if isinstance(widget, Gtk.Widget) and self.visible_widget(widget):
                return widget
        return None

    def explanation(self):
        """1–2 Sätze für die aktuelle Seite: (Text, Widget, Pose); noch nicht Erklärtes zuerst."""
        page = self.window.stack.get_visible_child_name()
        options = []
        for name, text in EXPLAIN.get(page, []) + EXPLAIN["*"]:
            widget = self.target(name)
            if widget is not None:
                options.append((name, text, widget))
        fresh = [o for o in options if (page, o[0]) not in self.explained]
        if not fresh and options:                                  # alles schon erklärt: von vorn
            self.explained = {key for key in self.explained if key[0] != page}
            fresh = options
        lines = []
        for name, text, widget in fresh[:1]:
            self.explained.add((page, name))
            lines.append((text, widget, ""))
        tip = self.w.tip()                                          # aktueller Hinweis (z. B. Limit)
        if tip and random.random() < 0.5:
            widget, text = tip
            lines.append((text, widget, "" if widget is not None else "talk"))
        return lines[:2]

    def start(self, lines, force=False, cheer=False):
        """Auftritt vorn: lines = [(Text, Ziel-Widget oder None, Pose)]. Sie läuft (hinter der UI)
        zur passenden Stelle, tritt dort nach vorn, erklärt, tritt zurück und läuft wieder heim."""
        if not self.active or not self.view.ready or (self.show and not force) or not lines:
            return
        now = time.monotonic()
        if self.away is not None:                        # war weg: läuft für den Auftritt zurück
            if self.away["phase"] == "gone":
                self.view.send({"type": "pause", "on": False})
            self.away = None
            self.next_away = now + random.uniform(*AWAY_GAP)
        self.show = {"lines": list(lines), "cheer": cheer, "phase": "approach", "line": None}
        self.dialog = None
        self.next_line()

    def end_show(self):
        """Fertig (oder Jobpilot arbeitet): zurücktreten und heimlaufen."""
        if self.show and self.show["phase"] not in ("step_out", "return"):
            self.show["phase"], self.layer_goal, self.dialog = "step_out", 0.0, None

    # --- Ereignisse von außen ------------------------------------------------------------------------
    def page_changed(self):
        """Neue Seite: manchmal kurz vorkommen und etwas darauf erklären – erst wenn die Seite
        angeordnet ist (sonst stimmen die Positionen der Knöpfe noch nicht)."""
        if self.page_timer:
            GLib.source_remove(self.page_timer)
        self.page_timer = GLib.timeout_add(600, self._page_reaction)

    def _page_reaction(self):
        self.page_timer = None
        now = time.monotonic()
        if self.active and not self.show and not self.busy and now - self.last_show > MIN_GAP \
                and random.random() < PAGE_CHANCE:
            self.start(self.explanation())
        return False

    def cheer(self, text):
        self.start([(text, None, "cheer")], force=True, cheer=True)

    def set_busy(self, busy):
        self.busy = busy
        if busy and self.show and not self.show["cheer"]:
            self.end_show()                              # beim Arbeiten nicht im Weg sein

    def on_motion(self, x, y):
        """Maus im Fenster (Fensterkoordinaten): Blickziel und Menüelement darunter merken."""
        if not self.active:
            return
        point = Graphene.Point()
        point.init(x, y)
        ok, local = self.window.compute_point(self.layer, point)
        if ok:
            self.mouse, self.mouse_time = [local.x, local.y], time.monotonic()
        widget = self.window.pick(x, y, Gtk.PickFlags.DEFAULT)
        while widget is not None and not isinstance(widget, INTERESTING):
            widget = widget.get_parent()
        if widget is not self.hovered:
            self.hovered, self.hover_since = widget, time.monotonic()
        # vorn über ihr: über leerer Fläche = streicheln, über einem Bedienelement = sie ist im Weg
        over = bool(ok and self.show and self.show["phase"] in ("stay", "reposition", "step_in")
                    and self.on_figure(local.x, local.y))
        self.petting = over and widget is None
        if over and widget is not None:
            self.make_way(local.x)
        if self.petting and random.random() < 0.01 and not self.dialog:
            self.say(random.choice(PET_LINES), 2.0)

    def on_figure(self, x, y) -> bool:
        box = self.box
        return bool(box) and box["x1"] - 20 < x < box["x2"] + 20 and box["y1"] - 30 < y < box["y2"]

    # --- Hilfen -------------------------------------------------------------------------------------
    def visible_widget(self, widget) -> bool:
        """Widget ist (wenigstens zum Teil) zu sehen: gezeichnet, nicht weggescrollt."""
        return self.local_center(widget) is not None

    def local_center(self, widget):
        """Mitte des sichtbaren Teils eines Widgets in Ebenen-Koordinaten (lange Listen ragen oft
        aus dem Bild – dann auf das, was man davon sieht). None = nicht zu sehen."""
        if widget is None or not widget.get_mapped() or self.stack is None:
            return None
        ok, rect = widget.compute_bounds(self.layer)
        if not ok:
            return None
        x1, y1 = max(0.0, rect.get_x()), max(0.0, rect.get_y())
        x2 = min(self.layer.get_width(), rect.get_x() + rect.get_width())
        y2 = min(self.layer.get_height() - 20, rect.get_y() + rect.get_height())
        if x2 - x1 < 8 or y2 - y1 < 8:
            return None
        # bei hohen Elementen eher ins obere Drittel des sichtbaren Teils zeigen
        return [(x1 + x2) / 2, y1 + (y2 - y1) * (0.5 if y2 - y1 < 120 else 0.3)]

    def say(self, text, seconds=None):
        seconds = seconds or max(3.5, 2.2 + len(text) / 15)
        now = time.monotonic()
        self.dialog = {"text": text, "t0": now, "until": now + seconds + len(text) / TYPE_SPEED}

    # --- je Bild -------------------------------------------------------------------------------------
    def tick(self, now, visible):
        if not self.active:
            return
        if not visible:
            if self.hidden_since is None:
                self.view.send({"type": "pause", "on": True})
                self.hidden_since = now
            return
        if self.hidden_since is not None:
            self.view.send({"type": "pause", "on": False})
            if now - self.hidden_since > AWAY:
                self.greet(again=True)                   # Fenster wieder geöffnet: neu begrüßen
            self.hidden_since = None
        width, height = self.layer.get_width(), self.layer.get_height()
        if width < 200 or height < 200 or not self.view.ready:
            return
        # Takt: 60 Bilder/s, wenn sie vorn ist oder läuft; ruhig im Hintergrund reichen 30
        # (sie ist dort gedämpft hinter den Karten – spart Python-, WebKit- und GPU-Arbeit)
        lively = self.show is not None or self.walk_to is not None or self.layer_k > 0
        if now - self.last_tick < (1 / 61 if lively else 1 / 31):
            return
        dt = min(0.1, now - self.last_tick) if self.last_tick else 1 / 60
        self.last_tick = now
        if not self.show and not self.busy and self.away is None and now >= self.next_away:
            self.away = {"phase": "leave"}                # mal kurz weggehen
        if not self.show and not self.busy and now >= self.next_show:
            self.next_show = now + random.uniform(*SHOW_GAP)
            lines = self.explanation() if random.random() < 0.8 else []
            self.start(lines or [(random.choice(SMALL_TALK), None, "talk")])
        if self.dialog and now > self.dialog["until"]:
            self.dialog = None
        walking, speed = self.move(dt, width, height)
        if self.show:
            self.run_show(now, width, height, walking)
        elif self.away is not None:
            if not self.run_away(now, width, height, walking):
                return                                   # weg: Ansicht pausiert, nichts senden
        state = self.state_at(self.x, height, now, look=not self.show)
        if walking:
            state.update(pose="walk", facing=self.facing, speed=speed, look=None)
        elif self.show and self.show["line"]:
            _text, widget, pose = self.show["line"]
            state["pose"] = pose if pose else ("talk" if widget is None else "")
            if self.show["cheer"] and not self.petting:
                state["mood"] = "celebrate"
            center = self.local_center(widget) if widget is not None else None
            if center and self.show["phase"] in ("step_in", "stay"):
                state.update(point=center, pose="", facing=1 if center[0] > self.x else -1)
            # Beim Reden schaut sie dich an – beim Zeigen erst kurz aufs Ziel, dann zu dir
            if self.dialog and (center is None or now - self.dialog["t0"] > GLANCE):
                state["gaze"] = "viewer"
        # hinten gedämpft, vorn voll; dazwischen weich (gleiche Figur, gleiche Stelle – kein Sprung)
        self.view.set_opacity(BACK_OPACITY + (1 - BACK_OPACITY) * self.layer_k)
        self.front.set_opacity(self.layer_k)
        # Vorder-Bild (zweite Darstellung der WebKit-Ansicht) nur angeschlossen, solange sie vorn
        # ist oder gleich nach vorn tritt – sonst würde GTK es bei jedem Bild der Figur mitführen
        front_needed = self.layer_k > 0 or self.layer_goal > 0
        if front_needed != (self.front.get_paintable() is not None):
            self.front.set_paintable(Gtk.WidgetPaintable.new(self.view) if front_needed else None)
        # Für die Seite: volle Auflösung und Umriss in jedem Bild nur während eines Auftritts
        # (Dialogfeld, Herzchen und Ausweichen brauchen ihn); im Hintergrund reicht weniger
        state["quality"] = "high" if front_needed or self.show else "low"
        state["boxEvery"] = 1 if self.show else 15
        self.send_state(state)
        # Dialog-/Herzchen-Fläche ist fensterbreit: jedes Neuzeichnen kostet eine ganze
        # Cairo-Fläche (~30 MB bei 4K) samt Hochladen – nur zeigen und zeichnen, wenn etwas darauf ist
        needs_area = bool(self.box and self.show and (self.dialog or self.petting))
        if needs_area != self.area.get_visible():
            self.area.set_visible(needs_area)
        if needs_area:
            self.area.queue_draw()

    def send_state(self, state):
        """Zustand an die Seite schicken – nur wenn er sich geändert hat (gerundet auf 0,1 px).
        Steht sie still und die Maus ruht, spart das den JavaScript-Aufruf bei jedem Bild."""
        key = repr(sorted((k, [round(v, 1) for v in val] if isinstance(val, (list, tuple))
                           else round(val, 1) if isinstance(val, float) else val)
                          for k, val in state.items()))
        if key != self.last_state:
            self.last_state = key
            self.view.send(state)

    def look_target(self, now):
        """Blickziel: Menüelement unter der Maus > Ladeanzeige > Mauszeiger > du (None)."""
        if self.hovered is not None and now - self.hover_since > HOVER_LOOK and self.hovered.get_mapped():
            return self.local_center(self.hovered)
        if self.busy:
            return [self.layer.get_width() / 2, self.layer.get_height() / 2]
        if self.mouse and now - self.mouse_time < MOUSE_LOOK:
            return self.mouse
        return None

    def figure(self, height):
        """Größe und Standhöhe – hinten wie vorn gleich (sonst springt der Maßstab und die Haare
        bekommen bei jedem Wechsel einen Ruck). Groß: Kopf oben, unten bis etwa zur Hüfte."""
        H = height * 1.4
        return H, height + H * 0.32

    def state_at(self, x, height, now, look=True):
        H, ground = self.figure(height)
        return {"type": "state", "height": H, "x": x, "ground": ground, "facing": -1, "pose": "",
                "mood": "pet" if self.petting else "happy", "speed": 0, "lift": 0, "point": None,
                "look": self.look_target(now) if look else None, "lean": 0, "hangY": 6}

    def move(self, dt, width, height):
        """Je Bild: zum Ziel laufen (nie springen) und weich zwischen hinten und vorn wechseln."""
        H = self.figure(height)[0]
        speed = H * 0.45                                 # px/s – passt zum Lauf-Clip in dieser Größe
        if self.x is None:
            self.x = width * 0.8
        walking = False
        if self.walk_to is not None:
            dx = self.walk_to - self.x
            if abs(dx) <= speed * dt:
                self.x, self.walk_to = self.walk_to, None
            else:
                self.x += math.copysign(speed * dt, dx)
                self.facing, walking = (1 if dx > 0 else -1), True
        else:
            self.facing = -1
        step = dt / FADE
        if self.layer_goal > self.layer_k:
            self.layer_k = min(self.layer_goal, self.layer_k + step)
        else:
            self.layer_k = max(self.layer_goal, self.layer_k - step)
        return walking, speed

    def run_show(self, now, width, height, walking):
        """Ablauf eines Auftritts: hinlaufen -> nach vorn treten -> Sätze (ggf. zum nächsten Ziel
        laufen) -> zurücktreten -> heimlaufen."""
        s = self.show
        phase = s["phase"]
        if phase == "approach" and not walking:
            s["phase"], self.layer_goal = "step_in", 1.0
        elif phase == "step_in" and self.layer_k >= 1.0:
            s["phase"] = "stay"
            self.say(s["line"][0])
        elif phase == "reposition" and not walking:      # zum nächsten Ziel / zur Seite gelaufen
            s["phase"] = "stay"
            if self.dialog is None:                      # beim Ausweichen läuft der Satz einfach weiter
                self.say(s["line"][0])
        elif phase == "stay" and self.dialog is None:
            if s["lines"]:
                self.next_line()
                if self.walk_to is not None:
                    s["phase"] = "reposition"
                else:
                    self.say(s["line"][0])
            else:
                self.end_show()
        elif phase == "step_out" and self.layer_k <= 0.0:
            s["phase"] = "return"
            self.walk_to = self.layer.get_width() * 0.8
        elif phase == "return" and not walking and self.walk_to is None:
            self.show, self.last_show = None, now
            self.next_show = max(self.next_show, now + SHOW_GAP[0])

    def run_away(self, now, width, height, walking):
        """Weggehen: zur Seite hinauslaufen, eine Weile weg sein (pausiert), wieder hereinlaufen.
        Rückgabe False = gerade ganz weg (nichts zeichnen)."""
        away = self.away
        H = self.figure(height)[0]
        if away["phase"] == "leave":
            if self.walk_to is None and self.x < width + H * 0.25:
                self.walk_to = width + H * 0.3
            elif not walking:
                away.update(phase="gone", until=now + random.uniform(*AWAY_TIME))
                self.view.set_opacity(0.0)
                self.view.send({"type": "pause", "on": True})
                return False
        elif away["phase"] == "gone":
            if now < away["until"]:
                return False
            self.view.send({"type": "pause", "on": False})
            away["phase"], self.walk_to = "return", width * 0.8
        elif away["phase"] == "return" and not walking and self.walk_to is None:
            self.away, self.next_away = None, now + random.uniform(*AWAY_GAP)
        return True

    def spot_for(self, widget):
        """Wo sie stehen soll, um auf das Widget zu zeigen: daneben (Abstand ~ ausgestreckter Arm),
        auf der Seite zur Bildmitte hin; ohne Ziel bleibt sie, wo sie ist (rechts im Bild)."""
        width = self.layer.get_width()
        H = self.figure(self.layer.get_height())[0]
        center = self.local_center(widget) if widget is not None else None
        if center:
            side = 1 if center[0] < width * 0.62 else -1  # Ziel links -> rechts daneben stehen
            x = center[0] + side * H * 0.3
        elif self.x is not None and width * 0.5 <= self.x <= width * 0.9:
            x = self.x
        else:
            x = width * random.uniform(0.62, 0.8)
        return max(H * 0.12, min(width - H * 0.1, x))

    def next_line(self):
        """Nächsten Satz holen und hinlaufen, wenn das Ziel woanders ist."""
        s = self.show
        s["line"] = s["lines"].pop(0)
        spot = self.spot_for(s["line"][1])
        H = self.figure(self.layer.get_height())[0]
        self.walk_to = spot if self.x is None or abs(spot - self.x) > H * 0.05 else None

    def make_way(self, mouse_x):
        """Sie steht vorn im Weg (Maus über ihr, darunter ein Bedienelement): zur Seite gehen –
        so weit, dass ihr Umriss die Maus freigibt. Bevorzugt Richtung Fensterrand (darf dabei halb
        hinausgehen), nie auf das Ziel, das sie gerade erklärt. Geht beides nicht, tritt sie zurück
        hinter die Oberfläche – dann ist sie auch nicht mehr im Weg."""
        now = time.monotonic()
        if now - self.last_make_way < 1.0 or not self.box or self.x is None:
            return
        self.last_make_way = now
        width = self.layer.get_width()
        H = self.figure(self.layer.get_height())[0]
        left_part, right_part = self.x - self.box["x1"] + 50, self.box["x2"] - self.x + 50
        lo, hi = H * 0.05, width + H * 0.02             # Mitte darf bis an den Rand (halb draußen)
        widget = self.show["line"][1] if self.show and self.show.get("line") else None
        target = self.local_center(widget) if widget is not None else None
        options = []
        for x in (mouse_x + left_part, mouse_x - right_part):          # rechts bzw. links vorbei
            covers_target = target and x - left_part < target[0] < x + right_part
            if lo <= x <= hi and not covers_target:
                options.append(x)
        options.sort(key=lambda x: -x)                  # Richtung rechter Rand zuerst
        if options:
            self.walk_to = options[0]
            if self.show and self.show["phase"] == "stay":
                self.show["phase"] = "reposition"         # der laufende Satz bleibt stehen
        else:
            self.end_show()

    # --- Zeichnen ------------------------------------------------------------------------------------
    def draw(self, _area, cr, width, height):
        if not self.active:
            return
        now = time.monotonic()
        if self.petting and self.box:
            from .gui_woelfchen import Woelfchen
            cr.set_source_rgba(0.95, 0.45, 0.6, 0.85)
            phase = (now * 0.8) % 1
            Woelfchen.heart(cr, self.box["head"][0] + 18, self.box["y1"] - 14 - phase * 18, 6)
        if self.dialog and self.show and self.box:
            self.draw_dialog(cr, width, height, now)

    def dialog_spot(self, width, height, w, h):
        """Platz fürs Dialogfeld: neben dem Kopf, ohne ihr Gesicht zu verdecken (sie schaut dich ja
        an) und möglichst nicht über dem Ziel, auf das sie zeigt. Kandidaten der Reihe nach:
        rechts/links neben dem Kopf, dann tiefer (Brusthöhe) links/rechts; der erste passende gewinnt."""
        head_x, head_y = self.box["head"]
        H = self.figure(height)[0]
        face = H * 0.075                                        # halbe Gesichtsbreite inkl. Haar (px)
        gap = face + 22
        widget = self.show["line"][1] if self.show and self.show.get("line") else None
        target = self.local_center(widget) if widget is not None else None
        top = head_y - h * 0.3
        low = head_y + face * 1.6                               # unter dem Kinn, neben dem Hals
        candidates = [(head_x + gap, top), (head_x - gap - w, top), (head_x - gap - w, low), (head_x + gap, low)]
        if head_x > width / 2:                                  # auf der Seite mit mehr Platz anfangen
            candidates = [candidates[1], candidates[0], candidates[2], candidates[3]]

        def fits(x, y):
            return 10 <= x <= width - w - 10 and 10 <= y <= height - h - 10

        def hides_face(x, y):
            return x < head_x + face and x + w > head_x - face and y < head_y + face and y + h > head_y - face * 1.3

        def hides_target(x, y):
            return bool(target) and x - 10 < target[0] < x + w + 10 and y - 10 < target[1] < y + h + 10

        for strict in (True, False):                            # erst ohne Ziel zu verdecken, dann egal
            for x, y in candidates:
                if fits(x, y) and not hides_face(x, y) and not (strict and hides_target(x, y)):
                    return x, y
        # nichts passt: so nah wie möglich, aber das Gesicht bleibt frei (notfalls oberhalb)
        x = max(10, min(width - w - 10, head_x - gap - w))
        y = max(10, head_y - face * 1.3 - h - 8) if hides_face(x, top) else max(10, min(height - h - 10, top))
        return x, y

    def draw_dialog(self, cr, width, height, now):
        """Dialogfeld im Spielstil neben ihrem Kopf (zur Bildmitte hin): Namensschild, Text tippt sich auf."""
        dialog = self.dialog
        age = now - dialog["t0"]
        progress = age * TYPE_SPEED                            # wie viele Zeichen schon "getippt"
        shown = int(progress)
        alpha = min(1.0, age / 0.2, max(0.0, (dialog["until"] - now) / 0.3))
        w = min(340, width * 0.4)
        layout = PangoCairo.create_layout(cr)
        layout.set_font_description(Pango.FontDescription.from_string("Sans 10.5"))
        layout.set_width(Pango.units_from_double(w - 28))
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        layout.set_text(dialog["text"], -1)
        _ink, logical = layout.get_pixel_extents()
        h = logical.height + 30
        # Platz weich nachführen (sie bewegt sich ja) – bei einem neuen Satz direkt dort beginnen
        goal = self.dialog_spot(width, height, w, h)
        if self.dialog_pos is None or self.dialog_pos[2] is not dialog:
            self.dialog_pos = [goal[0], goal[1], dialog]
        else:
            k = 1 - math.exp(-max(0.0, now - self.dialog_drawn) * 10)
            self.dialog_pos[0] += (goal[0] - self.dialog_pos[0]) * k
            self.dialog_pos[1] += (goal[1] - self.dialog_pos[1]) * k
        self.dialog_drawn = now
        rise = 1 - min(1.0, age / 0.25)
        x, y = self.dialog_pos[0], self.dialog_pos[1] + 10 * rise * rise   # gleitet beim Erscheinen hoch
        cut = 14
        dark = Adw.StyleManager.get_default().get_dark()
        accent = Adw.StyleManager.get_default().get_accent_color_rgba()
        cr.save()
        cr.new_path()
        cr.move_to(x + cut, y)
        cr.line_to(x + w, y)
        cr.line_to(x + w, y + h - cut)
        cr.line_to(x + w - cut, y + h)
        cr.line_to(x, y + h)
        cr.line_to(x, y + cut)
        cr.close_path()
        cr.set_source_rgba(*((0.09, 0.09, 0.11) if dark else (0.12, 0.12, 0.15)), 0.92 * alpha)
        cr.fill_preserve()
        cr.set_source_rgba(accent.red, accent.green, accent.blue, 0.9 * alpha)
        cr.set_line_width(1.5)
        cr.stroke()
        name = PangoCairo.create_layout(cr)                    # Namensschild
        name.set_font_description(Pango.FontDescription.from_string("Sans Bold 9"))
        name.set_text((self.character or {}).get("name", "")[:28], -1)
        _ink, nl = name.get_pixel_extents()
        tag_w, tag_h = nl.width + 18, nl.height + 6
        cr.new_path()
        cr.move_to(x + 10, y - tag_h / 2)
        cr.line_to(x + 10 + tag_w + 6, y - tag_h / 2)
        cr.line_to(x + 10 + tag_w, y + tag_h / 2)
        cr.line_to(x + 4, y + tag_h / 2)
        cr.close_path()
        cr.set_source_rgba(accent.red, accent.green, accent.blue, alpha)
        cr.fill()
        cr.set_source_rgba(1, 1, 1, alpha)
        cr.move_to(x + 16, y - tag_h / 2 + 3)
        PangoCairo.show_layout(cr, name)
        # Schreibmaschine mit weichem Einblenden: der ganze Text bleibt gesetzt (nichts springt beim
        # Umbrechen), noch nicht "getippte" Zeichen sind durchsichtig, das aktuelle blendet ein
        text = dialog["text"]
        attrs = Pango.AttrList()
        done = len(text[:shown].encode())
        if shown < len(text):
            current = len(text[:shown + 1].encode())
            fading = Pango.attr_foreground_alpha_new(max(1, int(65535 * (progress - shown))))
            fading.start_index, fading.end_index = done, current
            attrs.insert(fading)
            hidden = Pango.attr_foreground_alpha_new(1)
            hidden.start_index, hidden.end_index = current, len(text.encode())
            attrs.insert(hidden)
        layout.set_attributes(attrs)
        cr.set_source_rgba(1, 1, 1, 0.95 * alpha)
        cr.move_to(x + 14, y + 17)
        PangoCairo.show_layout(cr, layout)
        if shown >= len(dialog["text"]):                       # kleines ▼ wie im Spiel
            bob = math.sin(now * 5) * 2
            cr.set_source_rgba(accent.red, accent.green, accent.blue, alpha)
            cr.move_to(x + w - 22, y + h - 16 + bob)
            cr.line_to(x + w - 14, y + h - 16 + bob)
            cr.line_to(x + w - 18, y + h - 11 + bob)
            cr.close_path()
            cr.fill()
        cr.restore()

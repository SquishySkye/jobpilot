"""Wölfchen im Programmfenster: das Maskottchen (Zeichnung aus maskottchen.py) lebt unten im
Jobpilot-Fenster – schlendert umher, setzt sich, hängt sich oben an die Kante, schläft ein, wenn
länger nichts passiert, zeigt auf Dinge, die gerade wichtig sind, und freut sich über Bewerbungen.

Wichtig: Die Zeichenfläche nimmt keine Klicks an (can_target=False) – Wölfchen blockiert nie einen
Knopf. Maus über ihm (Bewegungsmelder am Fenster, fängt nichts ab) = er freut sich und wedelt.

Charakter (charaktere.py): das gezeichnete Wölfchen oder ein VTuber-Modell (VRM). Ein VRM-Charakter
lebt im Hintergrund hinter dem Seiteninhalt und kommt ab und zu mit dem Oberkörper nach vorn, um
etwas zu zeigen und zu erklären (gui_buehne.py); diese Klasse liefert dann nur Bildtakt und Tipps.

Verhalten = kleine Zustandsmaschine. Jede Handlung ist ein Eintrag in self.plan (Schritte werden
der Reihe nach abgearbeitet): ("walk", x), ("sit", s), ("stand", s), ("sleep", None),
("hang", s), ("point", (widget, text), s), ("cheer", text, s), ("say", text, s).
"""

from __future__ import annotations

import math
import random
import time

from gi.repository import Adw, Gtk, Pango, PangoCairo

from . import charaktere
from .gui_buehne import Buehne
from .maskottchen import SPRITE, draw_wolf

SCALE = 0.62                         # im Fenster kleiner als auf dem Desktop
SIZE = SPRITE * SCALE
WALK = 85                            # Schlendern px/s
IDLE_SLEEP = 150                     # so lange ohne Mausbewegung -> einschlafen
FLOOR_GAP = 34                       # Abstand zum unteren Rand (Statuszeile frei lassen)


class Woelfchen(Gtk.DrawingArea):
    def __init__(self, window):
        super().__init__(hexpand=True, vexpand=True, can_target=False)
        self.window = window
        self.x = None                # linke Kante der Figur (px)
        self.lift = 0.0              # Höhe über dem Boden (Sprung/Hängen), 0 = steht am Boden
        self.facing = -1
        self.pose, self.mood, self.running, self.point = "sit", "happy", False, None
        self.plan, self.step_until, self.bubble = [], 0.0, None    # bubble = (Text, bis)
        self.t0 = time.monotonic()
        self.blink_until, self.hover = 0.0, False
        self.last_input = time.monotonic()
        self.next_idea = time.monotonic() + 6
        self.busy = False
        self.w = self.h = SIZE        # Figurgröße (px)
        self.character = None
        # VRM-Charakter: Ebenen um den Seiten-Stack (wrap_content) – Wölfchen-Fläche bleibt dann leer
        self.buehne = Buehne(window, self)
        self.stage = Gtk.Overlay(can_target=False, hexpand=True, vexpand=True)
        self.stage.add_overlay(self)
        self.set_draw_func(self.draw)
        self.add_tick_callback(self.tick)
        motion = Gtk.EventControllerMotion(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        motion.connect("motion", self.on_motion)
        motion.connect("leave", lambda *_: setattr(self, "hover", False))
        window.add_controller(motion)
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", lambda *_: (self.activity(), False)[1])
        window.add_controller(keys)

    # --- Charakter ------------------------------------------------------------------------------
    def widget(self):
        """In das Fenster-Overlay einzuhängendes Element (Zeichenfläche des gezeichneten Wölfchens)."""
        return self.stage

    def wrap_content(self, stack):
        """Seiten-Stack in die Ebenen des VRM-Charakters einhängen (Figur dahinter, Auftritte davor)."""
        return self.buehne.wrap(stack)

    def set_character(self, character: dict):
        """Gezeichnetes Wölfchen oder VRM-Modell (wechselbar zur Laufzeit)."""
        if self.character and self.character["id"] == character["id"]:
            return
        self.character = character
        self.buehne.set_character(character)              # VRM: Figur laden, sonst abbauen
        self.w = self.h = SIZE

    # --- Eingaben -----------------------------------------------------------------------------
    def enabled(self) -> bool:
        # läuft in jedem Bild: nur die eine Einstellung lesen (snapshot() kopierte den ganzen
        # Zustand mit allen Stellen, ~4 ms je Bild – das war der Hauptgrund fürs Ruckeln)
        return bool(self.window.store.setting("mascot_app", True))

    def activity(self):
        was_asleep = self.pose == "sleep"
        self.last_input = time.monotonic()
        if was_asleep:                                    # aufwachen: strecken, freuen
            self.plan = [("stand", 0.4), ("cheer", "Oh, hallo! 🐾", 1.4), ("sit", 4)]
            self.step_until = 0

    def on_motion(self, _controller, x, y):
        self.activity()
        self.buehne.on_motion(x, y)                       # VRM: worauf zeigt die Maus gerade?
        if self.x is None or self.buehne.active:
            return
        ok, point = self.window.compute_point(self, _graphene(x, y)) if hasattr(self.window, "compute_point") \
            else (False, None)
        px, py = (point.x, point.y) if ok else (x, y)
        top = self.floor() - self.lift - self.h
        hover = self.x + 10 < px < self.x + self.w - 10 and top + 10 < py < top + self.h
        if hover and not self.hover and self.pose != "sleep" and random.random() < 0.5:
            self.say(random.choice(["Hihi! 🐾", "Kraul mich! 🐺", "Wuff!", "Das kitzelt!"]), 2.0)
        self.hover = hover

    # --- Steuerung von außen ---------------------------------------------------------------------
    def say(self, text, seconds=4.0):
        self.bubble = (text, time.monotonic() + seconds)

    def cheer(self, text):
        """Nach einer Bewerbung: Freudensprünge + Text (z. B. "+50 XP")."""
        if self.buehne.active:
            self.buehne.cheer(text)
            return
        self.plan = [("cheer", text, 2.6), ("sit", 5)]
        self.step_until = 0

    def set_busy(self, busy):
        """Während Jobpilot arbeitet: hinsetzen und geduldig warten."""
        self.busy = busy
        if self.buehne.active:
            self.buehne.set_busy(busy)
            return
        if busy:
            self.plan = [("sit", 999)]
            self.step_until = 0
            if random.random() < 0.5:
                self.say(random.choice(["Ich warte mit dir …", "Gleich fertig!", "Läuft! 🐾"]), 3)
        else:
            self.plan, self.step_until = [], 0
            self.next_idea = time.monotonic() + 3

    def page_changed(self):
        """Neue Seite: kurz danach passenden Tipp zeigen."""
        if self.buehne.active:
            self.bubble = None
            self.buehne.page_changed()
            return
        self.next_idea = time.monotonic() + 1.5
        self.plan, self.step_until, self.bubble = [], 0, None

    # --- Ideen: was als Nächstes? ----------------------------------------------------------------
    def tip(self):
        """(Widget, Text) für die aktuelle Seite oder None."""
        window, page = self.window, self.window.stack.get_visible_child_name()
        info = getattr(window, "progress_info", None) or {}
        if page == "queue":
            if info.get("limit_reached"):
                return None, "Für heute ist das Limit erreicht – morgen geht's weiter! 🌙"
            buttons = [b for b in getattr(window, "queue_yes_buttons", []) if self.on_screen(b)]
            if buttons:
                return buttons[0], random.choice(["Hier „Ja“ – und schon geht sie raus!",
                                                  "Die passt gut! Schau mal hier.",
                                                  f"Noch {info.get('limit', 0) - info.get('today', 0)} gehen heute!"])
            cards = [c for c in getattr(window, "queue_cards", []) if self.on_screen(c)]
            if cards:
                return cards[0], "Lies sie dir kurz durch – passt sie zu dir?"
        if page == "jobs" and not window.current_id and getattr(window, "link_button", None):
            return window.link_button, "Du hast einen Link zu einer Stelle? Hier rein!"
        if page == "progress" and getattr(window, "level_bar", None):
            need = info.get("level_needed", 0) - info.get("level_xp", 0)
            return window.level_bar, f"Noch {need} XP bis Level {info.get('level', 1) + 1}! ⭐"
        if page == "applications" and getattr(window, "applications_list", None):
            return window.applications_list, "Hier landen alle Antworten der Firmen."
        if info.get("streak_at_risk"):
            return None, f"Deine Serie 🔥 {info.get('streak')} läuft heute ab!"
        return None

    def idea(self, width):
        """Neuen Plan wählen: Tipp zeigen oder einfach Wolf sein."""
        now = time.monotonic()
        if now - self.last_input > IDLE_SLEEP:
            corner = width - self.w - 30
            self.plan = [("walk", corner), ("sit", 2), ("yawn", 1.6), ("sleep", None)]
            return
        found = self.tip() if random.random() < 0.6 else None
        if found:
            widget, text = found
            spot = self.spot_for(widget, width)
            if spot is not None:
                self.plan = [("walk", spot), ("point", (widget, text), 6), ("sit", 3)]
                return
            if widget is None:
                self.plan = [("sit", 0.5), ("say", text, 5)]
                return
        choice = random.random()
        if choice < 0.35:
            self.plan = [("walk", random.uniform(20, width - self.w - 20)), ("sit", random.uniform(5, 12))]
        elif choice < 0.55:
            self.plan = [("walk", random.uniform(40, width - self.w - 40)), ("hang", random.uniform(5, 9)),
                         ("stand", 1)]
        elif choice < 0.7:
            self.plan = [("stand", 1.5), ("yawn", 1.4), ("sit", 6)]
        else:
            self.plan = [("walk", random.uniform(20, width - self.w - 20)), ("stand", 2),
                         ("walk", random.uniform(20, width - self.w - 20)), ("sit", 8)]

    def spot_for(self, widget, width):
        """Wohin stellen, um auf das Widget zu zeigen (neben dessen Mitte, Blick dorthin)."""
        if widget is None or not widget.get_mapped():
            return None
        center = self.center_of(widget)
        if center is None:
            return None
        cx, cy = center
        if not (0 <= cx <= width and 0 <= cy <= self.get_height()):
            return None                                   # weggescrollt
        side = 1 if cx > width / 2 else -1                # vom Rand her darauf zeigen
        return max(10, min(width - self.w - 10, cx - side * (self.w * 0.9) - self.w / 2))

    def on_screen(self, widget) -> bool:
        """Mitte des Widgets liegt im sichtbaren Bereich (nicht weggescrollt)."""
        center = self.center_of(widget) if widget.get_mapped() else None
        return bool(center) and 0 <= center[0] <= self.get_width() and 0 <= center[1] <= self.floor() - 10

    def center_of(self, widget):
        ok, rect = widget.compute_bounds(self)
        if not ok:
            return None
        return rect.get_x() + rect.get_width() / 2, rect.get_y() + rect.get_height() / 2

    def floor(self):
        return self.get_height() - FLOOR_GAP

    # --- Ablauf je Bild ----------------------------------------------------------------------------
    def tick(self, _widget, clock):
        """Bild-Takt. Ein Fehler darf den Takt nie beenden (sonst erstarrt Wölfchen): dann Plan verwerfen."""
        try:
            return self._tick()
        except Exception as error:                        # noqa: BLE001 – nur melden, weiterleben
            print(f"[wölfchen] {error!r}", flush=True)
            self.plan, self.step_until = [], 0
            return True

    def _tick(self):
        visible = self.enabled() and self.window.get_visible()
        if self.buehne.active:                                    # VRM: lebt hinter dem Inhalt
            if self.stage.get_opacity() != 0.0:
                self.stage.set_opacity(0.0)
            self.buehne.tick(time.monotonic(), visible)
            return True
        # nicht ausblenden (set_visible): eine unsichtbare Fläche bekommt keine Bildtakte mehr und
        # käme nie zurück – stattdessen durchsichtig machen
        self.stage.set_opacity(1.0 if visible else 0.0)
        if not visible:
            return True
        width = self.get_width()
        if width < self.w * 2:
            return True
        now = time.monotonic()
        dt = 1 / 30 if not hasattr(self, "_last") else min(0.1, now - self._last)
        self._last = now
        if self.x is None:
            self.x = width - self.w - 40
        self.x = max(0, min(width - self.w, self.x))
        if random.random() < 0.004:
            self.blink_until = now + 0.14
        if not self.plan and now >= self.next_idea and not self.busy:
            self.idea(width)
            self.step_until = 0
        self.run_step(now, dt, width)
        self.queue_draw()
        return True

    def run_step(self, now, dt, width):
        if not self.plan:
            self.pose, self.running, self.point = "sit", False, None
            self.mood = "pet" if self.hover else "happy"
            self.settle(dt)
            return
        step = self.plan[0]
        kind = step[0]
        first = self.step_until == 0
        if kind == "walk":
            target = step[1]
            if target is None:                            # Ziel nicht (mehr) sichtbar
                self.next_step(now)
                return
            self.pose, self.point, self.mood = "", None, "happy"
            self.settle(dt)
            self.running = True
            if abs(target - self.x) < 3:
                self.next_step(now)
                return
            self.facing = 1 if target > self.x else -1
            self.x += self.facing * min(abs(target - self.x), WALK * dt)
            return
        if first:
            duration = step[-1] if isinstance(step[-1], (int, float)) else None
            self.step_until = now + duration if duration else float("inf")
            if kind in ("sleep", "hang"):
                self.bubble = None                        # alte Sprechblase weg (schlafen/abhängen)
            if kind == "say":
                self.say(step[1], step[2])
            elif kind == "cheer":
                self.say(step[1], step[2] + 1)
            elif kind == "point":
                widget, text = step[1]
                self.say(text, step[2])
        if kind == "hang":
            # hochspringen bis zur oberen Kante, hängen, wieder runterplumpsen
            top = self.floor() - self.h - 4
            remaining = self.step_until - now
            if remaining > 0.4:
                self.lift = min(top, self.lift + 900 * dt)
            else:
                self.lift = max(0.0, self.lift - 1100 * dt)
            self.pose = "hang" if self.lift > top * 0.6 else ""
            self.running, self.point, self.mood = False, None, "pet" if self.hover else "happy"
        else:
            self.settle(dt)
            self.running = False
            if kind == "sleep":
                self.pose, self.point, self.mood = "sleep", None, "happy"
            elif kind == "yawn":
                self.pose, self.point, self.mood = "sit", None, "yawn"
            elif kind == "cheer":
                self.pose, self.point, self.mood = "", None, "celebrate"
            elif kind == "point":
                widget = step[1][0]
                center = self.center_of(widget) if widget is not None and widget.get_mapped() else None
                self.pose, self.mood = "", "happy"
                if center:
                    head_x = self.x + self.w * (0.3 if self.facing < 0 else 0.7)
                    head_y = self.floor() - self.h * 0.55
                    self.facing = 1 if center[0] > head_x else -1
                    self.point = math.atan2(center[1] - head_y, center[0] - head_x)
            else:
                self.pose = "" if kind == "stand" else "sit"
                self.point = None
                self.mood = "pet" if self.hover else "happy"
        if now >= self.step_until:
            self.next_step(now)

    def settle(self, dt):
        self.lift = max(0.0, self.lift - 1100 * dt)        # nach Sprung/Hängen zurück auf den Boden

    def next_step(self, now):
        self.plan.pop(0)
        self.step_until = 0
        if not self.plan:
            self.next_idea = now + random.uniform(12, 30)

    # --- Zeichnen ----------------------------------------------------------------------------------
    def draw(self, _area, cr, width, height):
        if self.x is None:
            return
        t = time.monotonic() - self.t0
        top = self.floor() - self.h - self.lift
        cr.save()                                         # gezeichnetes Wölfchen
        cr.translate(self.x, top)
        cr.scale(SCALE, SCALE)
        if self.pose == "hang":                           # an der Oberkante: Pfoten oben am Rand
            cr.translate(0, -2)
        draw_wolf(cr, t, self.running, self.mood, self.facing, blink=time.monotonic() < self.blink_until,
                  pose=self.pose, point=self.point)
        cr.restore()
        if self.pose == "sleep":                          # z z z
            cr.set_source_rgba(*self.ink(), 0.7)
            cr.select_font_face("sans", 0, 1)
            for index in range(3):
                phase = (t * 0.5 + index / 3) % 1
                cr.set_font_size(10 + 6 * phase)
                cr.move_to(self.x + self.w * 0.25 + phase * 18, top + self.h * 0.55 - phase * 34)
                cr.show_text("z")
        if self.hover and self.pose != "sleep":           # Herzchen beim Streicheln
            cr.set_source_rgba(0.95, 0.45, 0.6, 0.85)
            phase = (t * 0.8) % 1
            self.heart(cr, self.x + self.w / 2, top + 6 - phase * 18, 6)
        if self.bubble and time.monotonic() < self.bubble[1]:
            self.draw_bubble(cr, width, top)

    def figure_rect(self):
        """Aktuelles Rechteck um die Figur (x1, y1, x2, y2) und Kopfmitte x – für die Sprechblase."""
        top = self.floor() - self.h - self.lift
        inset = self.w * 0.12                              # gezeichneter Welpe füllt sein Feld nicht ganz
        head = self.x + self.w * (0.3 if self.facing < 0 else 0.7)
        return self.x + inset, top + self.h * 0.1, self.x + self.w - inset, top + self.h, head

    def ink(self):
        color = self.get_color()
        return color.red, color.green, color.blue

    @staticmethod
    def heart(cr, x, y, r):
        cr.move_to(x, y + r)
        cr.curve_to(x - r * 2, y - r * 0.4, x - r * 0.6, y - r * 1.8, x, y - r * 0.5)
        cr.curve_to(x + r * 0.6, y - r * 1.8, x + r * 2, y - r * 0.4, x, y + r)
        cr.fill()

    def draw_bubble(self, cr, width, _top):
        """Sprechblase, die mit der Figur wandert und sie nie verdeckt: über dem Kopf, wenn dort Platz
        ist, sonst seitlich daneben (auf der Seite mit mehr Platz); der Zipfel zeigt zum Kopf."""
        dark = Adw.StyleManager.get_default().get_dark()
        layout = PangoCairo.create_layout(cr)
        layout.set_font_description(Pango.FontDescription.from_string("Sans Bold 10"))
        layout.set_width(Pango.units_from_double(210))
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        layout.set_text(self.bubble[0], -1)
        _ink, logical = layout.get_pixel_extents()
        w, h = logical.width + 22, logical.height + 16
        x1, y1, x2, y2, head_x = self.figure_rect()
        gap = 12                                            # Abstand zur Figur (Platz für den Zipfel)
        at_edge = x1 < 0 or x2 > width                      # schaut vom Rand herein: Blase daneben
        if y1 - h - gap >= 6 and not at_edge:               # 1. darüber
            side = "above"
            bx, by = max(6, min(width - w - 6, head_x - w / 2)), y1 - h - gap
        else:                                               # 2. daneben, wo mehr Platz ist
            right = (x1 + x2) / 2 < width / 2 if (x1 < 0 or x2 > width) else width - x2 >= x1
            side = "right" if right else "left"
            bx = x2 + gap if right else x1 - gap - w
            bx = max(6, min(width - w - 6, bx))
            # auf Kopfhöhe – darunter liegt beim Zeigen der ausgestreckte Arm
            by = max(6, min(self.get_height() - h - 6, y1 + (y2 - y1) * (0.02 if at_edge else 0.12)))
        fill = (*((0.16, 0.16, 0.2) if dark else (1, 1, 1)), 0.96)
        cr.save()
        r = 12
        cr.new_path()
        cr.arc(bx + w - r, by + r, r, -math.pi / 2, 0)
        cr.arc(bx + w - r, by + h - r, r, 0, math.pi / 2)
        cr.arc(bx + r, by + h - r, r, math.pi / 2, math.pi)
        cr.arc(bx + r, by + r, r, math.pi, 1.5 * math.pi)
        cr.close_path()
        cr.set_source_rgba(*fill)
        cr.fill_preserve()
        cr.set_source_rgba(*self.ink(), 0.25)
        cr.set_line_width(1)
        cr.stroke()
        cr.set_source_rgba(*fill)                           # Zipfel zum Kopf
        if side == "above":
            tip = max(bx + 14, min(bx + w - 14, head_x))
            cr.move_to(tip - 7, by + h - 1)
            cr.line_to(tip, by + h + 9)
            cr.line_to(tip + 7, by + h - 1)
        else:
            tip_y = min(by + h - 12, max(by + 12, y1 + (y2 - y1) * (0.06 if at_edge else 0.12) + 10))
            edge = bx if side == "right" else bx + w
            point = edge - 9 if side == "right" else edge + 9
            cr.move_to(edge + (1 if side == "right" else -1), tip_y - 7)
            cr.line_to(point, tip_y)
            cr.line_to(edge + (1 if side == "right" else -1), tip_y + 7)
        cr.fill()
        cr.set_source_rgba(*self.ink(), 1)
        cr.move_to(bx + 11, by + 8)
        PangoCairo.show_layout(cr, layout)
        cr.restore()


def _graphene(x, y):
    from gi.repository import Graphene
    point = Graphene.Point()
    point.init(x, y)
    return point

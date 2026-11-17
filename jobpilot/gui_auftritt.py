"""Auftritte eines VTuber-Charakters (VRM) im Programmfenster.

Statt dauernd unten herumzulaufen, ist sie meistens unsichtbar (3D-Ansicht pausiert, schont die
Grafikkarte) und taucht nur hin und wieder auf – oft nur mit dem Oberkörper:

  peek        (meistens) schaut vom linken/rechten Rand herein, Oberkörper sichtbar, gibt einen Tipp
              und zeigt dabei auf das, worum es geht (Seite des Ziels wird gewählt)
  pop         selten: schiebt sich von unten ins Bild
  background  selten: halb durchsichtig "im Hintergrund", schaut kurz zu dir, verblasst
  cheer       nach einer Bewerbung: kommt von unten hoch und klatscht
Gewünscht (Nutzerin/Nutzer): eher seitlich hereinschauen, auf Dinge zeigen, Tipps geben – nicht
dauernd herumlaufen, nicht riesig.

Jeder Auftritt hat drei Abschnitte: hinein (ease), bleiben, hinaus. Die Position wird hier je Bild
berechnet und als Zustand an web/js/stage.js geschickt (Fußpunkt darf unter dem Fensterrand
liegen – dann ist nur der Oberkörper zu sehen). Sprechblase/Herzchen zeichnet weiter Woelfchen.
"""

from __future__ import annotations

import math
import random
import time

FIRST_DELAY = (15, 30)               # erster Auftritt nach dem Start (s)
PAUSE = (70, 200)                    # Abstand zwischen Auftritten (s)
PAGE_CHANCE = 0.45                   # Chance auf einen Tipp-Auftritt nach einem Seitenwechsel
MIN_GAP = 25                         # frühestens so lange nach dem letzten Auftritt (s)
IN, OUT = 0.9, 0.8                   # Dauer hinein/hinaus (s)


def ease(k: float) -> float:
    k = max(0.0, min(1.0, k))
    return k * k * (3 - 2 * k)


class Auftritte:
    def __init__(self, woelfchen):
        self.w = woelfchen                 # Woelfchen: Fenster, Sprechblase, Tipps, VRM-Ansicht
        self.show = None                   # laufender Auftritt (dict) oder None
        self.next_at = time.monotonic() + random.uniform(*FIRST_DELAY)
        self.last_end = 0.0
        self.hidden_sent = False

    # --- Auslöser ----------------------------------------------------------------------------------
    def page_changed(self):
        now = time.monotonic()
        if self.show is None and now - self.last_end > MIN_GAP and random.random() < PAGE_CHANCE:
            self.next_at = now + 1.5

    def cheer(self, text):
        self.start("cheer", text=text, force=True)

    def busy(self, on):
        if on and self.show and self.show["kind"] not in ("cheer",):
            self.finish_soon()             # beim Arbeiten nicht im Weg sein

    # --- Planen ------------------------------------------------------------------------------------
    def pick(self):
        """Welcher Auftritt als Nächstes? Tipp für die aktuelle Seite bevorzugt."""
        tip = self.w.tip() if random.random() < 0.85 else None
        if tip:
            widget, text = tip
            target = widget if widget is not None and self.w.on_screen(widget) else None
            return self.start("peek", text=text, target=target)
        kind = random.choices(["peek", "pop", "background"], weights=[7, 1.5, 1])[0]
        greeting = random.choice(["Hi! 👋", "Na, wie läuft's?", "Ich schau nur kurz vorbei!", "Weiter so! 🐾",
                                  "Brauchst du eine Pause? ☕", "Du schaffst das!"])
        return self.start(kind, text=greeting if kind in ("peek", "pop") and random.random() < 0.7 else "")

    def start(self, kind, text="", target=None, force=False):
        width, height = self.w.get_width(), self.w.get_height()
        if width < 200 or height < 200 or (self.show and not force):
            return
        side = random.choice([-1, 1])
        if target is not None and self.w.center_of(target):
            side = -1 if self.w.center_of(target)[0] < width / 2 else 1   # vom näheren Rand aus zeigen
        show = {"kind": kind, "t0": time.monotonic(), "text": text, "target": target, "side": side,
                "stay": random.uniform(5.5, 8.5), "said": False}
        if kind == "peek":
            show["height"] = height * random.uniform(0.85, 1.1)          # Oberkörper, nicht riesig
            show["stay"] = 7.0 if text else 4.5
        elif kind in ("pop", "cheer"):
            show["height"] = height * random.uniform(0.62, 0.85)   # nicht zu groß: Inhalt bleibt sichtbar
            if target is not None:
                cx = self.w.center_of(target)[0] if self.w.center_of(target) else width / 2
                # unter dem Ziel, aber etwas daneben, damit der Arm darauf zeigen kann
                show["x"] = max(show["height"] * 0.2, min(width - show["height"] * 0.2,
                                                           cx + (-1 if cx > width / 2 else 1) * show["height"] * 0.28))
            else:
                show["x"] = random.uniform(width * 0.2, width * 0.8)
            if kind == "cheer":
                show["stay"] = 3.8
        elif kind == "background":
            show["height"] = height * random.uniform(1.05, 1.35)
            show["x"] = random.uniform(width * 0.3, width * 0.7)
            show["stay"] = random.uniform(5, 8)
        else:                                               # stroll
            show["height"] = 190
            show["stay"] = (width + 240) / 85               # Laufzeit quer durchs Bild
        self.show = show

    def finish_soon(self):
        if self.show:
            elapsed = time.monotonic() - self.show["t0"]
            self.show["stay"] = max(0.0, min(self.show["stay"], elapsed - IN))

    # --- je Bild -----------------------------------------------------------------------------------
    def tick(self, now, width, height):
        """Zustand berechnen und senden. Rückgabe: (Figurmitte x, Figurbreite) oder None (unsichtbar)."""
        view = self.w.vrm
        if self.show is None:
            if now >= self.next_at and not self.w.busy:
                self.pick()
                self.next_at = now + random.uniform(*PAUSE)
            if self.show is None:
                if not self.hidden_sent:                     # unsichtbar: pausieren
                    view.set_opacity(0.0)
                    view.send({"type": "pause", "on": True})
                    self.hidden_sent = True
                return None
        s = self.show
        if self.hidden_sent:
            view.send({"type": "pause", "on": False})
            self.hidden_sent = False
        t = now - s["t0"]
        total = IN + s["stay"] + OUT
        if t >= total:
            self.show, self.last_end = None, now
            self.w.bubble = None
            return None
        k_in, k_out = ease(t / IN), ease((t - IN - s["stay"]) / OUT)
        presence = k_in * (1 - k_out)                        # 0 = draußen, 1 = ganz da
        H = s["height"]
        state = {"type": "state", "height": H, "facing": -1, "pose": "", "mood": "happy", "speed": 0,
                 "lift": 0, "point": None, "lean": 0, "hangY": 6, "reset": t < 0.2}
        # erst zeigen, wenn das neue Bild steht (sonst blitzt kurz die alte Größe/Position auf)
        opacity = 1.0 if t > 0.25 else 0.0
        kind = s["kind"]
        holding = IN <= t <= IN + s["stay"]
        if kind == "peek":
            # vom Rand herein: halb im Bild, Kopf im oberen Drittel, ins Bild gelehnt
            edge = 0 if s["side"] < 0 else width
            out_x = edge + s["side"] * H * 0.32
            in_x = edge - s["side"] * H * 0.13                  # gut die Hälfte des Oberkörpers im Bild
            state.update(x=out_x + (in_x - out_x) * presence, ground=height * 0.26 + H * 0.92,
                         lean=-s["side"] * 7 * presence, facing=-s["side"],
                         pose="talk" if s["text"] else ("wave" if holding and t - IN < 2.4 else ""))
            if s["target"] is not None and holding and self.w.on_screen(s["target"]):
                state.update(point=list(self.w.center_of(s["target"])), pose="")   # zeigt darauf
        elif kind in ("pop", "cheer"):
            low, high = height + H * 0.05, height + H * 0.48      # ganz unten versteckt -> Oberkörper sichtbar
            state.update(x=s["x"], ground=low + (high - low) * presence,
                         pose="cheer" if kind == "cheer" else ("" if s["target"] else "talk" if s["text"] else ""))
            if s["target"] is not None and holding and self.w.on_screen(s["target"]):
                center = self.w.center_of(s["target"])
                state["point"] = list(center)
                state["facing"] = 1 if center[0] > s["x"] else -1
        elif kind == "background":
            opacity = 0.38 * presence if t > 0.25 else 0.0      # durchscheinend, wie hinter dem Menü
            state.update(x=s["x"], ground=height + H * 0.18, pose="")
        else:                                                   # stroll: klein von Rand zu Rand
            start, end = (-80, width + 80) if s["side"] > 0 else (width + 80, -80)
            k = min(1.0, max(0.0, (t - IN) / s["stay"])) if t > IN else 0.0
            state.update(x=start + (end - start) * k, ground=height - 30, facing=s["side"],
                         pose="walk", speed=85)
        view.set_opacity(opacity)
        view.send(state)
        # Sprechblase einmal zeigen, sobald sie im Bild ist
        if s["text"] and holding and not s["said"] and kind != "background":
            self.w.say(s["text"], s["stay"] - 0.3)
            s["said"] = True
        return state["x"], H * 0.5

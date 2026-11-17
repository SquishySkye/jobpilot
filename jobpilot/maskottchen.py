"""Bewerbungs-Maskottchen: ein kleiner Wolfswelpe mit Krawatte, der unten über den Desktop läuft,
in einer Sprechblase erinnert oder informiert und danach wieder davonläuft.

Läuft als eigener Prozess (Absturz oder Hänger stören Jobpilot nicht), weil gtk4-layer-shell vor
libwayland geladen sein muss (LD_PRELOAD) – siehe show() unten:
    python3 -m jobpilot.maskottchen '{"title": "…", "text": "…", "mood": "remind",
                                       "buttons": [["queue", "Zur Freigabe"], ["later", "Später"]]}'
Ausgabe auf stdout: ID des geklickten Knopfs (oder "timeout"/"closed").

Fenster: Layer "overlay", unten über die ganze Breite verankert, ohne exklusive Zone und ohne
Tastaturfokus. Die Eingabefläche (input region) umfasst nur Welpe und Sprechblase – Klicks daneben
gehen an die Fenster darunter durch.
Stimmungen (mood): remind (Pfote winkt), happy (hüpft leicht), celebrate (springt, Konfetti),
comfort (Ohren hängen, lieber Blick).
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import random
import subprocess
import sys

SPRITE = 150                          # Größe der Zeichenfläche des Welpen (px)
HEIGHT = 330                          # Höhe des Overlay-Streifens am unteren Rand
VRM_DESKTOP = 300                     # Höhe einer VRM-Figur auf dem Desktop (px)
SPEED = 420                           # Laufgeschwindigkeit px/s
FPS = 60
THEME = Path.home() / ".local/state/noctalia/shared-colors.json"

# Fellfarben (Wolf: grau-blau, Bauch hell) und Krawatte
FUR, FUR_DARK, BELLY = (0.55, 0.60, 0.70), (0.36, 0.40, 0.50), (0.90, 0.92, 0.96)
TIE = (0.16, 0.48, 0.86)


# --- Zeichnen (auch ohne Fenster nutzbar, z. B. für Testbilder) -----------------------------------

def _ellipse(cr, x, y, rx, ry):
    cr.save()
    cr.translate(x, y)
    cr.scale(rx, ry)
    cr.arc(0, 0, 1, 0, 2 * math.pi)
    cr.restore()


def _head(cr, hx, hy, mood, blink, droop):
    """Kopf mit Ohren, langer Schnauze, Augen, Mund (schaut nach links)."""
    for ox, tilt in ((-14, -0.25), (12, 0.25)):       # Ohren (bei "comfort" angelegt)
        cr.save()
        cr.translate(hx + ox, hy - 22)
        cr.rotate(tilt + (0.9 * (1 if ox > 0 else -1) if droop else 0))
        cr.set_source_rgb(*FUR_DARK)
        cr.move_to(-10, 6)
        cr.line_to(0, -22)
        cr.line_to(10, 6)
        cr.close_path()
        cr.fill()
        cr.set_source_rgb(0.95, 0.75, 0.80)            # Innenohr
        cr.move_to(-5, 3)
        cr.line_to(0, -13)
        cr.line_to(5, 3)
        cr.close_path()
        cr.fill()
        cr.restore()
    cr.set_source_rgb(*FUR)
    cr.arc(hx, hy, 27, 0, 2 * math.pi)
    cr.fill()
    cr.set_source_rgb(*BELLY)                         # helle Maske um Schnauze und Wangen
    _ellipse(cr, hx - 10, hy + 9, 16, 12)
    cr.fill()
    cr.set_source_rgb(*FUR)                           # Wangenfell – typisch Wolf
    for sx, sy in ((hx + 18, hy + 14), (hx + 24, hy + 6)):
        cr.move_to(sx - 8, sy - 6)
        cr.line_to(sx + 9, sy + 4)
        cr.line_to(sx - 4, sy + 6)
        cr.close_path()
        cr.fill()
    cr.set_source_rgb(*BELLY)                         # lange Schnauze (Keilform)
    cr.move_to(hx - 8, hy - 3)
    cr.curve_to(hx - 26, hy - 4, hx - 38, hy, hx - 41, hy + 5)
    cr.curve_to(hx - 38, hy + 14, hx - 22, hy + 18, hx - 6, hy + 16)
    cr.close_path()
    cr.fill()
    cr.set_source_rgb(*FUR)                           # Nasenrücken
    cr.move_to(hx - 8, hy - 4)
    cr.curve_to(hx - 24, hy - 6, hx - 34, hy - 2, hx - 38, hy + 1)
    cr.curve_to(hx - 30, hy + 1, hx - 18, hy + 1, hx - 8, hy + 3)
    cr.close_path()
    cr.fill()
    cr.set_source_rgb(0.12, 0.12, 0.16)
    _ellipse(cr, hx - 39, hy + 3, 4.5, 3.5)
    cr.fill()
    for ex in (hx - 12, hx + 6):                      # Augen (Glanzpunkt; geschlossen = Bogen)
        if blink:
            cr.set_source_rgb(0.12, 0.12, 0.16)
            cr.set_line_width(2.2)
            cr.arc(ex, hy - 6, 5, 0.15 * math.pi, 0.85 * math.pi)
            cr.stroke()
            continue
        cr.set_source_rgb(0.12, 0.12, 0.16)
        _ellipse(cr, ex, hy - 4, 5.5, 6.5 if not droop else 5.5)
        cr.fill()
        cr.set_source_rgb(1, 1, 1)
        cr.arc(ex - 1.8, hy - 6.5, 2, 0, 2 * math.pi)
        cr.fill()
    cr.set_source_rgb(0.12, 0.12, 0.16)
    cr.set_line_width(1.8)
    if mood in ("celebrate", "yawn"):                 # offener Mund (Freude / Gähnen)
        cr.set_source_rgb(0.85, 0.35, 0.45)
        _ellipse(cr, hx - 28, hy + 13, 6 if mood == "celebrate" else 5, 4 if mood == "celebrate" else 6)
        cr.fill()
    else:
        cr.move_to(hx - 36, hy + 9)
        cr.curve_to(hx - 32, hy + (14 if not droop else 11), hx - 26, hy + (14 if not droop else 11), hx - 20, hy + 10)
        cr.stroke()
    cr.set_source_rgba(1.0, 0.55, 0.65, 0.45)         # Wangenröte
    _ellipse(cr, hx + 10, hy + 9, 5, 3)
    cr.fill()


def _tie(cr, tx, ty):
    """Krawatte (Bewerbungs-Outfit), Knoten bei (tx, ty)."""
    cr.set_source_rgb(*TIE)
    cr.move_to(tx - 6, ty)
    cr.line_to(tx + 6, ty)
    cr.line_to(tx + 3, ty + 5)
    cr.line_to(tx + 7, ty + 22)
    cr.line_to(tx, ty + 28)
    cr.line_to(tx - 7, ty + 22)
    cr.line_to(tx - 3, ty + 5)
    cr.close_path()
    cr.fill()


def _tail(cr, x, y, angle):
    """Buschiger Schwanz: Fellbüschel entlang einer Kurve, Spitze hell."""
    cr.save()
    cr.translate(x, y)
    cr.rotate(angle)
    for index in range(9):
        k = index / 8
        size = math.sin(math.pi * min(1, k * 1.2))
        cr.set_source_rgb(*(BELLY if k > 0.86 else FUR_DARK))
        _ellipse(cr, 34 * k ** 0.8, -46 * k ** 1.3, 7 + 6 * size, 6 + 5 * size)
        cr.fill()
    cr.restore()


def _arm(cr, sx, sy, direction, length=38):
    """Vorderbein/Arm von der Schulter (sx, sy) in Richtung direction (Bogenmaß, 0 = rechts,
    −π/2 = oben), mit Pfote und Ballen am Ende."""
    cr.save()
    cr.translate(sx, sy)
    cr.rotate(direction - math.pi / 2)                # Arm liegt in +y-Richtung
    cr.set_source_rgb(*FUR_DARK)
    cr.move_to(-6, 0)
    cr.line_to(6, 0)
    cr.line_to(5, length)
    cr.line_to(-5, length)
    cr.close_path()
    cr.fill()
    cr.set_source_rgb(*BELLY)
    _ellipse(cr, 0, length + 2, 8, 7)
    cr.fill()
    cr.set_source_rgb(0.95, 0.70, 0.78)
    for px in (-4, 0, 4):
        cr.arc(px, length + 6, 1.6, 0, 2 * math.pi)
        cr.fill()
    cr.restore()


def _shadow(cr, x, y, rx):
    cr.set_source_rgba(0, 0, 0, 0.18)
    _ellipse(cr, x, y, rx, 6)
    cr.fill()


def draw_wolf(cr, t: float, running: bool, mood: str = "happy", facing: int = -1, blink: bool = False,
              pose: str = "", point: float | None = None):
    """Welpe in eine SPRITE×SPRITE-Fläche zeichnen. t = Zeit in s, facing −1 = schaut nach links.
    pose: "" (stehen/laufen), "sit", "sleep", "hang" (hält sich oben an einer Kante fest).
    point: Zeigerichtung der Pfote in Bildschirm-Bogenmaß (0 = rechts, −π/2 = oben) oder None."""
    cr.save()
    if facing > 0:                                    # gespiegelt: schaut nach rechts
        cr.translate(SPRITE, 0)
        cr.scale(-1, 1)
        if point is not None:
            point = math.pi - point                    # Richtung im gespiegelten Bild
    if point is not None:
        # nach vorn zeigen, höchstens ~50° nach oben/35° nach unten – sonst läge der Arm vor dem Gesicht
        forward = math.atan2(math.sin(point), math.cos(point))
        if abs(forward) < math.pi / 2:
            forward = math.pi - forward                # Ziel hinter ihm: Aufrufer dreht ihn um
        point = max(math.pi - 0.9, min(math.pi + 0.6, forward % (2 * math.pi)))
    ground = SPRITE - 12
    droop = mood == "comfort"
    happy_tail = mood in ("happy", "celebrate", "pet")

    if pose == "sleep":
        # zusammengerollt liegen, Kopf auf den Pfoten, Atmen hebt den Rücken
        breathe = math.sin(t * 1.6) * 1.5
        _shadow(cr, 80, ground + 6, 48)
        cr.set_source_rgb(*FUR)
        _ellipse(cr, 86, ground - 18 - breathe / 2, 44, 18 + breathe / 2)
        cr.fill()
        _tail(cr, 122, ground - 6, 3.6 + math.sin(t * 0.8) * 0.04)   # vorn um den Körper gelegt
        cr.set_source_rgb(*BELLY)
        for x in (40, 58):                            # Vorderpfoten vorn
            _ellipse(cr, x, ground - 3, 9, 5)
            cr.fill()
        _head(cr, 50, ground - 30, "happy", True, droop)
        cr.restore()
        return

    if pose == "hang":
        # Pfoten oben an der Kante (y≈6), Körper hängt darunter und pendelt leicht
        sway = math.sin(t * 1.8) * 0.10
        cr.translate(75, 6)
        cr.rotate(sway)
        cr.translate(-75, -6)
        _tail(cr, 92, 108, 2.1 + math.sin(t * 2.5) * 0.2)   # hängt nach unten, pendelt
        for index, x in enumerate((64, 86)):          # baumelnde Hinterbeine
            kick = math.sin(t * 3.2 + index * math.pi) * 6
            cr.set_source_rgb(*FUR_DARK)
            cr.move_to(x - 6, 108)
            cr.line_to(x + 6, 108)
            cr.line_to(x + 5 + kick, 136)
            cr.line_to(x - 5 + kick, 136)
            cr.close_path()
            cr.fill()
            cr.set_source_rgb(*BELLY)
            _ellipse(cr, x + kick, 137, 7, 4)
            cr.fill()
        cr.set_source_rgb(*FUR)                       # Körper hochkant
        _ellipse(cr, 75, 88, 26, 32)
        cr.fill()
        cr.set_source_rgb(*BELLY)
        _ellipse(cr, 72, 94, 15, 20)
        cr.fill()
        _tie(cr, 74, 58)
        _head(cr, 76, 44, mood, blink, droop)
        for sx, lean in ((50, -0.12), (102, 0.12)):   # Arme seitlich am Kopf vorbei zur Kante
            _arm(cr, sx, 70, -math.pi / 2 + lean, 56)
        cr.restore()
        return

    if pose == "sit":
        # sitzen: Hinterteil am Boden, Oberkörper aufrecht, Schwanz um die Pfoten
        breathe = math.sin(t * 2.2) * 1.2
        _shadow(cr, 80, ground + 6, 40)
        wag = math.sin(t * (12 if happy_tail else 3)) * (0.25 if happy_tail else 0.06)
        _tail(cr, 104, ground - 4, 3.9 + wag)        # um die Pfoten gelegt
        cr.set_source_rgb(*FUR_DARK)                  # Hinterbein (Oberschenkel) + Pfote
        _ellipse(cr, 96, ground - 18, 20, 16)
        cr.fill()
        cr.set_source_rgb(*BELLY)
        _ellipse(cr, 84, ground - 2, 9, 4)
        cr.fill()
        cr.set_source_rgb(*FUR)                       # aufrechter Oberkörper
        cr.save()
        cr.translate(76, ground - 40 + breathe)
        cr.rotate(-0.35)
        _ellipse(cr, 0, 0, 24, 34)
        cr.fill()
        cr.set_source_rgb(*BELLY)
        _ellipse(cr, -6, 4, 13, 22)
        cr.fill()
        cr.restore()
        if point is None:                             # Vorderbeine gerade nach unten
            for x in (56, 70):
                _arm(cr, x, ground - 46 + breathe, math.pi / 2, 38)
        else:
            _arm(cr, 70, ground - 46 + breathe, math.pi / 2, 38)
        hx, hy = 56, ground - 86 + breathe + math.sin(t * 1.3) * 1.2
        _tie(cr, hx + 12, hy + 26)
        _head(cr, hx, hy, mood, blink, droop)
        if point is not None:                         # Zeigearm vor dem Körper (über dem Kopf gezeichnet)
            _arm(cr, 44, ground - 50 + breathe, point, 44)
        cr.restore()
        return

    # --- stehen / laufen ---
    step = t * 11 if running else 0
    bounce = abs(math.sin(step)) * 6 if running else 0
    if mood == "celebrate" and not running:
        bounce = abs(math.sin(t * 6)) * 22             # Freudensprünge
    elif mood in ("happy", "pet") and not running:
        bounce = abs(math.sin(t * 3)) * 4
    breathe = 0 if running else math.sin(t * 2.2) * 1.2
    cr.translate(0, -bounce)
    cr.save()
    cr.translate(0, bounce)                           # Schatten springt nicht mit
    _shadow(cr, 78, ground + 6, 40 - bounce * 0.6)
    cr.restore()
    wag = math.sin(t * (14 if happy_tail else 7)) * (0.35 if not running else 0.12)
    _tail(cr, 112, ground - 40, -0.5 + wag + (0.3 if running else 0))
    legs = [(52, 0.0), (66, math.pi), (96, math.pi), (108, 0.0)]   # diagonale Paare gegenläufig
    for index, (x, phase) in enumerate(legs):
        if point is not None and index == 0:
            continue                                  # dieses Vorderbein zeigt
        swing = math.sin(step + phase) * 9 if running else 0
        lift = max(0.0, math.cos(step + phase)) * 5 if running else 0
        cr.set_source_rgb(*(FUR_DARK if index in (1, 2) else FUR))
        top = ground - 34 + breathe
        cr.move_to(x - 6, top)
        cr.line_to(x + 6, top)
        cr.line_to(x + 5 + swing, ground - lift)
        cr.line_to(x - 5 + swing, ground - lift)
        cr.close_path()
        cr.fill()
        cr.set_source_rgb(*BELLY)
        _ellipse(cr, x + swing, ground - lift, 7, 4)
        cr.fill()
    cr.set_source_rgb(*FUR)
    _ellipse(cr, 82, ground - 44 + breathe, 38, 24)
    cr.fill()
    cr.set_source_rgb(*BELLY)
    _ellipse(cr, 72, ground - 36 + breathe, 22, 13)
    cr.fill()
    nod = math.sin(step * 2) * 2 if running else math.sin(t * 1.5) * 1.5
    hx, hy = 46, ground - 78 + nod + breathe
    _head(cr, hx, hy, mood, blink, droop)
    _tie(cr, hx + 12, hy + 26)
    if point is not None:
        _arm(cr, hx - 2, hy + 42, point, 42)
    elif mood == "remind" and not running:            # winkende Pfote vor der Brust
        _arm(cr, hx + 4, hy + 40, 1.75 + math.sin(t * 8) * 0.3 + math.pi / 2, 38)
    cr.restore()


def draw_confetti(cr, pieces, t):
    for x, y0, speed, hue, spin in pieces:
        y = (y0 + t * speed) % HEIGHT
        cr.save()
        cr.translate(x, y)
        cr.rotate(t * spin)
        r, g, b = hue
        cr.set_source_rgba(r, g, b, 0.9)
        cr.rectangle(-4, -2, 8, 4)
        cr.fill()
        cr.restore()


# --- Fenster ---------------------------------------------------------------------------------------

def _theme():
    """Farben aus dem aktiven Noctalia-Theme (#AARRGGBB), sonst dunkle Vorgaben."""
    colors = {"mSurface": "#ff1e1e2e", "mOnSurface": "#ffcdd6f4", "mPrimary": "#ff74c7ec",
              "mOnPrimary": "#ff1e1e2e", "mOutline": "#ff4a4d5c", "mSurfaceVariant": "#ff313244"}
    try:
        colors.update(json.loads(THEME.read_text()))
    except (OSError, ValueError):
        pass
    return {key: "#" + value[3:] if value.startswith("#") and len(value) == 9 else value
            for key, value in colors.items()}


def run(spec: dict) -> str:
    import cairo
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import GLib, Gtk
    from gi.repository import Gtk4LayerShell as Layer

    result = {"id": "closed"}
    app = Gtk.Application(application_id=None)
    timeout_s = float(spec.get("timeout", 40))
    mood = spec.get("mood", "happy")
    # Charakter: gezeichneter Welpe (SPRITE²) oder VTuber-Modell (VRM, schmal und hoch)
    vrm_path = spec.get("vrm") or ""
    char_w, char_h = (VRM_DESKTOP * 0.5, VRM_DESKTOP) if vrm_path else (SPRITE, SPRITE)
    strip = char_h + 180 if vrm_path else HEIGHT     # Höhe des Overlay-Streifens

    def activate(_app):
        window = Gtk.Window(application=app, title="Jobpilot-Maskottchen", decorated=False)
        if Layer.is_supported():
            Layer.init_for_window(window)
            Layer.set_layer(window, Layer.Layer.OVERLAY)
            Layer.set_namespace(window, "jobpilot-maskottchen")
            for edge in (Layer.Edge.BOTTOM, Layer.Edge.LEFT, Layer.Edge.RIGHT):
                Layer.set_anchor(window, edge, True)
            Layer.set_exclusive_zone(window, 0)
            Layer.set_keyboard_mode(window, Layer.KeyboardMode.NONE)
        # mit Layer-Shell bestimmt die Verankerung die Breite; ohne (Test unter X11) ein breites Fenster
        window.set_default_size(1 if Layer.is_supported() else 1200, strip)
        colors = _theme()
        css = Gtk.CssProvider()
        css.load_from_string(f"""
            window {{ background: transparent; }}
            .bubble {{ background-color: alpha({colors['mSurface']}, 0.97); color: {colors['mOnSurface']};
                       border: 1px solid {colors['mOutline']}; border-radius: 18px; padding: 14px 16px;
                       box-shadow: 0 6px 18px rgba(0,0,0,0.35); }}
            .bubble-title {{ font-weight: 800; font-size: 12.5pt; color: {colors['mPrimary']}; }}
            .bubble button {{ border-radius: 999px; padding: 4px 14px; }}
            .bubble button {{ background-image: none; background-color: {colors['mSurfaceVariant']};
                              color: {colors['mOnSurface']}; border: none; box-shadow: none; }}
            .bubble button.main {{ background-color: {colors['mPrimary']}; color: {colors['mOnPrimary']};
                                   font-weight: 700; }}
        """)
        Gtk.StyleContext.add_provider_for_display(window.get_display(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        # Eine Zeichenfläche über die ganze Breite (Welpe + Konfetti, Cairo schneidet am Rand ab) –
        # ein über den Rand geschobenes Widget würde das Fenster sonst mitvergrößern.
        overlay = Gtk.Overlay()
        window.set_child(overlay)
        area = Gtk.DrawingArea(hexpand=True, vexpand=True, can_target=False)
        vrm = {"view": None, "box": None, "ready": not vrm_path}
        if vrm_path:
            # 3D-Figur (WebKit, web/js/stage.js) unter der Zeichenfläche (Konfetti) und der Blase
            from .vrm_view import VrmView

            def on_vrm(message):
                if message.get("type") == "ready":
                    vrm["ready"] = True
                elif message.get("type") == "box":
                    vrm["box"] = message
                elif message.get("type") == "error":       # Modell kaputt: gezeichneter Welpe
                    vrm.update(ready=True, view=None, failed=True)
            vrm["view"] = VrmView(vrm_path, int(char_h), on_vrm)
            overlay.set_child(vrm["view"])
            overlay.add_overlay(area)
        else:
            overlay.set_child(area)

        bubble = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, width_request=330)
        bubble.add_css_class("bubble")
        if spec.get("title"):
            bubble.append(Gtk.Label(label=spec["title"], xalign=0, wrap=True, css_classes=["bubble-title"]))
        bubble.append(Gtk.Label(label=spec.get("text", ""), xalign=0, wrap=True, max_width_chars=40))
        row = Gtk.Box(spacing=6, halign=Gtk.Align.END)
        for index, (key, text) in enumerate(spec.get("buttons") or [["ok", "Okay"]]):
            button = Gtk.Button(label=text)
            if index == 0:
                button.add_css_class("main")
            button.connect("clicked", lambda _b, k=key: leave(k))
            row.append(button)
        bubble.append(row)
        bubble.set_visible(False)
        bubble.set_halign(Gtk.Align.START)
        bubble.set_valign(Gtk.Align.START)
        overlay.add_overlay(bubble)               # Lage über margin_start/margin_top

        state = {"x": None, "target": 0.0, "phase": "enter", "t": 0.0, "facing": -1, "since": 0.0,
                 "blink": 0.0, "width": 0}
        pieces = []

        def leave(key):
            if state["phase"] != "leave":
                result["id"] = key
                state.update(phase="leave", facing=1)
                bubble.set_visible(False)
                update_region()

        def update_region():
            surface = window.get_surface()
            if surface is None or state["x"] is None:
                return
            region = cairo.Region()
            if vrm["view"] is not None and vrm["box"]:
                box = vrm["box"]
                region.union(cairo.RectangleInt(int(box["x1"]) - 4, int(box["y1"]) - 4,
                                                int(box["x2"] - box["x1"]) + 8, int(box["y2"] - box["y1"]) + 8))
            else:
                region.union(cairo.RectangleInt(int(state["x"]) + 20, strip - SPRITE + 20, SPRITE - 40, SPRITE - 20))
            if bubble.get_visible():
                bx, by = bubble_pos()
                width, height = bubble.get_width() or 330, bubble.get_height() or 140
                region.union(cairo.RectangleInt(int(bx), int(by), width, height))
            surface.set_input_region(region)

        def bubble_pos():
            height = bubble.get_height() or 140
            bx = max(12, state["x"] - 320)           # links über dem Welpen, Ohren bleiben frei
            if vrm["view"] is not None:               # VRM: neben die Figur, nie darüber
                width = bubble.get_width() or 330
                box = vrm["box"] or {"x1": state["x"], "x2": state["x"] + char_w,
                                     "head": [state["x"] + char_w / 2, strip - char_h]}
                bx = box["x1"] - width - 14                # links neben der Figur …
                if bx < 12:
                    bx = box["x2"] + 14                    # … sonst rechts
                return bx, max(6, min(strip - height - 6, box["head"][1] - 20))
            return bx, max(6, strip - SPRITE - height + 10)

        def draw(_area, cr, _w, _h):
            if pieces and state["phase"] == "talk":
                draw_confetti(cr, pieces, state["t"])
            if state["x"] is not None and vrm["view"] is None:
                cr.translate(state["x"], strip - SPRITE)
                draw_wolf(cr, state["t"], state["phase"] != "talk", mood if state["phase"] == "talk" else "happy",
                          state["facing"], blink=state["blink"] > 0)

        area.set_draw_func(draw)

        def frame():
            dt = 1 / FPS
            state["t"] += dt
            width = window.get_width()
            if width <= 1 or not vrm["ready"]:              # VRM: erst loslaufen, wenn das Modell geladen ist
                return True
            if vrm.get("failed") and vrm["view"] is not None:
                overlay.set_child(area)
            if state["x"] is None:                          # Start: rechts außerhalb
                state["x"] = width + 10
                state["target"] = width - char_w - 90
                state["width"] = width
                if mood == "celebrate":
                    pieces.extend((random.uniform(0, width), random.uniform(-strip, 0), random.uniform(60, 140),
                                   random.choice([(0.96, 0.55, 0.65), (0.45, 0.78, 0.93), (0.98, 0.85, 0.45),
                                                  (0.60, 0.85, 0.55)]), random.uniform(-6, 6)) for _ in range(70))
            if state["phase"] == "enter":
                state["x"] -= SPEED * dt
                if state["x"] <= state["target"]:
                    state.update(x=state["target"], phase="talk", since=state["t"])
                    bubble.set_visible(True)
            elif state["phase"] == "talk":
                if state["t"] - state["since"] > timeout_s:
                    leave("timeout")
                if random.random() < 0.006:
                    state["blink"] = 0.12
            elif state["phase"] == "leave":
                state["x"] += SPEED * dt
                if state["x"] > state["width"] + 20:
                    window.destroy()
                    app.quit()
                    return False
            state["blink"] = max(0.0, state["blink"] - dt)
            if bubble.get_visible():
                bx, by = bubble_pos()
                bubble.set_margin_start(int(bx))
                bubble.set_margin_top(int(by))
            if vrm["view"] is not None:                     # Zustand an die 3D-Figur
                talking = state["phase"] == "talk"
                since = state["t"] - state["since"]
                pose = "walk" if not talking else {"celebrate": "cheer", "remind": "wave" if since < 3 else "talk",
                                                   "comfort": ""}.get(mood, "talk" if since > 2 else "wave")
                vrm["view"].send({"type": "state", "x": state["x"] + char_w / 2, "ground": strip - 6,
                                  "facing": state["facing"] if not talking else -1, "pose": pose, "mood": mood,
                                  "speed": SPEED if not talking else 0, "lift": 0, "point": None})
            update_region()
            area.queue_draw()
            return True

        window.connect("close-request", lambda *_: (app.quit(), False)[1])
        window.present()
        GLib.timeout_add(int(1000 / FPS), frame)
        # Notbremse: spätestens nach Wartezeit + 15 s ist Schluss (Jobpilot wartet auf das Ende)
        GLib.timeout_add_seconds(int(timeout_s) + (45 if vrm_path else 15), lambda: (app.quit(), False)[1])

    app.connect("activate", activate)
    app.hold()                                       # läuft, bis quit() gerufen wird
    app.run([sys.argv[0]])
    return result["id"]


# --- Aufruf aus Jobpilot -----------------------------------------------------------------------

def show(spec: dict, done=None) -> subprocess.Popen | None:
    """Maskottchen in eigenem Prozess starten (LD_PRELOAD für gtk4-layer-shell). done(id) wird
    – im Hintergrund-Thread – mit dem geklickten Knopf aufgerufen. None, wenn es nicht geht
    (keine Wayland-Sitzung oder gtk4-layer-shell fehlt)."""
    import glob
    import threading
    library = next(iter(sorted(glob.glob("/usr/lib/libgtk4-layer-shell.so*"))), "")
    if not library or not os.environ.get("WAYLAND_DISPLAY"):
        return None
    env = dict(os.environ, LD_PRELOAD=library + (":" + os.environ["LD_PRELOAD"] if os.environ.get("LD_PRELOAD") else ""))
    process = subprocess.Popen([sys.executable, "-m", "jobpilot.maskottchen", json.dumps(spec, ensure_ascii=False)],
                               cwd=str(Path(__file__).resolve().parents[1]), env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)

    def wait():
        try:
            out, _ = process.communicate(timeout=float(spec.get("timeout", 40)) + (70 if spec.get("vrm") else 30))
        except subprocess.TimeoutExpired:            # hängt: beenden, Jobpilot nicht blockieren
            process.kill()
            out, _ = process.communicate()
        if done:
            done((out or "").strip().splitlines()[-1] if (out or "").strip() else "closed")
    threading.Thread(target=wait, daemon=True).start()
    return process


if __name__ == "__main__":
    print(run(json.loads(sys.argv[1]) if len(sys.argv) > 1 else
              {"title": "Hallo!", "text": "Ich bin dein Bewerbungs-Wölfchen.", "mood": "happy"}), flush=True)

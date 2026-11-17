"""Seiten mit eingebautem Browser (WebKitGTK) laden – für Jobbörsen, die einfache Abrufe sperren
(z. B. Indeed: "403 Forbidden") oder ihre Anzeige erst per JavaScript aufbauen (z. B. EURES).

Ablauf:
  • Die Seite lädt unsichtbar in einer WebView; danach wird das fertige HTML ausgelesen.
  • Zeigt die Seite eine Sicherheitsprüfung (Cloudflare "Security Check", "Just a moment …"),
    öffnet sich ein kleines Fenster mit der Seite: Prüfung einmal bestätigen, Jobpilot liest weiter
    und schließt das Fenster selbst.
  • Cookies bleiben in <Daten>/browser gespeichert, damit die Prüfung nicht jedes Mal kommt.
fetch() darf aus einem Hintergrund-Thread aufgerufen werden; die WebView läuft im GTK-Hauptthread.
"""

from __future__ import annotations

from pathlib import Path
import re
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("WebKit", "6.0")
from gi.repository import GLib, Gtk, WebKit  # noqa: E402

# Seitentitel/Texte von Sicherheitsprüfungen (Cloudflare, Indeed, DataDome …)
CHALLENGE = re.compile(r"security check|just a moment|nur einen moment|attention required|"
                       r"verify you are human|bestätigen sie, dass sie ein mensch|captcha|access denied", re.I)
SETTLE_MS = 2500                     # nach dem Laden warten, bis JavaScript die Anzeige aufgebaut hat
POLL_MS = 1500                       # so oft wird während einer Prüfung nachgesehen
TIMEOUT_S = 180                      # spätestens dann abbrechen (Prüfung nicht bestätigt)
MIN_TEXT = 300                       # weniger sichtbarer Text: Seite baut sich noch auf …
BUILD_WAIT_MS = 20000                # … darauf höchstens so lange warten


class Browser:
    def __init__(self, data_dir: Path, parent: Gtk.Window | None = None):
        self.data_dir, self.parent = data_dir, parent
        self.session = None

    def _session(self):
        if self.session is None:                      # erst bei Bedarf (im Hauptthread) anlegen
            folder = self.data_dir / "browser"
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.session = WebKit.NetworkSession.new(str(folder / "daten"), str(folder / "cache"))
            self.session.get_cookie_manager().set_persistent_storage(
                str(folder / "cookies.sqlite"), WebKit.CookiePersistentStorage.SQLITE)
        return self.session

    def fetch(self, url: str) -> str:
        """HTML der fertig aufgebauten Seite (blockiert den aufrufenden Hintergrund-Thread)."""
        if threading.current_thread() is threading.main_thread():
            raise RuntimeError("Browser.fetch nur aus einem Hintergrund-Thread aufrufen.")
        done, result = threading.Event(), {}
        GLib.idle_add(self._start, url, done, result)
        if not done.wait(TIMEOUT_S + 15):
            raise ValueError("Die Seite hat zu lange gebraucht.")
        if "error" in result:
            raise ValueError(result["error"])
        return result["html"]

    # --- ab hier im GTK-Hauptthread ---------------------------------------------------------
    def _start(self, url, done, result):
        view = WebKit.WebView(network_session=self._session())
        window = Gtk.Window(title="Sicherheitsprüfung der Jobbörse", default_width=900, default_height=760,
                            transient_for=self.parent, modal=False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        hint = Gtk.Label(label="Die Seite möchte prüfen, ob ein Mensch sie öffnet. Bitte die Prüfung "
                               "bestätigen – Jobpilot liest die Anzeige danach selbst weiter.",
                         wrap=True, margin_top=10, margin_bottom=10, margin_start=12, margin_end=12)
        view.set_vexpand(True)
        box.append(hint)
        box.append(view)
        window.set_child(box)                          # erst bei einer Prüfung sichtbar
        state = {"finished": False, "shown": False, "timer": 0, "polling": False, "waited": 0}

        def finish(html=None, error=None):
            if state["finished"]:
                return
            state["finished"] = True
            if state["timer"]:
                GLib.source_remove(state["timer"])
            if error:
                result["error"] = error
            else:
                result["html"] = html
            window.destroy()
            done.set()

        def check():
            def got(source, res):
                try:
                    html = source.evaluate_javascript_finish(res).to_string()
                except GLib.Error as error:
                    finish(error=f"Die Seite ließ sich nicht auslesen ({error.message}).")
                    return
                text_hint = (view.get_title() or "") + " " + html[:3000]
                if CHALLENGE.search(text_hint) and "JobPosting" not in html:
                    if not state["shown"]:                 # Prüfung: Fenster zeigen, weiter warten
                        state["shown"] = True
                        window.present()
                    GLib.timeout_add(POLL_MS, check)
                    return
                visible = re.sub(r"<(script|style)\b.*?</\1>|<[^>]+>", " ", html, flags=re.S | re.I)
                if len(" ".join(visible.split())) < MIN_TEXT and state["waited"] < BUILD_WAIT_MS:
                    state["waited"] += POLL_MS          # JavaScript-Seite noch im Aufbau (z. B. EURES)
                    GLib.timeout_add(POLL_MS, check)
                    return
                finish(html)
            if not state["finished"]:
                view.evaluate_javascript("document.documentElement.outerHTML", -1, None, None, None, got)
            return False

        def changed(_view, event):
            # nur eine Prüfschleife, auch wenn die Seite mehrmals neu lädt (Weiterleitung nach der Prüfung)
            if event == WebKit.LoadEvent.FINISHED and not state["finished"] and not state["polling"]:
                state["polling"] = True
                GLib.timeout_add(SETTLE_MS, check)

        def failed(_view, _event, _uri, error):
            finish(error=f"Die Seite ließ sich nicht laden ({error.message}).")
            return True

        def timeout():
            state["timer"] = 0
            finish(error="Die Sicherheitsprüfung der Seite wurde nicht bestätigt.")
            return False

        view.connect("load-changed", changed)
        view.connect("load-failed", failed)
        window.connect("close-request", lambda *_: (finish(error="Abgebrochen."), False)[1])
        state["timer"] = GLib.timeout_add_seconds(TIMEOUT_S, timeout)
        view.load_uri(url)
        return False

"""WebKit-Ansicht, die ein VRM-Modell als Maskottchen zeigt (Seite: jobpilot/web/, js/stage.js).

Inhalte kommen über das eigene URI-Schema jobpilot:// (web/ und unter /model.vrm das gewählte
Modell) – WebKit braucht so keinen file://-Zugriff. Durchsichtiger Hintergrund; die Ansicht nimmt
keine Klicks an (can_target=False), Mausberührung erkennt der Aufrufer selbst.

    view = VrmView(model_path, height_px, on_message)   # on_message({"type": "box"|"ready"|…})
    view.send({"type": "state", …})
"""

from __future__ import annotations

import json
import mimetypes
from pathlib import Path

import gi

gi.require_version("WebKit", "6.0")
from gi.repository import Gdk, Gio, GLib, WebKit  # noqa: E402

WEB_DIR = Path(__file__).resolve().parent / "web"
SCHEME = "jobpilot"
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("model/gltf-binary", ".vrm")
_models = {}                          # Ansicht -> Modellpfad (das Schema ist für alle Ansichten gleich)
_registered = False


def _serve(request: WebKit.URISchemeRequest):
    path = request.get_path().lstrip("/")
    view = request.get_web_view()
    if path == "model.vrm":
        file = Path(_models.get(view, ""))
    else:
        file = (WEB_DIR / path).resolve()
        if not file.is_relative_to(WEB_DIR):          # nichts außerhalb von web/ ausliefern
            file = None
    if not file or not file.is_file():
        request.finish_error(GLib.Error.new_literal(Gio.io_error_quark(), f"Nicht gefunden: {path}",
                                                    Gio.IOErrorEnum.NOT_FOUND))
        return
    data = file.read_bytes()
    stream = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(data))
    request.finish(stream, len(data), mimetypes.guess_type(file.name)[0] or "application/octet-stream")


def _register():
    global _registered
    if _registered:
        return
    context = WebKit.WebContext.get_default()
    context.register_uri_scheme(SCHEME, _serve)
    security = context.get_security_manager()
    security.register_uri_scheme_as_secure(SCHEME)
    security.register_uri_scheme_as_cors_enabled(SCHEME)
    _registered = True


class VrmView(WebKit.WebView):
    def __init__(self, model_path: str, height_px: int, on_message):
        _register()
        manager = WebKit.UserContentManager()
        super().__init__(user_content_manager=manager, can_target=False, hexpand=True, vexpand=True)
        self.on_message, self.ready, self.pending = on_message, False, []
        self.height_px = height_px
        _models[self] = model_path
        manager.register_script_message_handler("jobpilot", None)
        manager.connect("script-message-received::jobpilot", self._message)
        settings = self.get_settings()
        settings.set_enable_webgl(True)
        settings.set_hardware_acceleration_policy(WebKit.HardwareAccelerationPolicy.ALWAYS)
        settings.set_enable_write_console_messages_to_stdout(True)
        transparent = Gdk.RGBA()
        transparent.parse("rgba(0,0,0,0)")
        self.set_background_color(transparent)
        self.load_uri(f"{SCHEME}://app/index.html")

    def _message(self, _manager, value):
        try:
            message = json.loads(value.to_json(0))
        except (TypeError, ValueError):
            return
        if message.get("type") == "ready":
            self.ready = True
            self._eval({"type": "config", "height": self.height_px})
            for item in self.pending:
                self._eval(item)
            self.pending.clear()
        elif message.get("type") in ("log", "error"):
            print(f"[charakter] {message.get('msg')}", flush=True)
        self.on_message(message)

    def send(self, message: dict):
        if self.ready:
            self._eval(message)
        elif message.get("type") != "state":             # Zustände erst nach dem Laden (veraltet sonst)
            self.pending.append(message)

    def _eval(self, message: dict):
        self.evaluate_javascript(f"window.jobpilot && window.jobpilot.receive({json.dumps(message)});",
                                 -1, None, None, None, None, None)

    def forget(self):
        _models.pop(self, None)

"""
Katphi Translator - anfitrión del motor.

Carga katphi-app://translator/engine.html en una página oculta, con un perfil
propio sin almacenamiento, y le pasa las peticiones (detectar idioma, traducir).
Las webs nunca tocan esta página: el esquema katphi-app rechaza las peticiones
de otros orígenes y la comunicación va siempre por Python. Es el equivalente
al proceso aislado del motor de Firefox.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Callable, Dict, Optional

from PySide6.QtCore import QFile, QIODevice, QObject, QTimer, QUrl, Signal, Slot

logger = logging.getLogger(__name__)

HOST = "translator"
WEB_DIR = Path(__file__).resolve().parent / "web"

# Sin red: solo el propio origen. 'wasm-unsafe-eval' permite compilar el WASM.
CSP = ("default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self'; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'")

CALL_TIMEOUT_MS = 120_000
PAGE_IDLE_MS = 10 * 60 * 1000

Callback = Callable[[bool, object], None]


class _Bridge(QObject):
    ready = Signal()
    result = Signal(str)

    @Slot()
    def onReady(self):
        self.ready.emit()

    @Slot(str)
    def onResult(self, payload):
        self.result.emit(payload)


class EngineHost(QObject):

    def __init__(self, registry, parent=None):
        super().__init__(parent)
        self.registry = registry
        self._profile = None
        self._page = None
        self._channel = None
        self._bridge = None
        self._ready = False
        self._queue = []
        self._callbacks: Dict[int, tuple] = {}
        self._seq = 0
        self._qwebchannel_js: Optional[bytes] = None

        import app_scheme
        self._scheme = app_scheme
        app_scheme.register_app_host(HOST, WEB_DIR, dynamic=self._dynamic, csp=CSP)

        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.setInterval(PAGE_IDLE_MS)
        self._idle.timeout.connect(self._close_page)

        try:
            from PySide6.QtWidgets import QApplication
            QApplication.instance().aboutToQuit.connect(self._destroy_page)
        except Exception:
            pass

        self._timeouts = QTimer(self)
        self._timeouts.setInterval(5000)
        self._timeouts.timeout.connect(self._check_timeouts)

    @staticmethod
    def available() -> bool:
        try:
            import app_scheme
            return app_scheme.is_registered()
        except Exception:
            return False

    # --- archivos servidos al motor ----------------------------------------

    def _dynamic(self, path: str, job):
        rel = path.lstrip("/")
        if rel == "qwebchannel.js":
            if self._qwebchannel_js is None:
                f = QFile(":/qtwebchannel/qwebchannel.js")
                if f.open(QIODevice.OpenModeFlag.ReadOnly):
                    self._qwebchannel_js = bytes(f.readAll())
                    f.close()
                else:
                    self._qwebchannel_js = b""
            return ("text/javascript", self._qwebchannel_js)
        if rel.startswith("files/"):
            p = self.registry.file_path(rel[len("files/"):])
            if p is None or not p.is_file():
                return None
            return ("application/octet-stream", p.read_bytes())
        if rel == "content.js":
            return None  # solo lo inyecta Python; no hace falta servirlo
        return None

    # --- página oculta -----------------------------------------------------

    def _ensure_page(self):
        if self._page is not None:
            return
        from PySide6.QtWebChannel import QWebChannel
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile

        if self._profile is None:
            self._profile = QWebEngineProfile(self)  # sin nombre = sin disco
            self._scheme.install_on_profile(self._profile)
        self._ready = False
        self._page = QWebEnginePage(self._profile, self)
        self._bridge = _Bridge(self._page)
        self._bridge.ready.connect(self._on_ready)
        self._bridge.result.connect(self._on_result)
        self._channel = QWebChannel(self._page)
        self._channel.registerObject("bridge", self._bridge)
        self._page.setWebChannel(self._channel)
        self._page.loadFinished.connect(self._on_load_finished)
        try:
            self._page.renderProcessTerminated.connect(self._on_crash)
        except Exception:
            pass
        self._page.load(QUrl(self._scheme.app_url(HOST, "engine.html")))
        self._timeouts.start()

    def _on_load_finished(self, ok):
        if not ok:
            logger.error("[Translator] No se pudo cargar la página del motor")
            self._fail_all("No se pudo iniciar el motor de traducción")
            self._close_page()

    def _on_crash(self, *args):
        logger.error("[Translator] El proceso del motor se ha cerrado: %s", args)
        self._fail_all("El motor de traducción se ha cerrado inesperadamente")
        self._page = None
        self._ready = False

    def _on_ready(self):
        self._ready = True
        queue, self._queue = self._queue, []
        for msg in queue:
            self._run(msg)

    def _close_page(self):
        if self._callbacks:
            self._idle.start()
            return
        if self._page is not None:
            page, self._page = self._page, None
            self._ready = False
            self._timeouts.stop()
            page.deleteLater()

    def _destroy_page(self):
        """La página debe destruirse antes que su perfil (si no, Qt avisa)."""
        page, self._page = self._page, None
        self._ready = False
        if page is not None:
            try:
                import shiboken6
                shiboken6.delete(page)
            except Exception:
                page.deleteLater()

    def shutdown(self):
        self._fail_all("cerrando")
        self._callbacks.clear()
        self._destroy_page()
        try:
            self._scheme.unregister_app_host(HOST)
        except Exception:
            pass

    # --- llamadas ----------------------------------------------------------

    def call(self, msg: dict, cb: Optional[Callback] = None):
        import time
        self._ensure_page()
        self._seq += 1
        msg = dict(msg, id=self._seq)
        self._callbacks[self._seq] = (cb, time.monotonic())
        self._idle.start()
        if self._ready:
            self._run(msg)
        else:
            self._queue.append(msg)

    def _run(self, msg):
        if self._page is None:
            return
        self._page.runJavaScript("KT.call(%s)" % json.dumps(msg, ensure_ascii=False), 0)

    def _on_result(self, payload: str):
        try:
            data = json.loads(payload)
        except ValueError:
            return
        entry = self._callbacks.pop(data.get("id"), None)
        if entry is None:
            return
        cb = entry[0]
        if cb is not None:
            try:
                cb(bool(data.get("ok")), data.get("result") if data.get("ok") else data.get("error"))
            except Exception:
                logger.exception("[Translator] Error en la respuesta del motor")

    def _fail_all(self, error):
        callbacks, self._callbacks = self._callbacks, {}
        self._queue = []
        for cb, _t in callbacks.values():
            if cb is not None:
                try:
                    cb(False, error)
                except Exception:
                    logger.exception("[Translator] Error notificando un fallo")

    def _check_timeouts(self):
        import time
        now = time.monotonic()
        late = [i for i, (_cb, t) in self._callbacks.items() if (now - t) * 1000 > CALL_TIMEOUT_MS]
        for i in late:
            cb, _t = self._callbacks.pop(i)
            if cb is not None:
                cb(False, "El motor no ha respondido a tiempo")

    # --- operaciones -------------------------------------------------------

    def detect(self, text: str, cb: Callback):
        self.call({"op": "detect", "text": text[:20000], "isHTML": False}, cb)

    def translate(self, spec: dict, items: list, cb: Callback):
        self.call(dict(spec, op="translate", items=items), cb)

    def unload(self, key: str = ""):
        if self._page is not None and self._ready:
            self.call({"op": "unload", "key": key})

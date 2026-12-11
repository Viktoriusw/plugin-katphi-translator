"""
Katphi Translator - traducción de una pestaña.

Python mueve los datos entre la página (script de contenido en el mundo
aislado, con runJavaScript) y el motor (página oculta). Así no hace falta un
QWebChannel en la pestaña (allí ya está el del gestor de contraseñas) y la web
no puede ver ni alterar nada del traductor.
"""
from __future__ import annotations

import json
import logging
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWebEngineCore import QWebEngineScript

from translator_models import normalize_lang

logger = logging.getLogger(__name__)

APP_WORLD = int(QWebEngineScript.ScriptWorldId.ApplicationWorld)
CONTENT_JS = (Path(__file__).resolve().parent / "web" / "content.js").read_text(encoding="utf-8")

BATCH_CHARS = 1800
BATCH_ITEMS = 16
MAX_INFLIGHT = 5   # el motor reparte entre varios workers
POLL_MS = 1200
MIN_SAMPLE = 30

# Estados
IDLE = "idle"                # nada que ofrecer (mismo idioma, página interna...)
OFFER = "offer"              # página en otro idioma: se puede traducir
DOWNLOADING = "downloading"
TRANSLATING = "translating"
TRANSLATED = "translated"
ERROR = "error"


class TranslationCache:
    """Caché en memoria compartida por todas las pestañas (sin disco)."""

    def __init__(self, size=20000):
        self.size = size
        self.data = OrderedDict()

    def get(self, key):
        v = self.data.get(key)
        if v is not None:
            self.data.move_to_end(key)
        return v

    def put(self, key, value):
        self.data[key] = value
        self.data.move_to_end(key)
        while len(self.data) > self.size:
            self.data.popitem(last=False)


class PageTranslator(QObject):
    changed = Signal(object)   # self

    def __init__(self, browser, plugin):
        super().__init__(browser)
        self.browser = browser
        self.plugin = plugin
        self.registry = plugin.registry
        self.engine = plugin.engine
        self.cache = plugin.cache
        self.gen = 0
        self.state = IDLE
        self.declared = ""
        self.detected = ""
        self.src = ""
        self.tgt = ""
        self.error = ""
        self.progress = (0, 0)
        self.stats = {}
        self.host = ""
        self._spec = None
        self._pulling = False
        self._inflight = 0
        self._failures = 0
        self._download_key = ""
        self._translate_after_detect = False
        self._pending_manual = False
        # Traducción "pegajosa" de la pestaña: tras traducir una página, las
        # siguientes del mismo sitio en el mismo idioma se traducen solas
        self._sticky = None   # (host, src, tgt)

        self._poll = QTimer(self)
        self._poll.setInterval(POLL_MS)
        self._poll.timeout.connect(self._pump)

        browser.loadStarted.connect(self._on_load_started)
        browser.loadFinished.connect(self._on_load_finished)
        registry = self.registry
        registry.download_progress.connect(self._on_download_progress)
        registry.download_done.connect(self._on_download_done)

    def disconnect_all(self):
        self.gen += 1
        self._poll.stop()
        for sig, slot in ((self.browser.loadStarted, self._on_load_started),
                          (self.browser.loadFinished, self._on_load_finished),
                          (self.registry.download_progress, self._on_download_progress),
                          (self.registry.download_done, self._on_download_done)):
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass

    # --- utilidades --------------------------------------------------------

    def _page(self):
        try:
            return self.browser.page()
        except RuntimeError:
            return None

    def _js(self, code, cb=None):
        page = self._page()
        if page is None:
            return
        if cb is None:
            page.runJavaScript(code, APP_WORLD)
        else:
            page.runJavaScript(code, APP_WORLD, cb)

    def _call(self, expr, cb):
        """Llama a __katphiTr.<expr> y pasa a cb el resultado ya decodificado.

        Los objetos se devuelven como JSON: según la versión, PySide6 no
        convierte bien los objetos JS a dict/list en runJavaScript.
        """
        code = "JSON.stringify(window.__katphiTr ? window.__katphiTr.%s : null)" % expr

        def done(raw):
            try:
                value = json.loads(raw) if isinstance(raw, str) and raw else None
            except ValueError:
                value = None
            cb(value)
        self._js(code, done)

    def _set(self, state, error=""):
        self.state = state
        self.error = error
        self.changed.emit(self)

    def _url(self):
        try:
            return self.browser.url()
        except RuntimeError:
            return None

    @property
    def page_language(self) -> str:
        return self.detected or self.declared

    def is_active(self) -> bool:
        return self.state in (DOWNLOADING, TRANSLATING, TRANSLATED)

    # --- ciclo de la página --------------------------------------------------

    def _on_load_started(self):
        self.gen += 1
        self._poll.stop()
        self._pulling = False
        self._inflight = 0
        self._spec = None
        self.declared = self.detected = ""
        self.stats = {}
        self._set(IDLE)

    def _on_load_finished(self, ok):
        if ok:
            self.analyze()

    def analyze(self, then_translate=False):
        """Detecta el idioma de la página y decide si ofrecer o traducir."""
        url = self._url()
        if url is None or url.scheme() not in ("http", "https", "file"):
            self._set(IDLE)
            return
        self.host = (url.host() or "").lower()
        settings = self.registry.settings
        self._translate_after_detect = then_translate
        if not then_translate and not settings.get("offer") and not settings.get("always_langs") \
                and not (self._sticky and self._sticky[0] == self.host):
            self._set(IDLE)
            return
        gen = self.gen
        self._js(CONTENT_JS)
        self._call("info()", lambda info: self._on_info(gen, info))

    def _on_info(self, gen, info):
        if gen != self.gen or not isinstance(info, dict):
            return
        if info.get("active"):
            return  # ya se está traduciendo (p. ej. SPA)
        self.declared = normalize_lang(info.get("lang") or info.get("contentLang") or "")
        sample = info.get("sample") or ""
        if len(sample.strip()) < MIN_SAMPLE:
            self.detected = ""
            self._decide()
            return
        self.engine.detect(sample, lambda ok, res: self._on_detected(gen, ok, res))

    def _on_detected(self, gen, ok, res):
        if gen != self.gen:
            return
        self.detected = ""
        if ok and isinstance(res, dict):
            lang = normalize_lang(res.get("language") or "")
            if lang and lang != "un" and (res.get("confident") or not self.declared):
                self.detected = lang
        self._decide()

    def _decide(self):
        lang = self.page_language
        settings = self.registry.settings
        tgt = settings.target_language()
        manual = self._translate_after_detect
        self._translate_after_detect = False
        if not lang or lang == tgt:
            self.src = lang
            why = "unknown-language" if not lang else "same-language"
            self._set(ERROR if manual else IDLE, why if manual else "")
            return
        self.src, self.tgt = lang, tgt
        if not self.registry.has_catalog():
            # Primera vez: se pide el catálogo y el plugin vuelve a llamar aquí
            self._pending_manual = manual
            self.registry.refresh_catalog()
            self._set(IDLE)
            return
        if not self.registry.can_translate(lang, tgt):
            self._set(ERROR if manual else IDLE, "no-model" if manual else "")
            return
        if manual:
            self.translate(lang, tgt)
            return
        if lang in settings.get("never_langs") or self.host in settings.get("never_sites"):
            self._set(IDLE)
            return
        self._set(OFFER)
        auto = lang in settings.get("always_langs")
        if self._sticky and self._sticky == (self.host, lang, tgt):
            auto = True
        if auto:
            self.translate(lang, tgt)

    def catalog_arrived(self):
        """El catálogo acaba de llegar: se repite la decisión pendiente."""
        if self.state == IDLE and self.page_language:
            self._translate_after_detect = getattr(self, "_pending_manual", False)
            self._pending_manual = False
            self._decide()

    def recheck(self):
        """Los ajustes han cambiado: se recalcula la oferta (sin tocar lo traducido)."""
        if not self.is_active() and self.page_language:
            self._translate_after_detect = False
            self._decide()

    def translate_now(self):
        """Traducción pedida por el usuario (menú contextual / botón)."""
        if self.is_active():
            return
        if self.page_language and self.registry.has_catalog():
            self._translate_after_detect = True
            self._decide()
        else:
            self.analyze(then_translate=True)

    # --- traducir ----------------------------------------------------------

    def translate(self, src=None, tgt=None):
        src = src or self.page_language
        tgt = tgt or self.registry.settings.target_language()
        if not src or not tgt or src == tgt:
            return
        if self.is_active():
            self.restore(keep_offer=True)
        self.src, self.tgt = src, tgt
        self.error = ""
        if not self.registry.can_translate(src, tgt):
            self._set(ERROR, "no-model")
            return
        if self.registry.missing(src, tgt):
            self.progress = (0, self.registry.download_size(src, tgt))
            self._download_key = self.registry.download(src, tgt)
            self._set(DOWNLOADING)
            return
        self._start()

    def _on_download_progress(self, key, done, total):
        if key == self._download_key and self.state == DOWNLOADING:
            self.progress = (done, total)
            self.changed.emit(self)

    def _on_download_done(self, key, ok, error):
        if key != self._download_key or self.state != DOWNLOADING:
            return
        self._download_key = ""
        if not ok:
            self._set(ERROR, error or "download")
            return
        self._start()

    def _start(self):
        spec = self.registry.engine_spec(self.src, self.tgt)
        if spec is None:
            self._set(ERROR, "no-model")
            return
        self._spec = spec
        self._failures = 0
        self._sticky = (self.host, self.src, self.tgt)
        self.gen += 1
        gen = self.gen
        self._set(TRANSLATING)
        self._js(CONTENT_JS)
        self._call("start()", lambda st: self._on_started(gen, st))

    def _on_started(self, gen, st):
        if gen != self.gen:
            return
        if not isinstance(st, dict):
            self._set(ERROR, "script")
            return
        self.stats = st
        self._poll.start()
        self._pump()

    def _pump(self):
        if not self._spec or self._pulling or self._inflight >= MAX_INFLIGHT:
            return
        self._pulling = True
        gen = self.gen
        self._call("pull(%d, %d)" % (BATCH_CHARS, BATCH_ITEMS),
                   lambda batch: self._on_batch(gen, batch))

    def _on_batch(self, gen, batch):
        if gen != self.gen:
            return
        self._pulling = False
        if batch is None:
            # El script ha desaparecido (navegación interna que recarga el mundo)
            self._poll.stop()
            self._set(OFFER if self.src else IDLE)
            return
        if not batch:
            if self._inflight == 0 and self.state == TRANSLATING:
                self._set(TRANSLATED)
            return
        if self.state == TRANSLATED:
            self._set(TRANSLATING)
        key = self._spec["key"]
        ready, todo = [], []
        for it in batch:
            hit = self.cache.get((key, bool(it.get("html")), it.get("text", "")))
            if hit is not None:
                ready.append({"id": it["id"], "out": hit})
            else:
                todo.append(it)
        if ready:
            self._apply(gen, ready)
        if todo:
            self._inflight += 1
            items = [{"text": it["text"], "html": bool(it.get("html"))} for it in todo]
            self.engine.translate(self._spec, items,
                                  lambda ok, res: self._on_translated(gen, key, todo, ok, res))
        self._pump()

    def _on_translated(self, gen, key, todo, ok, res):
        if gen != self.gen:
            return
        self._inflight -= 1
        if not ok or not isinstance(res, list) or len(res) != len(todo):
            self._failures += 1
            logger.warning("[Translator] Lote fallido: %s", res)
            self._apply(gen, [{"id": it["id"], "out": None} for it in todo])
            if self._failures >= 3:
                self._poll.stop()
                self._spec = None
                self._set(ERROR, str(res) if not ok else "engine")
                return
        else:
            results = []
            for it, out in zip(todo, res):
                if isinstance(out, str):
                    self.cache.put((key, bool(it.get("html")), it["text"]), out)
                results.append({"id": it["id"], "out": out})
            self._apply(gen, results)
        self._pump()

    def _apply(self, gen, results):
        self._call("apply(%s)" % json.dumps(results, ensure_ascii=False),
                   lambda st: self._on_applied(gen, st))

    def _on_applied(self, gen, st):
        if gen == self.gen and isinstance(st, dict):
            self.stats = st
            self.changed.emit(self)

    def restore(self, keep_offer=False):
        """Muestra el original (sin recargar la página)."""
        self.gen += 1
        self._poll.stop()
        self._spec = None
        self._pulling = False
        self._inflight = 0
        self._download_key = ""
        if not keep_offer:
            self._sticky = None
        self._js("window.__katphiTr ? window.__katphiTr.restore() : null")
        self.stats = {}
        self._set(OFFER if self.src else IDLE)

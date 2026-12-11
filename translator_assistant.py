"""
Katphi Translator desde el asistente y el control por voz.

  <translate>page</translate>          traduce la página al idioma del usuario
  <translate>page en</translate>       traduce la página a otro idioma
  <translate>restore</translate>       vuelve al texto original
  <translate>text en: hola</translate> traduce un texto (en el equipo, sin enviarlo)
  <translate>status</translate>        idioma de la página y estado

También se entiende dicho o escrito tal cual: «traduce la página», «traduce la
página al inglés», «muestra el original», «¿cómo se dice gracias en alemán?».
"""
from __future__ import annotations

import unicodedata

from PySide6.QtCore import QTimer

from translator_i18n import LANGUAGES, lang_name, tr

WAIT_MS = 8000   # tiempo máximo esperando a que la traducción arranque

PROMPT = """Translator plugin (translates on this computer; nothing leaves the browser):
- <translate>page</translate> translates the current page into the user's language; <translate>page en</translate> into another language (ISO code such as en, fr, de).
- <translate>restore</translate> shows the original page again.
- <translate>text de: texto</translate> translates a short text into that language and returns the translation (use it when the user asks for the browser's own private translator).
- <translate>status</translate> tells the page language and whether it is translated."""

# Órdenes sin LLM (texto normalizado: minúsculas y sin acentos)
_PAGE = r"(?:la|esta) (?:pagina|web)"
DIRECT = [
    (rf"traduce(?:me)? {_PAGE}", "page"),
    (rf"traduce(?:me)?(?: {_PAGE})? (?:al|a|en) (\w+)", "page {}"),
    (rf"(?:quita|deshaz|cancela|desactiva) la traduccion|(?:muestra|ensename|pon|vuelve a)(?: la pagina)?"
     rf"(?: en)?(?: el)? (?:texto )?original|pagina original", "restore"),
    (r"(?:como se dice|como se escribe|traduce(?:me)?) (.+?) (?:en|al|a) (\w+)", "text {2}: {1}"),
    (rf"(?:en que idioma esta {_PAGE}|que idioma es este|de que idioma es {_PAGE})", "status"),
]


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFD", (text or "").lower())
    return "".join(c for c in text if unicodedata.category(c) != "Mn").strip(" .,:;!?¿¡\"'")


def language_code(value: str) -> str:
    """«inglés», «ingles», «English», «en» -> «en». "" si no se reconoce."""
    key = _plain(value)
    if not key:
        return ""
    if key in LANGUAGES:
        return key
    for code, names in LANGUAGES.items():
        if key in (_plain(n) for n in names):
            return code
    # «portugués de Brasil» -> se prueba la primera palabra
    first = key.split()[0]
    for code, names in LANGUAGES.items():
        if first in (_plain(n) for n in names):
            return code
    return ""


class TranslatorTools:
    def __init__(self, plugin):
        self.plugin = plugin

    def spec(self) -> dict:
        return {"tag": "translate", "name": "Translator", "prompt": PROMPT, "run": self.run,
                "direct": DIRECT}

    # ── Ejecución ───────────────────────────────────────────────────────────

    def run(self, arg: str, done) -> None:
        verb, _, rest = (arg or "page").strip().partition(" ")
        verb = verb.lower() or "page"
        if verb in ("restore", "original"):
            self._restore(done)
        elif verb == "text":
            self._text(rest, done)
        elif verb == "status":
            self._status(done)
        elif verb == "page":
            self._page(rest, done)
        elif language_code(arg):      # «<translate>fr</translate>»
            self._page(arg, done)
        else:
            done(False, tr("Orden no válida para el traductor: {arg}", arg=arg),
                 "[Browser] Unknown <translate> command. Use page, restore, text or status.")

    def _controller(self, done):
        view = self.plugin.current_view()
        try:
            scheme = view.url().scheme() if view is not None else ""
        except RuntimeError:
            scheme = ""
        if scheme not in ("http", "https", "file"):
            done(False, tr("Abre una página web para traducirla."),
                 "[Browser] The current tab is not a web page.")
            return None
        return self.plugin._controller(view, create=True)

    def _page(self, language: str, done) -> None:
        ctl = self._controller(done)
        if ctl is None:
            return
        tgt = language_code(language) if language.strip() else ""
        if language.strip() and not tgt:
            done(False, tr("No conozco el idioma «{lang}».", lang=language.strip()), "")
            return
        default_tgt = self.plugin.registry.settings.target_language()
        self._watch(ctl, done, tgt or default_tgt)
        if tgt and tgt != default_tgt and ctl.page_language:
            ctl.translate(ctl.page_language, tgt)
        elif tgt and tgt != default_tgt:
            # Idioma de la página aún desconocido: se detecta y luego se traduce
            ctl.analyze(then_translate=False)
            QTimer.singleShot(1500, lambda: ctl.translate(ctl.page_language, tgt)
                              if ctl.page_language else ctl.translate_now())
        else:
            ctl.translate_now()

    def _watch(self, ctl, done, tgt: str) -> None:
        """Espera a que la traducción arranque (o falle) para dar un aviso cierto."""
        from translator_page import DOWNLOADING, ERROR, TRANSLATED, TRANSLATING
        state = {"finished": False}

        def finish(ok, message):
            if state["finished"]:
                return
            state["finished"] = True
            try:
                ctl.changed.disconnect(on_changed)
            except (RuntimeError, TypeError):
                pass
            done(ok, message, "")

        def on_changed(_ctl):
            if ctl.state == ERROR and ctl.error:
                finish(False, self.plugin._error_text(ctl.error))
            elif ctl.state == DOWNLOADING:
                finish(True, tr("Descargando el modelo de idioma; la página se traducirá al {lang} en cuanto termine.",
                                lang=lang_name(ctl.tgt or tgt, True)))
            elif ctl.state in (TRANSLATING, TRANSLATED):
                src = lang_name(ctl.src, True) if ctl.src else "?"
                finish(True, tr("Traduciendo la página del {src} al {lang}.", src=src,
                                lang=lang_name(ctl.tgt or tgt, True)))

        ctl.changed.connect(on_changed)
        QTimer.singleShot(WAIT_MS, lambda: finish(True, tr("Traduciendo la página…")))

    def _restore(self, done) -> None:
        ctl = self._controller(done)
        if ctl is None:
            return
        if not ctl.is_active():
            done(True, tr("La página ya está en su idioma original."), "")
            return
        ctl.restore()
        done(True, tr("Mostrando la página original."), "")

    def _status(self, done) -> None:
        ctl = self._controller(done)
        if ctl is None:
            return
        lang = ctl.page_language
        if not lang:
            done(True, tr("No sé todavía en qué idioma está la página."),
                 "[Browser] The page language is not known yet.")
            return
        if ctl.is_active():
            msg = tr("La página está en {src} y se muestra traducida al {lang}.",
                     src=lang_name(lang, True), lang=lang_name(ctl.tgt, True))
        else:
            msg = tr("La página está en {src}.", src=lang_name(lang, True))
        done(True, msg, "")

    def _text(self, rest: str, done) -> None:
        language, sep, text = rest.partition(":")
        text = text.strip().strip("«»\"'")
        tgt = language_code(language)
        if not sep or not text or not tgt:
            done(False, tr("Dime qué texto quieres traducir y a qué idioma."),
                 "[Browser] Use <translate>text LANG: text</translate>.")
            return
        # Lo dictado suele estar en el idioma del navegador; si se traduce hacia él, se detecta
        ui = self.plugin.registry.settings.target_language()
        src = ui if tgt != ui else ""

        def got(ok, result, src_code):
            if ok:
                done(True, tr("En {lang}: {text}", lang=lang_name(tgt, True), text=result),
                     f"[Translator] «{text}» in {tgt}: {result}")
            else:
                done(False, result, f"[Translator] Translation failed: {result}")

        self.plugin.translate_text(text, src, tgt, got)

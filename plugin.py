#!/usr/bin/env python3
"""
Katphi Translator - traductor de páginas web 100 % local.

Funciona como Firefox Translations:
- Detección de idioma con CLD2 (compilado a JS, en un worker).
- Traducción con Bergamot (Marian NMT en WebAssembly) y los modelos de
  Mozilla, descargados bajo demanda y guardados para usarlos sin conexión.
- Pivota por el inglés cuando no hay modelo directo.
- El script de contenido recorre el DOM (TreeWalker), traduce primero lo
  visible, vigila el contenido nuevo (MutationObserver) y conserva el HTML.

Ningún texto de las páginas sale del equipo.
"""

try:
    from translator_i18n import tr, lang_name
except ImportError:  # carpeta del plugin aún fuera de sys.path
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
    from translator_i18n import tr, lang_name

import logging
import os
import sys

_PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
if _PLUGIN_DIR not in sys.path:
    sys.path.insert(0, _PLUGIN_DIR)

from PySide6.QtCore import QPoint, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout,
                               QLabel, QLineEdit, QMenu, QPlainTextEdit, QVBoxLayout)

from plugins.plugin_base import PluginBase, PluginMetadata

logger = logging.getLogger(__name__)

PLUGIN_ID = "translator"
VERSION = "1.0.1"
ICONS_DIR = os.path.join(_PLUGIN_DIR, "icons")
ACCENT = "#1a73e8"
ERROR_COLOR = "#d93025"

ERRORS = {
    "no-model": "No hay modelo de traducción para este par de idiomas.",
    "same-language": "La página ya está en el idioma de destino.",
    "unknown-language": "No se ha podido detectar el idioma de la página.",
    "script": "No se ha podido acceder al contenido de la página.",
    "engine": "El motor de traducción ha fallado.",
}


def _mb(n):
    return f"{n / 1_000_000:.0f} MB" if n >= 1_000_000 else f"{n / 1000:.0f} KB"


class TranslatorPlugin(PluginBase):

    def __init__(self):
        super().__init__()
        self.browser = None
        self.registry = None
        self.engine = None
        self.cache = None
        self.panel = None
        self.url_action = None
        self._ext = None
        self._controllers = {}

    def get_metadata(self) -> PluginMetadata:
        return PluginMetadata(
            id=PLUGIN_ID,
            name="Katphi Translator",
            version=VERSION,
            author="Katphi Team",
            description=tr("Traduce páginas web en tu equipo, sin enviar el texto a ningún "
                           "servidor (motor Bergamot de Firefox Translations)"),
            permissions=["network", "ui_modification"],
            tags=["translator", "traductor", "translate", "privacy", "offline"],
        )

    # ------------------------------------------------------------------

    def initialize(self, browser_instance) -> bool:
        from translator_engine import EngineHost
        if not EngineHost.available():
            logger.warning("Katphi Translator necesita el esquema katphi-app (Katphi 3.6+)")
            return False

        from translator_models import ModelRegistry
        from translator_page import TranslationCache
        from translator_panel import TranslatorPanel

        self.browser = browser_instance
        self.registry = ModelRegistry()
        self.engine = EngineHost(self.registry)
        self.cache = TranslationCache()
        self.registry.catalog_ready.connect(self._on_catalog_ready)
        self.registry.download_done.connect(self._on_download_done)

        tm = getattr(browser_instance, "tab_manager", None)
        self._ext = getattr(tm, "extensions", None)
        if self._ext is not None:
            self._ext.register("tab_setup_hook", self._on_tab_setup)
            self._ext.register("page_menu_provider", self._on_page_menu)
        tabs = getattr(tm, "tabs", None)
        if tabs is not None:
            tabs.currentChanged.connect(self._refresh_icon)

        self._attach_url_bar()
        self.panel = TranslatorPanel(self)

        for view in self._views():
            self._attach(view)
            QTimer.singleShot(1500, lambda v=view: self._analyze_existing(v))

        # Catálogo de modelos (si está viejo) unos segundos después del arranque
        QTimer.singleShot(8000, self.registry.refresh_catalog)
        return True

    def shutdown(self) -> bool:
        if self._ext is not None:
            self._ext.unregister("tab_setup_hook", self._on_tab_setup)
            self._ext.unregister("page_menu_provider", self._on_page_menu)
        for ctl in list(self._controllers.values()):
            try:
                ctl.restore()
                ctl.disconnect_all()
            except RuntimeError:
                pass
        self._controllers.clear()
        if self.url_action is not None:
            try:
                self.url_action.setVisible(False)
                bar = getattr(self.browser, "url_bar", None)
                if bar is not None:
                    bar.removeAction(self.url_action)
            except RuntimeError:
                pass
        if self.engine is not None:
            self.engine.shutdown()
        return True

    # ------------------------------------------------------------------
    # Panel
    # ------------------------------------------------------------------

    def get_panel(self):
        return self.panel

    def get_settings_widget(self):
        return self.panel

    def get_assistant_tools(self):
        """Traducir por voz o desde el chat del asistente (ver translator_assistant.py)."""
        if self.engine is None:
            return []
        from translator_assistant import TranslatorTools
        if getattr(self, "_assistant_tools", None) is None:
            self._assistant_tools = TranslatorTools(self)
        spec = self._assistant_tools.spec()
        spec["direct_llm"] = False   # el aviso ya dice el resultado
        return [spec]

    def show_panel(self):
        main = self.browser
        if self.panel is None or not hasattr(main, "show_advanced_panel"):
            return
        self.panel.refresh()
        main.show_advanced_panel(self.panel)

    def on_settings_changed(self):
        """Idioma de destino u otros ajustes cambiados desde el panel."""
        for ctl in list(self._controllers.values()):
            ctl.recheck()
        self._refresh_icon()

    # ------------------------------------------------------------------
    # Pestañas
    # ------------------------------------------------------------------

    def _views(self):
        tm = getattr(self.browser, "tab_manager", None)
        tabs = getattr(tm, "tabs", None)
        if tabs is None:
            return []
        out = []
        for i in range(tabs.count()):
            w = tabs.widget(i)
            if w is not None and hasattr(w, "page") and hasattr(w, "loadFinished"):
                out.append(w)
        return out

    def current_view(self):
        tm = getattr(self.browser, "tab_manager", None)
        try:
            w = tm.tabs.currentWidget()
        except Exception:
            return None
        return w if w is not None and hasattr(w, "page") else None

    def _controller(self, browser, create=False):
        if browser is None:
            return None
        ctl = self._controllers.get(id(browser))
        if ctl is None and create:
            ctl = self._attach(browser)
        return ctl

    def _attach(self, browser):
        key = id(browser)
        if key in self._controllers:
            return self._controllers[key]
        if not hasattr(browser, "loadFinished"):
            return None
        from translator_page import PageTranslator
        ctl = PageTranslator(browser, self)
        ctl.changed.connect(self._on_controller_changed)
        self._controllers[key] = ctl
        browser.destroyed.connect(lambda *_a, k=key: self._controllers.pop(k, None))
        return ctl

    def _on_tab_setup(self, browser, profile):
        self._attach(browser)

    def _analyze_existing(self, view):
        # Si la pestaña aún está cargando, loadFinished la analizará igualmente
        ctl = self._controller(view)
        if ctl is not None:
            try:
                ctl.analyze()
            except RuntimeError:
                pass

    def _on_catalog_ready(self, ok):
        if ok:
            self.registry.prune_unused()
            for ctl in list(self._controllers.values()):
                ctl.catalog_arrived()
        self._refresh_icon()

    def _on_download_done(self, key, ok, error):
        if not ok:
            self._status(tr("No se pudo descargar el modelo de idioma: {e}", e=error), 8000)
        else:
            self._status(tr("Modelo de idioma descargado: {pair}", pair=self._pair_label(key)), 4000)
        if self.panel is not None:
            self.panel.refresh()

    def _on_controller_changed(self, ctl):
        if ctl.browser is self.current_view():
            self._refresh_icon()
            from translator_page import DOWNLOADING, ERROR
            if ctl.state == DOWNLOADING:
                done, total = ctl.progress
                self._status(tr("Descargando el modelo {pair}: {done} de {total}",
                                pair=f"{lang_name(ctl.src)} → {lang_name(ctl.tgt)}",
                                done=_mb(done), total=_mb(total)), 3000)
            elif ctl.state == ERROR and ctl.error:
                self._status(self._error_text(ctl.error), 8000)

    # ------------------------------------------------------------------
    # Icono en la barra de direcciones
    # ------------------------------------------------------------------

    def _attach_url_bar(self):
        bar = getattr(self.browser, "url_bar", None)
        if bar is None or not isinstance(bar, QLineEdit):
            return
        self.url_action = bar.addAction(self._icon(None), QLineEdit.TrailingPosition)
        self.url_action.setVisible(False)
        self.url_action.triggered.connect(self._show_url_menu)

    def _icon(self, color):
        try:
            from ui.core.strip_icons import build_nav_icon
            icon = build_nav_icon("translate", color, QSize(16, 16), icons_dir=ICONS_DIR)
            if not icon.isNull():
                return icon
        except Exception:
            pass
        return QIcon(os.path.join(ICONS_DIR, "translate.svg"))

    def _refresh_icon(self, *_a):
        if self.url_action is None:
            return
        from translator_page import DOWNLOADING, ERROR, IDLE, OFFER, TRANSLATED, TRANSLATING
        ctl = self._controller(self.current_view())
        try:
            if ctl is None or ctl.state == IDLE and not ctl.error:
                self.url_action.setVisible(False)
                return
            if ctl.state == OFFER:
                self.url_action.setIcon(self._icon(None))
                tip = tr("Traducir esta página ({src} → {tgt})",
                         src=lang_name(ctl.src, True), tgt=lang_name(ctl.tgt, True))
            elif ctl.state == DOWNLOADING:
                self.url_action.setIcon(self._icon(ACCENT))
                done, total = ctl.progress
                tip = tr("Descargando el modelo de idioma ({done} de {total})",
                         done=_mb(done), total=_mb(total))
            elif ctl.state == TRANSLATING:
                self.url_action.setIcon(self._icon(ACCENT))
                st = ctl.stats or {}
                tip = tr("Traduciendo… {done} de {total}", done=st.get("done", 0), total=st.get("total", 0))
            elif ctl.state == TRANSLATED:
                self.url_action.setIcon(self._icon(ACCENT))
                tip = tr("Traducida del {src} al {tgt}", src=lang_name(ctl.src, True), tgt=lang_name(ctl.tgt, True))
            elif ctl.state == ERROR:
                self.url_action.setIcon(self._icon(ERROR_COLOR))
                tip = self._error_text(ctl.error)
            else:
                self.url_action.setVisible(False)
                return
            self.url_action.setToolTip(tip)
            self.url_action.setVisible(True)
        except RuntimeError:
            pass

    def _show_url_menu(self):
        view = self.current_view()
        ctl = self._controller(view, create=True)
        if ctl is None:
            return
        menu = QMenu(self.browser)
        self._fill_menu(menu, ctl, view)
        bar = getattr(self.browser, "url_bar", None)
        pos = bar.mapToGlobal(QPoint(bar.width() - 24, bar.height())) if bar else None
        menu.exec(pos) if pos is not None else menu.exec()

    def _fill_menu(self, menu, ctl, view):
        from translator_page import DOWNLOADING, ERROR
        st = self.registry.settings
        src, tgt = ctl.src or ctl.page_language, st.target_language()
        if src:
            head = menu.addAction(tr("Esta página está en {lang}", lang=lang_name(src, True)))
            head.setEnabled(False)
        if ctl.state == ERROR and ctl.error:
            err = menu.addAction(self._error_text(ctl.error))
            err.setEnabled(False)
        menu.addSeparator()

        if ctl.is_active():
            label = tr("Cancelar") if ctl.state == DOWNLOADING else tr("Mostrar original")
            menu.addAction(label, ctl.restore)
        elif src and src != tgt and self.registry.can_translate(src, tgt):
            size = self.registry.download_size(src, tgt)
            label = tr("Traducir al {lang}", lang=lang_name(tgt, True))
            if size:
                label += "  " + tr("(descarga de {size})", size=_mb(size))
            menu.addAction(label, lambda: ctl.translate(src, tgt))
        else:
            menu.addAction(tr("Traducir página"), ctl.translate_now)

        if self.registry.has_catalog():
            sub_src = menu.addMenu(tr("Traducir desde otro idioma"))
            for code in sorted(self.registry.source_languages(), key=lang_name):
                if code != tgt and self.registry.can_translate(code, tgt):
                    sub_src.addAction(lang_name(code), lambda c=code: ctl.translate(c, tgt))
            sub_tgt = menu.addMenu(tr("Traducir a otro idioma"))
            for code in sorted(self.registry.target_languages(), key=lang_name):
                if src and code != src and self.registry.can_translate(src, code):
                    sub_tgt.addAction(lang_name(code), lambda c=code: ctl.translate(src, c))
            sub_tgt.setEnabled(bool(src))

        menu.addSeparator()
        if src and src != tgt:
            a = menu.addAction(tr("Traducir siempre del {lang}", lang=lang_name(src, True)))
            a.setCheckable(True)
            a.setChecked(src in st.get("always_langs"))
            a.toggled.connect(lambda on: self._set_always(src, on, ctl))
            n = menu.addAction(tr("No traducir nunca del {lang}", lang=lang_name(src, True)))
            n.setCheckable(True)
            n.setChecked(src in st.get("never_langs"))
            n.toggled.connect(lambda on: self._set_never(src, on, ctl))
        host = ctl.host
        if host:
            s = menu.addAction(tr("No traducir nunca {host}", host=host))
            s.setCheckable(True)
            s.setChecked(host in st.get("never_sites"))
            s.toggled.connect(lambda on: self._set_never_site(host, on, ctl))
        menu.addSeparator()
        menu.addAction(tr("Ajustes del traductor…"), self.show_panel)

    def _set_always(self, lang, on, ctl):
        st = self.registry.settings
        st.toggle_in("always_langs", lang, on)
        if on:
            st.toggle_in("never_langs", lang, False)
            if not ctl.is_active():
                ctl.translate(lang, st.target_language())

    def _set_never(self, lang, on, ctl):
        st = self.registry.settings
        st.toggle_in("never_langs", lang, on)
        if on:
            st.toggle_in("always_langs", lang, False)
            if ctl.is_active():
                ctl.restore()
        self._refresh_icon()

    def _set_never_site(self, host, on, ctl):
        self.registry.settings.toggle_in("never_sites", host, on)
        if on and ctl.is_active():
            ctl.restore()

    def _error_text(self, code):
        if code in ERRORS:
            return tr(ERRORS[code])
        if code == "download" or (code and "SHA" in code) or (code and "HTTP" in code.upper()):
            return tr("No se pudo descargar el modelo de idioma: {e}", e=code)
        return tr("Error del traductor: {e}", e=code)

    def _pair_label(self, key):
        a, _, b = (key or "").partition(">")
        return f"{lang_name(a)} → {lang_name(b)}"

    def _status(self, text, ms=4000):
        try:
            sb = self.browser.statusBar()
            sb.showMessage(text, ms)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Menú contextual de la página
    # ------------------------------------------------------------------

    def _on_page_menu(self, menu, browser, link_url):
        try:
            url = browser.url()
        except RuntimeError:
            return
        if url.scheme() not in ("http", "https", "file"):
            return
        ctl = self._controller(browser, create=True)
        if ctl is None:
            return
        tgt = self.registry.settings.target_language()
        selected = ""
        try:
            selected = browser.page().selectedText().strip()
        except Exception:
            pass
        menu.addSeparator()
        if selected:
            act = QAction(tr("Traducir la selección al {lang}", lang=lang_name(tgt, True)), menu)
            act.triggered.connect(lambda: self.translate_selection(selected))
            menu.addAction(act)
        if ctl.is_active():
            act = QAction(tr("Mostrar la página original"), menu)
            act.triggered.connect(ctl.restore)
        else:
            act = QAction(tr("Traducir la página al {lang}", lang=lang_name(tgt, True)), menu)
            act.triggered.connect(ctl.translate_now)
        menu.addAction(act)

    # ------------------------------------------------------------------
    # Traducir un texto suelto (selección)
    # ------------------------------------------------------------------

    def translate_selection(self, text):
        dlg = SelectionDialog(self, text, self.browser)
        dlg.show()

    def translate_text(self, text, src, tgt, cb):
        """Traduce `text` (src puede ser "" = detectar). cb(ok, resultado|error, src)."""
        from translator_models import normalize_lang

        def with_src(src_code):
            if not src_code:
                cb(False, tr(ERRORS["unknown-language"]), "")
                return
            if src_code == tgt:
                cb(True, text, src_code)
                return
            if not self.registry.has_catalog():
                self.registry.refresh_catalog()
                cb(False, tr("Preparando la lista de modelos; vuelve a intentarlo en unos segundos."), src_code)
                return
            if not self.registry.can_translate(src_code, tgt):
                cb(False, tr(ERRORS["no-model"]), src_code)
                return
            if self.registry.missing(src_code, tgt):
                key = self.registry.download(src_code, tgt)

                def done(k, ok, err):
                    if k != key:
                        return
                    try:
                        self.registry.download_done.disconnect(done)
                    except (RuntimeError, TypeError):
                        pass
                    if ok:
                        run(src_code)
                    else:
                        cb(False, tr("No se pudo descargar el modelo de idioma: {e}", e=err), src_code)
                self.registry.download_done.connect(done)
                return
            run(src_code)

        def run(src_code):
            spec = self.registry.engine_spec(src_code, tgt)
            paras = text.split("\n")
            items = [{"text": p, "html": False} for p in paras]

            def got(ok, res):
                if ok and isinstance(res, list):
                    cb(True, "\n".join(r if isinstance(r, str) else p for r, p in zip(res, paras)), src_code)
                else:
                    cb(False, tr("Error del traductor: {e}", e=res), src_code)
            self.engine.translate(spec, items, got)

        if src:
            with_src(src)
        else:
            self.engine.detect(text, lambda ok, res: with_src(
                normalize_lang(res.get("language", "")) if ok and isinstance(res, dict)
                and res.get("language") not in (None, "un") else ""))


class SelectionDialog(QDialog):
    """Ventana pequeña con el texto seleccionado y su traducción."""

    def __init__(self, plugin, text, parent=None):
        super().__init__(parent)
        self.plugin = plugin
        self.text = text[:20000]
        self.src = ""
        self.setWindowTitle(tr("Traducción"))
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.resize(520, 380)
        lay = QVBoxLayout(self)

        row = QHBoxLayout()
        self.src_label = QLabel(tr("Detectando el idioma…"))
        row.addWidget(self.src_label, 1)
        row.addWidget(QLabel(tr("Traducir a:")))
        self.combo = QComboBox()
        reg = plugin.registry
        target = reg.settings.target_language()
        langs = reg.target_languages() if reg.has_catalog() else [target]
        for code in sorted(set(langs) | {target}, key=lang_name):
            self.combo.addItem(lang_name(code), code)
        self.combo.setCurrentIndex(max(0, self.combo.findData(target)))
        self.combo.currentIndexChanged.connect(self._run)
        row.addWidget(self.combo)
        lay.addLayout(row)

        self.original = QPlainTextEdit(self.text)
        self.original.setReadOnly(True)
        self.original.setMaximumHeight(110)
        lay.addWidget(self.original)
        self.result = QPlainTextEdit()
        self.result.setReadOnly(True)
        self.result.setPlaceholderText(tr("Traduciendo…"))
        lay.addWidget(self.result, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.copy_btn = buttons.addButton(tr("Copiar"), QDialogButtonBox.ActionRole)
        self.copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(self.result.toPlainText()))
        buttons.rejected.connect(self.close)
        lay.addWidget(buttons)
        self._run()

    def _run(self, *_a):
        self.result.clear()
        self.result.setPlaceholderText(tr("Traduciendo…"))
        tgt = self.combo.currentData()
        self.plugin.translate_text(self.text, self.src, tgt, self._done)

    def _done(self, ok, res, src):
        try:
            if src:
                self.src = src
                self.src_label.setText(tr("Idioma original: {lang}", lang=lang_name(src)))
            if ok:
                self.result.setPlainText(res)
            else:
                self.result.setPlaceholderText(str(res))
        except RuntimeError:
            pass  # ventana ya cerrada


# ============================================================================
# Interfaz del módulo para UnifiedPluginManager
# ============================================================================

_plugin_instance = None


def initialize_plugin():
    global _plugin_instance
    if _plugin_instance is None:
        _plugin_instance = TranslatorPlugin()
    return True


def get_plugin_instance():
    return _plugin_instance


def shutdown_plugin():
    global _plugin_instance
    if _plugin_instance is not None:
        _plugin_instance.shutdown()
        _plugin_instance = None
    return True


shutdown = shutdown_plugin

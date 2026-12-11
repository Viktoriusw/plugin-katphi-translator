"""Panel lateral de Katphi Translator (ajustes y modelos descargados)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGroupBox, QHBoxLayout, QLabel,
                               QListWidget, QListWidgetItem, QMessageBox, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

from base_panel import BasePanel
from translator_i18n import lang_name, tr


def _mb(n: int) -> str:
    return f"{n / 1_000_000:.1f} MB"


class TranslatorPanel(BasePanel):

    def __init__(self, plugin, parent=None):
        self._plugin = plugin
        super().__init__(parent)
        reg = plugin.registry
        reg.catalog_ready.connect(lambda _ok: self.refresh())
        reg.download_done.connect(lambda *_a: self.refresh())
        reg.download_progress.connect(self._on_progress)

    def setup_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        title = QLabel(tr("TRADUCTOR"))
        title.setStyleSheet("QWidget { font-size: 11px; font-weight: 600; letter-spacing: 0.8px; "
                            "background: transparent; }")
        layout.addWidget(title)

        note = QLabel(tr("Las páginas se traducen en tu equipo con los modelos de Firefox "
                         "Translations (Bergamot). El texto nunca sale del navegador: solo se "
                         "descargan los modelos de idioma, una vez, desde los servidores de Mozilla."))
        note.setWordWrap(True)
        layout.addWidget(note)

        # Idioma de destino
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Traducir a:")))
        self.target_combo = QComboBox()
        self.target_combo.currentIndexChanged.connect(self._on_target_changed)
        row.addWidget(self.target_combo, 1)
        layout.addLayout(row)

        self.offer_check = QCheckBox(tr("Ofrecer la traducción cuando una página esté en otro idioma"))
        self.offer_check.toggled.connect(lambda on: self._settings().set("offer", bool(on)))
        layout.addWidget(self.offer_check)

        # Listas de preferencias
        self.always_list = self._list_box(layout, tr("Traducir siempre"), "always_langs", True)
        self.never_list = self._list_box(layout, tr("No traducir nunca"), "never_langs", True)
        self.sites_list = self._list_box(layout, tr("Sitios sin traducción"), "never_sites", False)

        # Modelos
        box = QGroupBox(tr("Idiomas descargados"))
        bl = QVBoxLayout(box)
        self.models_list = QListWidget()
        self.models_list.setMinimumHeight(110)
        bl.addWidget(self.models_list)
        brow = QHBoxLayout()
        self.del_btn = QPushButton(tr("Eliminar"))
        self.del_btn.clicked.connect(self._delete_selected)
        brow.addWidget(self.del_btn)
        self.del_all_btn = QPushButton(tr("Eliminar todos"))
        self.del_all_btn.clicked.connect(self._delete_all)
        brow.addWidget(self.del_all_btn)
        brow.addStretch(1)
        bl.addLayout(brow)

        drow = QHBoxLayout()
        self.dl_combo = QComboBox()
        drow.addWidget(self.dl_combo, 1)
        self.dl_btn = QPushButton(tr("Descargar"))
        self.dl_btn.clicked.connect(self._download_selected)
        drow.addWidget(self.dl_btn)
        bl.addLayout(drow)
        self.usage_label = QLabel()
        self.usage_label.setWordWrap(True)
        bl.addWidget(self.usage_label)
        layout.addWidget(box)

        self.pre_check = QCheckBox(tr("Usar también modelos en pruebas de Mozilla (más idiomas, menos calidad)"))
        self.pre_check.toggled.connect(self._on_prerelease)
        layout.addWidget(self.pre_check)

        credits = QLabel(tr("Motor Bergamot y modelos de Mozilla (MPL-2.0); detección de idioma "
                            "con CLD2 (Apache-2.0)."))
        credits.setWordWrap(True)
        credits.setStyleSheet("QLabel { font-size: 11px; opacity: 0.7; }")
        layout.addWidget(credits)
        layout.addStretch(1)

    # --- utilidades ---------------------------------------------------------

    def _settings(self):
        return self._plugin.registry.settings

    def _list_box(self, layout, title, key, is_lang):
        box = QGroupBox(title)
        bl = QVBoxLayout(box)
        lw = QListWidget()
        lw.setMaximumHeight(90)
        bl.addWidget(lw)
        btn = QPushButton(tr("Quitar"))
        btn.clicked.connect(lambda: self._remove_from(lw, key))
        bl.addWidget(btn, 0, Qt.AlignLeft)
        lw.setProperty("is_lang", is_lang)
        layout.addWidget(box)
        return lw

    def _fill_list(self, lw, key):
        lw.clear()
        for v in self._settings().get(key):
            it = QListWidgetItem(lang_name(v) if lw.property("is_lang") else v)
            it.setData(Qt.UserRole, v)
            lw.addItem(it)

    def _remove_from(self, lw, key):
        it = lw.currentItem()
        if it is None:
            return
        self._settings().toggle_in(key, it.data(Qt.UserRole), False)
        self.refresh()

    # --- refresco -----------------------------------------------------------

    def refresh(self):
        reg = self._plugin.registry
        st = self._settings()
        target = st.target_language()

        self.target_combo.blockSignals(True)
        self.target_combo.clear()
        langs = reg.target_languages() if reg.has_catalog() else [target]
        if target not in langs:
            langs.append(target)
        for code in sorted(langs, key=lang_name):
            self.target_combo.addItem(lang_name(code), code)
        self.target_combo.setCurrentIndex(max(0, self.target_combo.findData(target)))
        self.target_combo.blockSignals(False)

        self.offer_check.blockSignals(True)
        self.offer_check.setChecked(bool(st.get("offer")))
        self.offer_check.blockSignals(False)
        self.pre_check.blockSignals(True)
        self.pre_check.setChecked(bool(st.get("allow_prerelease")))
        self.pre_check.blockSignals(False)

        self._fill_list(self.always_list, "always_langs")
        self._fill_list(self.never_list, "never_langs")
        self._fill_list(self.sites_list, "never_sites")

        self.models_list.clear()
        for a, b in reg.installed_pairs():
            it = QListWidgetItem(f"{lang_name(a)} → {lang_name(b)}   ({_mb(reg.pair_size(a, b))})")
            it.setData(Qt.UserRole, (a, b))
            self.models_list.addItem(it)

        self.dl_combo.clear()
        if reg.has_catalog():
            for code in sorted(reg.source_languages(), key=lang_name):
                if code == target:
                    continue
                if reg.can_translate(code, target):
                    size = reg.download_size(code, target)
                    label = tr("{src} → {tgt}", src=lang_name(code), tgt=lang_name(target))
                    label += f"  ({_mb(size)})" if size else "  ✓"
                    self.dl_combo.addItem(label, code)
        else:
            reg.refresh_catalog()
        self.usage_label.setText(tr("Espacio usado: {size}", size=_mb(reg.disk_usage())))

    def _on_progress(self, key, done, total):
        if total:
            self.usage_label.setText(tr("Descargando {key}: {done} de {total}",
                                        key=key.replace(">", " → "), done=_mb(done), total=_mb(total)))

    # --- acciones -----------------------------------------------------------

    def _on_target_changed(self, _i):
        code = self.target_combo.currentData()
        if code:
            self._settings().set("target", code)
            self._plugin.on_settings_changed()
            self.refresh()

    def _on_prerelease(self, on):
        self._settings().set("allow_prerelease", bool(on))
        self._plugin.on_settings_changed()
        self.refresh()

    def _download_selected(self):
        code = self.dl_combo.currentData()
        if code:
            self._plugin.registry.download(code, self._settings().target_language())

    def _delete_selected(self):
        it = self.models_list.currentItem()
        if it is None:
            return
        a, b = it.data(Qt.UserRole)
        self._plugin.engine.unload()
        self._plugin.registry.delete_pair(a, b)
        self.refresh()

    def _delete_all(self):
        if QMessageBox.question(self, tr("Traductor"),
                                tr("¿Eliminar todos los idiomas descargados? Se volverán a "
                                   "descargar cuando hagan falta.")) != QMessageBox.Yes:
            return
        self._plugin.engine.unload()
        self._plugin.registry.delete_all()
        self.refresh()


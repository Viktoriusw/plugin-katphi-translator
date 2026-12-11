"""
Katphi Translator - modelos, descargas y ajustes.

Los modelos son los mismos que usa Firefox Translations: se listan en Remote
Settings de Mozilla y se descargan bajo demanda desde su CDN. Se guardan tal
cual llegan (comprimidos con zstd) y se comprueba su SHA-256 antes de usarlos;
la descompresión la hace el worker del motor. Lo único que sale del equipo son
estas descargas: el texto de las páginas nunca.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import QObject, Signal

logger = logging.getLogger(__name__)

RS_BASE = "https://firefox.settings.services.mozilla.com/v1/buckets/main/collections"
MODELS_COLLECTION = "translations-models-v2"
WASM_COLLECTION = "translations-wasm-v2"
ATTACHMENTS_BASE = "https://firefox-settings-attachments.cdn.mozilla.net/"

# Mismas versiones que Firefox (TranslationsParent.sys.mjs)
BERGAMOT_MAJOR_VERSION = 4
MODEL_MAJOR_VERSION = 3

CATALOG_MAX_AGE = 3 * 24 * 3600
DOWNLOAD_TIMEOUT = (15, 120)
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")

PIVOT = "en"


def data_dir() -> Path:
    try:
        from plugin_paths import _user_data_dir
        base = Path(_user_data_dir())
    except Exception:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "Katphi"
    d = base / "translator"
    try:
        (d / "files").mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return d


def _version_tuple(v: str):
    """'3.1' -> (3, 1, 1, 0); '3.0a1' -> (3, 0, 0, 1): las alfa van antes."""
    m = re.match(r"^(\d+)\.(\d+)(?:([ab])(\d*))?$", v or "")
    if not m:
        return None
    major, minor, pre, pre_n = m.groups()
    return (int(major), int(minor), 0 if pre else 1, int(pre_n or 0))


def is_prerelease(v: str) -> bool:
    return bool(re.search(r"[ab]", v or ""))


def normalize_lang(code: str) -> str:
    """Etiqueta de idioma de una página o de CLD2 -> código de los modelos."""
    if not code:
        return ""
    code = code.strip().replace("_", "-")
    low = code.lower()
    if low in ("zh-hant", "zh-tw", "zh-hk", "zh-mo"):
        return "zh-Hant"
    if low.startswith("zh"):
        return "zh-Hans"
    base = low.split("-")[0]
    return {"iw": "he", "no": "nb", "fil": "tl", "in": "id", "jw": "jv"}.get(base, base)


# ---------------------------------------------------------------------------
# Ajustes
# ---------------------------------------------------------------------------

class Settings:
    DEFAULTS = {
        "target": "",               # vacío = idioma del navegador
        "offer": True,              # mostrar el icono cuando la página está en otro idioma
        "always_langs": [],         # traducir siempre estas lenguas de origen
        "never_langs": [],          # no ofrecer nunca estas
        "never_sites": [],          # hosts sin traducción
        "allow_prerelease": False,  # modelos en pruebas (alfa) de Mozilla
    }

    def __init__(self, path: Path):
        self.path = path
        self.data = dict(self.DEFAULTS)
        try:
            with open(path, encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                for k, v in loaded.items():
                    if k in self.DEFAULTS and type(v) is type(self.DEFAULTS[k]):
                        self.data[k] = v
        except (OSError, ValueError):
            pass

    def get(self, key):
        return self.data.get(key, self.DEFAULTS.get(key))

    def set(self, key, value):
        self.data[key] = value
        self.save()

    def toggle_in(self, key, value, present: bool):
        items = [x for x in self.get(key) if x != value]
        if present:
            items.append(value)
        self.set(key, sorted(items))

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except OSError as e:
            logger.error("[Translator] No se pudieron guardar los ajustes: %s", e)

    def target_language(self) -> str:
        t = self.get("target")
        if t:
            return t
        try:
            from i18n import get_language
            return normalize_lang(get_language()) or "es"
        except Exception:
            return "es"


# ---------------------------------------------------------------------------
# Catálogo y descargas
# ---------------------------------------------------------------------------

class ModelRegistry(QObject):
    """Catálogo de Remote Settings + archivos descargados."""

    catalog_ready = Signal(bool)          # ok
    download_progress = Signal(str, int, int)  # clave del par, bytes, total
    download_done = Signal(str, bool, str)     # clave del par, ok, error

    def __init__(self, parent=None):
        super().__init__(parent)
        self.dir = data_dir()
        self.files_dir = self.dir / "files"
        self.settings = Settings(self.dir / "settings.json")
        self._models: List[dict] = []
        self._wasm: List[dict] = []
        self._catalog_time = 0.0
        self._lock = threading.Lock()
        self._fetching = False
        self._downloads: Dict[str, threading.Thread] = {}
        self._load_cached_catalog()

    # --- catálogo -----------------------------------------------------------

    def _catalog_path(self) -> Path:
        return self.dir / "catalog.json"

    def _load_cached_catalog(self):
        try:
            with open(self._catalog_path(), encoding="utf-8") as f:
                data = json.load(f)
            self._models = data.get("models", [])
            self._wasm = data.get("wasm", [])
            self._catalog_time = float(data.get("time", 0))
        except (OSError, ValueError, TypeError):
            pass

    def has_catalog(self) -> bool:
        return bool(self._models and self._wasm)

    def refresh_catalog(self, force: bool = False):
        """Descarga el catálogo en segundo plano si está viejo (o no existe)."""
        if self._fetching:
            return
        if not force and self.has_catalog() and time.time() - self._catalog_time < CATALOG_MAX_AGE:
            self.catalog_ready.emit(True)
            return
        self._fetching = True
        threading.Thread(target=self._fetch_catalog, daemon=True).start()

    def _get(self, url, **kw):
        import requests
        try:
            from net_proxy import requests_proxies
            proxies = requests_proxies(url)
        except Exception:
            proxies = None
        return requests.get(url, timeout=DOWNLOAD_TIMEOUT, proxies=proxies,
                            headers={"User-Agent": "KatphiBrowser-Translator"}, **kw)

    def _fetch_catalog(self):
        ok = False
        try:
            models = self._get(f"{RS_BASE}/{MODELS_COLLECTION}/records").json()["data"]
            wasm = self._get(f"{RS_BASE}/{WASM_COLLECTION}/records").json()["data"]
            if not isinstance(models, list) or not isinstance(wasm, list) or not models:
                raise ValueError("catálogo vacío")
            with self._lock:
                self._models, self._wasm, self._catalog_time = models, wasm, time.time()
            tmp = self._catalog_path().with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"time": self._catalog_time, "models": models, "wasm": wasm}, f)
            os.replace(tmp, self._catalog_path())
            ok = True
        except Exception as e:
            logger.warning("[Translator] No se pudo descargar el catálogo de modelos: %s", e)
            ok = self.has_catalog()
        finally:
            self._fetching = False
        self.catalog_ready.emit(ok)

    # --- elección de archivos (como Firefox) -------------------------------

    def _usable(self, rec, major) -> bool:
        vt = _version_tuple(rec.get("version", ""))
        if not vt or vt[0] != major:
            return False
        if is_prerelease(rec.get("version", "")) and not self.settings.get("allow_prerelease"):
            return False
        att = rec.get("attachment") or {}
        return bool(_HASH_RE.match(att.get("hash", "")) and att.get("location"))

    def wasm_record(self) -> Optional[dict]:
        recs = [r for r in self._wasm if r.get("name") == "bergamot-translator"
                and self._usable(r, BERGAMOT_MAJOR_VERSION)]
        return max(recs, key=lambda r: _version_tuple(r["version"])) if recs else None

    def pair_files(self, src: str, tgt: str) -> Optional[Dict[str, dict]]:
        """Archivos {model, lex?, vocab | srcvocab+trgvocab} de la mejor versión."""
        recs = [r for r in self._models if r.get("sourceLanguage") == src
                and r.get("targetLanguage") == tgt and self._usable(r, MODEL_MAJOR_VERSION)]
        if not recs:
            return None
        groups: Dict[tuple, Dict[str, dict]] = {}
        for r in recs:
            groups.setdefault((r["version"], r.get("architecture", "")), {})[r.get("fileType")] = r
        arch_rank = {"base": 2, "base-memory": 1, "tiny": 0}
        for key in sorted(groups, key=lambda k: (_version_tuple(k[0]), arch_rank.get(k[1], -1)),
                          reverse=True):
            files = groups[key]
            if "model" in files and ("vocab" in files or ("srcvocab" in files and "trgvocab" in files)):
                return files
        return None

    def source_languages(self) -> List[str]:
        return sorted({r.get("sourceLanguage") for r in self._models
                       if r.get("targetLanguage") == PIVOT and self._usable(r, MODEL_MAJOR_VERSION)}
                      | {PIVOT})

    def target_languages(self) -> List[str]:
        return sorted({r.get("targetLanguage") for r in self._models
                       if r.get("sourceLanguage") == PIVOT and self._usable(r, MODEL_MAJOR_VERSION)}
                      | {PIVOT})

    def route(self, src: str, tgt: str) -> Optional[List[tuple]]:
        """[(src, tgt)] directo o [(src, en), (en, tgt)] pivotando por el inglés."""
        if not src or not tgt or src == tgt:
            return None
        if self.pair_files(src, tgt):
            return [(src, tgt)]
        if PIVOT not in (src, tgt) and self.pair_files(src, PIVOT) and self.pair_files(PIVOT, tgt):
            return [(src, PIVOT), (PIVOT, tgt)]
        return None

    def can_translate(self, src: str, tgt: str) -> bool:
        return self.wasm_record() is not None and self.route(src, tgt) is not None

    # --- archivos locales ---------------------------------------------------

    def file_path(self, sha: str) -> Optional[Path]:
        if not _HASH_RE.match(sha or ""):
            return None
        return self.files_dir / sha

    def _have(self, rec) -> bool:
        p = self.file_path(rec["attachment"]["hash"])
        return bool(p and p.is_file() and p.stat().st_size == rec["attachment"].get("size", -1))

    def _needed(self, src, tgt) -> List[dict]:
        route = self.route(src, tgt)
        wasm = self.wasm_record()
        if not route or not wasm:
            return []
        recs = [wasm]
        for a, b in route:
            recs.extend(self.pair_files(a, b).values())
        return recs

    def missing(self, src, tgt) -> List[dict]:
        return [r for r in self._needed(src, tgt) if not self._have(r)]

    def download_size(self, src, tgt) -> int:
        return sum(r["attachment"].get("size", 0) for r in self.missing(src, tgt))

    def engine_spec(self, src, tgt) -> Optional[dict]:
        """Lo que necesita el worker para arrancar (todo ya descargado)."""
        route = self.route(src, tgt)
        wasm = self.wasm_record()
        if not route or not wasm or self.missing(src, tgt):
            return None
        models = []
        for a, b in route:
            files = self.pair_files(a, b)
            name = files["model"].get("name", "")
            models.append({
                "from": a, "to": b,
                "gemm": "int8shiftAll" if name.endswith("intgemm8.bin") else "int8shiftAlphaAll",
                "files": {t: r["attachment"]["hash"] for t, r in files.items()},
            })
        key = "|".join(f"{m['from']}>{m['to']}:{m['files']['model'][:12]}" for m in models)
        return {"key": key, "from": src, "to": tgt,
                "wasm": wasm["attachment"]["hash"], "models": models}

    def is_downloading(self, key: str) -> bool:
        t = self._downloads.get(key)
        return bool(t and t.is_alive())

    def download(self, src: str, tgt: str) -> str:
        """Descarga en segundo plano lo que falte; devuelve la clave del par."""
        key = f"{src}>{tgt}"
        if self.is_downloading(key):
            return key
        recs = self.missing(src, tgt)
        t = threading.Thread(target=self._download_worker, args=(key, recs), daemon=True)
        self._downloads[key] = t
        t.start()
        return key

    def _download_worker(self, key, recs):
        total = sum(r["attachment"].get("size", 0) for r in recs)
        done = 0
        try:
            for r in recs:
                att = r["attachment"]
                dest = self.file_path(att["hash"])
                if dest is None:
                    raise ValueError("hash no válido")
                if dest.is_file() and dest.stat().st_size == att.get("size"):
                    done += att.get("size", 0)
                    continue
                part = dest.with_suffix(".part")
                h = hashlib.sha256()
                with self._get(ATTACHMENTS_BASE + att["location"], stream=True) as resp:
                    resp.raise_for_status()
                    last = 0.0
                    with open(part, "wb") as f:
                        for chunk in resp.iter_content(256 * 1024):
                            f.write(chunk)
                            h.update(chunk)
                            done += len(chunk)
                            now = time.monotonic()
                            if now - last > 0.4:
                                last = now
                                self.download_progress.emit(key, done, total)
                if h.hexdigest() != att["hash"]:
                    part.unlink(missing_ok=True)
                    raise ValueError(f"{r.get('name')}: el SHA-256 no coincide")
                os.replace(part, dest)
            self.download_done.emit(key, True, "")
        except Exception as e:
            logger.warning("[Translator] Descarga %s fallida: %s", key, e)
            self.download_done.emit(key, False, str(e))

    # --- gestión de espacio -------------------------------------------------

    def installed_pairs(self) -> List[tuple]:
        """Pares (src, tgt) cuyos archivos están todos en disco."""
        out = []
        pairs = {(r.get("sourceLanguage"), r.get("targetLanguage")) for r in self._models}
        for a, b in sorted(p for p in pairs if all(p)):
            files = self.pair_files(a, b)
            if files and all(self._have(r) for r in files.values()):
                out.append((a, b))
        return out

    def pair_size(self, src, tgt) -> int:
        files = self.pair_files(src, tgt) or {}
        return sum(r["attachment"].get("size", 0) for r in files.values())

    def delete_pair(self, src, tgt):
        for r in (self.pair_files(src, tgt) or {}).values():
            p = self.file_path(r["attachment"]["hash"])
            if p:
                p.unlink(missing_ok=True)

    def disk_usage(self) -> int:
        try:
            return sum(p.stat().st_size for p in self.files_dir.iterdir() if p.is_file())
        except OSError:
            return 0

    def delete_all(self):
        shutil.rmtree(self.files_dir, ignore_errors=True)
        self.files_dir.mkdir(parents=True, exist_ok=True)

    def prune_unused(self):
        """Borra archivos que ya no corresponden a ningún modelo del catálogo
        (versiones antiguas sustituidas por otras nuevas)."""
        if not self.has_catalog():
            return
        keep = set()
        w = self.wasm_record()
        if w:
            keep.add(w["attachment"]["hash"])
        pairs = {(r.get("sourceLanguage"), r.get("targetLanguage")) for r in self._models}
        for a, b in pairs:
            for r in (self.pair_files(a, b) or {}).values():
                keep.add(r["attachment"]["hash"])
        try:
            for p in self.files_dir.iterdir():
                if p.is_file() and p.suffix != ".part" and p.name not in keep:
                    p.unlink(missing_ok=True)
        except OSError:
            pass

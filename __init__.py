#!/usr/bin/env python3
"""Katphi Translator: traductor de páginas web local (Bergamot / Firefox Translations)."""

import os as _os
import sys as _sys

_d = _os.path.dirname(_os.path.abspath(__file__))
if _d not in _sys.path:
    _sys.path.insert(0, _d)

__version__ = "1.0.1"
__author__ = "Katphi Team"

from .plugin import (  # noqa: E402
    TranslatorPlugin,
    initialize_plugin,
    get_plugin_instance,
    shutdown_plugin,
)

__all__ = ["TranslatorPlugin", "initialize_plugin", "get_plugin_instance", "shutdown_plugin"]

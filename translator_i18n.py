"""
Textos del plugin translator en el idioma del navegador (español / inglés).

Los módulos del plugin importan ``from translator_i18n import tr, lang_name``.
EN = español -> inglés.
"""

EN = {
    '(descarga de {size})': '({size} download)',
    'Ajustes del traductor…': 'Translator settings…',
    'Cancelar': 'Cancel',
    'Copiar': 'Copy',
    'Descargando el modelo de idioma ({done} de {total})': 'Downloading the language model ({done} of {total})',
    'Descargando el modelo {pair}: {done} de {total}': 'Downloading the {pair} model: {done} of {total}',
    'Descargando {key}: {done} de {total}': 'Downloading {key}: {done} of {total}',
    'Descargar': 'Download',
    'Detectando el idioma…': 'Detecting the language…',
    'El motor de traducción ha fallado.': 'The translation engine failed.',
    'Eliminar': 'Delete',
    'Eliminar todos': 'Delete all',
    'Error del traductor: {e}': 'Translator error: {e}',
    'Espacio usado: {size}': 'Space used: {size}',
    'Esta página está en {lang}': 'This page is in {lang}',
    'Idioma original: {lang}': 'Original language: {lang}',
    'Idiomas descargados': 'Downloaded languages',
    'La página ya está en el idioma de destino.': 'The page is already in the target language.',
    'Las páginas se traducen en tu equipo con los modelos de Firefox Translations (Bergamot). El texto nunca sale del navegador: solo se descargan los modelos de idioma, una vez, desde los servidores de Mozilla.':
        'Pages are translated on your computer with the Firefox Translations (Bergamot) models. The text never leaves the browser: only the language models are downloaded, once, from Mozilla\'s servers.',
    'Modelo de idioma descargado: {pair}': 'Language model downloaded: {pair}',
    'Mostrar la página original': 'Show the original page',
    'Mostrar original': 'Show original',
    'Motor Bergamot y modelos de Mozilla (MPL-2.0); detección de idioma con CLD2 (Apache-2.0).':
        'Bergamot engine and Mozilla models (MPL-2.0); language detection with CLD2 (Apache-2.0).',
    'No hay modelo de traducción para este par de idiomas.': 'There is no translation model for this language pair.',
    'No se ha podido acceder al contenido de la página.': 'Could not access the page content.',
    'No se ha podido detectar el idioma de la página.': 'Could not detect the page language.',
    'No se pudo descargar el modelo de idioma: {e}': 'Could not download the language model: {e}',
    'No traducir nunca': 'Never translate',
    'No traducir nunca del {lang}': 'Never translate {lang}',
    'No traducir nunca {host}': 'Never translate {host}',
    'Ofrecer la traducción cuando una página esté en otro idioma': 'Offer to translate pages in another language',
    'Preparando la lista de modelos; vuelve a intentarlo en unos segundos.': 'Preparing the model list; try again in a few seconds.',
    'Quitar': 'Remove',
    'Sitios sin traducción': 'Sites never translated',
    'TRADUCTOR': 'TRANSLATOR',
    'Traducción': 'Translation',
    'Traduce páginas web en tu equipo, sin enviar el texto a ningún servidor (motor Bergamot de Firefox Translations)':
        'Translates web pages on your computer without sending the text to any server (Bergamot engine from Firefox Translations)',
    'Traducida del {src} al {tgt}': 'Translated from {src} to {tgt}',
    'Traduciendo…': 'Translating…',
    'Traduciendo… {done} de {total}': 'Translating… {done} of {total}',
    'Traducir a otro idioma': 'Translate to another language',
    'Traducir a:': 'Translate to:',
    'Traducir al {lang}': 'Translate to {lang}',
    'Traducir desde otro idioma': 'Translate from another language',
    'Traducir esta página ({src} → {tgt})': 'Translate this page ({src} → {tgt})',
    'Traducir la página al {lang}': 'Translate the page to {lang}',
    'Traducir la selección al {lang}': 'Translate the selection to {lang}',
    'Traducir página': 'Translate page',
    'Traducir siempre': 'Always translate',
    'Traducir siempre del {lang}': 'Always translate {lang}',
    'Traductor': 'Translator',
    'Usar también modelos en pruebas de Mozilla (más idiomas, menos calidad)':
        'Also use Mozilla\'s test models (more languages, lower quality)',
    '{src} → {tgt}': '{src} → {tgt}',
    '¿Eliminar todos los idiomas descargados? Se volverán a descargar cuando hagan falta.':
        'Delete all downloaded languages? They will be downloaded again when needed.',
}

ES = {}

# Nombres de idioma: código de los modelos -> (español, inglés)
LANGUAGES = {
    "af": ("afrikáans", "Afrikaans"), "ar": ("árabe", "Arabic"), "az": ("azerí", "Azerbaijani"),
    "be": ("bielorruso", "Belarusian"), "bg": ("búlgaro", "Bulgarian"), "bn": ("bengalí", "Bengali"),
    "bs": ("bosnio", "Bosnian"), "ca": ("catalán", "Catalan"), "cs": ("checo", "Czech"),
    "cy": ("galés", "Welsh"), "da": ("danés", "Danish"), "de": ("alemán", "German"),
    "el": ("griego", "Greek"), "en": ("inglés", "English"), "es": ("español", "Spanish"),
    "et": ("estonio", "Estonian"), "eu": ("euskera", "Basque"), "fa": ("persa", "Persian"),
    "fi": ("finés", "Finnish"), "fr": ("francés", "French"), "ga": ("irlandés", "Irish"),
    "gl": ("gallego", "Galician"), "gu": ("guyaratí", "Gujarati"), "he": ("hebreo", "Hebrew"),
    "hi": ("hindi", "Hindi"), "hr": ("croata", "Croatian"), "hu": ("húngaro", "Hungarian"),
    "hy": ("armenio", "Armenian"), "id": ("indonesio", "Indonesian"), "is": ("islandés", "Icelandic"),
    "it": ("italiano", "Italian"), "ja": ("japonés", "Japanese"), "ka": ("georgiano", "Georgian"),
    "kk": ("kazajo", "Kazakh"), "kn": ("canarés", "Kannada"), "ko": ("coreano", "Korean"),
    "lt": ("lituano", "Lithuanian"), "lv": ("letón", "Latvian"), "mk": ("macedonio", "Macedonian"),
    "ml": ("malayalam", "Malayalam"), "mr": ("maratí", "Marathi"), "ms": ("malayo", "Malay"),
    "mt": ("maltés", "Maltese"), "nb": ("noruego bokmål", "Norwegian Bokmål"),
    "nl": ("neerlandés", "Dutch"), "nn": ("noruego nynorsk", "Norwegian Nynorsk"),
    "pl": ("polaco", "Polish"), "pt": ("portugués", "Portuguese"), "ro": ("rumano", "Romanian"),
    "ru": ("ruso", "Russian"), "sk": ("eslovaco", "Slovak"), "sl": ("esloveno", "Slovenian"),
    "sq": ("albanés", "Albanian"), "sr": ("serbio", "Serbian"), "sv": ("sueco", "Swedish"),
    "sw": ("suajili", "Swahili"), "ta": ("tamil", "Tamil"), "te": ("telugu", "Telugu"),
    "th": ("tailandés", "Thai"), "tl": ("tagalo", "Tagalog"), "tr": ("turco", "Turkish"),
    "ug": ("uigur", "Uyghur"), "uk": ("ucraniano", "Ukrainian"), "ur": ("urdu", "Urdu"),
    "uz": ("uzbeko", "Uzbek"), "vi": ("vietnamita", "Vietnamese"),
    "zh-Hans": ("chino simplificado", "Chinese (Simplified)"),
    "zh-Hant": ("chino tradicional", "Chinese (Traditional)"),
}

try:
    from i18n import register_catalog as _register, tr  # noqa: F401
    from i18n import get_language as _get_language
except ImportError:  # navegador sin i18n
    def tr(text, **kw):
        if not kw:
            return text
        try:
            return text.format(**kw)
        except (KeyError, IndexError, ValueError):
            return text

    def _get_language():
        return "es"
else:
    _register(EN, "en")
    _register(ES, "es")


def _ui_is_english() -> bool:
    try:
        return (_get_language() or "es").lower().startswith("en")
    except Exception:
        return False


def lang_name(code: str, inline: bool = False) -> str:
    """Nombre del idioma en el idioma del navegador.

    inline=True: para usarlo dentro de una frase (en español va en minúscula:
    «Traducir al inglés»); si no, con mayúscula inicial para listas.
    """
    names = LANGUAGES.get(code)
    if names is None:
        try:
            from PySide6.QtCore import QLocale
            name = QLocale.languageToString(QLocale(code.replace("-", "_")).language())
        except Exception:
            name = ""
        return name or code or "?"
    if _ui_is_english():
        return names[1]
    return names[0] if inline else names[0][:1].upper() + names[0][1:]

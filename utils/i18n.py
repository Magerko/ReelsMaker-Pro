"""Переводы интерфейса.

Строки лежат в resources/i18n/<язык>.json, ключ — точка-разделённое имя.
Модуль не зависит от Qt: им пользуются и воркер, и отчёт об обработке.
Если ключа нет в выбранном языке, берётся английский, а если нет и там —
сам ключ, чтобы пропуск был виден, а не ронял программу.
"""
import json
import logging
import os
from typing import Dict, Optional

from .path_utils import resource_path

logger = logging.getLogger(__name__)

FALLBACK_LANGUAGE = "en"
# Порядок задаёт порядок в списке выбора языка.
LANGUAGES = {
    "en": "English",
    "ru": "Русский",
    "uk": "Українська",
    "zh": "简体中文",
}

_catalogs: Dict[str, Dict[str, str]] = {}
_current = FALLBACK_LANGUAGE


def catalog_path(language: str) -> str:
    return resource_path(os.path.join("resources", "i18n", f"{language}.json"))


def load_catalog(language: str) -> Dict[str, str]:
    if language not in _catalogs:
        try:
            with open(catalog_path(language), encoding="utf-8") as handle:
                _catalogs[language] = json.load(handle)
        except (OSError, ValueError) as error:
            logger.error("Cannot load translations for %s: %s", language, error)
            _catalogs[language] = {}
    return _catalogs[language]


def language_from_locale(name: Optional[str]) -> str:
    """'ru_RU', 'uk-UA', 'zh_CN' -> код поддерживаемого языка или английский."""
    if not name:
        return FALLBACK_LANGUAGE
    prefix = name.replace("-", "_").split("_")[0].lower()
    return prefix if prefix in LANGUAGES else FALLBACK_LANGUAGE


def set_language(language: Optional[str]):
    global _current
    _current = language if language in LANGUAGES else FALLBACK_LANGUAGE
    load_catalog(_current)


def current_language() -> str:
    return _current


def tr(key: str, **values) -> str:
    text = load_catalog(_current).get(key)
    if text is None:
        text = load_catalog(FALLBACK_LANGUAGE).get(key, key)
    if values:
        try:
            return text.format(**values)
        except (KeyError, IndexError, ValueError):
            logger.warning("Bad placeholders in translation %s/%s", _current, key)
            return text
    return text

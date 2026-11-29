"""Настройки, которые переживают перезапуск: язык, стиль субтитров и т. п.

Обычный JSON рядом с логом. Повреждённый или чужой файл не должен мешать
запуску — тогда просто берутся значения по умолчанию.
"""
import json
import logging
import os
from typing import Dict, Optional

from .constants import CODECS
from .i18n import LANGUAGES
from .path_utils import user_data_dir

logger = logging.getLogger(__name__)

SETTINGS_FILE = "settings.json"

# A key that fails its check is dropped, so the window takes its own default.
# I keep keys I do not know: they may belong to a newer version.
_CHECKS = {
    "ffmpeg_path": lambda value: isinstance(value, str),
    "strip_metadata": lambda value: isinstance(value, bool),
    "theme": lambda value: isinstance(value, str) and value.lower() in ("dark", "light"),
    "language": lambda value: isinstance(value, str) and value in LANGUAGES,
    "whisper_device": lambda value: isinstance(value, str) and value in ("auto", "cpu", "cuda"),
    "codec": lambda value: isinstance(value, str) and value in CODECS.values(),
    "subtitle_style": lambda value: isinstance(value, dict),
}


def settings_path(base_dir: Optional[str] = None) -> str:
    return os.path.join(base_dir or user_data_dir(), SETTINGS_FILE)


def _checked(data: Dict) -> Dict:
    result = {}
    for key, value in data.items():
        check = _CHECKS.get(key)
        if check is None or check(value):
            result[key] = value
        else:
            logger.warning("Ignoring invalid setting %s=%r", key, value)
    return result


def load_settings(base_dir: Optional[str] = None) -> Dict:
    path = settings_path(base_dir)
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return _checked(data) if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        logger.warning("Ignoring unreadable settings file %s: %s", path, error)
        return {}


def save_settings(settings: Dict, base_dir: Optional[str] = None) -> bool:
    path = settings_path(base_dir)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # Пишем во временный файл и подменяем: при сбое посреди записи старые
        # настройки остаются целыми.
        temp_path = path + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(settings, handle, ensure_ascii=False, indent=2)
        os.replace(temp_path, path)
        return True
    except (OSError, TypeError, ValueError) as error:
        logger.warning("Cannot save settings to %s: %s", path, error)
        return False

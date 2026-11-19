"""Настройки, которые переживают перезапуск: язык, стиль субтитров и т. п.

Обычный JSON рядом с логом. Повреждённый или чужой файл не должен мешать
запуску — тогда просто берутся значения по умолчанию.
"""
import json
import logging
import os
from typing import Dict, Optional

from .path_utils import user_data_dir

logger = logging.getLogger(__name__)

SETTINGS_FILE = "settings.json"


def settings_path(base_dir: Optional[str] = None) -> str:
    return os.path.join(base_dir or user_data_dir(), SETTINGS_FILE)


def load_settings(base_dir: Optional[str] = None) -> Dict:
    path = settings_path(base_dir)
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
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

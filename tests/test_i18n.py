import json
import os
import string

import pytest

from conftest import ROOT
from utils import i18n

CATALOG_DIR = os.path.join(ROOT, "resources", "i18n")


def load(language):
    with open(os.path.join(CATALOG_DIR, f"{language}.json"), encoding="utf-8") as handle:
        return json.load(handle)


def placeholders(text):
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def test_every_language_has_a_catalog():
    assert sorted(f[:-5] for f in os.listdir(CATALOG_DIR) if f.endswith(".json")) == sorted(i18n.LANGUAGES)


@pytest.mark.parametrize("language", [lang for lang in i18n.LANGUAGES if lang != "en"])
def test_catalog_keys_match_english(language):
    english, other = load("en"), load(language)
    assert set(other) - set(english) == set(), "keys missing in en.json"
    assert set(english) - set(other) == set(), f"keys missing in {language}.json"


@pytest.mark.parametrize("language", list(i18n.LANGUAGES))
def test_placeholders_match_english(language):
    english, other = load("en"), load(language)
    for key, text in other.items():
        assert placeholders(text) == placeholders(english[key]), (language, key)
        assert text.strip(), (language, key)


@pytest.mark.parametrize("name,expected", [
    ("ru_RU", "ru"), ("uk-UA", "uk"), ("zh_CN", "zh"), ("en_US", "en"), ("de_DE", "en"), ("", "en"), (None, "en"),
])
def test_language_from_locale(name, expected):
    assert i18n.language_from_locale(name) == expected


def test_tr_falls_back_to_english_then_key():
    i18n.set_language("ru")
    try:
        assert i18n.tr("main.process") == "Обработать"
        assert i18n.tr("no.such.key") == "no.such.key"
        assert i18n.tr("report.summary", ok=1, failed=2) == "Успешно: 1, ошибок: 2."
    finally:
        i18n.set_language("en")
    i18n.set_language("xx")
    assert i18n.current_language() == "en"

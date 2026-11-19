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


def test_dynamic_keys_exist():
    from utils import constants as c
    english = load("en")
    expected = (
        [f"filter.{k}" for k in c.FILTERS]
        + [f"filter_group.{g}" for g, _ in c.FILTER_GROUPS]
        + [f"scenario.{k}" for k in c.SCENARIOS]
        + [f"format.{k}" for k in c.OUTPUT_FORMATS]
        + [f"position.{k}" for k in c.OVERLAY_POSITIONS]
        + [f"split.layout_{k}" for k in c.SPLIT_LAYOUTS]
        + [f"split.{k}" for k in c.SPLIT_POSITIONS]
        + [f"lang.{k}" for k in c.WHISPER_LANGUAGES]
        + [f"style.preset_{k}" for k in c.SUBTITLE_PRESETS]
    )
    assert [k for k in expected if k not in english] == []


def _python_sources(*folders):
    for folder in folders:
        base = os.path.join(ROOT, folder)
        for name in sorted(os.listdir(base)):
            if name.endswith(".py"):
                yield os.path.join(base, name)


def test_literal_keys_used_in_code_exist():
    import ast
    english = load("en")
    missing = []
    for path in list(_python_sources("ui", "utils", "workers")) + [os.path.join(ROOT, "main.py")]:
        tree = ast.parse(open(path, encoding="utf-8").read())
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "tr" and node.args
                    and isinstance(node.args[0], ast.Constant) and node.args[0].value not in english):
                missing.append(f"{os.path.basename(path)}:{node.lineno} {node.args[0].value}")
    assert missing == []


def test_no_cyrillic_strings_left_in_ui_modules():
    """User-visible text in ui/ must come from the catalogs; comments and docstrings may stay Russian."""
    import ast
    import re
    cyrillic = re.compile("[\u0400-\u04FF]")
    offenders = []
    for path in _python_sources("ui"):
        tree = ast.parse(open(path, encoding="utf-8").read())
        docstrings = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                body = node.body
                if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                    docstrings.add(id(body[0].value))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                    and id(node) not in docstrings and cyrillic.search(node.value)):
                offenders.append(f"{os.path.basename(path)}:{node.lineno} {node.value[:40]!r}")
    assert offenders == []

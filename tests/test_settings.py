"""A damaged or hand-edited settings.json must never keep the window from opening."""
import json
import os

import pytest

from utils.i18n import set_language
from utils.settings_store import load_settings
from utils.subtitle_style import DEFAULT_STYLE, normalize_style

GOOD = {"theme": "Light", "language": "uk", "whisper_device": "cpu", "strip_metadata": False,
        "ffmpeg_path": "C:/x/ffmpeg.exe", "subtitle_style": {"size": 20}, "from_the_future": [1]}
BAD = ['{"subtitle_style": {"size": "big"}}', '{"subtitle_style": ["x"]}', '{"theme": 5}', '{"theme": "Neon"}',
       '{"language": ["ru"]}', '{"language": "de"}', '{"subtitle_style": {"size": 1e999, "position": [], "bold": "no"}}',
       '{"subtitle_style": {"font": ["Arial"], "color": 7, "shadow": NaN, "outline_width": {}}}',
       '{"ffmpeg_path": 1, "strip_metadata": "yes", "whisper_device": {}}', '[1, 2]', '{broken']


@pytest.fixture(autouse=True)
def english():
    yield
    set_language("en")


def test_valid_settings_survive(tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps(GOOD), encoding="utf-8")
    assert load_settings(str(tmp_path)) == GOOD


def test_only_the_wrong_key_falls_back(tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps({**GOOD, "theme": 5, "language": ["ru"]}), encoding="utf-8")
    assert load_settings(str(tmp_path)) == {k: v for k, v in GOOD.items() if k not in ("theme", "language")}


def test_wrong_style_values_fall_back_one_by_one():
    style = normalize_style({"size": "big", "position": None, "bold": "no", "font": 3, "shadow": 2,
                             "outline_width": float("inf"), "color": ["#fff"]})
    assert style == {**DEFAULT_STYLE, "shadow": 2}
    assert normalize_style(["x"]) == DEFAULT_STYLE


@pytest.mark.parametrize("text", BAD)
def test_window_opens_with_bad_settings(tmp_path, monkeypatch, text):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    os.makedirs(tmp_path / "ReelsMakerPro")
    (tmp_path / "ReelsMakerPro" / "settings.json").write_text(text, encoding="utf-8")
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    import main
    from ui import main_window
    monkeypatch.setattr(main_window, "detect_available_codecs", lambda codecs: {})

    main.setup_language(app)
    window = main_window.VideoUnicApp()
    main_window.SettingsDialog(window, window.settings).get_settings()
    assert window.processing_widget.subtitle_style["size"] == DEFAULT_STYLE["size"]
    window.close()

"""Hardware encoding by default when it works; the user's own choice wins."""
import json
import os

import pytest

from utils.constants import CODECS, choose_codec


@pytest.mark.parametrize("working,saved,expected", [
    (["libx264"], None, "libx264"),
    (["libx264", "h264_nvenc", "hevc_nvenc"], None, "h264_nvenc"),
    (["libx264", "h264_amf", "h264_qsv"], None, "h264_qsv"),
    (["libx264", "h264_amf"], None, "libx264"),
    (["libx264", "hevc_qsv"], None, "libx264"),
    (["libx264", "h264_nvenc"], "libx264", "libx264"),
    (["libx264", "h264_nvenc", "hevc_nvenc"], "hevc_nvenc", "hevc_nvenc"),
    (["libx264", "h264_nvenc"], "h264_amf", "h264_nvenc"),
    ([], None, "libx264"),
])
def test_choose_codec(working, saved, expected):
    assert choose_codec(working, saved) == expected


@pytest.mark.parametrize("saved,expected", [(None, "h264_nvenc"), ("libx264", "libx264")])
def test_window_picks_hardware_but_keeps_a_saved_choice(tmp_path, monkeypatch, saved, expected):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    settings_file = tmp_path / "ReelsMakerPro" / "settings.json"
    os.makedirs(settings_file.parent)
    if saved:
        settings_file.write_text(json.dumps({"codec": saved}), encoding="utf-8")
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from ui import main_window
    monkeypatch.setattr(main_window, "detect_available_codecs", lambda codecs: {})
    window = main_window.VideoUnicApp()
    content = window.processing_widget
    content.codec_probe.wait()
    app.processEvents()
    assert content.codec_combo.currentData() == "libx264"
    content.on_codecs_detected({label: codec in ("libx264", "h264_nvenc") for label, codec in CODECS.items()})
    assert content.codec_combo.currentData() == expected
    # My own pick is not a choice of the user and is not written down.
    assert window.settings.get("codec") == saved and settings_file.exists() == bool(saved)

    content.codec_combo.setCurrentIndex(content.codec_combo.findData("libx264"))
    content.codec_combo.activated.emit(content.codec_combo.currentIndex())
    assert json.loads(settings_file.read_text(encoding="utf-8"))["codec"] == "libx264"
    window.close()

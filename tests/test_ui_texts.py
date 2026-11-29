"""Texts and colours that Qt, not the program, puts on the screen."""
import pytest

from utils.i18n import load_catalog, set_language


@pytest.fixture
def window(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from ui import main_window
    monkeypatch.setattr(main_window, "detect_available_codecs", lambda codecs: {})
    window = main_window.VideoUnicApp()
    yield window
    window.close()
    app.processEvents()
    set_language("en")


@pytest.mark.parametrize("language", ["en", "ru", "uk", "zh"])
def test_details_button_is_translated(window, language):
    from PyQt5.QtWidgets import QMessageBox
    set_language(language)
    box = QMessageBox(window)
    box.setDetailedText("log")
    button = next(b for b in box.buttons() if box.buttonRole(b) == QMessageBox.ActionRole)
    assert button.text() == load_catalog(language)["report.show_details"]
    button.click()
    assert button.text() == load_catalog(language)["report.hide_details"]


@pytest.mark.parametrize("theme", ["Dark", "Light"])
def test_details_text_contrasts_with_its_background(window, theme):
    from PyQt5.QtWidgets import QMessageBox, QTextEdit
    window.apply_stylesheet(theme)
    box = QMessageBox(window)
    box.setDetailedText("log")
    box.ensurePolished()
    edit = box.findChild(QTextEdit)
    edit.ensurePolished()
    text, base = edit.palette().text().color(), edit.palette().base().color()
    assert abs(text.lightness() - base.lightness()) > 120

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


@pytest.mark.parametrize("theme,colour", [("Dark", "#4ecdc4"), ("Light", "#0d7c72")])
def test_footer_links_follow_the_theme_and_wrap(window, theme, colour):
    window.apply_stylesheet(theme)
    label = window.processing_widget.watermark_label
    assert label.text().count(f'<a style="color:{colour}"') == label.text().count("<a ") == 3
    assert label.wordWrap()


def test_settings_dialog_keeps_room_for_the_ffmpeg_group(window):
    from PyQt5.QtWidgets import QApplication
    from ui.main_window import SettingsDialog
    dialog = SettingsDialog(window, window.settings)
    dialog.show()
    dialog.resize(100, 100)
    QApplication.processEvents()
    edit = dialog.ffmpeg_path_edit
    group = edit.parentWidget()
    assert edit.height() >= 30
    assert group.rect().contains(edit.geometry())
    dialog.close()


def test_no_message_box_after_stop_and_quit(window, monkeypatch):
    from ui import main_window
    from workers.report import BatchReport
    shown = []
    monkeypatch.setattr(main_window.QMessageBox, "exec_", lambda box: shown.append(box.text()))
    report = BatchReport(total=2, succeeded=["a.mp4"], cancelled=True)
    window.processing_widget.on_batch_finished(report)
    assert len(shown) == 1
    window._close_requested = True
    window.processing_widget.on_batch_finished(report)
    assert len(shown) == 1

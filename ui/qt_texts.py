from PyQt5.QtCore import QTranslator

from utils.i18n import tr

_KEYS = {
    ("QMessageBox", "Show Details..."): "report.show_details",
    ("QMessageBox", "Hide Details..."): "report.hide_details",
}


class QtTexts(QTranslator):
    """Подписи, которые Qt ставит сам, — из наших переводов.

    PyQt5 ships no Simplified Chinese catalog at all, so I do not rely on
    its .qm files for these.
    """

    def isEmpty(self):
        return False

    def translate(self, context, source_text, disambiguation=None, n=-1):
        key = _KEYS.get((context, source_text))
        return tr(key) if key else None


def install_qt_texts(app):
    if app is not None and not isinstance(getattr(app, "_qt_texts", None), QtTexts):
        app._qt_texts = QtTexts(app)
        app.installTranslator(app._qt_texts)

import logging

from PyQt5.QtCore import QObject, Qt, pyqtSignal
from PyQt5.QtWidgets import QApplication, QMessageBox

from utils.i18n import tr

logger = logging.getLogger(__name__)


class ErrorNotice(QObject):
    """Один раз за сеанс говорит человеку о необработанном исключении.

    The exception may come from any thread or from the middle of a paint
    event, so report() only queues a signal and the box opens later, from the
    event loop of the GUI thread.
    """
    _reported = pyqtSignal()

    def __init__(self, window, log_path: str):
        super().__init__(window)
        self.log_path = log_path
        self._shown = False
        self._reported.connect(self._on_reported, Qt.QueuedConnection)

    def report(self):
        self._reported.emit()

    def _on_reported(self):
        window = self.parent()
        # An exception that left this slot would come straight back through
        # the excepthook, so none may.
        try:
            window.processing_widget.recover_controls()
        except Exception:
            logger.exception("Cannot restore the window after an error")
        if self._shown or window.is_closing:
            return
        self._shown = True
        try:
            box = QMessageBox(QMessageBox.Critical, tr("error.internal_title"),
                              tr("error.internal", path=self.log_path), QMessageBox.Ok,
                              QApplication.activeModalWidget() or window)
            box.setAttribute(Qt.WA_DeleteOnClose)
            # Not exec_(): a nested event loop has no place after a failure.
            box.open()
        except Exception:
            logger.exception("Cannot show the error")

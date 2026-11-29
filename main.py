import sys
import os
import ctypes
import threading
from PyQt5.QtCore import QLibraryInfo, QLocale, QTranslator
from PyQt5.QtWidgets import QApplication
from PyQt5.QtGui import QIcon
import logging

project_root = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, project_root)

from ui.error_notice import ErrorNotice
from ui.main_window import VideoUnicApp
from utils.constants import APP_NAME, APP_VERSION, LOG_FILE
from utils import ffmpeg_utils
from utils.file_utils import remove_stale_temp_dirs
from utils.i18n import current_language, language_from_locale, set_language
from utils.path_utils import resource_path, user_data_dir
from utils.settings_store import load_settings


def set_app_user_model_id(app_id):
    if sys.platform == 'win32':
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)


def log_path():
    return os.path.join(user_data_dir(), LOG_FILE)


def setup_logging():
    # Лог рядом с программой не годится: в собранном виде это временная папка,
    # которая удаляется при выходе, а в Program Files запись запрещена - то
    # есть крэш-лог пропадал ровно тогда, когда он нужен.
    os.makedirs(user_data_dir(), exist_ok=True)
    handlers = [logging.FileHandler(log_path(), mode='w', encoding='utf-8')]
    # В оконной сборке стандартного вывода нет, и StreamHandler по нему падает.
    if sys.stdout is not None:
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s [%(levelname)s] %(name)s - %(message)s',
        handlers=handlers,
        # ffmpeg_utils вызывает logging.info() ещё при импорте, определяя путь
        # к ffmpeg. Этот вызов сам настраивает корневой логгер, и без force
        # наша конфигурация просто игнорируется - лог создавался, но оставался
        # пустым.
        force=True
    )


def setup_language(app):
    # Язык выбирается до построения окна: подписи берутся при создании виджетов.
    saved = load_settings().get('language')
    set_language(saved or language_from_locale(QLocale.system().name()))
    logging.info("Interface language: %s", current_language())

    # Стандартные кнопки Qt (Yes/No, Cancel) переводит сам Qt.
    # Для упрощённого китайского в поставке PyQt5 файла нет — остаётся английский.
    translator = QTranslator(app)
    qt_locale = {'ru': 'ru', 'uk': 'uk'}.get(current_language())
    if qt_locale and translator.load(f"qtbase_{qt_locale}",
                                     QLibraryInfo.location(QLibraryInfo.TranslationsPath)):
        app.installTranslator(translator)


error_notice = None


def log_unhandled(kind, error, traceback):
    logging.critical("Unhandled exception", exc_info=(kind, error, traceback))
    if error_notice is not None and issubclass(kind, Exception):
        try:
            error_notice.report()
        except RuntimeError:
            # Qt has already destroyed the window: the program is on its way out.
            logging.warning("No window to report the exception in")


def main():
    global error_notice
    setup_logging()
    # With the default hook PyQt5 aborts the whole program on an exception in a slot.
    sys.excepthook = log_unhandled
    logging.info(f"{APP_NAME} {APP_VERSION} started.")

    threading.Thread(target=remove_stale_temp_dirs, daemon=True).start()

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    setup_language(app)

    icon_path = resource_path(os.path.join('resources', 'icon.png'))
    if os.path.exists(icon_path):
        app.setWindowIcon(QIcon(icon_path))

    set_app_user_model_id(f'Magerko.{APP_NAME}.{APP_VERSION}')

    w = VideoUnicApp()
    error_notice = ErrorNotice(w, log_path())
    if not ffmpeg_utils.FFMPEG_PATH_EFFECTIVE:
        logging.error("ffmpeg not found next to the application or on PATH.")
    w.show()
    # По этой строке сборка релиза проверяет, что собранное окно открывается.
    logging.info("Main window shown.")
    code = app.exec_()
    # A global that outlived the application would keep the window alive with it.
    error_notice = None
    sys.exit(code)


if __name__ == "__main__":
    main()

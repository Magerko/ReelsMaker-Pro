"""Запуск дочернего процесса rm-transcribe: распознавание речи и поиск лиц.

Обе задачи живут вне процесса интерфейса: Qt и ctranslate2 конфликтуют при
загрузке нативных библиотек, а numpy и onnxruntime в сборке есть только у
распознавания.
"""
import logging
import os
import subprocess
import sys
import threading
from typing import Callable, List, Optional

from .cancel import CancelToken, Cancelled, tracked

logger = logging.getLogger(__name__)


class WorkerError(RuntimeError):
    """Дочерний процесс сообщил об ошибке или завершился с ненулевым кодом."""

    def __init__(self, message: Optional[str], code: int):
        super().__init__(message or f"exit code {code}")
        self.message = message
        self.code = code


def worker_base_command() -> List[str]:
    """Как запустить дочерний процесс — из сборки или из исходников."""
    if getattr(sys, 'frozen', False):
        # Отдельный исполняемый файл со своим набором библиотек. Перезапускать
        # само приложение нельзя: рядом с ним лежит Qt, Windows подтянет его в
        # оба процесса, и распознавание снова упадёт.
        return [os.path.join(os.path.dirname(os.path.abspath(sys.executable)),
                             'transcriber', 'rm-transcribe.exe')]
    entry = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'transcribe_cli.py')
    return [sys.executable, entry]


def run_worker(arguments: List[str], progress_callback: Optional[Callable[[int], None]] = None,
               cancel_token: Optional[CancelToken] = None, log_name: str = 'worker') -> None:
    """Запускает процесс и ждёт его. Строки «PROGRESS n» уходят в
    progress_callback, «ERROR …» — в исключение, остальное — в журнал."""
    if cancel_token:
        cancel_token.raise_if_cancelled()
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    process = subprocess.Popen(
        worker_base_command() + list(arguments), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL, text=True, encoding='utf-8',
        errors='replace', bufsize=1, creationflags=creationflags)

    # stdout вычитываем отдельным потоком: иначе дочерний процесс упрётся в
    # переполненный буфер канала, пока родитель читает stderr, и оба замрут.
    drained = []
    reader = threading.Thread(target=lambda: drained.append(process.stdout.read()), daemon=True)
    reader.start()

    failure = None
    with tracked(cancel_token, process):
        for line in process.stderr:
            line = line.strip()
            if line.startswith('PROGRESS ') and progress_callback:
                try:
                    progress_callback(int(line.split(' ', 1)[1]))
                except ValueError:
                    pass
            elif line.startswith('ERROR '):
                failure = line.split(' ', 1)[1]
            elif line:
                logger.info('%s: %s', log_name, line)
        code = process.wait()
    reader.join(timeout=5)
    process.stdout.close()
    process.stderr.close()

    if cancel_token and cancel_token.cancelled:
        raise Cancelled()
    if code != 0 or failure:
        raise WorkerError(failure, code)

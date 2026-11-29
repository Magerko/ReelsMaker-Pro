"""Остановка обработки, которая действительно останавливает.

Флага в воркере мало: он проверяется между файлами, а ffmpeg и распознавание
речи живут минутами в дочерних процессах. Токен помнит запущенные процессы и
при отмене завершает их сразу.
"""
import threading
from contextlib import contextmanager

from .process_job import adopt


class Cancelled(Exception):
    """Работа прервана по просьбе пользователя."""


class CancelToken:
    def __init__(self):
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._processes = set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self):
        with self._lock:
            self._event.set()
            processes = list(self._processes)
        for process in processes:
            _kill(process)

    def wait(self, seconds: float) -> bool:
        """Спит до seconds секунд; True — если за это время отменили."""
        return self._event.wait(seconds)

    def raise_if_cancelled(self):
        if self._event.is_set():
            raise Cancelled()

    @contextmanager
    def track(self, process):
        """Регистрирует процесс на время работы с ним."""
        with self._lock:
            self._processes.add(process)
            already = self._event.is_set()
        if already:
            _kill(process)
        try:
            yield process
        finally:
            with self._lock:
                self._processes.discard(process)


@contextmanager
def tracked(token, process):
    """То же, что token.track, но допускает token=None.

    Every long-running child passes through here, so this is also where I tie
    it to the life of the program.
    """
    adopt(process)
    if token is None:
        yield process
    else:
        with token.track(process):
            yield process


def _kill(process):
    try:
        if process.poll() is None:
            process.kill()
    except OSError:
        pass

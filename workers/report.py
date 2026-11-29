"""Итог пакетной обработки и общий прогресс — без Qt, чтобы проверять тестами."""
import os
import subprocess
import threading
from dataclasses import dataclass, field
from typing import List, Optional

from utils.i18n import tr


@dataclass
class FileFailure:
    path: str
    message: str

    @property
    def name(self) -> str:
        return os.path.basename(self.path)


@dataclass
class BatchReport:
    total: int
    succeeded: List[str] = field(default_factory=list)
    failed: List[FileFailure] = field(default_factory=list)
    cancelled: bool = False
    fatal: Optional[str] = None
    # I keep files done with a caveat (say, without subtitles) apart from failures.
    notes: List[FileFailure] = field(default_factory=list)

    @property
    def skipped(self) -> int:
        return max(0, self.total - len(self.succeeded) - len(self.failed))

    @property
    def ok(self) -> bool:
        return not self.failed and not self.fatal and not self.cancelled

    def summary(self) -> str:
        if self.fatal:
            return tr("report.fatal", error=self.fatal)
        text = tr("report.summary", ok=len(self.succeeded), failed=len(self.failed))
        if self.cancelled:
            text = tr("report.cancelled") + " " + text
            if self.skipped:
                text += " " + tr("report.skipped", count=self.skipped)
        if self.notes:
            text += " " + tr("report.notes", count=len(self.notes))
        return text

    def details(self) -> str:
        blocks = [f"{failure.name}:\n{failure.message}" for failure in self.failed]
        blocks += [f"{note.name}: {note.message}" for note in self.notes]
        return "\n\n".join(blocks)


def describe_error(error: Exception) -> str:
    """Короткое объяснение для человека; хвост лога ffmpeg — если он есть."""
    tail = getattr(error, "tail", None)
    if tail:
        code = getattr(error, "code_text", None) or getattr(error, "returncode", "?")
        return tr("error.ffmpeg", code=code, log="\n".join(tail[-8:]))
    message = getattr(error, "user_message", None)
    if message:
        return message
    if isinstance(error, FileNotFoundError):
        return tr("error.not_found", error=error)
    if isinstance(error, subprocess.CalledProcessError) and error.output:
        return f"{type(error).__name__}: {error}\n{str(error.output)[-500:]}"
    return f"{type(error).__name__}: {error}"


class BatchProgress:
    """Общий процент пакета.

    Каждый файл весит одинаково. Внутри файла подготовка (распознавание речи,
    поиск лица) и рендер делят вес по долям: при распознавании оно занимает
    заметную часть времени, без него — почти никакую.
    """

    def __init__(self, total: int, prepare_share: float = 0.0):
        self.total = max(1, total)
        self.prepare_share = min(max(prepare_share, 0.0), 0.9)
        self._prepare = [0.0] * total
        self._render = [0.0] * total
        self._lock = threading.Lock()

    def set_prepare(self, index: int, fraction: float):
        with self._lock:
            self._prepare[index] = min(max(fraction, 0.0), 1.0)

    def set_render(self, index: int, fraction: float):
        with self._lock:
            self._render[index] = min(max(fraction, 0.0), 1.0)

    def finish(self, index: int):
        with self._lock:
            self._prepare[index] = 1.0
            self._render[index] = 1.0

    def percent(self) -> int:
        with self._lock:
            share = self.prepare_share
            done = sum(share * p + (1 - share) * r for p, r in zip(self._prepare, self._render))
        return min(100, int(done / self.total * 100))

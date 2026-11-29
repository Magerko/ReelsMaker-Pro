"""Дочерние процессы не переживают программу.

«Стоп» и закрытие окна завершают ffmpeg и распознавание сами, но при падении
или снятии задачи завершать их некому. Windows делает это за нас: процессы
состоят в объекте задания, а его последний дескриптор закрывается вместе с
программой.
"""
import ctypes
import logging
import os
import threading
from ctypes import wintypes

logger = logging.getLogger(__name__)

_EXTENDED_LIMIT_INFORMATION = 9
_KILL_ON_JOB_CLOSE = 0x2000

_lock = threading.Lock()
_job = None


class _BasicLimits(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD)]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [("Basic", _BasicLimits), ("IoInfo", ctypes.c_uint64 * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


def _create_job():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = kernel32.CreateJobObjectW(None, None)
    limits = _ExtendedLimits()
    limits.Basic.LimitFlags = _KILL_ON_JOB_CLOSE
    if not job or not kernel32.SetInformationJobObject(
            job, _EXTENDED_LIMIT_INFORMATION, ctypes.byref(limits), ctypes.sizeof(limits)):
        raise ctypes.WinError(ctypes.get_last_error())
    return kernel32, job


def adopt(process):
    """Привязывает процесс к жизни программы. Вне Windows ничего не делает.

    I add each child instead of putting the program itself into the job: a
    browser opened from a footer link would inherit it and close with us.
    """
    global _job
    if os.name != "nt":
        return
    try:
        with _lock:
            if _job is None:
                _job = _create_job()
        kernel32, job = _job
        if not kernel32.AssignProcessToJobObject(job, int(process._handle)) and process.poll() is None:
            raise ctypes.WinError(ctypes.get_last_error())
    except Exception as error:
        logger.warning("Cannot tie process %s to the program: %s", getattr(process, "pid", "?"), error)

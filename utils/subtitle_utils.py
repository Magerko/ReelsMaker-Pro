import logging
from typing import Callable, Optional

from .cancel import CancelToken
from .ffmpeg_utils import format_exit_code, run_ffmpeg
from .filter_graph import PROTOCOL_ARGS
from .i18n import tr
from .transcribe_cli import WORKER_FLAG
from .worker_process import WorkerError, run_worker

logger = logging.getLogger(__name__)

def extract_audio(video_path: str, audio_path: str, cancel_token: Optional[CancelToken] = None):
    cmd = [
        "-y",
        *PROTOCOL_ARGS,
        "-i", video_path,
        "-vn",
        "-ar", "16000",
        "-ac", "1",
        "-c:a", "pcm_s16le",
        audio_path
    ]
    run_ffmpeg(cmd, video_path, cancel_token=cancel_token)


def _format_time(seconds):
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    ms = int((s - int(s)) * 1000)
    return f"{int(h):02}:{int(m):02}:{int(s):02},{ms:03}"


def _worker_arguments(audio_path, srt_path, model_name, language, words_per_line,
                      words_json_path=None, device='auto'):
    arguments = [
        WORKER_FLAG,
        '--audio', audio_path,
        '--srt', srt_path,
        '--model', model_name,
        '--language', language or '',
        '--words-per-line', str(words_per_line),
        '--device', device if device in ('auto', 'cpu', 'cuda') else 'auto',
    ]
    if words_json_path:
        arguments += ['--words-json', words_json_path]
    return arguments


def generate_srt_from_whisper(
        audio_path: str,
        srt_path: str,
        model_name: str,
        language: str,
        words_per_line: int,
        progress_callback: Optional[Callable[[int], None]] = None,
        cancel_token: Optional[CancelToken] = None,
        words_json_path: Optional[str] = None,
        device: str = 'auto',
):
    """Распознаёт речь и пишет SRT (и, если просят, время слов в JSON).

    Работа идёт в отдельном процессе: Qt и ctranslate2 конфликтуют при загрузке
    нативных библиотек, и в одном процессе с интерфейсом обращение к модели
    роняет программу без единого сообщения.
    """
    arguments = _worker_arguments(audio_path, srt_path, model_name, language, words_per_line,
                                  words_json_path, device)
    try:
        run_worker(arguments, progress_callback, cancel_token, 'transcriber')
    except WorkerError as error:
        raise RuntimeError(tr("error.transcribe",
                              error=error.message or tr("error.exit_code", code=format_exit_code(error.code)))) from None

    logger.info(f"SRT file saved to {srt_path}")
    return srt_path

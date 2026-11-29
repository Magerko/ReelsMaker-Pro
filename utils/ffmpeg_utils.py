# C:\Users\27030\Desktop\RLS\utils\ffmpeg_utils.py

import json
import os
import subprocess
import random
import platform
import shlex
import shutil
import re
import threading
from typing import List, NamedTuple, Optional, Tuple, Dict, Callable
import logging
from collections import OrderedDict, deque
from contextlib import contextmanager

from .cancel import CancelToken, Cancelled, tracked
from .constants import FFMPEG_EXE_PATH, PRESETS_DIR, REELS_FORMAT_NAME, VIDEO_EXTENSIONS
from .filter_graph import PROTOCOL_ARGS, build_preview_command, build_render_command, resolve_filter_templates
from .face_crop import detect_face_track
from .file_utils import make_temp_dir
from .i18n import tr
from .subtitle_style import subtitle_filter as build_subtitle_filter
from .path_utils import resource_path

logger = logging.getLogger(__name__)


def _is_program(path: str) -> bool:
    # Windows runs .bat and .cmd through cmd.exe, which would execute a part of
    # a video's name: "a&del b.mp4".
    return os.name != "nt" or path.lower().endswith(".exe")


def find_executable(base_path, exe_name):
    if os.path.exists(base_path):
        return base_path

    logging.info(f"Info: Executable not found at '{base_path}'. Trying system PATH for '{exe_name}'...")
    # By the full name, or a ffmpeg.bat earlier on PATH would hide the real one.
    exe_in_path = shutil.which(exe_name + ".exe" if os.name == "nt" else exe_name)
    if exe_in_path and _is_program(exe_in_path):
        logging.info(f"Info: Using '{exe_name}' found in system PATH: {exe_in_path}")
        return exe_in_path

    logging.warning(f"Warning: '{exe_name}' not found at '{base_path}' or in system PATH.")
    return None


FFMPEG_PATH_BASE = resource_path(FFMPEG_EXE_PATH)
# ИСПРАВЛЕНО: Убран лишний .replace(), который ломал путь
FFPROBE_PATH_BASE = FFMPEG_PATH_BASE.replace("ffmpeg.exe", "ffprobe.exe")

FFMPEG_PATH_EFFECTIVE = find_executable(FFMPEG_PATH_BASE, "ffmpeg")
FFPROBE_PATH_EFFECTIVE = find_executable(FFPROBE_PATH_BASE, "ffprobe")


def use_ffmpeg(path: Optional[str]):
    """Берёт ffmpeg (и ffprobe рядом с ним) из настроек; иначе — свой или из PATH."""
    global FFMPEG_PATH_EFFECTIVE, FFPROBE_PATH_EFFECTIVE
    FFMPEG_PATH_EFFECTIVE = find_executable(FFMPEG_PATH_BASE, "ffmpeg")
    FFPROBE_PATH_EFFECTIVE = find_executable(FFPROBE_PATH_BASE, "ffprobe")
    path = os.path.abspath(path.strip().strip('"')) if path and path.strip() else ""
    if not path:
        return
    folder, name = os.path.split(path)
    if not os.path.isfile(path) or not name.lower().startswith("ffmpeg") or not _is_program(path):
        logger.warning("Ignoring ffmpeg path from the settings: %s", path)
        return
    FFMPEG_PATH_EFFECTIVE = path
    probe = os.path.join(folder, "ffprobe" + os.path.splitext(name)[1])
    if os.path.isfile(probe):
        FFPROBE_PATH_EFFECTIVE = probe
    logger.info("Using ffmpeg from the settings: %s", path)


# Containers I accept as a source video or a filler clip, by ffprobe's name.
# All of them hold their own data; playlists (concat, hls, dash) are left out.
SUPPORTED_FORMATS = frozenset((
    "mov", "mp4", "matroska", "webm", "avi", "flv", "asf", "gif", "mpeg", "mpegts", "ogg",
))
# A banner may be any picture and music any sound, so there I refuse only the
# formats that make ffmpeg read other files.
PLAYLIST_FORMATS = frozenset(("concat", "hls", "applehttp", "dash", "sdp"))
PROBE_TIMEOUT = 30
# The second try in a batch: a sleeping network drive or an on-demand cloud
# file may need minutes to wake up.
PROBE_RETRY_TIMEOUT = 120

# Сколько последних строк вывода ffmpeg держать для сообщения об ошибке. Раньше
# копился весь вывод уровня debug: на длинном ролике это сотни мегабайт.
LOG_TAIL_LINES = 40

# Ключи, которые ffmpeg пишет в канал -progress. В хвост лога они не идут:
# иначе к моменту ошибки там остался бы только счётчик кадров.
_PROGRESS_KEYS = frozenset((
    "frame", "fps", "stream_0_0_q", "bitrate", "total_size", "out_time_us",
    "out_time_ms", "out_time", "dup_frames", "drop_frames", "speed", "progress",
))
_TIME_RE = re.compile(r"out_time_(?:ms|us)=(\d+)")


def format_exit_code(code) -> str:
    """Код возврата так, как его поймёт человек: -22, а не 4294967274."""
    # Windows hands me exit codes as unsigned 32-bit numbers. ffmpeg's AVERROR
    # values are negative ints; crashes are NTSTATUS codes, readable only in hex.
    if not isinstance(code, int) or code < 2 ** 31:
        return str(code)
    if 0xC0000000 <= code <= 0xC0FFFFFF:
        return f"0x{code:08X}"
    return str(code - 2 ** 32)


class FFmpegError(RuntimeError):
    """ffmpeg завершился с ошибкой; tail — последние строки его вывода."""

    def __init__(self, returncode: int, input_name: str, tail: List[str]):
        self.returncode = returncode
        self.code_text = format_exit_code(returncode)
        self.input_name = input_name
        self.tail = list(tail)
        details = "\n".join(self.tail[-15:])
        super().__init__(f"FFmpeg exited with code {self.code_text} on '{input_name}'"
                         + (f":\n{details}" if details else ""))


class EmptyOutputError(RuntimeError):
    """ffmpeg ended without an error but wrote no video; text already translated."""

    @property
    def user_message(self) -> str:
        return str(self)


class UnsupportedFormatError(ValueError):
    """Файл не того формата, который здесь годится; текст уже переведён."""

    @property
    def user_message(self) -> str:
        return str(self)


def _hidden_window_flags():
    if platform.system() != "Windows":
        return 0, None
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = subprocess.SW_HIDE
    return subprocess.CREATE_NO_WINDOW, startupinfo


@contextmanager
def subtitle_workdir(srt_path: Optional[str]):
    """Yields (folder, name) of a copy of the subtitles, or (None, None).

    The subtitle path goes into the filter graph, where an apostrophe, a comma
    or a colon mean something. I copy the file under a neutral name and run
    ffmpeg inside that folder, so neither the profile path (O'Brien) nor the
    file name ever reaches the graph.
    """
    if not srt_path:
        yield None, None
        return
    ext = os.path.splitext(srt_path)[1].lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,5}", ext):
        ext = ".srt"
    work_dir = make_temp_dir("reelsmaker_subs_")
    try:
        name = "subs" + ext
        shutil.copyfile(srt_path, os.path.join(work_dir, name))
        yield work_dir, name
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def run_ffmpeg(cmd: List[str], input_file_for_log: str = "input", duration: float = 0,
               progress_callback: Optional[Callable[[int], None]] = None,
               cancel_token: Optional[CancelToken] = None, cwd: Optional[str] = None):
    if not FFMPEG_PATH_EFFECTIVE:
        raise FileNotFoundError("FFmpeg executable not found. Cannot run command.")
    if cancel_token:
        cancel_token.raise_if_cancelled()

    creationflags, startupinfo = _hidden_window_flags()
    final_cmd = [FFMPEG_PATH_EFFECTIVE]
    if "-loglevel" not in cmd:
        # Предупреждения оставляем: по ним видно, что не так с исходником.
        final_cmd.extend(["-loglevel", "warning"])
    final_cmd.append("-nostats")
    if progress_callback:
        final_cmd.extend(["-progress", "pipe:1"])
    if "-hide_banner" not in cmd:
        final_cmd.append("-hide_banner")
    final_cmd.extend(cmd)
    input_name = os.path.basename(input_file_for_log)
    logging.info("Running FFmpeg command: %s", ' '.join(shlex.quote(str(c)) for c in final_cmd))

    try:
        process = subprocess.Popen(
            final_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, text=True, encoding='utf-8', errors='replace',
            creationflags=creationflags, startupinfo=startupinfo, bufsize=1,
            cwd=cwd or os.path.dirname(FFMPEG_PATH_EFFECTIVE))
    except FileNotFoundError:
        raise FileNotFoundError(
            f"FFmpeg executable not found at '{FFMPEG_PATH_EFFECTIVE}'. "
            "Please ensure FFmpeg is installed and accessible.")

    tail = deque(maxlen=LOG_TAIL_LINES)
    with tracked(cancel_token, process):
        for line in process.stdout:
            line = line.strip()
            if not line:
                continue
            key = line.split("=", 1)[0] if "=" in line else None
            if key in _PROGRESS_KEYS:
                if progress_callback and duration > 0:
                    match = _TIME_RE.match(line)
                    if match:
                        # out_time_ms у ffmpeg исторически в микросекундах.
                        progress_callback(min(100, int(int(match.group(1)) / (duration * 1e6) * 100)))
                continue
            tail.append(line)
            logging.debug("FFmpeg: %s", line)
        process.stdout.close()
        return_code = process.wait()

    if return_code != 0:
        # With code 0 the file is complete even if Stop came at the last
        # moment, and I must not report it as an interrupted one.
        if cancel_token and cancel_token.cancelled:
            raise Cancelled()
        raise FFmpegError(return_code, input_name, list(tail))
    logging.info("FFmpeg successfully processed '%s'", input_name)


# ==============================================================================
# ИСПРАВЛЕННАЯ ВЕРСИЯ ФУНКЦИИ
# ==============================================================================
def detect_crop_dimensions(path: str, cancel_token: Optional[CancelToken] = None) -> Optional[str]:
    """
    Определяет размеры обрезки, используя FFMPEG (а не FFPROBE), что является
    правильным подходом для применения видеофильтров.
    """
    logging.info(f"Detecting crop dimensions for {os.path.basename(path)} using ffmpeg...")

    if not FFMPEG_PATH_EFFECTIVE:
        error_msg = "FFmpeg executable not found. Cannot perform crop detection."
        logging.error(error_msg)
        raise FileNotFoundError(error_msg)

    try:
        # Используем FFMPEG, пропускаем первые 5 секунд (чтобы избежать титров)
        # и анализируем следующие 10 секунд. Это надежно и быстро.
        cmd = [
            FFMPEG_PATH_EFFECTIVE,
            "-hide_banner",
            "-ss", "5",
            "-t", "10",
            *PROTOCOL_ARGS,
            "-i", path,
            "-vf", "cropdetect=limit=24:round=16",
            "-an",
            "-f", "null",
            "-"
        ]

        # Результат cropdetect пишется в stderr.
        # Флаги скрытия обязательны: без них на каждое обновление
        # предпросмотра поверх окна мигает консоль.
        creationflags = 0
        startupinfo = None
        if platform.system() == "Windows":
            creationflags = subprocess.CREATE_NO_WINDOW
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = subprocess.SW_HIDE
        process = subprocess.Popen(
            cmd,
            stderr=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding='utf-8',
            errors='replace',
            creationflags=creationflags,
            startupinfo=startupinfo
        )
        with tracked(cancel_token, process):
            try:
                _, stderr_output = process.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise
        if cancel_token and cancel_token.cancelled:
            return None

        # Ищем последнюю строку с результатом
        crop_lines = [line for line in stderr_output.split('\n') if 'crop=' in line]

        if not crop_lines:
            logging.warning(f"cropdetect found no crop values for {os.path.basename(path)}")
            return None

        last_crop_line = crop_lines[-1]
        crop_match = re.search(r'crop=(\d+:\d+:\d+:\d+)', last_crop_line)

        if crop_match:
            crop_params = crop_match.group(1)
            logging.info(f"Successfully detected crop dimensions: crop={crop_params}")
            return f"crop={crop_params}"  # Возвращаем готовую часть фильтра

        return None

    except Exception as e:
        logging.error(f"An error occurred during crop detection for {os.path.basename(path)}: {e}")
        return None


# ==============================================================================
# КОНЕЦ ИСПРАВЛЕННОЙ ВЕРСИИ ФУНКЦИИ
# ==============================================================================


def _ffprobe(path: str, *arguments: str, timeout: float = PROBE_TIMEOUT,
             cancel_token: Optional[CancelToken] = None) -> subprocess.CompletedProcess:
    if cancel_token:
        cancel_token.raise_if_cancelled()
    creationflags, startupinfo = _hidden_window_flags()
    process = subprocess.Popen(
        [FFPROBE_PATH_EFFECTIVE, "-v", "error", *PROTOCOL_ARGS, *arguments, os.path.abspath(path)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
        text=True, encoding='utf-8', errors='replace', creationflags=creationflags, startupinfo=startupinfo)
    with tracked(cancel_token, process):
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise
    if cancel_token:
        cancel_token.raise_if_cancelled()
    return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)


class MediaInfo(NamedTuple):
    format_name: str
    duration: float
    has_audio: bool
    has_video: bool = True


_probe_cache = OrderedDict()
_probe_lock = threading.Lock()


def probe_media(path: str, cancel_token: Optional[CancelToken] = None) -> MediaInfo:
    # Starting ffprobe costs up to a second on a busy machine, and one file is
    # asked about several times on its way through the batch.
    path = os.path.abspath(path)
    try:
        stat = os.stat(path)
        version = stat.st_mtime_ns, stat.st_size
    except OSError:
        version = 0, 0
    key = (path, *version)
    with _probe_lock:
        info = _probe_cache.get(key)
    if info is None:
        info = _probe_media(path, cancel_token)
        with _probe_lock:
            _probe_cache[key] = info
            while len(_probe_cache) > 256:
                _probe_cache.popitem(last=False)
    return info


def _probe_media(path: str, cancel_token: Optional[CancelToken]) -> MediaInfo:
    name = os.path.basename(path)
    # I wait long only where Stop can cut it short; a preview gives up early.
    for timeout in (PROBE_TIMEOUT, PROBE_RETRY_TIMEOUT) if cancel_token else (PROBE_TIMEOUT,):
        try:
            result = _ffprobe(path, "-show_entries", "format=format_name,duration:stream=codec_type",
                              "-of", "json", timeout=timeout, cancel_token=cancel_token)
            break
        except subprocess.TimeoutExpired:
            logger.warning("ffprobe gave no answer on '%s' in %s s", name, timeout)
    else:
        raise FFmpegError(1, name, [f"ffprobe: no answer in {timeout} s"])
    if result.returncode != 0:
        raise FFmpegError(result.returncode, name, [s.strip() for s in result.stderr.splitlines() if s.strip()])
    data = json.loads(result.stdout)
    container = data.get("format", {})
    try:
        duration = float(container.get("duration", 0))
    except ValueError:
        duration = 0.0
    kinds = {stream.get("codec_type") for stream in data.get("streams", [])}
    return MediaInfo(container.get("format_name", ""), duration, "audio" in kinds, "video" in kinds)


def check_input_format(path: str, cancel_token: Optional[CancelToken] = None):
    """Бросает ошибку, если файл не видео: например, плейлист с именем .mp4.

    ffmpeg goes by the content, not by the extension: a concat script named
    .mp4 would quietly pull in other videos that lie next to it.
    """
    if not FFPROBE_PATH_EFFECTIVE:
        return
    format_name = probe_media(path, cancel_token).format_name
    if not SUPPORTED_FORMATS.intersection(format_name.split(",")):
        raise UnsupportedFormatError(tr("error.unsupported_format", format=format_name or "?"))


def check_output_has_video(path: str):
    """Raises EmptyOutputError if a finished render holds no video frames.

    A silent ffprobe (missing, hung, odd answer) never counts against the
    file: a render that took an hour is not thrown away on a doubt.
    """
    if not FFPROBE_PATH_EFFECTIVE:
        return
    try:
        info = _probe_media(path, None)
    except Exception as error:
        logger.warning("Cannot check the finished file %s: %s", path, error)
        return
    if not info.has_video or info.duration <= 0:
        raise EmptyOutputError(tr("error.empty_output"))


def check_extra_input(path: Optional[str], cancel_token: Optional[CancelToken] = None):
    """Бросает ошибку, если баннер или музыка — плейлист либо не открываются."""
    if not FFPROBE_PATH_EFFECTIVE or not path or not os.path.exists(path):
        return
    try:
        # ffmpeg 8 no longer recognises HLS under a foreign extension and then
        # fails as if the picture were broken, hence my own look at the start.
        with open(path, "rb") as handle:
            reason = "hls" if handle.read(7) == b"#EXTM3U" else probe_media(path, cancel_token).format_name
        if not PLAYLIST_FORMATS.intersection(reason.split(",")):
            return
    except FFmpegError as error:
        # ffprobe opens a playlist the way ffmpeg does, so it may also stumble
        # on what is inside: a network address, a missing segment.
        reason = error.tail[-1].replace(f"{path}: ", "") if error.tail else error.code_text
    raise UnsupportedFormatError(tr("error.unsupported_extra", name=os.path.basename(path), reason=reason))


def get_video_dimensions(path: str) -> Tuple[int, int]:
    if not FFPROBE_PATH_EFFECTIVE:
        logging.warning("ffprobe not found, cannot get video dimensions.")
        return 0, 0
    try:
        result = _ffprobe(path, "-select_streams", "v:0", "-show_entries", "stream=width,height",
                          "-of", "csv=s=x:p=0")
        result.check_returncode()
        width, height = result.stdout.strip().split('x')
        return int(width), int(height)
    except Exception as e:
        logging.error(f"Cannot get dimensions of '{os.path.basename(path)}': {e}")
        return 0, 0


def get_video_duration(path: str) -> float:
    if not FFPROBE_PATH_EFFECTIVE:
        logging.warning("ffprobe not found, cannot get video duration.")
        return 0.0
    try:
        return probe_media(path).duration
    except Exception:
        return 0.0


def has_audio_stream(path: str) -> bool:
    """Есть ли в файле звуковая дорожка. При сбое проверки считаем, что есть."""
    if not FFPROBE_PATH_EFFECTIVE:
        return True
    try:
        return probe_media(path).has_audio
    except Exception as e:
        logger.warning(f"Audio probe failed for {os.path.basename(path)}: {e}")
        return True


def probe_encoder(codec: str, timeout: int = 20) -> bool:
    """Проверяет, что кодировщик реально работает на этой машине.

    Списку `ffmpeg -encoders` доверять нельзя: сборки содержат nvenc, qsv и amf
    одновременно, независимо от установленного железа. Единственный надёжный
    признак — попытка закодировать кадр.
    """
    if not FFMPEG_PATH_EFFECTIVE:
        return False
    cmd = [
        FFMPEG_PATH_EFFECTIVE, "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=black:s=256x256:d=0.1",
        "-frames:v", "1", "-c:v", codec, "-f", "null", "-",
    ]
    try:
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        result = subprocess.run(
            cmd, capture_output=True, timeout=timeout,
            stdin=subprocess.DEVNULL, creationflags=creationflags)
        return result.returncode == 0
    except Exception as e:
        logger.warning(f"Encoder probe failed for {codec}: {e}")
        return False


def detect_available_codecs(codecs: Dict[str, str]) -> Dict[str, bool]:
    """Отображение "название в интерфейсе -> доступен ли кодировщик"."""
    availability = {}
    for label, codec in codecs.items():
        availability[label] = probe_encoder(codec)
        logger.info(f"Encoder {codec}: {'available' if availability[label] else 'unavailable'}")
    return availability


def user_presets_dir() -> str:
    """Папка, куда человек кладёт свои залипалки.

    Отдельная от поставочной: та лежит внутри установленной программы и
    очищается при обновлении, а сюда можно складывать своё надолго.
    """
    from .path_utils import user_data_dir
    return os.path.join(user_data_dir(), 'presets')


def list_filler_presets() -> List[str]:
    """Фоновые ролики: и поставочные, и добавленные человеком."""
    found = []
    for folder in (resource_path(PRESETS_DIR), user_presets_dir()):
        if not os.path.isdir(folder):
            continue
        found.extend(
            os.path.join(folder, name)
            for name in os.listdir(folder)
            if os.path.splitext(name)[1].lower() in VIDEO_EXTENSIONS
        )
    return sorted(found, key=lambda path: os.path.basename(path).lower())


def pick_random_filler() -> Optional[str]:
    """Случайный фоновый ролик или None, если библиотека пуста."""
    presets = list_filler_presets()
    return random.choice(presets) if presets else None


def build_uniquify_plan(in_path: str, methods: Optional[Dict] = None) -> Dict:
    """Разыгрывает незаметные изменения для одного файла.

    Отобраны те, что подтверждаются не только советами в блогах:

    * сдвиг тона и темпа — единственное, про что в исследованиях прямо
      сказано, что отпечаток звука их не переносит;
    * срез начала и конца сдвигает временную нарезку целиком;
    * перекодирование со своим качеством и своей группой кадров меняет
      каждый байт файла.

    Отражение, поворот и цветокоррекция сюда не входят намеренно: модели
    поиска копий обучают на этих же преобразованиях, то есть они по замыслу
    ничего не меняют в описателе. Они остались отдельными фильтрами — на
    случай, когда нужен именно вид, а не уникальность.

    Начало режем не глубже 0.4 с: первая секунда держит зрителя, и ради
    уникальности терять её нельзя.
    """
    on = methods or {}

    def enabled(name, default=True):
        return on.get(name, default)

    return {
        'head': round(random.uniform(0.10, 0.40), 3) if enabled('trim') else 0.0,
        'tail': round(random.uniform(0.15, 0.60), 3) if enabled('trim') else 0.0,
        'pitch': round(random.uniform(0.994, 1.006), 4) if enabled('pitch') else 1.0,
        'speed': round(random.uniform(0.97, 1.03), 4) if enabled('speed', False) else 1.0,
        'crf': random.randint(19, 23) if enabled('encode') else 24,
        'gop': random.choice([48, 50, 60, 72, 75]) if enabled('encode') else 0,
    }


def process_single(
        in_path: str,
        out_path: str,
        filters: List[str],
        zoom_p: int,
        speed_p: int,
        overlay_file: Optional[str],
        overlay_pos: str,
        output_format: str,
        blur_background: bool,
        mute_audio: bool = False,
        strip_metadata: bool = False,
        codec: str = "libx264",
        srt_path: Optional[str] = None,
        subtitle_style: Optional[Dict] = None,
        crop_filter: Optional[str] = None,
        overlay_audio_path: Optional[str] = None,
        original_volume: float = 1.0,
        overlay_volume: float = 1.0,
        filler_path: Optional[str] = None,
        split_content_height: int = 1080,
        content_on_top: bool = True,
        uniquify: bool = False,
        uniquify_methods: Optional[Dict] = None,
        progress_callback: Optional[Callable[[int], None]] = None,
        cancel_token: Optional[CancelToken] = None,
        face_keypoints: Optional[List] = None,
):
    # Значения разыгрываются на каждый файл заново. Постоянный набор правок
    # сам становится приметой: по ней вычисляли партии роликов из телеграм-ботов.
    unique = build_uniquify_plan(in_path, uniquify_methods) if uniquify else None
    # ffmpeg runs in the subtitle folder, so every other path must be absolute.
    in_path, out_path, overlay_file, overlay_audio_path, filler_path = (
        _absolute(p) for p in (in_path, out_path, overlay_file, overlay_audio_path, filler_path))
    check_input_format(in_path, cancel_token)
    if filler_path and os.path.exists(filler_path):
        check_input_format(filler_path, cancel_token)
    check_extra_input(overlay_file, cancel_token)
    check_extra_input(overlay_audio_path, cancel_token)
    duration = get_video_duration(in_path)
    with subtitle_workdir(srt_path) as (work_dir, subtitle_name):
        cmd = build_render_command(
            in_path, out_path,
            filter_templates=resolve_filter_templates(filters),
            zoom_factor=zoom_p / 100.0,
            speed_factor=speed_p / 100.0,
            overlay_file=overlay_file,
            overlay_pos=overlay_pos,
            output_format=output_format,
            blur_background=blur_background,
            mute_audio=mute_audio,
            strip_metadata=strip_metadata,
            codec=codec,
            subtitle_filter=build_subtitle_filter(subtitle_name, subtitle_style) if subtitle_name else None,
            crop_filter=crop_filter,
            overlay_audio_path=overlay_audio_path,
            original_volume=original_volume,
            overlay_volume=overlay_volume,
            filler_path=filler_path,
            split_content_height=split_content_height,
            content_on_top=content_on_top,
            unique=unique,
            source_duration=duration,
            has_audio=has_audio_stream(in_path),
            face_keypoints=face_keypoints,
        )
        # Прогресс считается по времени выходного файла, а скорость его меняет.
        output_duration = duration / (speed_p / 100.0) if speed_p > 0 else duration
        run_ffmpeg(cmd, input_file_for_log=in_path, duration=output_duration,
                   progress_callback=progress_callback, cancel_token=cancel_token, cwd=work_dir)


def _absolute(path: Optional[str]) -> Optional[str]:
    return os.path.abspath(path) if path else path


def generate_preview(
        in_path: str,
        out_path: str,
        filters: List[str],
        zoom_p: int,
        overlay_file: Optional[str],
        overlay_pos: str,
        output_format: str,
        blur_background: bool,
        crop_filter: Optional[str] = None,
        filler_path: Optional[str] = None,
        split_content_height: int = 1080,
        content_on_top: bool = True,
        srt_path: Optional[str] = None,
        subtitle_style: Optional[Dict] = None,
        face_crop: bool = False,
):
    in_path, out_path, overlay_file, filler_path = (
        _absolute(p) for p in (in_path, out_path, overlay_file, filler_path))
    check_input_format(in_path)
    if filler_path and os.path.exists(filler_path):
        check_input_format(filler_path)
    check_extra_input(overlay_file)
    duration = get_video_duration(in_path)
    is_gif_input = in_path.lower().endswith('.gif')
    seek = duration / 2 if duration > 0 and not is_gif_input else 0
    face_keypoints = None
    if face_crop and output_format == REELS_FORMAT_NAME and not is_gif_input and not filler_path:
        # Для кадра хватает секунды вокруг него: весь ролик ради предпросмотра
        # не просматриваем.
        face_keypoints = detect_face_track(
            in_path, FFMPEG_PATH_EFFECTIVE, os.path.dirname(os.path.abspath(out_path)),
            crop_filter=crop_filter, start=seek, duration=1.0)
    with subtitle_workdir(srt_path) as (work_dir, subtitle_name):
        cmd = build_preview_command(
            in_path, out_path,
            filter_templates=resolve_filter_templates(filters, preview=True),
            zoom_factor=zoom_p / 100.0,
            overlay_file=overlay_file,
            overlay_pos=overlay_pos,
            output_format=output_format,
            blur_background=blur_background,
            crop_filter=crop_filter,
            filler_path=filler_path,
            split_content_height=split_content_height,
            content_on_top=content_on_top,
            seek_seconds=seek,
            subtitle_filter=build_subtitle_filter(subtitle_name, subtitle_style) if subtitle_name else None,
            face_keypoints=face_keypoints,
        )
        run_ffmpeg(cmd, input_file_for_log=in_path, cwd=work_dir)

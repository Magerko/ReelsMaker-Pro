# C:\Users\27030\Desktop\RLS\utils\ffmpeg_utils.py

import os
import subprocess
import random
import platform
import shlex
import shutil
import re
from typing import List, Optional, Tuple, Dict, Callable
import logging

from .constants import FFMPEG_EXE_PATH, PRESETS_DIR, VIDEO_EXTENSIONS
from .filter_graph import (
    build_preview_command, build_render_command, build_subtitle_filter,
    resolve_filter_templates,
)
from .path_utils import resource_path

logger = logging.getLogger(__name__)


def find_executable(base_path, exe_name):
    if os.path.exists(base_path):
        return base_path

    logging.info(f"Info: Executable not found at '{base_path}'. Trying system PATH for '{exe_name}'...")
    exe_in_path = shutil.which(exe_name)
    if exe_in_path:
        logging.info(f"Info: Using '{exe_name}' found in system PATH: {exe_in_path}")
        return exe_in_path

    logging.warning(f"Warning: '{exe_name}' not found at '{base_path}' or in system PATH.")
    return None


FFMPEG_PATH_BASE = resource_path(FFMPEG_EXE_PATH)
# ИСПРАВЛЕНО: Убран лишний .replace(), который ломал путь
FFPROBE_PATH_BASE = FFMPEG_PATH_BASE.replace("ffmpeg.exe", "ffprobe.exe")

FFMPEG_PATH_EFFECTIVE = find_executable(FFMPEG_PATH_BASE, "ffmpeg")
FFPROBE_PATH_EFFECTIVE = find_executable(FFPROBE_PATH_BASE, "ffprobe")


def run_ffmpeg(cmd: List[str], input_file_for_log: str = "input", duration: float = 0,
               progress_callback: Optional[Callable[[int], None]] = None):
    if not FFMPEG_PATH_EFFECTIVE:
        raise FileNotFoundError("FFmpeg executable not found. Cannot run command.")

    creationflags = 0
    startupinfo = None
    if platform.system() == "Windows":
        creationflags = subprocess.CREATE_NO_WINDOW
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE

    final_cmd = [FFMPEG_PATH_EFFECTIVE]

    if "-loglevel" not in cmd:
        final_cmd.extend(["-loglevel", "debug"])
    if progress_callback:
        final_cmd.extend(["-progress", "pipe:1"])
    if "-hide_banner" not in cmd:
        final_cmd.append("-hide_banner")
    final_cmd.extend(cmd)
    command_for_log = ' '.join(shlex.quote(str(c)) for c in final_cmd)
    logging.info(f"Running FFmpeg command: {command_for_log}")
    try:
        process_cwd = os.path.dirname(FFMPEG_PATH_EFFECTIVE)

        process = subprocess.Popen(
            final_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding='utf-8', errors='replace',
            creationflags=creationflags, startupinfo=startupinfo, bufsize=1,
            cwd=process_cwd
        )
        output_lines = []
        time_regex = re.compile(r"out_time_ms=(\d+)")
        while True:
            line = process.stdout.readline()
            if not line: break
            line = line.strip()
            if line:
                logging.debug(f"FFmpeg: {line}")
                output_lines.append(line)
                if progress_callback and duration > 0 and line.startswith("out_time_ms"):
                    match = time_regex.search(line)
                    if match:
                        elapsed_ms = int(match.group(1))
                        progress = int((elapsed_ms / (duration * 1000000)) * 100)
                        progress_callback(min(progress, 100))
        process.stdout.close()
        return_code = process.wait()
        if return_code != 0:
            raise subprocess.CalledProcessError(return_code, final_cmd, output="\n".join(output_lines),
                                                stderr="\n".join(output_lines))
        logging.info(f"FFmpeg successfully processed '{os.path.basename(input_file_for_log)}'")
    except FileNotFoundError:
        raise FileNotFoundError(
            f"FFmpeg executable not found at '{FFMPEG_PATH_EFFECTIVE}'. Please ensure FFmpeg is installed and accessible.")
    except Exception as e:
        raise RuntimeError(
            f"An error occurred while running FFmpeg for file '{os.path.basename(input_file_for_log)}': {e}")


# ==============================================================================
# ИСПРАВЛЕННАЯ ВЕРСИЯ ФУНКЦИИ
# ==============================================================================
def detect_crop_dimensions(path: str) -> Optional[str]:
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
            text=True,
            encoding='utf-8',
            errors='replace',
            creationflags=creationflags,
            startupinfo=startupinfo
        )
        _, stderr_output = process.communicate(timeout=60)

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


def get_video_dimensions(path: str) -> Tuple[int, int]:
    if not FFPROBE_PATH_EFFECTIVE:
        logging.warning("ffprobe not found, cannot get video dimensions.")
        return 0, 0

    cmd = [FFPROBE_PATH_EFFECTIVE, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
           "-of", "csv=s=x:p=0", path]
    try:
        creationflags = 0;
        startupinfo = None
        if platform.system() == "Windows": creationflags = subprocess.CREATE_NO_WINDOW; startupinfo = subprocess.STARTUPINFO(); startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW; startupinfo.wShowWindow = subprocess.SW_HIDE

        process_cwd = os.path.dirname(FFPROBE_PATH_EFFECTIVE)

        result = subprocess.run(cmd, capture_output=True, text=True, check=True, encoding='utf-8', errors='replace',
                                creationflags=creationflags, startupinfo=startupinfo, cwd=process_cwd)
        dims = result.stdout.strip().split('x')
        if len(dims) == 2:
            return int(dims[0]), int(dims[1])
        else:
            logging.warning(
                f"Warning: Could not parse dimensions from ffprobe output: '{result.stdout.strip()}' for file '{os.path.basename(path)}'");
            return 0, 0
    except subprocess.CalledProcessError as e:
        logging.error(f"Error running ffprobe for '{os.path.basename(path)}': {e.stderr.strip()}");
        return 0, 0
    except FileNotFoundError:
        logging.error(f"Error: ffprobe executable not found at '{FFPROBE_PATH_EFFECTIVE}'.");
        return 0, 0
    except Exception as e:
        logging.error(f"Unexpected error getting dimensions for '{os.path.basename(path)}': {e}");
        return 0, 0


def get_video_duration(path: str) -> float:
    if not FFPROBE_PATH_EFFECTIVE:
        logging.warning("ffprobe not found, cannot get video duration.")
        return 0.0

    cmd = [FFPROBE_PATH_EFFECTIVE, "-v", "error", "-show_entries", "format=duration", "-of",
           "default=noprint_wrappers=1:nokey=1", path]
    try:
        creationflags = 0;
        startupinfo = None
        if platform.system() == "Windows": creationflags = subprocess.CREATE_NO_WINDOW; startupinfo = subprocess.STARTUPINFO(); startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW; startupinfo.wShowWindow = subprocess.SW_HIDE

        process_cwd = os.path.dirname(FFPROBE_PATH_EFFECTIVE)

        result = subprocess.run(cmd, capture_output=True, text=True, check=True, encoding='utf-8', errors='replace',
                                creationflags=creationflags, startupinfo=startupinfo, cwd=process_cwd)
        return float(result.stdout.strip())
    except Exception:
        return 0.0


def has_audio_stream(path: str) -> bool:
    """Есть ли в файле звуковая дорожка. При сбое проверки считаем, что есть."""
    if not FFPROBE_PATH_EFFECTIVE:
        return True
    cmd = [FFPROBE_PATH_EFFECTIVE, "-v", "error", "-select_streams", "a",
           "-show_entries", "stream=index", "-of", "csv=p=0", path]
    try:
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30,
                                stdin=subprocess.DEVNULL, creationflags=creationflags)
        if result.returncode != 0:
            return True
        return bool(result.stdout.strip())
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
):
    # Значения разыгрываются на каждый файл заново. Постоянный набор правок
    # сам становится приметой: по ней вычисляли партии роликов из телеграм-ботов.
    unique = build_uniquify_plan(in_path, uniquify_methods) if uniquify else None
    duration = get_video_duration(in_path)
    subtitle_filter = (build_subtitle_filter(srt_path, subtitle_style)
                       if srt_path and subtitle_style else None)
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
        subtitle_filter=subtitle_filter,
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
    )
    run_ffmpeg(cmd, input_file_for_log=in_path, duration=duration, progress_callback=progress_callback)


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
        content_on_top: bool = True
):
    duration = get_video_duration(in_path)
    is_gif_input = in_path.lower().endswith('.gif')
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
        seek_seconds=duration / 2 if duration > 0 and not is_gif_input else 0,
    )
    run_ffmpeg(cmd, input_file_for_log=in_path)

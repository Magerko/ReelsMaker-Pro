from PyQt5.QtCore import QThread, pyqtSignal
import logging
import os
import random
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from itertools import chain, count
from typing import Dict, Iterator, List, Optional, Set
from uuid import uuid4

from utils import ffmpeg_utils
from utils.cancel import CancelToken, Cancelled
from utils.constants import RANDOM_FILLER, ORIGINAL_FORMAT, REELS_FORMAT_NAME
from utils.face_crop import detect_face_track
from utils.ffmpeg_utils import (
    check_input_format, check_output_has_video, detect_crop_dimensions, get_video_duration, has_audio_stream, pick_random_filler,
    process_single,
)
from utils.file_utils import make_temp_dir, rename_new
from utils.i18n import tr
from utils.subtitle_style import write_highlight_ass
from utils.subtitle_utils import extract_audio, generate_srt_from_whisper
from workers.report import BatchProgress, BatchReport, FileFailure, describe_error

logger = logging.getLogger(__name__)

# A player, an antivirus or a cloud client may hold a fresh file for a moment.
RENAME_DELAYS = (0.2, 0.3, 0.5, 1.0, 1.5, 1.5)


def output_path_for(in_path: str, out_dir: str, output_format: str) -> str:
    name_part, _ = os.path.splitext(os.path.basename(in_path))
    suffix = "_processed" if output_format == ORIGINAL_FORMAT else "_reels"
    out_path = os.path.join(out_dir, f"{name_part}{suffix}.mp4")
    if os.path.abspath(in_path) == os.path.abspath(out_path):
        out_path = os.path.join(out_dir, f"{name_part}{suffix}_output.mp4")
    return out_path


def partial_path_for(out_path: str) -> str:
    # Random, because a second copy of the program may be rendering into the
    # same folder under the same name right now.
    stem, ext = os.path.splitext(out_path)
    return f"{stem}.{uuid4().hex[:8]}.part{ext}"


def numbered_paths(path: str) -> Iterator[str]:
    stem, ext = os.path.splitext(path)
    yield path
    for number in count(2):
        yield f"{stem}_{number}{ext}"


def plan_output_paths(files: List[str], out_dir: str, output_format: str) -> List[str]:
    """Distinct output names for the whole batch, decided before it starts.

    day1/clip.mp4 and day2/clip.mp4 (or clip.mp4 and clip.mov) used to write
    to the same file. I never pick a name that already exists in the output
    folder either: a result of an earlier run stays untouched. The plan books
    nothing: another copy of the program may still take a name, see _publish.
    """
    taken = set()
    plan = []
    for path in files:
        candidate = next(
            name for name in numbered_paths(output_path_for(path, out_dir, output_format))
            if os.path.normcase(name) not in taken and not os.path.exists(name))
        taken.add(os.path.normcase(candidate))
        plan.append(candidate)
    return plan


@dataclass
class Prepared:
    """То, что готовится к рендеру заранее, пока рендерится предыдущий файл."""
    crop_filter: Optional[str] = None
    srt_path: Optional[str] = None
    face_keypoints: Optional[list] = None
    temp_files: List[str] = field(default_factory=list)
    note: Optional[str] = None

    def cleanup(self):
        for path in self.temp_files:
            try:
                if os.path.exists(path):
                    os.remove(path)
            except OSError as error:
                logger.warning("Cannot remove temp file %s: %s", path, error)


class Worker(QThread):
    progress = pyqtSignal(int, int)  # обработано файлов, всего
    batch_progress = pyqtSignal(int)  # общий процент пакета
    status_update = pyqtSignal(str)  # строка о текущем файле
    file_failed = pyqtSignal(str, str)  # имя файла, причина
    batch_finished = pyqtSignal(object)  # BatchReport

    def __init__(
            self,
            files: List[str],
            filters: List[str],
            zoom_mode: str,
            zoom_static: int,
            zoom_min: int,
            zoom_max: int,
            speed_mode: str,
            speed_static: int,
            speed_min: int,
            speed_max: int,
            overlay_file: Optional[str],
            overlay_pos: str,
            out_dir: str,
            mute_audio: bool,
            output_format: str,
            blur_background: bool,
            strip_metadata: bool,
            codec: str,
            subtitle_settings: Dict,
            auto_crop: bool,
            overlay_audio: Optional[str],
            original_volume: int,
            overlay_volume: int,
            filler_path: Optional[str] = None,
            split_content_height: int = 1080,
            content_on_top: bool = True,
            uniquify: bool = False,
            uniquify_methods: dict = None,
            face_crop: bool = False,
    ):
        super().__init__()
        self.files = list(files)
        self.filters = list(filters)
        self.zoom_mode = zoom_mode
        self.zoom_static = zoom_static
        self.zoom_min = zoom_min
        self.zoom_max = zoom_max
        self.speed_mode = speed_mode
        self.speed_static = speed_static
        self.speed_min = speed_min
        self.speed_max = speed_max
        self.overlay_file = overlay_file
        self.overlay_pos = overlay_pos
        self.out_dir = out_dir
        self.mute_audio = mute_audio
        self.output_format = output_format
        self.blur_background = blur_background
        self.strip_metadata = strip_metadata
        self.codec = codec
        self.subtitle_settings = subtitle_settings
        self.auto_crop = auto_crop
        self.overlay_audio = overlay_audio
        self.original_volume = original_volume / 100.0
        self.overlay_volume = overlay_volume / 100.0
        self.filler_path = filler_path
        self.split_content_height = split_content_height
        self.content_on_top = content_on_top
        self.uniquify = uniquify
        self.uniquify_methods = uniquify_methods or {}
        self.face_crop = face_crop
        self.output_paths = []
        self._cancel = CancelToken()
        self._temp_dir = None
        self._progress = None
        self._status_lock = threading.Lock()
        self._render_line = ""
        self._prepare_line = ""

    def pick_zoom(self) -> int:
        if self.zoom_mode == 'dynamic' and self.zoom_max >= self.zoom_min:
            return random.randint(self.zoom_min, self.zoom_max)
        return self.zoom_static

    def pick_speed(self) -> int:
        if self.speed_mode == 'dynamic' and self.speed_max >= self.speed_min:
            return random.randint(self.speed_min, self.speed_max)
        return self.speed_static

    def stop(self):
        """Прерывает текущий ffmpeg и распознавание, а не только следующий файл."""
        logger.info("Worker stop requested.")
        self._cancel.cancel()

    @property
    def is_stopping(self) -> bool:
        return self._cancel.cancelled

    # --- статус ------------------------------------------------------------

    def _emit_status(self, render_line=None, prepare_line=None):
        with self._status_lock:
            if render_line is not None:
                self._render_line = render_line
            if prepare_line is not None:
                self._prepare_line = prepare_line
            text = self._render_line
            if self._prepare_line:
                text = f"{text}  ·  {self._prepare_line}" if text else self._prepare_line
        self.status_update.emit(text)

    def _emit_progress(self):
        self.batch_progress.emit(self._progress.percent())

    def _uses_transcription(self) -> bool:
        return self.subtitle_settings.get("mode") == "whisper"

    def _uses_face_crop(self, path: str) -> bool:
        # Разделённый экран и GIF кадрируются по-своему; лицо ищем только для
        # обычного кадра 9:16 из видео.
        return (self.face_crop and self.output_format == REELS_FORMAT_NAME and not self.filler_path
                and not path.lower().endswith('.gif'))

    def _track_face(self, index: int, prepared: Prepared):
        total = len(self.files)

        def on_progress(percent):
            self._emit_status(prepare_line=tr("status.face_track", index=index + 1, total=total,
                                              percent=percent))

        on_progress(0)
        try:
            prepared.face_keypoints = detect_face_track(
                self.files[index], ffmpeg_utils.FFMPEG_PATH_EFFECTIVE, self._temp_dir,
                crop_filter=prepared.crop_filter, duration=get_video_duration(self.files[index]),
                progress_callback=on_progress, cancel_token=self._cancel)
        except Cancelled:
            raise
        except Exception as error:
            # Без лица кадр просто останется по центру — это не повод терять файл.
            logger.warning("Face tracking failed for %s: %s", self.files[index], error)
        if not prepared.face_keypoints:
            logger.info("No face track for %s, cropping at the center", self.files[index])
            prepared.face_keypoints = [(0.0, 0.5)]

    # --- подготовка (идёт параллельно с рендером предыдущего файла) ---------

    def _prepare(self, index: int) -> Prepared:
        token = self._cancel
        token.raise_if_cancelled()
        path = self.files[index]
        total = len(self.files)
        prepared = Prepared()
        try:
            check_input_format(path, token)
            if self.auto_crop:
                self._emit_status(prepare_line=tr("status.detect_crop", index=index + 1, total=total))
                prepared.crop_filter = detect_crop_dimensions(path, cancel_token=token)

            if self._uses_face_crop(path):
                self._track_face(index, prepared)

            mode = self.subtitle_settings.get("mode")
            if mode == "whisper" and not has_audio_stream(path):
                # Nothing to transcribe: I render the file without subtitles
                # instead of failing it on an empty audio extraction.
                logger.info("No audio in %s, subtitles skipped", path)
                prepared.note = tr("report.no_audio_subtitles")
            elif mode == "whisper":
                stem = f"{index:04d}"
                audio_path = os.path.join(self._temp_dir, f"{stem}.wav")
                srt_path = os.path.join(self._temp_dir, f"{stem}.srt")
                highlight = bool(self.subtitle_settings.get("style", {}).get("word_highlight"))
                words_path = os.path.join(self._temp_dir, f"{stem}.words.json") if highlight else None
                ass_path = os.path.join(self._temp_dir, f"{stem}.ass")
                prepared.temp_files += [audio_path, srt_path, ass_path] + ([words_path] if words_path else [])

                self._emit_status(prepare_line=tr("status.extract_audio", index=index + 1, total=total))
                extract_audio(path, audio_path, cancel_token=token)

                def on_progress(percent):
                    self._progress.set_prepare(index, percent / 100.0)
                    self._emit_progress()
                    self._emit_status(prepare_line=tr(
                        "status.transcribe", index=index + 1, total=total, percent=percent))

                generate_srt_from_whisper(
                    audio_path=audio_path,
                    srt_path=srt_path,
                    model_name=self.subtitle_settings.get("model"),
                    language=self.subtitle_settings.get("language"),
                    words_per_line=self.subtitle_settings.get("words_per_line"),
                    progress_callback=on_progress,
                    cancel_token=token,
                    words_json_path=words_path,
                    device=self.subtitle_settings.get("device", "auto"),
                )
                # Звук нужен только распознаванию; на длинном ролике это сотни мегабайт.
                os.remove(audio_path)
                prepared.srt_path = srt_path
                if words_path and os.path.exists(words_path):
                    prepared.srt_path = write_highlight_ass(
                        words_path, ass_path, self.subtitle_settings.get("style", {}),
                        self.subtitle_settings.get("words_per_line") or 4)
            elif mode == "srt_file":
                srt_path = self.subtitle_settings.get("srt_path")
                if not srt_path or not os.path.exists(srt_path):
                    raise FileNotFoundError(tr("error.srt_missing", path=srt_path or ""))
                prepared.srt_path = srt_path
        except BaseException:
            prepared.cleanup()
            raise
        finally:
            self._progress.set_prepare(index, 1.0)
            self._emit_status(prepare_line="")
        return prepared

    # --- рендер -------------------------------------------------------------

    def _render(self, index: int, prepared: Prepared, out_path: str):
        path = self.files[index]
        name = os.path.basename(path)
        total = len(self.files)

        def on_progress(percent):
            self._progress.set_render(index, percent / 100.0)
            self._emit_progress()
            self._emit_status(render_line=tr(
                "status.render", index=index + 1, total=total, name=name, percent=percent))

        on_progress(0)
        process_single(
            in_path=path,
            out_path=out_path,
            filters=self.filters,
            zoom_p=self.pick_zoom(),
            speed_p=self.pick_speed(),
            overlay_file=self.overlay_file,
            overlay_pos=self.overlay_pos,
            output_format=self.output_format,
            blur_background=self.blur_background,
            mute_audio=self.mute_audio,
            strip_metadata=self.strip_metadata,
            codec=self.codec,
            srt_path=prepared.srt_path,
            subtitle_style=self.subtitle_settings.get("style", {}),
            crop_filter=prepared.crop_filter,
            face_keypoints=prepared.face_keypoints,
            overlay_audio_path=self.overlay_audio,
            original_volume=self.original_volume,
            overlay_volume=self.overlay_volume,
            filler_path=(pick_random_filler()
                         if self.filler_path == RANDOM_FILLER
                         else self.filler_path),
            split_content_height=self.split_content_height,
            content_on_top=self.content_on_top,
            uniquify=self.uniquify,
            uniquify_methods=self.uniquify_methods,
            progress_callback=on_progress,
            cancel_token=self._cancel,
        )
        check_output_has_video(out_path)

    # --- пакет --------------------------------------------------------------

    def run(self):
        report = BatchReport(total=len(self.files))
        try:
            self._run_batch(report)
        except Exception as error:
            logger.exception("Batch failed")
            report.fatal = describe_error(error)
        finally:
            report.cancelled = self._cancel.cancelled
            if self._temp_dir:
                shutil.rmtree(self._temp_dir, ignore_errors=True)
                self._temp_dir = None
            logger.info("Batch finished: %d ok, %d failed, cancelled=%s",
                        len(report.succeeded), len(report.failed), report.cancelled)
            self.batch_finished.emit(report)

    def _run_batch(self, report: BatchReport):
        total = len(self.files)
        if total == 0:
            return
        try:
            os.makedirs(self.out_dir, exist_ok=True)
        except OSError as error:
            raise OSError(tr("error.out_dir", path=self.out_dir, error=error)) from error

        # Временные файлы — в системной временной папке, а не рядом с
        # результатами: при сбое там оставались .wav на сотни мегабайт.
        self._temp_dir = make_temp_dir()
        share = 0.35 if self._uses_transcription() else (0.05 if self.auto_crop else 0.0)
        if self.face_crop and self.output_format == REELS_FORMAT_NAME:
            share = min(0.5, share + 0.15)
        self._progress = BatchProgress(total, prepare_share=share)
        self.batch_progress.emit(0)

        # Подготовка следующего файла (распознавание речи) идёт в отдельном
        # потоке, пока ffmpeg рендерит текущий: распознавание и кодирование
        # загружают машину по-разному, и вместе пакет проходит быстрее.
        out_paths = plan_output_paths(self.files, self.out_dir, self.output_format)
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="prepare")
        futures = {}
        try:
            futures[0] = executor.submit(self._prepare, 0)
            for index, path in enumerate(self.files):
                if self._cancel.cancelled:
                    break
                if index + 1 < total:
                    futures[index + 1] = executor.submit(self._prepare, index + 1)
                out_path = out_paths[index]
                # I render into .part and rename only on success: a failed or
                # stopped render can then delete just its own leftover.
                part_path = partial_path_for(out_path)
                prepared = None
                rendering = False
                try:
                    prepared = futures.pop(index).result()
                    rendering = True
                    self._render(index, prepared, part_path)
                    rendering = False
                    result_path = self._publish(part_path, out_path, output_path_for(
                        path, self.out_dir, self.output_format), out_paths)
                    report.succeeded.append(result_path)
                    self.output_paths.append(result_path)
                    if result_path == part_path:
                        report.notes.append(FileFailure(
                            path, tr("report.kept_name", path=os.path.normpath(part_path))))
                    if prepared.note:
                        report.notes.append(FileFailure(path, prepared.note))
                except Cancelled:
                    if rendering:
                        self._remove_partial(part_path)
                    break
                except Exception as error:
                    if rendering:
                        self._remove_partial(part_path)
                    if self._cancel.cancelled:
                        break
                    logger.exception("Failed to process %s", path)
                    message = describe_error(error)
                    report.failed.append(FileFailure(path, message))
                    self.file_failed.emit(os.path.basename(path), message)
                finally:
                    if prepared:
                        prepared.cleanup()
                    self._progress.finish(index)
                    self._emit_progress()
                    self.progress.emit(len(report.succeeded) + len(report.failed), total)
        finally:
            for future in futures.values():
                future.cancel()
            executor.shutdown(wait=True)

    def _publish(self, part_path: str, out_path: str, base_path: str, planned: List[str]) -> str:
        """Даёт готовому ролику итоговое имя; возвращает имя, которое получилось.

        If someone has taken out_path meanwhile, I go on to the next number of
        base_path, leaving alone the names planned for other files.
        The render is done and may have taken an hour, so from here on nothing
        deletes the file: if the rename never works, it stays as .part.
        """
        reserved = {os.path.normcase(name) for name in planned}
        delays = iter(RENAME_DELAYS)
        while True:
            try:
                return self._claim_name(part_path, out_path, base_path, reserved)
            except OSError as error:
                delay = next(delays, None)
                if delay is not None and not self._cancel.wait(delay):
                    continue
                if not os.path.exists(part_path):
                    raise
                logger.warning("Cannot rename the finished %s: %s", part_path, error)
                return part_path

    @staticmethod
    def _claim_name(part_path: str, out_path: str, base_path: str, reserved: Set[str]) -> str:
        free = (name for name in numbered_paths(base_path) if os.path.normcase(name) not in reserved)
        for name in chain([out_path], free):
            try:
                rename_new(part_path, name)
                return name
            except FileExistsError:
                continue

    @staticmethod
    def _remove_partial(out_path: str):
        try:
            if os.path.exists(out_path):
                os.remove(out_path)
        except OSError as error:
            logger.warning("Cannot remove partial output %s: %s", out_path, error)

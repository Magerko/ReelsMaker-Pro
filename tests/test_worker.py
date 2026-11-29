import os
import time

import pytest

from conftest import make_clip, needs_ffmpeg, probe
from utils.constants import REELS_FORMAT_NAME
from utils.i18n import set_language
from workers.report import BatchProgress, BatchReport, FileFailure, describe_error


@pytest.fixture(autouse=True)
def english():
    set_language("en")
    yield
    set_language("en")


@pytest.fixture(scope="module")
def qapp():
    from PyQt5.QtCore import QCoreApplication
    return QCoreApplication.instance() or QCoreApplication([])


def make_worker(files, out_dir, **overrides):
    from workers.worker import Worker
    params = dict(
        files=files, filters=[], zoom_mode="static", zoom_static=100, zoom_min=100, zoom_max=100,
        speed_mode="static", speed_static=100, speed_min=100, speed_max=100,
        overlay_file=None, overlay_pos="", out_dir=str(out_dir), mute_audio=False,
        output_format=REELS_FORMAT_NAME, blur_background=False, strip_metadata=True,
        codec="libx264", subtitle_settings={"mode": "none"}, auto_crop=False,
        overlay_audio=None, original_volume=100, overlay_volume=100)
    params.update(overrides)
    return Worker(**params)


def test_report_summary_and_details():
    report = BatchReport(total=3, succeeded=["a.mp4", "b.mp4"],
                         failed=[FileFailure("C:/in/c.mp4", "boom")])
    assert report.summary() == "Succeeded: 2, failed: 1."
    assert "c.mp4:\nboom" in report.details()
    assert not report.ok


def test_report_cancelled_mentions_skipped():
    report = BatchReport(total=5, succeeded=["a"], cancelled=True)
    text = report.summary()
    assert "Stopped" in text and "Not processed: 4" in text


def test_report_is_translated():
    set_language("ru")
    assert BatchReport(total=1, succeeded=["a"]).summary() == "Успешно: 1, ошибок: 0."


def test_describe_error_uses_ffmpeg_tail():
    from utils.ffmpeg_utils import FFmpegError
    text = describe_error(FFmpegError(1, "x.mp4", [f"line {i}" for i in range(30)]))
    assert "line 29" in text and "line 10" not in text


def test_batch_progress_is_overall():
    progress = BatchProgress(4, prepare_share=0.5)
    assert progress.percent() == 0
    progress.finish(0)
    assert progress.percent() == 25
    progress.set_prepare(1, 1.0)
    progress.set_render(1, 0.5)
    assert progress.percent() == 25 + int(0.75 * 25)


@needs_ffmpeg
def test_failed_file_does_not_stop_batch(qapp, tmp_path):
    good = make_clip(tmp_path / "good.mp4", seconds=1)
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not a video")
    worker = make_worker([str(broken), good], tmp_path / "out")
    reports, failures = [], []
    worker.batch_finished.connect(reports.append)
    worker.file_failed.connect(lambda name, msg: failures.append(name))
    worker.run()

    report = reports[0]
    assert len(report.succeeded) == 1 and len(report.failed) == 1
    assert failures == ["broken.mp4"]
    assert report.summary() == "Succeeded: 1, failed: 1."
    assert probe(report.succeeded[0])[:2] == (1080, 1920)
    # Nothing half-written is left for the broken file.
    assert sorted(os.listdir(tmp_path / "out")) == ["good_reels.mp4"]


@needs_ffmpeg
def test_stop_kills_running_ffmpeg(qapp, tmp_path):
    long_clip = make_clip(tmp_path / "long.mp4", seconds=90, size="1920x1080", rate=30)
    worker = make_worker([long_clip, long_clip], tmp_path / "out",
                         filters=["blur_strong", "noise_strong"], blur_background=True)
    reports = []
    worker.batch_finished.connect(reports.append)
    worker.start()
    time.sleep(2.0)
    assert worker.isRunning()
    started = time.monotonic()
    worker.stop()
    assert worker.wait(30000), "worker did not stop"
    assert time.monotonic() - started < 10
    qapp.processEvents()
    report = reports[0]
    assert report.cancelled and not report.succeeded and not report.failed
    assert not os.listdir(tmp_path / "out")
    assert worker._temp_dir is None


@pytest.mark.parametrize("code,text", [
    (0, "0"), (1, "1"), (183, "183"), (4294967274, "-22"), (3199971767, "-1094995529"),
    (3221225477, "0xC0000005"), (3221225725, "0xC00000FD"), (-22, "-22"),
])
def test_exit_code_is_readable(code, text):
    from utils.ffmpeg_utils import FFmpegError, format_exit_code
    assert format_exit_code(code) == text
    assert f"(code {text})" in describe_error(FFmpegError(code, "x.mp4", ["boom"]))


@needs_ffmpeg
def test_whisper_skips_files_without_sound(qapp, tmp_path):
    import subprocess
    from conftest import FFMPEG
    silent = make_clip(tmp_path / "silent.mp4", seconds=1, audio=False)
    gif = str(tmp_path / "anim.gif")
    subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                    "-i", "testsrc=size=160x120:rate=10:duration=1", gif], check=True)
    # No model is needed: a file without sound must never reach the recogniser.
    worker = make_worker([silent, gif], tmp_path / "out", subtitle_settings={
        "mode": "whisper", "model": "tiny", "language": "en", "words_per_line": 3, "device": "cpu"})
    reports = []
    worker.batch_finished.connect(reports.append)
    worker.run()

    report = reports[0]
    assert report.ok and len(report.succeeded) == 2 and not report.failed
    assert [note.name for note in report.notes] == ["silent.mp4", "anim.gif"]
    assert "No sound, subtitles skipped." in report.details()
    assert report.summary() == "Succeeded: 2, failed: 0. Notes: 2."


@needs_ffmpeg
def test_same_names_never_overwrite_or_delete_results(qapp, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    # A result of an earlier run that must survive untouched.
    (out / "clip_reels.mp4").write_bytes(b"earlier result")
    files = []
    for folder, good in (("day1", True), ("day2", True), ("day3", False)):
        (tmp_path / folder).mkdir()
        target = tmp_path / folder / "clip.mp4"
        if good:
            make_clip(target, seconds=1)
        else:
            target.write_bytes(b"not a video")
        files.append(str(target))
    worker = make_worker(files, out)
    reports = []
    worker.batch_finished.connect(reports.append)
    worker.run()

    report = reports[0]
    assert [os.path.basename(p) for p in report.succeeded] == ["clip_reels_2.mp4", "clip_reels_3.mp4"]
    assert [f.path for f in report.failed] == [files[2]]
    assert sorted(os.listdir(out)) == ["clip_reels.mp4", "clip_reels_2.mp4", "clip_reels_3.mp4"]
    assert (out / "clip_reels.mp4").read_bytes() == b"earlier result"
    for path in report.succeeded:
        assert probe(path)[:2] == (1080, 1920)


def test_output_plan_is_case_insensitive_and_skips_existing(tmp_path):
    from workers.worker import plan_output_paths
    (tmp_path / "a_reels.mp4").write_bytes(b"x")
    plan = plan_output_paths(["x/a.mp4", "y/a.mov", "z/A.mkv", "b.mp4"], str(tmp_path), REELS_FORMAT_NAME)
    names = [os.path.basename(p) for p in plan]
    assert names[0] == "a_reels_2.mp4" and names[3] == "b_reels.mp4"
    assert len({n.lower() for n in names}) == 4


@needs_ffmpeg
def test_random_filler_from_the_library(qapp, tmp_path, monkeypatch):
    # Issue #2: RANDOM_FILLER and pick_random_filler were not imported, so
    # every file failed, with or without a filler.
    from utils.constants import RANDOM_FILLER
    from utils import ffmpeg_utils
    filler = make_clip(tmp_path / "filler.mp4", seconds=1, size="320x240")
    monkeypatch.setattr(ffmpeg_utils, "list_filler_presets", lambda: [filler])
    source = make_clip(tmp_path / "in.mp4", seconds=1, size="320x240")
    for choice in (RANDOM_FILLER, None):
        reports = []
        worker = make_worker([source], tmp_path / "out", filler_path=choice)
        worker.batch_finished.connect(reports.append)
        worker.run()
        assert reports[0].ok, reports[0].details()
        assert probe(reports[0].succeeded[0])[:2] == (1080, 1920)


@needs_ffmpeg
def test_empty_result_is_a_failure_and_is_deleted(qapp, tmp_path, monkeypatch):
    import subprocess
    from conftest import FFMPEG
    from workers import worker as worker_module
    good = make_clip(tmp_path / "a.mp4", seconds=1)

    def fake_process_single(in_path, out_path, **kwargs):
        # Seeking past the end gives exit code 0 and a tiny file without frames.
        subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-ss", "100", "-i", in_path,
                        "-t", "1", "-c:v", "libx264", out_path], check=True)

    monkeypatch.setattr(worker_module, "process_single", fake_process_single)
    worker = make_worker([good], tmp_path / "out")
    reports = []
    worker.batch_finished.connect(reports.append)
    worker.run()

    report = reports[0]
    assert report.succeeded == [] and len(report.failed) == 1
    assert "no video" in report.failed[0].message
    assert os.listdir(tmp_path / "out") == []


@needs_ffmpeg
def test_finished_file_is_kept_when_ffprobe_is_silent(tmp_path, monkeypatch):
    from utils import ffmpeg_utils
    clip = make_clip(tmp_path / "a.mp4", seconds=1)
    ffmpeg_utils.check_output_has_video(clip)

    def hung(*args, **kwargs):
        raise TimeoutError("no answer")

    monkeypatch.setattr(ffmpeg_utils, "_probe_media", hung)
    ffmpeg_utils.check_output_has_video(clip)
    monkeypatch.setattr(ffmpeg_utils, "FFPROBE_PATH_EFFECTIVE", None)
    ffmpeg_utils.check_output_has_video(str(tmp_path / "missing.mp4"))

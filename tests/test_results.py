"""A finished render is never lost: not to a locked file, not to another copy of the program."""
import os
import threading
import time

import pytest

from test_worker import english, make_worker, qapp  # noqa: F401  fixtures
from utils.cancel import CancelToken
from utils.constants import ORIGINAL_FORMAT, REELS_FORMAT_NAME
from workers import worker as worker_module

pytestmark = pytest.mark.usefixtures("english", "qapp")


@pytest.fixture
def renders(monkeypatch):
    """Replaces ffmpeg: a render writes a few bytes and calls after(out_path)."""

    def fake(in_path, out_path, **_):
        fake.paths.append(out_path)
        with open(out_path, "wb") as handle:
            handle.write(b"rendered " + os.path.basename(in_path).encode())
        fake.after(out_path)

    fake.after = lambda out_path: None
    fake.paths = []
    monkeypatch.setattr(worker_module, "process_single", fake)
    monkeypatch.setattr(worker_module, "check_input_format", lambda *_, **__: None)
    return fake


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(worker_module, "RENAME_DELAYS", (0.01,) * 6, raising=False)


def run(worker):
    reports = []
    worker.batch_finished.connect(reports.append)
    worker.run()
    return reports[0]


def read(path):
    with open(path, "rb") as handle:
        return handle.read()


def lock_renames(monkeypatch, times=10 ** 6):
    left = [times]

    def guard(real):
        def move(*args):
            if left[0] > 0:
                left[0] -= 1
                raise PermissionError(13, "the file is in use")
            return real(*args)
        return move

    monkeypatch.setattr(os, "rename", guard(os.rename))
    monkeypatch.setattr(os, "replace", guard(os.replace))


def test_retries_last_about_five_seconds():
    assert 4 <= sum(worker_module.RENAME_DELAYS) <= 6


def test_briefly_locked_result_gets_its_name(tmp_path, renders, quick, monkeypatch):
    lock_renames(monkeypatch, times=3)
    report = run(make_worker(["a.mp4"], tmp_path))
    assert report.ok and not report.notes, report.details()
    assert report.succeeded == [os.path.join(str(tmp_path), "a_reels.mp4")]
    assert os.listdir(tmp_path) == ["a_reels.mp4"]


def test_locked_result_is_kept_and_reported(tmp_path, renders, quick, monkeypatch):
    lock_renames(monkeypatch)
    worker = make_worker(["a.mp4"], tmp_path)
    report = run(worker)
    assert os.listdir(tmp_path) == [os.path.basename(renders.paths[0])]
    assert read(renders.paths[0]) == b"rendered a.mp4"
    assert report.ok and report.succeeded == renders.paths == worker.output_paths
    assert [note.name for note in report.notes] == ["a.mp4"]
    assert os.path.basename(renders.paths[0]) in report.details()


@pytest.mark.skipif(os.name != "nt", reason="an open file blocks a rename only on Windows")
def test_file_opened_by_another_program(tmp_path, renders):
    def hold(path):
        threading.Timer(0.8, open(path, "rb").close).start()

    renders.after = hold
    report = run(make_worker(["a.mp4"], tmp_path))
    assert report.ok and not report.notes, report.details()
    assert os.listdir(tmp_path) == ["a_reels.mp4"]


def test_stop_does_not_wait_for_the_lock_and_keeps_the_file(tmp_path, renders, monkeypatch):
    monkeypatch.setattr(worker_module, "RENAME_DELAYS", (30.0,), raising=False)
    lock_renames(monkeypatch)
    worker = make_worker(["a.mp4", "b.mp4"], tmp_path)
    renders.after = lambda path: threading.Timer(0.3, worker.stop).start()
    started = time.monotonic()
    report = run(worker)
    assert time.monotonic() - started < 10
    assert report.cancelled and report.succeeded == renders.paths and len(renders.paths) == 1
    assert os.path.exists(renders.paths[0])


@pytest.mark.parametrize("stopped", [False, True])
def test_unfinished_render_removes_its_leftover(tmp_path, renders, stopped):
    from utils.cancel import Cancelled

    def fail(path):
        raise Cancelled() if stopped else RuntimeError("ffmpeg failed")

    renders.after = fail
    report = run(make_worker(["a.mp4"], tmp_path))
    assert not report.succeeded and len(report.failed) == (0 if stopped else 1)
    assert os.listdir(tmp_path) == []


def test_stop_after_the_last_frame_does_not_spoil_the_file(tmp_path, monkeypatch):
    from utils import ffmpeg_utils
    token = CancelToken()

    class Finished:
        stdout = open(os.devnull)

        def wait(self):
            token.cancel()
            return 0

        def poll(self):
            return 0

    monkeypatch.setattr(ffmpeg_utils, "FFMPEG_PATH_EFFECTIVE", "ffmpeg")
    monkeypatch.setattr(ffmpeg_utils.subprocess, "Popen", lambda *_, **__: Finished())
    monkeypatch.setattr("utils.cancel.adopt", lambda process: None)
    ffmpeg_utils.run_ffmpeg([], cancel_token=token)


def test_original_format_is_published_too(tmp_path, renders):
    report = run(make_worker(["a.mp4"], tmp_path, output_format=ORIGINAL_FORMAT))
    assert [os.path.basename(p) for p in report.succeeded] == ["a_processed.mp4"]


def test_name_taken_during_the_render_is_not_overwritten(tmp_path, renders):
    def someone_else(path):
        for name in ("a_reels.mp4", "a_reels_3.mp4"):
            (tmp_path / name).write_bytes(b"not yours")

    renders.after = someone_else
    # The second file's planned name, a_reels_2.mp4, must stay reserved for it.
    report = run(make_worker(["x/a.mp4", "y/a.mov"], tmp_path))
    assert report.ok
    assert [os.path.basename(p) for p in report.succeeded] == ["a_reels_4.mp4", "a_reels_2.mp4"]
    assert read(report.succeeded[0]) == b"rendered a.mp4" and read(report.succeeded[1]) == b"rendered a.mov"
    assert read(tmp_path / "a_reels.mp4") == read(tmp_path / "a_reels_3.mp4") == b"not yours"


def test_two_copies_rendering_into_one_folder_keep_everything(tmp_path, renders):
    files = ["a.mp4", "b.mp4"]
    reports = []

    def second_copy(path):
        # The second copy starts and finishes while the first one, with all
        # its names already planned, has just rendered its first file.
        renders.after = lambda path: None
        reports.append(run(make_worker(files, tmp_path)))

    renders.after = second_copy
    reports.append(run(make_worker(files, tmp_path)))
    results = [path for report in reports for path in report.succeeded]
    assert all(report.ok for report in reports)
    assert len(set(renders.paths)) == 4
    assert sorted(os.path.basename(p) for p in results) == sorted(os.listdir(tmp_path)) == [
        "a_reels.mp4", "a_reels_2.mp4", "b_reels.mp4", "b_reels_2.mp4"]
    assert all(read(p) == b"rendered " + files[i % 2].encode() for i, p in enumerate(results))


@pytest.mark.parametrize("platform", ["nt", "posix"])
def test_rename_never_overwrites(tmp_path, monkeypatch, platform):
    from utils.file_utils import rename_new
    if platform == "nt" != os.name:
        pytest.skip("os.rename refuses to overwrite only on Windows")
    source, taken, free = (str(tmp_path / name) for name in ("source", "taken", "free"))
    for path in (source, taken):
        with open(path, "w") as handle:
            handle.write(path)
    with monkeypatch.context() as patched:
        patched.setattr(os, "name", platform)
        with pytest.raises(FileExistsError):
            rename_new(source, taken)
        rename_new(source, free)
        # A failed rename must not leave the empty file that held the name.
        with pytest.raises(OSError):
            rename_new(source, source + "2")
    assert read(taken) == taken.encode() and read(free) == source.encode()
    assert sorted(os.listdir(tmp_path)) == ["free", "taken"]


@pytest.mark.parametrize("output_format", [ORIGINAL_FORMAT, REELS_FORMAT_NAME])
def test_folder_scan_skips_unfinished_renders(tmp_path, output_format):
    from utils.file_utils import find_videos_in_folder
    plan = worker_module.plan_output_paths(["a.mp4", "b/a.mov", "c\u0436.avi"], str(tmp_path), output_format)
    plan.append(worker_module.output_path_for(plan[0], str(tmp_path), output_format))
    leftovers = [worker_module.partial_path_for(path) for path in plan]
    leftovers.append(str(tmp_path / "clip_processed.part.mp4"))
    own = [str(tmp_path / name) for name in ("holiday.part.mp4", "film.0123abcd.part.mp4", "a_reels.mp4")]
    for path in leftovers + own:
        with open(path, "wb"):
            pass
    assert sorted(find_videos_in_folder(str(tmp_path))) == sorted(own)

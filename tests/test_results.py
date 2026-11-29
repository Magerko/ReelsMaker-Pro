"""A finished render is never lost: not to a locked file, not to another copy of the program."""
import os
import threading
import time

import pytest

from test_worker import english, make_worker, qapp  # noqa: F401  fixtures
from utils.cancel import CancelToken
from utils.constants import ORIGINAL_FORMAT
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

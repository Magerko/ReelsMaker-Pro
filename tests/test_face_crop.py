import importlib.util
import io
import os
import subprocess
import sys

import pytest

from conftest import FFMPEG, ROOT, needs_ffmpeg, probe
from utils import face_crop, face_track
from utils.filter_graph import build_render_command

# Checked without importing: onnxruntime loaded into a process that already has
# Qt crashes it, and other tests load Qt.
needs_onnxruntime = pytest.mark.skipif(importlib.util.find_spec("onnxruntime") is None,
                                       reason="onnxruntime is not installed")


def samples(xs, step=0.5):
    return [{"t": round((i + 0.5) * step, 3), "x": x, "w": None if x is None else 0.1} for i, x in enumerate(xs)]


def evaluate(expression, t):
    return eval(expression, {"clip": lambda v, a, b: min(max(v, a), b), "t": t})


def test_no_face_means_no_track():
    assert face_crop.smooth_track(samples([None] * 20)) is None
    assert face_crop.smooth_track([]) is None


def test_still_face_gives_a_still_window():
    track = face_crop.smooth_track(samples([0.7] * 40))
    assert len(track) == 2 and all(abs(x - 0.7) < 1e-6 for _, x in track)


def test_jitter_inside_dead_zone_does_not_move_the_window():
    xs = [0.5 + (0.015 if i % 2 else -0.015) for i in range(40)]
    track = face_crop.smooth_track(samples(xs))
    positions = [x for _, x in track]
    assert max(positions) - min(positions) < 0.01


def test_single_wrong_detection_is_ignored():
    xs = [0.3] * 20 + [0.9] + [0.3] * 20
    track = face_crop.smooth_track(samples(xs))
    assert all(abs(x - 0.3) < 0.01 for _, x in track)


def test_gaps_are_held_and_movement_followed():
    xs = [0.2] * 10 + [None] * 6 + [0.8] * 20
    track = face_crop.smooth_track(samples(xs))
    expression = face_crop.position_expression(track)
    assert abs(evaluate(expression, 1.0) - 0.2) < 0.01
    # The window follows with the dead zone, so it ends a little short of the face.
    assert abs(evaluate(expression, 17.0) - (0.8 - face_crop.DEAD_ZONE)) < 0.01


@pytest.mark.parametrize("count", [2000, 7200])
def test_long_track_is_simplified_but_keeps_moving(count):
    import math
    xs = [0.5 + 0.3 * math.sin(i / 14) for i in range(count)]
    track = face_crop.smooth_track(samples(xs))
    assert 10 < len(track) <= face_crop.MAX_KEYPOINTS
    positions = [x for _, x in track]
    assert max(positions) - min(positions) > 0.3
    assert len(face_crop.face_crop_filter(track, 1.5)) < 20000


def test_expression_is_piecewise_linear_and_shifted():
    keypoints = [(1.0, 0.2), (3.0, 0.6), (5.0, 0.6)]
    expression = face_crop.position_expression(keypoints)
    assert evaluate(expression, 0.0) == pytest.approx(0.2)
    assert evaluate(expression, 2.0) == pytest.approx(0.4)
    assert evaluate(expression, 9.0) == pytest.approx(0.6)
    # With the first two seconds trimmed, output t=0 is source t=2.
    shifted = face_crop.position_expression(keypoints, 2.0)
    assert "(t+2.000)" in shifted
    assert evaluate(shifted, 0.0) == pytest.approx(0.4)


def test_render_command_uses_face_crop_instead_of_padding():
    unique = {"head": 1.5, "tail": 0, "speed": 1.0, "pitch": 1.0, "crf": 24, "gop": 0}
    cmd = build_render_command("in.mp4", "out.mp4", [], 1.0, 1.0, None, "", "reels", True,
                               unique=unique, face_keypoints=[(0.0, 0.3), (4.0, 0.7)])
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert "crop=w='min(iw,2*trunc(ih*9/32))'" in graph and "(t+1.500)" in graph
    assert "gblur" not in graph and "pad=" not in graph
    plain = build_render_command("in.mp4", "out.mp4", [], 1.0, 1.0, None, "", "reels", False)
    assert "pad=" in plain[plain.index("-filter_complex") + 1]


def test_ppm_reader_handles_several_frames():
    frame = b"P6\n# comment\n2 1\n255\n" + bytes([255, 0, 0, 0, 255, 0])
    frames = list(face_track.read_ppm_frames(io.BytesIO(frame * 3)))
    assert len(frames) == 3
    assert frames[0][0, 0].tolist() == [0, 0, 255]  # RGB red becomes BGR


@needs_onnxruntime
def test_detector_finds_nothing_on_a_flat_frame():
    # The app keeps the detector in the recognition process for the same reason.
    code = ("import numpy, face_track; "
            "print(face_track.FaceDetector().detect(numpy.full((360, 640, 3), 128, dtype=numpy.uint8)))")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                            cwd=os.path.join(ROOT, "utils"), check=True)
    assert result.stdout.strip() == "[]"


@needs_ffmpeg
@pytest.mark.parametrize("size", ["640x360", "360x640"])
def test_face_crop_renders_9_16(clip, tmp_path, size):
    from conftest import make_clip
    source = make_clip(tmp_path / f"src_{size}.mp4", seconds=2, size=size)
    out = tmp_path / "out.mp4"
    cmd = build_render_command(source, str(out), [], 1.0, 1.0, None, "", "reels", False,
                               face_keypoints=[(0.0, 0.1), (2.0, 0.9)])
    subprocess.run([FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error"] + cmd, check=True)
    width, height, duration = probe(out)
    assert (width, height) == (1080, 1920)
    assert abs(duration - 2.0) < 0.2


@needs_ffmpeg
@needs_onnxruntime
def test_tracker_runs_in_the_worker_process(tmp_path):
    from conftest import make_clip
    source = make_clip(tmp_path / "src.mp4", seconds=2)
    track = face_crop.detect_face_track(source, FFMPEG, str(tmp_path), duration=2.0)
    # testsrc has no faces: the caller falls back to the center.
    assert track is None
    assert not [name for name in os.listdir(tmp_path) if name.startswith("faces_")]


@needs_ffmpeg
def test_failed_face_search_falls_back_to_center(clip, tmp_path, monkeypatch):
    from test_worker import make_worker
    from workers import worker as worker_module

    def broken(*args, **kwargs):
        raise RuntimeError("detector exploded")
    monkeypatch.setattr(worker_module, "detect_face_track", broken)
    seen = {}
    real_process_single = worker_module.process_single

    def spy(**kwargs):
        seen["keypoints"] = kwargs.get("face_keypoints")
        return real_process_single(**kwargs)
    monkeypatch.setattr(worker_module, "process_single", spy)

    worker = make_worker([clip], tmp_path, face_crop=True)
    reports = []
    worker.batch_finished.connect(reports.append)
    worker.run()
    assert reports[0].ok
    assert seen["keypoints"] == [(0.0, 0.5)]
    assert probe(worker.output_paths[0])[:2] == (1080, 1920)


class NoFaces:
    def detect(self, frame):
        return []


def run_with_deadline(target, seconds):
    import threading
    result = {}

    def body():
        try:
            result["value"] = target()
        except Exception as error:
            result["error"] = error
    thread = threading.Thread(target=body, daemon=True)
    thread.start()
    thread.join(seconds)
    assert not thread.is_alive(), "face tracking hung"
    return result


@needs_ffmpeg
def test_damaged_video_does_not_hang_the_tracker(tmp_path):
    from conftest import make_clip
    source = make_clip(tmp_path / "src.mp4", seconds=8, audio=False)
    data = bytearray(open(source, "rb").read())
    for offset in range(len(data) // 10, len(data) * 9 // 10, 1500):
        data[offset:offset + 40] = b"\xff" * 40
    damaged = tmp_path / "damaged.mp4"
    damaged.write_bytes(bytes(data))
    # Several kilobytes of decoder errors used to fill the stderr pipe and
    # freeze ffmpeg for good.
    result = run_with_deadline(lambda: face_track.track(FFMPEG, str(damaged), duration=8.0,
                                                        detector=NoFaces()), 60)
    assert "error" not in result
    assert len(result["value"]) >= 10


@needs_ffmpeg
@pytest.mark.skipif(os.name != "nt", reason="uses a Windows named pipe as a silent input")
def test_tracker_gives_up_when_ffmpeg_sends_nothing():
    import time
    import uuid
    from multiprocessing.connection import Listener
    name = r"\\.\pipe\rm_stall_" + uuid.uuid4().hex
    listener = Listener(name, family="AF_PIPE")
    try:
        started = time.monotonic()
        result = run_with_deadline(lambda: face_track.track(FFMPEG, name, detector=NoFaces(),
                                                            stall_timeout=1.5), 30)
        assert "no frame from ffmpeg" in str(result.get("error"))
        assert time.monotonic() - started < 10
    finally:
        listener.close()


def multi(frames, step=0.5):
    """Samples in the tracker's format: frames is a list of [(x, w), ...]."""
    return [{"t": round((i + 0.5) * step, 3), "faces": faces,
             "x": max(faces, key=lambda f: f[1])[0] if faces else None,
             "w": max(faces, key=lambda f: f[1])[1] if faces else None}
            for i, faces in enumerate(frames)]


def test_two_people_of_one_size_do_not_make_the_window_swing():
    # The largest face flips between two people every other sample.
    frames = [[(0.37, 0.090), (0.68, 0.085)] if i % 2 else [(0.37, 0.085), (0.68, 0.090)]
              for i in range(120)]
    xs = face_crop.follow_subject(multi(frames))
    assert set(xs) == {0.68}  # the larger one in the first frame
    track = face_crop.smooth_track(multi(frames))
    assert len(track) == 2 and all(abs(x - 0.68) < 1e-6 for _, x in track)


def test_clearly_larger_face_takes_over_only_after_a_while():
    frames = [[(0.3, 0.08), (0.7, 0.08)]] * 10 + [[(0.3, 0.08), (0.7, 0.2)]] * 10
    xs = face_crop.follow_subject(multi(frames))
    assert xs[:11] == [0.3] * 11  # one larger sample is not enough
    assert xs[-1] == 0.7


def test_lost_face_is_held_then_replaced():
    short_gap = [[(0.3, 0.08), (0.7, 0.08)]] * 6 + [[(0.7, 0.08)]] * 2 + [[(0.3, 0.08), (0.7, 0.08)]] * 6
    assert set(x for x in face_crop.follow_subject(multi(short_gap)) if x is not None) == {0.3}
    long_gap = [[(0.3, 0.08), (0.7, 0.08)]] * 6 + [[(0.7, 0.08)]] * 8
    xs = face_crop.follow_subject(multi(long_gap))
    assert xs[6:9] == [None] * 3 and xs[-1] == 0.7

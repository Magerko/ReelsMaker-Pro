"""Source files are checked by content: no playlists, no protocols but file."""
import subprocess

import pytest

from conftest import FFMPEG, make_clip, needs_ffmpeg
from utils import ffmpeg_utils
from utils.constants import REELS_FORMAT_NAME
from utils.ffmpeg_utils import UnsupportedFormatError, check_input_format
from utils.filter_graph import build_preview_command, build_render_command
from utils.i18n import set_language
from workers.report import describe_error


@pytest.fixture(autouse=True)
def english():
    set_language("en")


def concat_script(tmp_path):
    make_clip(tmp_path / "secret.mp4", seconds=1, size="320x240")
    script = tmp_path / "innocent.mp4"
    script.write_text("ffconcat version 1.0\nfile secret.mp4\n", encoding="ascii")
    return str(script)


@needs_ffmpeg
@pytest.mark.parametrize("as_filler", [False, True])
def test_playlist_named_mp4_is_refused(tmp_path, as_filler):
    script = concat_script(tmp_path)
    video = str(tmp_path / "secret.mp4")
    out = tmp_path / "out.mp4"
    with pytest.raises(UnsupportedFormatError) as caught:
        ffmpeg_utils.process_single(
            in_path=video if as_filler else script, out_path=str(out), filters=[], zoom_p=100, speed_p=100,
            overlay_file=None, overlay_pos="", output_format=REELS_FORMAT_NAME, blur_background=False,
            filler_path=script if as_filler else None)
    assert "concat" in describe_error(caught.value) and "Error" not in describe_error(caught.value)
    assert not out.exists()


@needs_ffmpeg
def test_broken_file_keeps_ffmpegs_own_explanation(tmp_path):
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not a video")
    with pytest.raises(ffmpeg_utils.FFmpegError) as caught:
        check_input_format(str(broken))
    assert "Invalid data" in describe_error(caught.value)


@needs_ffmpeg
@pytest.mark.parametrize("ext", ["mp4", "mov", "mkv", "avi", "flv", "wmv", "gif", "webm", "mpg", "ts"])
def test_every_accepted_extension_passes(tmp_path, ext):
    path = tmp_path / f"clip.{ext}"
    subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=25:duration=0.4",
                    str(path)], check=True)
    check_input_format(str(path))


def test_every_input_allows_only_local_files(tmp_path):
    extra = {}
    for name in ("filler.mp4", "logo.png", "music.mp3"):
        (tmp_path / name).write_bytes(b"x")
        extra[name] = str(tmp_path / name)
    render = build_render_command("in.mp4", "out.mp4", [], 1.0, 1.0, extra["logo.png"], "top_left",
                                  REELS_FORMAT_NAME, False, overlay_audio_path=extra["music.mp3"],
                                  filler_path=extra["filler.mp4"])
    preview = build_preview_command("in.mp4", "out.png", [], 1.0, extra["logo.png"], "top_left",
                                    REELS_FORMAT_NAME, False, filler_path=extra["filler.mp4"])
    for cmd, inputs in ((render, 4), (preview, 3)):
        places = [i for i, part in enumerate(cmd) if part == "-i"]
        assert len(places) == inputs
        assert all(cmd[i - 2:i] == ["-protocol_whitelist", "file"] for i in places)


def test_probes_do_not_wait_forever(monkeypatch):
    monkeypatch.setattr(ffmpeg_utils, "FFPROBE_PATH_EFFECTIVE", "ffprobe")
    timeouts = []

    def slow(*_, **kwargs):
        timeouts.append(kwargs["timeout"])
        raise subprocess.TimeoutExpired("ffprobe", kwargs["timeout"])

    monkeypatch.setattr(ffmpeg_utils.subprocess, "run", slow)
    assert ffmpeg_utils.get_video_duration("a.mp4") == 0.0
    assert ffmpeg_utils.get_video_dimensions("a.mp4") == (0, 0)
    assert ffmpeg_utils.has_audio_stream("a.mp4") is True
    with pytest.raises(ffmpeg_utils.FFmpegError):
        check_input_format("a.mp4")
    assert timeouts == [30] * 4


@pytest.fixture
def default_ffmpeg():
    yield ffmpeg_utils.FFMPEG_PATH_EFFECTIVE, ffmpeg_utils.FFPROBE_PATH_EFFECTIVE
    ffmpeg_utils.use_ffmpeg(None)


def test_ffmpeg_path_from_settings(tmp_path, default_ffmpeg):
    own = tmp_path / "ffmpeg.exe"
    own.write_bytes(b"")
    (tmp_path / "ffprobe.exe").write_bytes(b"")
    ffmpeg_utils.use_ffmpeg(f'"{own}"')
    assert ffmpeg_utils.FFMPEG_PATH_EFFECTIVE == str(own)
    assert ffmpeg_utils.FFPROBE_PATH_EFFECTIVE == str(tmp_path / "ffprobe.exe")
    ffmpeg_utils.use_ffmpeg("")
    assert (ffmpeg_utils.FFMPEG_PATH_EFFECTIVE, ffmpeg_utils.FFPROBE_PATH_EFFECTIVE) == default_ffmpeg


@pytest.mark.parametrize("name,exists", [("ffmpeg.exe", False), ("notepad.exe", True)])
def test_wrong_ffmpeg_path_is_ignored(tmp_path, default_ffmpeg, name, exists):
    path = tmp_path / name
    if exists:
        path.write_bytes(b"")
    ffmpeg_utils.use_ffmpeg(str(path))
    assert (ffmpeg_utils.FFMPEG_PATH_EFFECTIVE, ffmpeg_utils.FFPROBE_PATH_EFFECTIVE) == default_ffmpeg


@needs_ffmpeg
def test_ffmpeg_from_settings_is_the_one_that_runs(tmp_path, default_ffmpeg, monkeypatch):
    own = tmp_path / "ffmpeg.exe"
    own.write_bytes(b"")
    ffmpeg_utils.use_ffmpeg(str(own))
    launched = []

    def popen(cmd, **_):
        launched.append(cmd[0])
        raise FileNotFoundError

    monkeypatch.setattr(ffmpeg_utils.subprocess, "Popen", popen)
    with pytest.raises(FileNotFoundError):
        ffmpeg_utils.run_ffmpeg(["-version"])
    assert launched == [str(own)]


@needs_ffmpeg
def test_one_ffprobe_per_file_until_it_changes(tmp_path, monkeypatch):
    path = make_clip(tmp_path / "a.mp4", seconds=1, size="320x240")
    calls = []
    real = ffmpeg_utils._ffprobe
    monkeypatch.setattr(ffmpeg_utils, "_ffprobe", lambda *a: calls.append(a) or real(*a))
    for _ in range(2):
        check_input_format(path)
        assert ffmpeg_utils.get_video_duration(path) == pytest.approx(1, abs=0.1)
        assert ffmpeg_utils.has_audio_stream(path) is True
    assert len(calls) == 1
    make_clip(path, seconds=2, size="320x240", audio=False)
    assert ffmpeg_utils.get_video_duration(path) == pytest.approx(2, abs=0.1)
    assert ffmpeg_utils.has_audio_stream(path) is False
    assert len(calls) == 2

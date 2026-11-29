"""Source files are checked by content: no playlists, no protocols but file."""
import os
import subprocess
import sys
import threading
import time

import pytest

from conftest import FFMPEG, make_clip, needs_ffmpeg
from utils import ffmpeg_utils
from utils.cancel import CancelToken, Cancelled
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


PLAYLISTS = {
    "concat": "ffconcat version 1.0\nfile secret.mp4\n",
    "hls": "#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\nsecret.ts\n#EXT-X-ENDLIST\n",
    "dash": ('<?xml version="1.0"?><MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="static" '
             'profiles="urn:mpeg:dash:profile:isoff-on-demand:2011" mediaPresentationDuration="PT1S"><Period><AdaptationSet mimeType="video/mp4">'
             '<Representation id="1" bandwidth="1"><BaseURL>http://127.0.0.1:9/a.mp4</BaseURL>'
             '</Representation></AdaptationSet></Period></MPD>'),
    "sdp": "v=0\no=- 0 0 IN IP4 127.0.0.1\ns=x\nc=IN IP4 127.0.0.1\nt=0 0\nm=video 9 RTP/AVP 96\n"
           "a=rtpmap:96 H264/90000\n",
}


def render(source, out, **extra):
    ffmpeg_utils.process_single(
        in_path=str(source), out_path=str(out), filters=[], zoom_p=100, speed_p=100,
        overlay_pos="x=0:y=0", output_format=REELS_FORMAT_NAME, blur_background=False,
        **{"overlay_file": None, **extra})


@needs_ffmpeg
@pytest.mark.parametrize("option,name", [("overlay_file", "banner.png"), ("overlay_audio_path", "music.mp3")])
@pytest.mark.parametrize("kind", list(PLAYLISTS))
def test_playlist_as_banner_or_music_is_refused(tmp_path, kind, option, name):
    source = make_clip(tmp_path / "secret.mp4", seconds=1, size="320x240")
    make_clip(tmp_path / "secret.ts", seconds=1, size="320x240")
    (tmp_path / name).write_text(PLAYLISTS[kind], encoding="ascii")
    with pytest.raises(UnsupportedFormatError) as caught:
        render(source, tmp_path / "out.mp4", **{option: str(tmp_path / name)})
    assert name in describe_error(caught.value)
    assert not (tmp_path / "out.mp4").exists()


@needs_ffmpeg
def test_playlist_as_banner_is_refused_in_preview(tmp_path):
    source = make_clip(tmp_path / "secret.mp4", seconds=1, size="320x240")
    banner = tmp_path / "banner.png"
    banner.write_text(PLAYLISTS["concat"], encoding="ascii")
    with pytest.raises(UnsupportedFormatError):
        ffmpeg_utils.generate_preview(
            in_path=source, out_path=str(tmp_path / "out.png"), filters=[], zoom_p=100, overlay_file=str(banner),
            overlay_pos="x=0:y=0", output_format=REELS_FORMAT_NAME, blur_background=False)


@needs_ffmpeg
@pytest.mark.parametrize("option,name", [
    ("overlay_file", "b.png"), ("overlay_file", "b.jpg"), ("overlay_file", "b.bmp"), ("overlay_file", "b.webp"),
    ("overlay_file", "b.gif"), ("overlay_audio_path", "m.mp3"), ("overlay_audio_path", "m.wav"),
    ("overlay_audio_path", "m.m4a"), ("overlay_audio_path", "m.aac")])
def test_ordinary_banner_and_music_still_render(tmp_path, option, name):
    source = make_clip(tmp_path / "in.mp4", seconds=1, size="320x240")
    extra = str(tmp_path / name)
    lavfi = "testsrc=size=64x64:rate=5:duration=0.4" if option == "overlay_file" else "sine=duration=1"
    frames = ["-frames:v", "1"] if name.endswith(("png", "jpg", "bmp", "webp")) else []
    subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", lavfi, *frames, extra], check=True)
    render(source, tmp_path / "out.mp4", **{option: extra})
    assert (tmp_path / "out.mp4").stat().st_size > 0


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


class SlowProbe:
    """An ffprobe that answers only from the given call on, if at all."""
    returncode = 0
    args = ["ffprobe"]

    def __init__(self, timeouts, awake_after=None):
        self.timeouts, self.awake_after = timeouts, awake_after

    def communicate(self, timeout=None):
        if timeout is None:
            return "", ""
        self.timeouts.append(timeout)
        if self.awake_after is None or len(self.timeouts) <= self.awake_after:
            raise subprocess.TimeoutExpired("ffprobe", timeout)
        return '{"format": {"format_name": "mov,mp4", "duration": "1"}, "streams": []}', ""

    def kill(self):
        pass

    def poll(self):
        return 0


def test_probes_do_not_wait_forever(monkeypatch):
    monkeypatch.setattr(ffmpeg_utils, "FFPROBE_PATH_EFFECTIVE", "ffprobe")
    timeouts = []
    monkeypatch.setattr(ffmpeg_utils.subprocess, "Popen", lambda *_, **__: SlowProbe(timeouts))
    monkeypatch.setattr("utils.cancel.adopt", lambda process: None)
    assert ffmpeg_utils.get_video_duration("a.mp4") == 0.0
    assert ffmpeg_utils.get_video_dimensions("a.mp4") == (0, 0)
    assert ffmpeg_utils.has_audio_stream("a.mp4") is True
    with pytest.raises(ffmpeg_utils.FFmpegError):
        check_input_format("a.mp4")
    assert timeouts == [30] * 4


def test_slow_file_in_a_batch_gets_a_second_longer_try(monkeypatch, tmp_path):
    monkeypatch.setattr(ffmpeg_utils, "FFPROBE_PATH_EFFECTIVE", "ffprobe")
    monkeypatch.setattr("utils.cancel.adopt", lambda process: None)
    timeouts = []
    monkeypatch.setattr(ffmpeg_utils.subprocess, "Popen", lambda *_, **__: SlowProbe(timeouts, awake_after=1))
    path = str(tmp_path / "sleeping.mp4")
    check_input_format(path, CancelToken())
    assert timeouts == [30, 120]
    check_input_format(path)
    assert timeouts == [30, 120], "the answer must be remembered"

    timeouts.clear()
    monkeypatch.setattr(ffmpeg_utils.subprocess, "Popen", lambda *_, **__: SlowProbe(timeouts))
    with pytest.raises(ffmpeg_utils.FFmpegError) as caught:
        check_input_format(str(tmp_path / "dead.mp4"), CancelToken())
    assert timeouts == [30, 120] and "no answer in 120 s" in describe_error(caught.value)


def test_stop_interrupts_a_hanging_ffprobe(monkeypatch, tmp_path):
    # Python stands in for an ffprobe that never answers.
    monkeypatch.setattr(ffmpeg_utils, "FFPROBE_PATH_EFFECTIVE", sys.executable)
    real = subprocess.Popen
    started = []

    def hanging(cmd, **kwargs):
        started.append(real([cmd[0], "-c", "import time; time.sleep(60)"], **kwargs))
        return started[-1]

    monkeypatch.setattr(ffmpeg_utils.subprocess, "Popen", hanging)
    token = CancelToken()
    threading.Timer(0.5, token.cancel).start()
    begin = time.monotonic()
    with pytest.raises(Cancelled):
        check_input_format(str(tmp_path / "a.mp4"), token)
    assert time.monotonic() - begin < 10
    assert len(started) == 1 and started[0].poll() is not None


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


@pytest.mark.skipif(os.name != "nt", reason="batch files exist only on Windows")
@pytest.mark.parametrize("ext", ["bat", "cmd"])
def test_batch_file_is_never_run_as_ffmpeg(tmp_path, default_ffmpeg, monkeypatch, ext):
    scripts, programs = tmp_path / "scripts", tmp_path / "programs"
    for folder, suffix in ((scripts, ext), (programs, "exe")):
        folder.mkdir()
        for name in ("ffmpeg", "ffprobe"):
            (folder / f"{name}.{suffix}").write_bytes(b"")
    ffmpeg_utils.use_ffmpeg(str(scripts / f"ffmpeg.{ext}"))
    assert (ffmpeg_utils.FFMPEG_PATH_EFFECTIVE, ffmpeg_utils.FFPROBE_PATH_EFFECTIVE) == default_ffmpeg

    nowhere = str(tmp_path / "ffmpeg.exe")
    monkeypatch.setenv("PATH", str(scripts))
    assert ffmpeg_utils.find_executable(nowhere, "ffmpeg") is None
    monkeypatch.setenv("PATH", os.pathsep.join((str(scripts), str(programs))))
    found = ffmpeg_utils.find_executable(nowhere, "ffprobe")
    assert found.lower() == str(programs / "ffprobe.exe").lower()

    # An .exe from the settings never brings along a batch file from its folder.
    (scripts / "ffmpeg.exe").write_bytes(b"")
    ffmpeg_utils.use_ffmpeg(str(scripts / "ffmpeg.exe"))
    assert ffmpeg_utils.FFPROBE_PATH_EFFECTIVE.lower() == found.lower()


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
    monkeypatch.setattr(ffmpeg_utils, "_ffprobe", lambda *a, **k: calls.append(a) or real(*a, **k))
    for _ in range(2):
        check_input_format(path)
        assert ffmpeg_utils.get_video_duration(path) == pytest.approx(1, abs=0.1)
        assert ffmpeg_utils.has_audio_stream(path) is True
    assert len(calls) == 1
    make_clip(path, seconds=2, size="320x240", audio=False)
    assert ffmpeg_utils.get_video_duration(path) == pytest.approx(2, abs=0.1)
    assert ffmpeg_utils.has_audio_stream(path) is False
    assert len(calls) == 2

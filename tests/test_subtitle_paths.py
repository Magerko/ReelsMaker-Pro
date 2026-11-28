"""Subtitle paths must not be able to break or rewrite the filter graph."""
import os
import subprocess
import tempfile

import pytest

from conftest import FFMPEG, needs_ffmpeg
from utils.constants import REELS_FORMAT_NAME

SRT = "1\n00:00:00,000 --> 00:00:05,000\nHELLO SUBTITLE\n"


def make_black_clip(path):
    subprocess.run([FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                    "-i", "color=black:size=320x240:rate=10:duration=1", "-c:v", "libx264",
                    "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)], check=True)
    return str(path)


def brightest_pixel(video):
    frame = subprocess.run([FFMPEG, "-v", "error", "-ss", "0.5", "-i", video, "-frames:v", "1",
                            "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
    return max(frame)


def render_with_subtitles(tmp_path, folder_name):
    from utils.ffmpeg_utils import process_single
    folder = tmp_path / folder_name
    folder.mkdir()
    srt = folder / (folder_name + ".srt")
    srt.write_text(SRT, encoding="utf-8")
    source = make_black_clip(folder / "in.mp4")
    out = str(folder / "out.mp4")
    process_single(in_path=source, out_path=out, filters=[], zoom_p=100, speed_p=100, overlay_file=None,
                   overlay_pos="", output_format=REELS_FORMAT_NAME, blur_background=False,
                   srt_path=str(srt), subtitle_style={"size": 16})
    return out


@needs_ffmpeg
@pytest.mark.parametrize("folder_name", ["O'Brien", "Ocean's Eleven", "a',hflip,null'", "[x];y, z", "100% real"])
def test_subtitles_from_awkward_folders_are_drawn(tmp_path, folder_name):
    out = render_with_subtitles(tmp_path, folder_name)
    # The source is pure black: anything bright is the drawn subtitle text.
    assert brightest_pixel(out) > 200


@needs_ffmpeg
def test_profile_temp_with_apostrophe(tmp_path, monkeypatch):
    # Whisper writes its SRT into %TEMP%, which for a user named O'Brien is
    # C:\Users\O'Brien\AppData\Local\Temp.
    temp = tmp_path / "O'Brien" / "Temp"
    temp.mkdir(parents=True)
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    out = render_with_subtitles(temp, "whisper")
    assert brightest_pixel(out) > 200
    assert not [name for name in os.listdir(temp) if name.startswith("reelsmaker_subs_")]


def test_graph_gets_only_a_neutral_name(tmp_path):
    from utils.ffmpeg_utils import subtitle_workdir
    from utils.subtitle_style import subtitle_filter
    srt = tmp_path / "Mike's videos, part 1.srt"
    srt.write_text(SRT, encoding="utf-8")
    with subtitle_workdir(str(srt)) as (work_dir, name):
        assert name == "subs.srt"
        assert os.path.exists(os.path.join(work_dir, name))
        assert subtitle_filter(name, {}).startswith("subtitles='subs.srt':force_style=")
    assert not os.path.exists(work_dir)

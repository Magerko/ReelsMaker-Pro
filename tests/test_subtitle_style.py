import json
import subprocess

import pytest

from conftest import FFMPEG, needs_ffmpeg
from utils import subtitle_style as ss


def test_colour_is_bgr_with_alpha():
    assert ss.ass_colour("#FF8000") == "&H000080FF"
    assert ss.ass_colour("#CC0000", 0x80) == "&H800000CC"


def test_normalize_accepts_legacy_font_size_and_clamps():
    style = ss.normalize_style({"font_size": 48, "position": 42, "color": "red", "outline_width": 99})
    assert style["size"] == 48
    assert style["position"] == 2
    assert style["color"] == "#FFFFFF"
    assert style["outline_width"] == 10


def test_chinese_gets_a_cjk_font_by_default():
    assert ss.normalize_style({}, "zh")["font"] == ss.CJK_FONT
    assert ss.normalize_style({}, "ru")["font"] == "Arial"
    assert ss.normalize_style({"font": "Impact"}, "zh")["font"] == "Impact"


@pytest.mark.parametrize("numpad,legacy", [(2, 2), (5, 10), (8, 6), (7, 5), (4, 9)])
def test_force_style_uses_legacy_alignment(numpad, legacy):
    assert f"Alignment={legacy}," in ss.force_style({"position": numpad})


def test_force_style_carries_every_setting():
    text = ss.force_style({"font": "Impact", "size": 50, "color": "#00FF00", "outline_color": "#0000FF",
                           "bold": True, "outline_width": 3, "shadow": 0})
    for part in ("FontName=Impact", "FontSize=50", "PrimaryColour=&H0000FF00", "OutlineColour=&H00FF0000",
                 "Bold=-1", "Outline=3", "Shadow=0"):
        assert part in text


def test_subtitle_filter_escapes_path_and_skips_force_style_for_ass():
    srt = ss.subtitle_filter("C:\\tmp\\a.srt", {"size": 40})
    assert srt.startswith("subtitles='C\\:/tmp/a.srt':force_style='") and "FontSize=40" in srt
    assert ss.subtitle_filter("C:\\tmp\\a.ass", {"size": 40}) == "subtitles='C\\:/tmp/a.ass'"


def test_highlight_ass_one_event_per_word():
    words = [(0.0, 0.4, "one"), (0.5, 0.9, "two"), (1.0, 1.4, "three")]
    text = ss.build_highlight_ass(ss.group_words(words, 2), {"highlight_color": "#FF0000"})
    events = [line for line in text.splitlines() if line.startswith("Dialogue:")]
    assert len(events) == 3
    # The line stays until the next word starts, so it never blinks between words.
    assert events[0].startswith("Dialogue: 0,0:00:00.00,0:00:00.50,")
    assert "{\\1c&H0000FF&}two{\\r}" in events[1] and events[1].endswith("one {\\1c&H0000FF&}two{\\r}")
    assert events[2].endswith("{\\1c&H0000FF&}three{\\r}")
    assert "Style: Default,Arial,15," in text


def test_highlight_ass_escapes_braces():
    text = ss.build_highlight_ass([[(0.0, 1.0, "{evil}")]], {})
    assert "{evil}" not in text


def test_write_highlight_ass_from_words_json(tmp_path):
    words = tmp_path / "w.json"
    words.write_text(json.dumps([{"start": 0, "end": 1, "words": [
        {"start": 0.0, "end": 0.5, "word": "Привет"}, {"start": 0.5, "end": 1.0, "word": "мир"}]}]),
        encoding="utf-8")
    out = ss.write_highlight_ass(str(words), str(tmp_path / "s.ass"), {"word_highlight": True}, 4)
    assert open(out, encoding="utf-8").read().count("Dialogue:") == 2


def test_first_subtitle_text(tmp_path):
    srt = tmp_path / "a.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nFirst line\nsecond\n\n2\n00:00:03,000 --> 00:00:04,000\nNext\n",
                   encoding="utf-8")
    assert ss.first_subtitle_text(str(srt)) == "First line second"


def test_sample_subtitles_switch_format_with_highlight(tmp_path):
    plain = ss.write_sample_subtitles(str(tmp_path / "s.srt"), "a b c", {})
    highlighted = ss.write_sample_subtitles(str(tmp_path / "h.srt"), "a b c", {"word_highlight": True})
    assert plain.endswith(".srt") and highlighted.endswith(".ass")


def test_process_single_passes_the_whole_style(monkeypatch, tmp_path):
    from utils import ffmpeg_utils
    captured = {}
    monkeypatch.setattr(ffmpeg_utils, "run_ffmpeg", lambda cmd, *a, **k: captured.setdefault("cmd", cmd))
    monkeypatch.setattr(ffmpeg_utils, "check_input_format", lambda path: None)
    monkeypatch.setattr(ffmpeg_utils, "get_video_duration", lambda path: 5.0)
    monkeypatch.setattr(ffmpeg_utils, "has_audio_stream", lambda path: True)
    srt = tmp_path / "s.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", encoding="utf-8")
    ffmpeg_utils.process_single("in.mp4", "out.mp4", [], 100, 100, None, "", "reels", False,
                                srt_path=str(srt),
                                subtitle_style={"font": "Impact", "color": "#FF0000", "position": 8})
    graph = captured["cmd"][captured["cmd"].index("-filter_complex") + 1]
    assert "FontName=Impact" in graph and "PrimaryColour=&H000000FF" in graph and "Alignment=6" in graph


@needs_ffmpeg
@pytest.mark.parametrize("highlight", [False, True])
def test_styles_render_in_ffmpeg(tmp_path, highlight):
    style = {"font": "Arial", "size": 30, "position": 5, "word_highlight": highlight, "bold": True}
    subs = ss.write_sample_subtitles(str(tmp_path / "s.srt"), "Hello Привет 你好", style)
    out = tmp_path / "frame.png"
    subprocess.run([FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "color=gray:s=540x960:d=1",
                    "-filter_complex", f"[0:v]{ss.subtitle_filter(subs, style)}[v]",
                    "-map", "[v]", "-frames:v", "1", str(out)], check=True, cwd=str(tmp_path))
    assert out.stat().st_size > 1000


def test_chinese_words_are_not_spaced_and_whisper_spacing_is_kept():
    chinese = ss.build_highlight_ass([[(0.0, 0.5, "你好"), (0.5, 1.0, "世界")]], {})
    assert "你好{\\1c" in chinese and "你好 " not in chinese
    latin = ss.build_highlight_ass([[(0.0, 0.5, " Hello"), (0.5, 1.0, " world")]], {})
    first = [line for line in latin.splitlines() if line.startswith("Dialogue:")][0]
    assert first.endswith(",,{\\1c&H00D4FF&}Hello{\\r} world")


@needs_ffmpeg
@pytest.mark.parametrize("style", [{}, {"bold": True}] + [{"preset": name} for name in
                                                          ("classic", "tiktok", "neon", "minimal", "youtube")])
def test_long_russian_word_fits_a_reels_frame(tmp_path, style):
    from utils.constants import SUBTITLE_PRESETS
    if "preset" in style:
        style = SUBTITLE_PRESETS[style["preset"]]
    (tmp_path / "s.srt").write_text("1\n00:00:00,000 --> 00:00:05,000\nфундаментальные\n", encoding="utf-8")
    frame = subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi",
                            "-i", "color=black:size=1080x1920:duration=1," + ss.subtitle_filter("s.srt", style),
                            "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                           capture_output=True, check=True, cwd=str(tmp_path)).stdout
    lit = [x for x in range(1080) if any(frame[y * 1080 + x] > 128 for y in range(0, 1920, 2))]
    assert lit, "no subtitle drawn"
    assert lit[0] > 10 and lit[-1] < 1070, (lit[0], lit[-1])

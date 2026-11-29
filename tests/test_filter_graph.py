import random
import subprocess

import pytest

from conftest import FFMPEG, needs_ffmpeg, probe
from utils.constants import REELS_FORMAT_NAME
from utils.filter_graph import (
    VideoGraph, atempo_chain, build_audio_graph, build_preview_command,
    build_render_command, build_video_graph, escape_filter_path, quality_args,
    resolve_filter_templates,
)

ORIGINAL = "original"


def graph_of(cmd):
    return cmd[cmd.index("-filter_complex") + 1]


@pytest.mark.parametrize("blur,filler,expected", [
    (False, None, "pad=1080:1920"),
    (True, None, "gblur=sigma=25"),
    (False, "[1:v]", "vstack=inputs=2"),
    (True, "[1:v]", "vstack=inputs=2"),  # split screen wins over blur
])
def test_reels_frame_modes(blur, filler, expected):
    parts = build_video_graph("[0:v]", VideoGraph(
        output_format=REELS_FORMAT_NAME, blur_background=blur, filler_label=filler))
    graph = ";".join(parts)
    assert expected in graph
    assert "[formatted]" in graph
    assert parts[-1] == "[formatted]format=pix_fmts=yuv420p[vout]"


def test_original_format_keeps_frame():
    parts = build_video_graph("[0:v]", VideoGraph(output_format=ORIGINAL))
    assert parts == ["[0:v]format=pix_fmts=yuv420p[vout]"]


def test_chain_order_crop_filters_zoom_subs_speed_overlay():
    parts = build_video_graph("[0:v]", VideoGraph(
        output_format=REELS_FORMAT_NAME, crop_filter="crop=10:10:0:0",
        filter_templates=["hflip", "negate"], zoom_factor=1.2,
        subtitle_filter="subtitles='a.srt'", speed_factor=1.5,
        overlay_label="[2:v]", overlay_pos="bottom_right"))
    graph = ";".join(parts)
    order = ["crop=10:10:0:0", "pad=1080", "hflip", "negate", "scale=iw*1.2",
             "crop=1080:1920", "subtitles=", "setpts=PTS/1.5", "overlay=x=W-w-10:y=H-h-10", "[vout]"]
    positions = [graph.index(token) for token in order]
    assert positions == sorted(positions)


def test_zoom_out_has_no_crop():
    parts = build_video_graph("[0:v]", VideoGraph(output_format=ORIGINAL, zoom_factor=0.8))
    assert any("scale=iw*0.8" in p for p in parts)
    assert not any("crop=" in p for p in parts)


@pytest.mark.parametrize("speed,expected", [
    (1.0, []),
    (1.5, ["atempo=1.5"]),
    (3.0, ["atempo=2.0", "atempo=1.5"]),
    (0.3, ["atempo=0.5", "atempo=0.6"]),
])
def test_atempo_chain(speed, expected):
    chain = atempo_chain(speed)
    assert [c.split("=")[0] for c in chain] == [e.split("=")[0] for e in expected]
    product = 1.0
    for item in chain:
        product *= float(item.split("=")[1])
    assert product == pytest.approx(speed)


def test_audio_graph_variants():
    assert build_audio_graph(None, None, False, 1.0, 1.0, 1.0) == ([], None)
    assert build_audio_graph("[0:a]", None, True, 1.0, 1.0, 1.0) == ([], None)
    parts, out = build_audio_graph("[0:a]", "[3:a]", False, 0.5, 0.8, 1.0, pitch=1.004)
    assert out == "[aout]"
    joined = ";".join(parts)
    assert "amix=inputs=2" in joined and "rubberband=pitch=1.004" in joined


def test_random_filter_preview_is_deterministic():
    names = ["random", "invert", "random_color"]
    first = resolve_filter_templates(names, preview=True)
    assert first == resolve_filter_templates(names, preview=True)
    # In preview the random filter hides the others so the frame is stable.
    assert len(first) == 1


def test_random_color_is_formatted():
    templates = resolve_filter_templates(["random_color"], rng=random.Random(1))
    assert "{" not in templates[0]


def test_escape_filter_path_windows_drive():
    assert escape_filter_path("C:\\Users\\a b\\s.srt") == "C\\:/Users/a b/s.srt"


@pytest.mark.parametrize("codec,flag", [
    ("libx264", "-crf"), ("h264_nvenc", "-cq"), ("hevc_amf", "-cq"), ("h264_qsv", "-global_quality")])
def test_quality_args(codec, flag):
    assert flag in quality_args(codec, 22)


def test_render_command_inputs_and_maps(tmp_path):
    filler = tmp_path / "filler.mp4"
    overlay = tmp_path / "logo.png"
    music = tmp_path / "music.mp3"
    for f in (filler, overlay, music):
        f.write_bytes(b"x")
    cmd = build_render_command(
        "in.mp4", "out.mp4", [], 1.0, 1.0, str(overlay), "top_left", REELS_FORMAT_NAME, False,
        overlay_audio_path=str(music), filler_path=str(filler))
    assert cmd[0] == "-y" and cmd[-1] == "out.mp4"
    inputs = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-i"]
    assert inputs == ["in.mp4", str(filler), str(overlay), str(music)]
    graph = graph_of(cmd)
    assert "[1:v]scale=1080" in graph and "[2:v]format=rgba" in graph and "[3:a]volume" in graph
    assert cmd.count("-map") == 2
    # Looping filler needs -shortest or the render never ends.
    assert "-shortest" in cmd


def test_render_command_missing_optional_files_are_ignored():
    cmd = build_render_command("in.mp4", "out.mp4", [], 1.0, 1.0, "nope.png", "", ORIGINAL, False,
                               overlay_audio_path="nope.mp3", filler_path="nope.mp4")
    assert [a for a in cmd if a == "-i"] == ["-i"]


def test_render_command_uniquify_trims_tail():
    unique = {"head": 0.2, "tail": 0.3, "pitch": 1.0, "speed": 1.0, "crf": 21, "gop": 50}
    cmd = build_render_command("in.mp4", "out.mp4", [], 1.0, 1.0, None, "", ORIGINAL, False,
                               unique=unique, source_duration=10.0)
    assert cmd[cmd.index("-ss") + 1] == "0.200"
    assert cmd[cmd.index("-t") + 1] == "9.500"
    assert cmd[cmd.index("-crf") + 1] == "21"
    assert cmd[cmd.index("-g") + 1] == "50"


def test_preview_command_single_frame():
    cmd = build_preview_command("in.mp4", "p.png", [], 1.0, None, "", REELS_FORMAT_NAME, True,
                                seek_seconds=4.0)
    assert cmd[cmd.index("-ss") + 1] == "4.0"
    assert "-vframes" in cmd and cmd[-1] == "p.png"
    assert graph_of(cmd).endswith("format=rgba[vout]")


@needs_ffmpeg
@pytest.mark.parametrize("blur", [False, True])
def test_graph_runs_in_ffmpeg(clip, tmp_path, blur):
    out = tmp_path / "out.mp4"
    cmd = build_render_command(clip, str(out), ["hflip"], 1.1, 1.25, None, "", REELS_FORMAT_NAME, blur)
    subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error"] + cmd, check=True)
    width, height, duration = probe(out)
    assert (width, height) == (1080, 1920)
    assert duration == pytest.approx(2 / 1.25, abs=0.15)


def test_video_without_audio_track_has_no_audio_graph():
    cmd = build_render_command("in.mp4", "out.mp4", [], 1.0, 1.0, None, "", ORIGINAL, False,
                               has_audio=False)
    assert "[0:a]" not in graph_of(cmd)
    assert "-an" in cmd


def test_gif_without_music_is_not_looped_forever():
    cmd = build_render_command("in.gif", "out.mp4", [], 1.0, 1.0, None, "", ORIGINAL, False)
    assert "-stream_loop" not in cmd
    assert "anullsrc" not in " ".join(cmd)


def test_gif_with_music_is_not_looped_under_the_music(tmp_path):
    music = tmp_path / "m.mp3"
    music.write_bytes(b"x")
    cmd = build_render_command("in.gif", "out.mp4", [], 1.0, 1.0, None, "", ORIGINAL, False,
                               overlay_audio_path=str(music), source_duration=3.0)
    assert "-stream_loop" not in cmd
    assert "-shortest" in cmd
    assert cmd[cmd.index("-t") + 1] == "3.000"


@needs_ffmpeg
def test_silent_video_and_gif_render(tmp_path):
    from conftest import make_clip
    silent = make_clip(tmp_path / "silent.mp4", seconds=1, audio=False)
    gif = tmp_path / "anim.gif"
    subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                    "-i", "testsrc=size=160x120:rate=10:duration=1", str(gif)], check=True)
    for source, has_audio in ((silent, False), (str(gif), False)):
        out = tmp_path / ("out_" + source.split("\\")[-1].split("/")[-1] + ".mp4")
        cmd = build_render_command(source, str(out), [], 1.0, 1.0, None, "", REELS_FORMAT_NAME, False,
                                   has_audio=has_audio)
        subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error"] + cmd, check=True, timeout=60)
        assert probe(out)[:2] == (1080, 1920)


def test_random_filter_never_yields_unformatted_template():
    rng = random.Random(0)
    for _ in range(500):
        for template in resolve_filter_templates(["random"], rng=rng):
            assert "{" not in template and template != "RANDOM_PLACEHOLDER"


def test_split_screen_without_audio_has_its_own_length(tmp_path):
    filler = tmp_path / "filler.mp4"
    filler.write_bytes(b"x")
    for kwargs in ({"has_audio": False}, {"mute_audio": True}):
        cmd = build_render_command("in.mp4", "out.mp4", [], 1.0, 1.0, None, "", REELS_FORMAT_NAME, False,
                                   filler_path=str(filler), source_duration=12.5, **kwargs)
        assert "-an" in cmd
        assert "vstack=inputs=2:shortest=1" in graph_of(cmd)
        assert cmd[cmd.index("-t") + 1] == "12.500"


def test_split_screen_length_follows_speed(tmp_path):
    filler = tmp_path / "filler.mp4"
    filler.write_bytes(b"x")
    cmd = build_render_command("in.mp4", "out.mp4", [], 1.0, 0.5, None, "", REELS_FORMAT_NAME, False,
                               filler_path=str(filler), source_duration=10.0)
    assert cmd[cmd.index("-t") + 1] == "20.000"


@needs_ffmpeg
@pytest.mark.parametrize("case", ["silent", "gif", "mute"])
def test_split_screen_render_ends_with_main_video(tmp_path, case):
    from conftest import make_clip
    filler = make_clip(tmp_path / "filler.mp4", seconds=0.5, size="320x240")
    if case == "gif":
        source = str(tmp_path / "anim.gif")
        subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                        "-i", "testsrc=size=160x120:rate=10:duration=1.5", source], check=True)
    else:
        source = make_clip(tmp_path / "main.mp4", seconds=1.5, size="320x240", audio=case == "mute")
    duration = probe(source)[2]
    out = tmp_path / "out.mp4"
    cmd = build_render_command(source, str(out), [], 1.0, 1.0, None, "", REELS_FORMAT_NAME, False,
                               mute_audio=case == "mute", filler_path=filler, source_duration=duration,
                               has_audio=case == "mute", codec="libx264")
    # Before the fix this render never finished and kept growing the file.
    subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error"] + cmd, check=True, timeout=30)
    assert probe(out)[2] == pytest.approx(duration, abs=0.15)


@needs_ffmpeg
def test_gif_banner_does_not_make_the_render_endless(tmp_path):
    from conftest import make_clip
    source = make_clip(tmp_path / "main.mp4", seconds=1.5, size="320x240", audio=False)
    banner = str(tmp_path / "banner.gif")
    subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                    "-i", "testsrc=size=40x40:rate=10:duration=0.5", banner], check=True)
    out = tmp_path / "out.mp4"
    cmd = build_render_command(source, str(out), [], 1.0, 1.0, banner, "top_left", REELS_FORMAT_NAME, False,
                               has_audio=False, codec="libx264")
    subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error"] + cmd, check=True, timeout=30)
    assert probe(out)[2] == pytest.approx(1.5, abs=0.15)


def test_music_pads_audio_and_fixes_the_length(tmp_path):
    music = tmp_path / "m.mp3"
    music.write_bytes(b"x")
    cmd = build_render_command("in.mp4", "out.mp4", [], 1.0, 2.0, None, "", ORIGINAL, False,
                               overlay_audio_path=str(music), source_duration=20.0)
    assert "apad[aout]" in graph_of(cmd)
    assert cmd[cmd.index("-t") + 1] == "10.000"
    assert "-shortest" in cmd


def test_without_music_audio_is_not_padded():
    cmd = build_render_command("in.mp4", "out.mp4", [], 1.0, 1.0, None, "", ORIGINAL, False,
                               source_duration=20.0)
    assert "apad" not in graph_of(cmd)
    assert "-t" not in cmd


MUSIC_CASES = {
    # name: (main has sound, mute, split screen, gif banner, gif main)
    "sound": (True, False, False, False, False),
    "sound_split": (True, False, True, False, False),
    "silent": (False, False, False, False, False),
    "silent_split": (False, False, True, False, False),
    "mute": (True, True, False, False, False),
    "mute_split": (True, True, True, False, False),
    "banner": (True, False, False, True, False),
    "silent_banner_split": (False, False, True, True, False),
    "gif_main": (False, False, False, False, True),
}


@needs_ffmpeg
@pytest.mark.parametrize("music_seconds", [1.0, 6.0], ids=["shorter_music", "longer_music"])
@pytest.mark.parametrize("case", list(MUSIC_CASES))
def test_clip_with_music_is_as_long_as_the_main_video(tmp_path, case, music_seconds):
    from conftest import make_clip
    has_sound, mute, split, banner_gif, gif_main = MUSIC_CASES[case]
    if gif_main:
        source = str(tmp_path / "main.gif")
        subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                        "-i", "testsrc=size=160x120:rate=10:duration=2.5", source], check=True)
    else:
        source = make_clip(tmp_path / "main.mp4", seconds=3, size="320x240", audio=has_sound)
    duration = probe(source)[2]
    music = str(tmp_path / "music.m4a")
    subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                    "-i", f"sine=frequency=880:duration={music_seconds}", music], check=True)
    filler = make_clip(tmp_path / "filler.mp4", seconds=0.5, size="320x240") if split else None
    banner = None
    if banner_gif:
        banner = str(tmp_path / "banner.gif")
        subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                        "-i", "testsrc=size=40x40:rate=10:duration=0.5", banner], check=True)
    out = tmp_path / "out.mp4"
    cmd = build_render_command(source, str(out), [], 1.0, 1.0, banner, "top_left", REELS_FORMAT_NAME, False,
                               mute_audio=mute, overlay_audio_path=music, filler_path=filler,
                               source_duration=duration, has_audio=has_sound, codec="libx264")
    subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error"] + cmd, check=True, timeout=60)
    assert probe(out)[2] == pytest.approx(duration, abs=0.2)

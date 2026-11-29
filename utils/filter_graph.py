"""Сборка команд ffmpeg для обработки и предпросмотра.

Модуль ничего не запускает и не зависит от Qt: на вход — настройки, на выход —
список аргументов. Раньше обработка и предпросмотр собирали граф фильтров
каждый своей копией кода, и правка в одной копии расходилась с другой.
"""
import os
import random
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .face_crop import face_crop_filter
from .constants import (
    FILTERS, OVERLAY_POSITIONS, REELS_WIDTH, REELS_HEIGHT, REELS_FORMAT_NAME,
)

NO_FILTER = "none"
RANDOM_FILTER = "random"
RANDOM_COLOR_FILTER = "random_color"
# The user's files are local; nothing inside them may make ffmpeg go elsewhere.
PROTOCOL_ARGS = ("-protocol_whitelist", "file")
DEFAULT_OVERLAY_POSITION = "x=(W-w)/2:y=(H-h)/2"


def resolve_filter_templates(names: Sequence[str], rng=None, preview: bool = False) -> List[str]:
    """Превращает выбранные в интерфейсе фильтры в готовые выражения ffmpeg.

    Случайные значения разыгрываются здесь, поэтому граф строится уже из
    готовых строк. В предпросмотре случайность заменяется постоянными
    значениями: кадр должен совпадать от нажатия к нажатию.
    """
    rng = rng or random
    names = list(names)
    templates = []
    random_in_list = RANDOM_FILTER in names
    for name in names:
        template = FILTERS.get(name)
        if not template or name == NO_FILTER:
            continue
        if preview and random_in_list and name != RANDOM_FILTER:
            continue
        resolved = ""
        if name == RANDOM_FILTER:
            if preview:
                resolved = FILTERS["sepia"]
            else:
                # Случайный цвет исключён: его шаблон с подстановками и
                # без них не разбирается ffmpeg.
                candidates = [key for key, value in FILTERS.items()
                              if value and key not in (NO_FILTER, RANDOM_FILTER, RANDOM_COLOR_FILTER)]
                if candidates:
                    resolved = FILTERS[rng.choice(candidates)]
        elif name == RANDOM_COLOR_FILTER:
            if preview:
                resolved = template.format(br=0.1, ct=1.1, sat=1.1, hue=2)
            else:
                resolved = template.format(br=rng.uniform(-0.15, 0.15), ct=rng.uniform(0.8, 1.2),
                                           sat=rng.uniform(0.8, 1.3), hue=rng.uniform(-5, 5))
        else:
            resolved = template
        if resolved:
            templates.append(resolved)
    return templates


@dataclass
class VideoGraph:
    """Параметры видеочасти графа — общие для обработки и предпросмотра."""
    output_format: str
    blur_background: bool = False
    crop_filter: Optional[str] = None
    filter_templates: Sequence[str] = field(default_factory=list)
    zoom_factor: float = 1.0
    filler_label: Optional[str] = None
    split_content_height: int = 1080
    content_on_top: bool = True
    subtitle_filter: Optional[str] = None
    speed_factor: float = 1.0
    overlay_label: Optional[str] = None
    overlay_pos: str = ""
    overlay_looped: bool = False
    final_format: str = "format=pix_fmts=yuv420p"
    face_crop: Optional[str] = None

    @property
    def is_reels(self) -> bool:
        return self.output_format == REELS_FORMAT_NAME

    @property
    def uses_split_screen(self) -> bool:
        return bool(self.filler_label) and self.is_reels


def build_split_screen_filter(
        content_node: str,
        filler_node: str,
        content_height: int,
        content_on_top: bool,
) -> str:
    """Складывает две панели в вертикальный кадр 1080x1920.

    Обе панели кадрируются по центру под свою высоту, а не вписываются с
    полями: залипалку принято показывать во всю ширину, без чёрных краёв.
    """
    target_w, target_h = REELS_WIDTH, REELS_HEIGHT
    content_h = max(2, min(target_h - 2, int(content_height)))
    content_h -= content_h % 2  # yuv420p не принимает нечётные размеры
    filler_h = target_h - content_h

    # setsar=1 обязателен: при разном пиксельном соотношении vstack
    # отказывается склеивать панели.
    panels = (
        f"{content_node}scale={target_w}:{content_h}:force_original_aspect_ratio=increase,"
        f"crop={target_w}:{content_h},setsar=1[sp_content];"
        f"{filler_node}scale={target_w}:{filler_h}:force_original_aspect_ratio=increase,"
        f"crop={target_w}:{filler_h},setsar=1[sp_filler];"
    )
    order = "[sp_content][sp_filler]" if content_on_top else "[sp_filler][sp_content]"
    # I loop the filler forever, so the stack has to end with the content.
    return panels + f"{order}vstack=inputs=2:shortest=1[formatted]"


def build_reels_frame(node: str, graph: VideoGraph) -> str:
    """Приводит кадр к 1080x1920 выбранным способом; выход — [formatted]."""
    target_w, target_h = REELS_WIDTH, REELS_HEIGHT
    if graph.uses_split_screen:
        return build_split_screen_filter(node, graph.filler_label,
                                         graph.split_content_height, graph.content_on_top)
    if graph.face_crop:
        # Кадр целиком из исходника, без полей и фона: окно 9:16 идёт за лицом.
        return f"{node}{graph.face_crop},scale={target_w}:{target_h},setsar=1[formatted]"
    if graph.blur_background:
        return (
            f"{node}split[original][original_copy];"
            f"[original_copy]scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
            f"crop={target_w}:{target_h}:(in_w-{target_w})/2:(in_h-{target_h})/2,"
            f"gblur=sigma=25[bg];"
            f"[original]scale={target_w}:{target_h}:force_original_aspect_ratio=decrease[fg];"
            f"[bg][fg]overlay=x=(W-w)/2:y=(H-h)/2:shortest=1[formatted]"
        )
    return (
        f"{node}scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
        f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:color=black[formatted]"
    )


def build_video_graph(main_label: str, graph: VideoGraph) -> List[str]:
    """Видеочасть filter_complex. Последний узел всегда называется [vout]."""
    parts = []
    node = main_label
    index = 0

    def next_label():
        nonlocal index
        label = f"[v{index}]"
        index += 1
        return label

    if graph.crop_filter:
        label = next_label()
        parts.append(f"{node}{graph.crop_filter}{label}")
        node = label

    if graph.is_reels:
        parts.append(build_reels_frame(node, graph))
        node = "[formatted]"

    for template in graph.filter_templates:
        label = next_label()
        parts.append(f"{node}{template}{label}")
        node = label

    zoom = graph.zoom_factor
    if abs(zoom - 1.0) > 1e-5:
        scale_label = next_label()
        parts.append(f"{node}scale=iw*{zoom}:ih*{zoom}:flags=bicubic{scale_label}")
        node = scale_label
        if zoom >= 1.0:
            crop_label = next_label()
            if graph.is_reels:
                tw, th = REELS_WIDTH, REELS_HEIGHT
                parts.append(f"{node}crop={tw}:{th}:(in_w-{tw})/2:(in_h-{th})/2{crop_label}")
            else:
                parts.append(f"{node}crop=iw/{zoom}:ih/{zoom}:"
                             f"(in_w-iw/{zoom})/2:(in_h-ih/{zoom})/2{crop_label}")
            node = crop_label

    if graph.subtitle_filter:
        label = next_label()
        parts.append(f"{node}{graph.subtitle_filter}{label}")
        node = label

    if abs(graph.speed_factor - 1.0) > 1e-5:
        parts.append(f"{node}setpts=PTS/{graph.speed_factor}[v_speed]")
        node = "[v_speed]"

    if graph.overlay_label:
        position = OVERLAY_POSITIONS.get(graph.overlay_pos, DEFAULT_OVERLAY_POSITION)
        alpha_label = f"[ovl{index}]"
        index += 1
        overlay_label = next_label()
        parts.append(f"{graph.overlay_label}format=rgba{alpha_label}")
        # A looped GIF banner never ends, so the result has to end with the video.
        ending = ":shortest=1" if graph.overlay_looped else ""
        parts.append(f"{node}{alpha_label}overlay={position}{ending}{overlay_label}")
        node = overlay_label

    parts.append(f"{node}{graph.final_format}[vout]")
    return parts


def atempo_chain(speed: float) -> List[str]:
    """atempo принимает 0.5..2.0, поэтому крайние значения раскладываем на звенья."""
    filters = []
    tempo = speed
    while tempo > 2.0:
        filters.append("atempo=2.0")
        tempo /= 2.0
    while tempo < 0.5:
        filters.append("atempo=0.5")
        tempo /= 0.5
    if abs(tempo - 1.0) > 1e-5:
        filters.append(f"atempo={tempo}")
    return filters


def build_audio_graph(
        main_audio_label: Optional[str],
        overlay_audio_label: Optional[str],
        mute_audio: bool,
        original_volume: float,
        overlay_volume: float,
        speed_factor: float,
        pitch: float = 1.0,
        pad_to_video: bool = False,
) -> Tuple[List[str], Optional[str]]:
    """Звуковая часть графа и имя выходного узла (или None, если звука нет)."""
    parts = []
    sources = []
    if main_audio_label and not mute_audio:
        parts.append(f"{main_audio_label}volume={original_volume}[a_orig_vol]")
        sources.append("[a_orig_vol]")
    if overlay_audio_label:
        parts.append(f"{overlay_audio_label}volume={overlay_volume}[a_over_vol]")
        sources.append("[a_over_vol]")
    if not sources:
        return parts, None

    node = sources[0]
    if len(sources) > 1:
        parts.append(f"{''.join(sources)}amix=inputs={len(sources)}:duration=longest[a_mixed]")
        node = "[a_mixed]"

    if abs(speed_factor - 1.0) > 1e-5:
        tempo = atempo_chain(speed_factor)
        if tempo:
            parts.append(f"{node}{','.join(tempo)}[a_speed]")
            node = "[a_speed]"

    if abs(pitch - 1.0) > 1e-6:
        # Сдвиг тона — единственный приём из отобранных, про который в
        # исследованиях прямо сказано, что отпечаток звука его не переносит.
        # Меньше процента на слух не различимо.
        parts.append(f"{node}rubberband=pitch={pitch}[apitch]")
        node = "[apitch]"

    if pad_to_video:
        # Music shorter than the clip: silence (or the original sound) goes on
        # to the end of the picture instead of cutting the video at the music.
        parts.append(f"{node}apad[aout]")
    else:
        parts.append(f"{node}anull[aout]")
    return parts, "[aout]"


def escape_filter_path(path: str) -> str:
    """Путь для аргумента фильтра: двоеточие диска иначе читается как разделитель."""
    return path.replace('\\', '/').replace(':', '\\:')


def quality_args(codec: str, quality: int) -> List[str]:
    if "nvenc" in codec or "amf" in codec:
        return ["-cq", str(quality)]
    if "qsv" in codec:
        return ["-global_quality", str(quality)]
    return ["-preset", "veryfast", "-crf", str(quality)]


def _face_crop(keypoints, time_offset: float) -> Optional[str]:
    return face_crop_filter(keypoints, time_offset) if keypoints else None


def build_render_command(
        in_path: str,
        out_path: str,
        filter_templates: Sequence[str],
        zoom_factor: float,
        speed_factor: float,
        overlay_file: Optional[str],
        overlay_pos: str,
        output_format: str,
        blur_background: bool,
        mute_audio: bool = False,
        strip_metadata: bool = False,
        codec: str = "libx264",
        subtitle_filter: Optional[str] = None,
        crop_filter: Optional[str] = None,
        overlay_audio_path: Optional[str] = None,
        original_volume: float = 1.0,
        overlay_volume: float = 1.0,
        filler_path: Optional[str] = None,
        split_content_height: int = 1080,
        content_on_top: bool = True,
        unique: Optional[Dict] = None,
        source_duration: float = 0.0,
        has_audio: bool = True,
        face_keypoints: Optional[Sequence] = None,
) -> List[str]:
    """Аргументы ffmpeg (без пути к самому ffmpeg) для обработки одного файла."""
    is_gif_input = in_path.lower().endswith('.gif')
    has_overlay_audio = bool(overlay_audio_path) and os.path.exists(overlay_audio_path)
    cmd = []
    input_count = 0

    if is_gif_input:
        cmd.extend([*PROTOCOL_ARGS, "-i", in_path])
        main_audio_label = None
    else:
        if unique and unique['head'] > 0:
            cmd.extend(["-ss", f"{unique['head']:.3f}"])
        cmd.extend([*PROTOCOL_ARGS, "-i", in_path])
        # [0:a] у файла без звуковой дорожки роняет весь граф.
        main_audio_label = "[0:a]" if has_audio else None
    input_count += 1

    # Фоновый ролик для разделения экрана. Зацикливаем: залипалки обычно
    # короче исходного видео, а обрывать картинку на середине нельзя.
    # Длину ограничит -shortest по основному видео.
    filler_label = None
    if filler_path and os.path.exists(filler_path):
        cmd.extend(["-stream_loop", "-1", *PROTOCOL_ARGS, "-i", filler_path])
        filler_label = f"[{input_count}:v]"
        input_count += 1

    overlay_label = None
    overlay_looped = False
    if overlay_file and os.path.exists(overlay_file):
        if overlay_file.lower().endswith('.gif'):
            overlay_looped = True
            cmd.extend(["-stream_loop", "-1"])
        cmd.extend([*PROTOCOL_ARGS, "-i", overlay_file])
        overlay_label = f"[{input_count}:v]"
        input_count += 1

    overlay_audio_label = None
    if has_overlay_audio:
        cmd.extend([*PROTOCOL_ARGS, "-i", overlay_audio_path])
        overlay_audio_label = f"[{input_count}:a]"
        input_count += 1

    if unique and abs(unique['speed'] - 1.0) > 1e-6 and abs(speed_factor - 1.0) <= 1e-5:
        # Разброс скорости применяем только когда человек не задал её сам:
        # его настройка важнее случайной.
        speed_factor = unique['speed']

    graph = VideoGraph(
        output_format=output_format,
        blur_background=blur_background,
        crop_filter=crop_filter,
        filter_templates=filter_templates,
        zoom_factor=zoom_factor,
        filler_label=filler_label,
        split_content_height=split_content_height,
        content_on_top=content_on_top,
        subtitle_filter=subtitle_filter,
        speed_factor=speed_factor,
        overlay_label=overlay_label,
        overlay_pos=overlay_pos,
        overlay_looped=overlay_looped,
        face_crop=_face_crop(face_keypoints, unique['head'] if unique and not is_gif_input else 0.0),
    )
    parts = build_video_graph("[0:v]", graph)
    audio_parts, audio_out = build_audio_graph(
        main_audio_label, overlay_audio_label, mute_audio,
        original_volume, overlay_volume, speed_factor,
        pitch=unique['pitch'] if unique else 1.0,
        pad_to_video=has_overlay_audio)
    parts.extend(audio_parts)

    cmd.extend(["-filter_complex", ";".join(filter(None, parts))])
    cmd.extend(["-map", "[vout]"])
    if audio_out:
        cmd.extend(["-map", audio_out, "-c:a", "aac", "-b:a", "128k"])
    else:
        cmd.append("-an")

    cmd.extend(["-c:v", codec])
    cmd.extend(quality_args(codec, unique['crf'] if unique else 24))
    # keep is in source seconds; -t counts output time, so I divide by speed.
    keep = None
    if unique:
        # Размер группы кадров меняет структуру потока, а не картинку.
        if unique['gop']:
            cmd.extend(["-g", str(unique['gop'])])
        if unique['tail'] > 0 and source_duration > 0:
            trimmed = source_duration - unique['head'] - unique['tail']
            if trimmed > 1.0:
                keep = trimmed
    if keep is None and (graph.uses_split_screen or has_overlay_audio) and source_duration > 0:
        # Without an audio stream (-an: silent source, GIF, mute) -shortest cuts
        # nothing and the looped filler never ends, so I set the length myself.
        # With music the audio is padded and may be longer than the video, so
        # the main video's length has to be explicit there too.
        head = unique['head'] if unique and not is_gif_input else 0.0
        keep = source_duration - head
    if keep is not None and keep > 0:
        cmd.extend(["-t", f"{keep / speed_factor:.3f}"])
    if strip_metadata:
        cmd.extend(["-map_metadata", "-1", "-map_chapters", "-1"])
    # Залипалка подаётся с -stream_loop -1, поэтому без -shortest рендер не
    # закончится никогда: длину должно задавать основное видео.
    cmd.append("-shortest")
    return ["-y"] + cmd + [out_path]


def build_preview_command(
        in_path: str,
        out_path: str,
        filter_templates: Sequence[str],
        zoom_factor: float,
        overlay_file: Optional[str],
        overlay_pos: str,
        output_format: str,
        blur_background: bool,
        crop_filter: Optional[str] = None,
        filler_path: Optional[str] = None,
        split_content_height: int = 1080,
        content_on_top: bool = True,
        seek_seconds: float = 0.0,
        subtitle_filter: Optional[str] = None,
        face_keypoints: Optional[Sequence] = None,
) -> List[str]:
    """Аргументы ffmpeg для одного кадра предпросмотра."""
    is_gif_input = in_path.lower().endswith('.gif')
    cmd = ["-y"]
    if not is_gif_input:
        cmd.extend(["-ss", str(seek_seconds)])
    cmd.extend([*PROTOCOL_ARGS, "-i", in_path])
    input_count = 1

    filler_label = None
    if filler_path and os.path.exists(filler_path):
        cmd.extend([*PROTOCOL_ARGS, "-i", filler_path])
        filler_label = f"[{input_count}:v]"
        input_count += 1

    overlay_label = None
    if overlay_file and os.path.exists(overlay_file):
        cmd.extend([*PROTOCOL_ARGS, "-i", overlay_file])
        overlay_label = f"[{input_count}:v]"
        input_count += 1

    graph = VideoGraph(
        output_format=output_format,
        blur_background=blur_background,
        crop_filter=crop_filter,
        filter_templates=filter_templates,
        zoom_factor=zoom_factor,
        filler_label=filler_label,
        split_content_height=split_content_height,
        content_on_top=content_on_top,
        subtitle_filter=subtitle_filter,
        overlay_label=overlay_label,
        overlay_pos=overlay_pos,
        final_format="format=rgba",
        face_crop=_face_crop(face_keypoints, seek_seconds if not is_gif_input else 0.0),
    )
    cmd.extend(["-filter_complex", ";".join(build_video_graph("[0:v]", graph))])
    cmd.extend(["-map", "[vout]", "-vframes", "1", out_path])
    return cmd

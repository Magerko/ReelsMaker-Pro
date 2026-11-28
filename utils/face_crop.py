"""Кадрирование 9:16 по лицу: от точек детектора до фильтра crop.

Детектор (face_track) отдаёт центр лица дважды в секунду. Если вести кадр
прямо за этими точками, картинка дёргается: детектор ошибается на несколько
пикселей от кадра к кадру и иногда теряет лицо. Поэтому траектория:
1) заполняет пропуски ближайшим найденным положением;
2) проходит медианный фильтр — убирает одиночные выбросы;
3) получает «мёртвую зону» — камера стоит, пока лицо не уйдёт от центра
   заметно, и только тогда догоняет;
4) сглаживается скользящим средним — разгон и торможение без рывков;
5) упрощается до нескольких десятков опорных точек (Рамер — Дуглас — Пекер),
   чтобы выражение для ffmpeg оставалось коротким.
Между опорными точками кадр движется линейно.
"""
import json
import logging
import os
from typing import List, Optional, Sequence, Tuple

from .cancel import CancelToken
from .worker_process import run_worker

logger = logging.getLogger(__name__)

FACE_FLAG = '--face-track'  # то же, что transcribe_cli.FACE_FLAG
MIN_DETECTED_SHARE = 0.1
MEDIAN_WINDOW = 5
DEAD_ZONE = 0.04
SMOOTH_WINDOW = 5
RDP_EPSILON = 0.004
# Каждая точка — около 45 символов выражения, а командная строка Windows
# ограничена 32 767 символами на всю команду ffmpeg.
MAX_KEYPOINTS = 300
MAX_EPSILON = 0.03
# Choosing whom to follow when several people are in the frame.
MATCH_DISTANCE = 1.0  # the same person moves less than a face width per sample
MIN_MATCH_WIDTH = 0.06
SWITCH_RATIO = 1.5  # another face must be this much wider (about 2.25x the area)
SWITCH_SECONDS = 1.0  # ... for this long
LOST_SECONDS = 1.5  # the current face is gone this long: take the largest one

Keypoint = Tuple[float, float]


def _median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def _window(values: List[float], index: int, size: int) -> List[float]:
    half = size // 2
    return values[max(0, index - half):index + half + 1]


def _rdp(points: List[Keypoint], epsilon: float) -> List[Keypoint]:
    """Рамер — Дуглас — Пекер без рекурсии: час видео — это 7200 точек."""
    if len(points) < 3:
        return list(points)
    keep = {0, len(points) - 1}
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        (t0, x0), (t1, x1) = points[first], points[last]
        worst, worst_index = -1.0, None
        for index in range(first + 1, last):
            t, x = points[index]
            expected = x0 + (x1 - x0) * (t - t0) / (t1 - t0) if t1 > t0 else x0
            if abs(x - expected) > worst:
                worst, worst_index = abs(x - expected), index
        if worst_index is not None and worst > epsilon:
            keep.add(worst_index)
            stack += [(first, worst_index), (worst_index, last)]
    return [points[i] for i in sorted(keep)]


def _faces_of(sample: dict) -> List[Tuple[float, float]]:
    faces = sample.get('faces')
    if faces is None:
        # Older tracks keep only the largest face of each frame.
        return [] if sample.get('x') is None else [(float(sample['x']), float(sample.get('w') or 0.1))]
    return [(float(x), float(w)) for x, w in faces]


def follow_subject(samples: Sequence[dict]) -> List[Optional[float]]:
    """Centre x of the one person the window follows, per sample (None = not seen).

    Picking the largest face in every frame made the window swing between two
    people of the same size several times a minute, cutting both in half. I
    stay with the current person and switch only when another face is clearly
    larger for a while, or when the current one has been gone long enough.
    """
    current: Optional[Tuple[float, float]] = None
    lost_since = bigger_since = None
    xs: List[Optional[float]] = []
    for sample in samples:
        t = float(sample['t'])
        faces = _faces_of(sample)
        largest = max(faces, key=lambda f: f[1]) if faces else None
        if current is None:
            current = largest
            xs.append(current[0] if current else None)
            continue
        match = min(faces, key=lambda f: abs(f[0] - current[0])) if faces else None
        if match is not None and abs(match[0] - current[0]) > max(current[1], MIN_MATCH_WIDTH) * MATCH_DISTANCE:
            match = None
        if match is None:
            lost_since = t if lost_since is None else lost_since
            bigger_since = None
            if largest is not None and t - lost_since >= LOST_SECONDS:
                current, lost_since = largest, None
                xs.append(current[0])
            else:
                xs.append(None)
            continue
        lost_since = None
        current = match
        if largest is not match and largest[1] > match[1] * SWITCH_RATIO:
            bigger_since = t if bigger_since is None else bigger_since
            if t - bigger_since >= SWITCH_SECONDS:
                current, bigger_since = largest, None
        else:
            bigger_since = None
        xs.append(current[0])
    return xs


def smooth_track(samples: Sequence[dict]) -> Optional[List[Keypoint]]:
    """Опорные точки (t, x) или None, если лицо почти не находилось."""
    samples = [s for s in samples if s.get('t') is not None]
    if not samples:
        return None
    xs: List[Optional[float]] = follow_subject(samples)
    found = [x for x in xs if x is not None]
    if len(found) < max(1, MIN_DETECTED_SHARE * len(samples)):
        return None

    times = [float(s['t']) for s in samples]
    last = next(x for x in xs if x is not None)
    for index, x in enumerate(xs):
        if x is None:
            xs[index] = last
        else:
            last = x

    xs = [_median(_window(xs, i, MEDIAN_WINDOW)) for i in range(len(xs))]

    camera = xs[0]
    held = []
    for x in xs:
        if x - camera > DEAD_ZONE:
            camera = x - DEAD_ZONE
        elif camera - x > DEAD_ZONE:
            camera = x + DEAD_ZONE
        held.append(camera)

    smooth = [sum(_window(held, i, SMOOTH_WINDOW)) / len(_window(held, i, SMOOTH_WINDOW))
              for i in range(len(held))]

    points = list(zip(times, smooth))
    epsilon = RDP_EPSILON
    simplified = _rdp(points, epsilon)
    while len(simplified) > MAX_KEYPOINTS and epsilon < MAX_EPSILON:
        epsilon *= 1.5
        simplified = _rdp(points, epsilon)
    if len(simplified) > MAX_KEYPOINTS:
        # Длинный ролик, где лицо всё время ходит: грубое упрощение срезало бы
        # движение целиком, поэтому берём точки через равные промежутки.
        step = (len(points) - 1) / (MAX_KEYPOINTS - 1)
        simplified = [points[round(i * step)] for i in range(MAX_KEYPOINTS)]
    return [(round(t, 3), round(min(1.0, max(0.0, x)), 4)) for t, x in simplified]


def position_expression(keypoints: Sequence[Keypoint], time_offset: float = 0.0) -> str:
    """Кусочно-линейная функция времени для выражений ffmpeg.

    t в фильтре идёт от начала обработанного куска: если начало файла срезано
    (уникализация) или предпросмотр взят с середины, time_offset возвращает
    его к времени исходного файла, в котором считал детектор.
    """
    if not keypoints:
        return "0.5"
    clock = f"(t+{time_offset:.3f})" if time_offset else "t"
    terms = [f"{keypoints[0][1]:.4f}"]
    for (t0, x0), (t1, x1) in zip(keypoints, keypoints[1:]):
        span = t1 - t0
        if span <= 0 or abs(x1 - x0) < 1e-4:
            continue
        terms.append(f"{(x1 - x0) / span:+.6f}*clip({clock}-{t0:.3f},0,{span:.3f})")
    return "".join(terms)


def face_crop_filter(keypoints: Sequence[Keypoint], time_offset: float = 0.0) -> str:
    """crop до 9:16 вокруг лица. Значения в кавычках: внутри них запятые не
    делят граф на фильтры."""
    center = position_expression(keypoints, time_offset)
    return ("crop=w='min(iw,2*trunc(ih*9/32))':h='min(ih,2*trunc(iw*8/9))'"
            f":x='max(0,min(iw-ow,({center})*iw-ow/2))':y='(ih-oh)/2'")


def detect_face_track(video: str, ffmpeg: str, temp_dir: str, crop_filter: Optional[str] = None,
                      start: float = 0.0, duration: float = 0.0, progress_callback=None,
                      cancel_token: Optional[CancelToken] = None) -> Optional[List[Keypoint]]:
    """Запускает детектор в процессе распознавания и сглаживает результат."""
    out_path = os.path.join(temp_dir, f"faces_{os.getpid()}_{id(video)}_{int(start * 1000)}.json")
    arguments = [FACE_FLAG, '--video', video, '--out', out_path, '--ffmpeg', ffmpeg,
                 '--crop', crop_filter or '', '--start', f"{start:.3f}", '--duration', f"{duration:.3f}"]
    try:
        run_worker(arguments, progress_callback, cancel_token, 'faces')
        with open(out_path, encoding='utf-8') as handle:
            samples = json.load(handle)
    finally:
        try:
            os.remove(out_path)
        except OSError:
            pass
    keypoints = smooth_track(samples)
    found = sum(1 for s in samples if s.get('x') is not None)
    logger.info("Face track for %s: %d of %d frames with a face, %s keypoints",
                video, found, len(samples), len(keypoints) if keypoints else 0)
    return keypoints

"""Где в кадре лицо — по времени. Для кадрирования 9:16 по лицу.

Работает в процессе распознавания речи (rm-transcribe): там уже есть numpy и
onnxruntime, так что детектор не добавляет к сборке ничего, кроме модели в
230 КБ. Здесь, как и в transcribe_cli, нельзя импортировать PyQt5 и пакет
utils: в сборке этот модуль лежит отдельно от остального кода.

Детектор — YuNet (OpenCV Zoo, MIT), вариант с динамическим размером входа.
Кадры отдаёт ffmpeg в формате PPM через канал, по два в секунду.
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

MODEL_FILE = 'face_detection_yunet_2026may.onnx'
SAMPLE_FPS = 2.0
# Half a second of any sane video decodes far faster than this; silence that
# long means ffmpeg is stuck, and the caller falls back to the frame centre.
STALL_SECONDS = 30.0
ANALYSIS_WIDTH = 640
MIN_SCORE = 0.6
STRIDES = (8, 16, 32)


def model_path():
    roots = []
    if getattr(sys, 'frozen', False):
        roots.append(getattr(sys, '_MEIPASS', os.path.dirname(sys.executable)))
    roots.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for root in roots:
        candidate = os.path.join(root, 'resources', 'models', MODEL_FILE)
        if os.path.exists(candidate):
            return candidate
    raise FileNotFoundError(MODEL_FILE)


class FaceDetector:
    def __init__(self, path=None):
        import onnxruntime

        options = onnxruntime.SessionOptions()
        # Распознавание и рендер соседнего файла идут параллельно: детектору
        # хватит пары потоков.
        options.intra_op_num_threads = 2
        self.session = onnxruntime.InferenceSession(
            path or model_path(), options, providers=['CPUExecutionProvider'])
        self.outputs = [o.name for o in self.session.get_outputs()]

    def detect(self, bgr):
        """Лица на кадре BGR (H, W, 3): список (cx, cy, w, h, score) в пикселях."""
        import numpy

        height, width = bgr.shape[:2]
        pad_h = (height + 31) // 32 * 32
        pad_w = (width + 31) // 32 * 32
        blob = numpy.zeros((1, 3, pad_h, pad_w), dtype=numpy.float32)
        blob[0, :, :height, :width] = bgr.transpose(2, 0, 1)
        result = dict(zip(self.outputs, self.session.run(self.outputs, {'input': blob})))

        faces = []
        for stride in STRIDES:
            cols, rows = pad_w // stride, pad_h // stride
            cls = numpy.clip(result[f'cls_{stride}'][0, :, 0], 0, 1)
            obj = numpy.clip(result[f'obj_{stride}'][0, :, 0], 0, 1)
            score = numpy.sqrt(cls * obj)
            keep = numpy.nonzero(score >= MIN_SCORE)[0]
            if not len(keep):
                continue
            bbox = result[f'bbox_{stride}'][0, keep]
            col, row = keep % cols, keep // cols
            for i, index in enumerate(keep):
                if row[i] >= rows:
                    continue
                cx = (col[i] + bbox[i, 0]) * stride
                cy = (row[i] + bbox[i, 1]) * stride
                w = float(numpy.exp(bbox[i, 2])) * stride
                h = float(numpy.exp(bbox[i, 3])) * stride
                faces.append((float(cx), float(cy), w, h, float(score[index])))
        return faces


def distinct_faces(faces, frame_width):
    """One (centre x, width) per person as fractions of the frame, largest first.

    YuNet answers with several overlapping anchors per face; I keep the
    strongest one and drop every box whose centre lies inside a kept one.
    """
    kept = []
    for cx, cy, w, h, score in sorted(faces, key=lambda f: f[2] * f[3] * f[4], reverse=True):
        if all(abs(cx - kx) > max(w, kw) / 2 or abs(cy - ky) > max(h, kh) / 2 for kx, ky, kw, kh in kept):
            kept.append((cx, cy, w, h))
    return [(round(cx / frame_width, 4), round(w / frame_width, 4)) for cx, _, w, _ in kept]


def main_face(faces, frame_width):
    """Самое крупное уверенное лицо: в кадре с несколькими людьми это обычно
    тот, кто говорит в камеру. Возвращает (центр x, ширина) в долях кадра."""
    if not faces:
        return None
    cx, _, w, _, _ = max(faces, key=lambda f: f[2] * f[3] * f[4])
    return cx / frame_width, w / frame_width


def read_ppm_frames(stream):
    """Кадры из потока PPM (P6) один за другим как массивы BGR."""
    import numpy

    def token():
        value = b''
        while True:
            char = stream.read(1)
            if not char:
                return None
            if char == b'#':
                stream.readline()
                continue
            if char.isspace():
                if value:
                    return value
                continue
            value += char

    while True:
        magic = token()
        if magic is None:
            return
        if magic != b'P6':
            raise ValueError('unexpected frame format %r' % magic)
        width, height, maxval = int(token()), int(token()), int(token())
        if maxval != 255:
            raise ValueError('unexpected PPM depth %d' % maxval)
        size = width * height * 3
        data = stream.read(size)
        if len(data) < size:
            return
        rgb = numpy.frombuffer(data, dtype=numpy.uint8).reshape(height, width, 3)
        yield rgb[:, :, ::-1]


def track(ffmpeg, video, crop_filter='', start=0.0, duration=0.0, progress=None, detector=None,
          stall_timeout=STALL_SECONDS):
    """Список {"t", "x", "w", "faces"} на каждый проанализированный кадр; x=None — лица нет.

    x and w describe the largest face, faces lists every person found as
    (x, w); face_crop.follow_subject decides which one the window follows.

    t отсчитывается от начала файла, x и w — доли ширины кадра после
    crop_filter (обрезки чёрных полос), то есть того же кадра, который потом
    кадрируется.
    """
    detector = detector or FaceDetector()
    filters = [f for f in (crop_filter, f'fps={SAMPLE_FPS}', f'scale={ANALYSIS_WIDTH}:-2') if f]
    command = [ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error']
    if start > 0:
        command += ['-ss', '%.3f' % start]
    command += ['-protocol_whitelist', 'file', '-i', video]
    if duration > 0:
        command += ['-t', '%.3f' % duration]
    command += ['-an', '-vf', ','.join(filters), '-c:v', 'ppm', '-f', 'image2pipe', 'pipe:1']
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    samples = []
    # On a damaged file ffmpeg writes a line per broken packet. A stderr pipe
    # nobody reads fills up, ffmpeg blocks on it and stops sending frames, so
    # I send stderr to a file and read it only at the end.
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors,
                                   stdin=subprocess.DEVNULL, creationflags=flags)
        last_frame = [time.monotonic()]
        stalled = threading.Event()
        finished = threading.Event()

        def watchdog():
            while not finished.wait(0.5):
                if time.monotonic() - last_frame[0] > stall_timeout:
                    stalled.set()
                    process.kill()
                    return

        threading.Thread(target=watchdog, daemon=True).start()
        try:
            for index, frame in enumerate(read_ppm_frames(process.stdout)):
                last_frame[0] = time.monotonic()
                faces = detector.detect(frame)
                found = main_face(faces, frame.shape[1])
                # fps отдаёт последний кадр своего интервала, то есть кадр из
                # середины между отсчётами, а не с их начала (проверено на 25 и 30 к/с).
                samples.append({'t': round(start + (index + 0.5) / SAMPLE_FPS, 3),
                                'x': None if found is None else round(found[0], 4),
                                'w': None if found is None else round(found[1], 4),
                                'faces': distinct_faces(faces, frame.shape[1])})
                if progress and duration > 0:
                    progress(min(99, int(index / SAMPLE_FPS / duration * 100)))
        finally:
            finished.set()
            process.stdout.close()
            code = process.wait()
            errors.seek(0)
            error = errors.read()[-2000:].decode('utf-8', 'replace')
    if stalled.is_set():
        raise RuntimeError('no frame from ffmpeg for %d s, giving up' % stall_timeout)
    if code != 0 and not samples:
        raise RuntimeError('ffmpeg exited with %d: %s' % (code, error.strip()[-500:]))
    return samples


def main(argv):
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument('--video', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--ffmpeg', required=True)
    parser.add_argument('--crop', default='')
    parser.add_argument('--start', type=float, default=0.0)
    parser.add_argument('--duration', type=float, default=0.0)
    args = parser.parse_args(argv)

    def progress(value):
        print('PROGRESS %d' % value, file=sys.stderr, flush=True)

    try:
        samples = track(args.ffmpeg, args.video, args.crop, args.start, args.duration, progress)
        with open(args.out, 'w', encoding='utf-8') as handle:
            json.dump(samples, handle)
    except Exception as error:
        print('ERROR %s' % str(error).replace('\n', ' '), file=sys.stderr, flush=True)
        return 1
    progress(100)
    return 0

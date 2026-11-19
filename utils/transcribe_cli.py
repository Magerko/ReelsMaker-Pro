"""Дочерний процесс распознавания речи.

Запускается отдельно от интерфейса намеренно: Qt и ctranslate2 конфликтуют при
загрузке нативных библиотек, и если Qt загрузился первым, обращение к модели
роняет процесс без единого сообщения. Отдельный процесс загруженных Qt
библиотек не наследует.

Здесь нельзя импортировать PyQt5 — ни прямо, ни через utils. Прогресс идёт в
stderr строками «PROGRESS n», готовый SRT пишется в файл.
"""
import argparse
import json
import sys

WORKER_FLAG = '--transcribe-worker'
FACE_FLAG = '--face-track'

# Интерфейс передаёт коды ISO 639-1. Названия остались для совместимости с
# прежними версиями, где в настройках хранилось слово, а не код: немецкий и
# остальные языки из списка тогда до модели не доходили.
LANGUAGE_CODES = {
    'русский': 'ru', 'russian': 'ru',
    'английский': 'en', 'english': 'en',
    'украинский': 'uk', 'ukrainian': 'uk',
    'german': 'de', 'french': 'fr', 'spanish': 'es', 'italian': 'it', 'chinese': 'zh',
}
AUTO_LANGUAGE = ('', 'auto', 'auto-detect')


def _emit(kind, value):
    print('%s %s' % (kind, value), file=sys.stderr, flush=True)


def _format_time(seconds):
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    ms = int((s - int(s)) * 1000)
    return '%02d:%02d:%02d,%03d' % (int(h), int(m), int(s), ms)


def probe_cuda(model_name='tiny'):
    """Модель на видеокарте, проверенная коротким прогоном, или исключение.

    cuBLAS и cuDNN подгружаются лениво: модель на CUDA создаётся и без них, а
    падает уже на первом кадре звука. Поэтому прогоняем секунду тишины сразу,
    пока ещё можно спокойно откатиться на процессор.
    """
    import ctranslate2
    import numpy
    from faster_whisper import WhisperModel

    if ctranslate2.get_cuda_device_count() < 1:
        raise RuntimeError('no CUDA device')
    model = WhisperModel(model_name, device='cuda', compute_type='float16')
    segments, _ = model.transcribe(numpy.zeros(16000, dtype=numpy.float32), language='en')
    list(segments)
    return model


def load_model(model_name, device):
    """Возвращает (модель, 'cuda'|'cpu'). Любая ошибка CUDA — откат на CPU."""
    from faster_whisper import WhisperModel

    if device in ('auto', 'cuda'):
        try:
            return probe_cuda(model_name), 'cuda'
        except Exception as error:
            _emit('FALLBACK', 'cuda unavailable: %s' % str(error).replace('\n', ' '))
    # int8 на CPU: та же модель, но без тяжёлой зависимости от torch и заметно
    # быстрее на машинах без видеокарты.
    return WhisperModel(model_name, device='cpu', compute_type='int8'), 'cpu'


def read_wav_samples(path):
    """16-битный WAV в float32 для модели — без PyAV.

    faster-whisper 1.2.1 открывает файлы через av.open(metadata_errors=...),
    а PyAV 19 этот аргумент уже не принимает: на свежей установке
    распознавание падало на первом же файле. Звук и так готовит ffmpeg в
    нужном виде (16 кГц, моно), поэтому читаем его сами.
    """
    import wave

    import numpy

    with wave.open(path, 'rb') as handle:
        if handle.getsampwidth() != 2:
            return None
        channels = handle.getnchannels()
        rate = handle.getframerate()
        data = numpy.frombuffer(handle.readframes(handle.getnframes()), dtype=numpy.int16)
    if rate != 16000:
        return None
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data.astype(numpy.float32) / 32768.0


def transcribe(model, args, language):
    audio = args.audio
    if audio.lower().endswith('.wav'):
        try:
            samples = read_wav_samples(audio)
        except Exception:
            samples = None
        if samples is not None:
            audio = samples
    segments, info = model.transcribe(audio, language=language, word_timestamps=True)

    total = getattr(info, 'duration', 0) or 0
    lines = []
    timed_segments = []
    index = 1
    # segments — генератор: распознавание идёт по мере обхода, поэтому прогресс
    # отдаём прямо здесь.
    for segment in segments:
        words = getattr(segment, 'words', None)
        if not words:
            continue
        timed_segments.append({
            'start': segment.start, 'end': segment.end,
            # Слово хранится с ведущим пробелом, как его отдаёт модель: в
            # китайском пробелов между словами нет, и вставлять их нельзя.
            'words': [{'start': w.start, 'end': w.end, 'word': w.word} for w in words],
        })
        for start in range(0, len(words), args.words_per_line):
            chunk = words[start:start + args.words_per_line]
            if not chunk:
                continue
            text = ''.join(word.word for word in chunk).strip()
            lines.append('%d\n%s --> %s\n%s\n\n' % (
                index, _format_time(chunk[0].start), _format_time(chunk[-1].end), text))
            index += 1
        if total > 0:
            _emit('PROGRESS', min(99, int(segment.end / total * 100)))
    return lines, timed_segments


def run(args):
    _emit('STAGE', 'loading')
    model, device = load_model(args.model, args.device)
    _emit('DEVICE', device)

    language = None
    if args.language and args.language.lower() not in AUTO_LANGUAGE:
        language = LANGUAGE_CODES.get(args.language.lower(), args.language.lower())

    _emit('STAGE', 'transcribing')
    try:
        lines, timed_segments = transcribe(model, args, language)
    except Exception as error:
        if device != 'cuda':
            raise
        # Видеокарта прошла пробу, но сдалась на настоящем файле (например,
        # не хватило памяти) — доделываем на процессоре, а не роняем файл.
        _emit('FALLBACK', 'cuda failed mid-file: %s' % str(error).replace('\n', ' '))
        model, device = load_model(args.model, 'cpu')
        _emit('DEVICE', device)
        lines, timed_segments = transcribe(model, args, language)

    with open(args.srt, 'w', encoding='utf-8') as handle:
        handle.write(''.join(lines))
    if args.words_json:
        # Время каждого слова — для режима с подсветкой текущего слова.
        with open(args.words_json, 'w', encoding='utf-8') as handle:
            json.dump(timed_segments, handle, ensure_ascii=False)
    _emit('PROGRESS', 100)
    return 0


def main(argv):
    if argv[:1] == [FACE_FLAG]:
        # Поиск лиц живёт в этом же процессе: numpy и onnxruntime в сборке есть
        # только здесь. Модуль лежит рядом и в исходниках, и в сборке.
        try:
            import face_track
        except ImportError:
            from utils import face_track
        return face_track.main(argv[1:])
    parser = argparse.ArgumentParser()
    parser.add_argument(WORKER_FLAG, action='store_true', dest='worker')
    parser.add_argument('--audio', required=True)
    parser.add_argument('--srt', required=True)
    parser.add_argument('--model', default='base')
    parser.add_argument('--language', default='')
    parser.add_argument('--words-per-line', type=int, default=5, dest='words_per_line')
    parser.add_argument('--words-json', default='', dest='words_json')
    parser.add_argument('--device', default='auto', choices=('auto', 'cpu', 'cuda'))
    args = parser.parse_args(argv)
    try:
        return run(args)
    except Exception as error:
        _emit('ERROR', error)
        return 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

"""Проверка, заработает ли распознавание речи на видеокарте.

Раньше скрипт импортировал torch, которого нет в зависимостях: распознавание
давно идёт через faster-whisper и ctranslate2. Теперь он делает ровно то же,
что программа в режиме «Авто», и печатает причину, если видеокарта не подошла.
"""
import sys

from utils.transcribe_cli import probe_cuda


def main():
    import ctranslate2
    count = ctranslate2.get_cuda_device_count()
    print(f"CUDA devices visible to ctranslate2: {count}")
    try:
        probe_cuda('tiny')
    except Exception as error:
        print(f"Speech recognition will use the CPU: {error}")
        return 1
    print("Speech recognition will use the GPU (CUDA, float16).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

# ReelsMaker Pro

**English** · [Русский](README.ru.md) · [Українська](README.uk.md) · [简体中文](README.zh.md)

Batch-convert videos for Reels, TikTok and Shorts: vertical 9:16 frame, filters, automatic subtitles, overlays and music. Runs on Windows, works offline, free.

**[Download the Windows installer](https://github.com/Magerko/ReelsMaker-Pro/releases/latest)** — the `ReelsMakerPro-…-setup.exe` file. Windows 10/11, 64-bit. No administrator rights needed; ffmpeg and speech recognition are included.

## Features

- **Batch processing** — a whole list of videos and GIFs in one go. A file that fails does not stop the batch; at the end you get a report: how many succeeded and what went wrong with the rest.
- **Reels/TikTok format 1080x1920** — black bars, a blurred copy of the video as background, or a split screen with a looping filler clip.
- **Follow the face** (optional) — instead of fitting the whole frame, a 9:16 window moves after the speaker's face; without a face it stays in the center.
- **Black bar cropping** — letterbox borders of the source are detected and removed automatically.
- **27 filters** — color grading, VHS, vignette, noise, lens distortion and more, or a random filter for every file.
- **Subtitles** — from an SRT file or recognised offline by Whisper (faster-whisper). The style editor shows a live preview: font, size, colors, outline, shadow, position and presets. Optional highlight of the word being spoken. Recognition languages: auto, English, Russian, Ukrainian, Chinese, German, French, Spanish, Italian.
- **Speech recognition on the graphics card** — uses an NVIDIA card when it works and falls back to the processor otherwise.
- **Overlays** — PNG, JPG or GIF on top of the video: watermark, logo, frame.
- **Audio** — volume, muting, background music.
- **Transform** — zoom, speed, mirroring; a fixed value or a random range for every file.
- **Uniquify** — trim of the start and end, speed change within ±3%, a slight pitch shift, own compression settings.
- **Hardware encoding** — NVIDIA NVENC, Intel Quick Sync, AMD AMF (H.264 and H.265); the app checks which ones actually work.
- **Interface** in English, Russian, Ukrainian and Simplified Chinese; dark and light themes.

## How to use

1. **Add videos** — drop files or folders onto the list, or use *Add videos*.
2. **Set it up** — pick a scenario or configure the *Main*, *Transform* and *Audio* tabs. *Refresh preview* renders one frame with the current settings.
3. **Process** — press *Process* and choose the output folder. *Stop* interrupts the batch immediately.

Input: MP4, MOV, AVI, MKV, FLV, WMV, GIF. Output: MP4 in the original frame size or 1080x1920.

### Notes

- **Chinese subtitles.** Arial and most Latin fonts have no Chinese characters. Choose a CJK font such as Microsoft YaHei in the subtitle style editor; it is the default when the interface is in Chinese.
- **Whisper models** are downloaded from Hugging Face on first use: from about 75 MB (`tiny`) to about 3 GB (`large`).
- **Graphics card for recognition** needs an NVIDIA card with the CUDA 12 and cuDNN 9 libraries installed. Without them the processor is used, and nothing has to be configured. *Settings → Speech recognition* switches to the processor permanently. `python check_gpu.py` shows whether the card will be used and why not.
- **Log** — `%APPDATA%\ReelsMakerPro\app.log`. Settings are kept next to it in `settings.json`.

## Running from source

Requirements: Windows 10/11, Python 3.12 (3.10 or newer should work), ffmpeg with libass; rubberband is needed for the pitch shift.

```bash
git clone https://github.com/Magerko/ReelsMaker-Pro.git
cd ReelsMaker-Pro
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File tools\fetch_ffmpeg.ps1 -Destination ffmpeg\bin
python main.py
```

`tools\fetch_ffmpeg.ps1` downloads the same ffmpeg build that ships with the installer (gyan.dev full build 8.1.1) and checks its SHA-256. ffmpeg already on `PATH` works too.

### Dependencies

| Package | Purpose |
|---|---|
| PyQt5 5.15 | interface |
| qtawesome | icons |
| faster-whisper 1.2 | speech recognition (CTranslate2, no PyTorch) |
| ffmpeg | all video and audio processing; bundled in the installer |

### Tests

```bash
pip install -r requirements-dev.txt
ruff check .
python -m pytest
```

### Building the installer

The installer is built by GitHub Actions from a `v*` tag (`.github/workflows/release.yml`) and attached to a draft release. To build it by hand: run `tools\fetch_ffmpeg.ps1` (into `vendor\`), then `pyinstaller ReelsMakerPro.spec` and `pyinstaller transcriber.spec` from a path without Cyrillic letters, move `dist\transcriber` into `dist\ReelsMakerPro\`, and run `ISCC.exe /DAppVersion=1.1.0 installer.iss` (Inno Setup 6).

## Project structure

```
ReelsMaker-Pro/
├── main.py                 # entry point
├── ui/                     # main window, subtitle style editor
├── workers/                # batch processing in the background, report
├── utils/                  # ffmpeg graph, subtitles, recognition, translations
├── resources/              # styles, icons, filler clips, i18n dictionaries
├── tests/                  # pytest
├── tools/                  # ffmpeg download, style build
├── ReelsMakerPro.spec      # PyInstaller: the app
├── transcriber.spec        # PyInstaller: speech recognition process
└── installer.iss           # Inno Setup
```

## Feedback

- **Found a bug or have an idea?** [Open an issue](https://github.com/Magerko/ReelsMaker-Pro/issues). For a bug, describe the steps and attach `%APPDATA%\ReelsMakerPro\app.log`.
- **Telegram:** [@magerdev1](https://t.me/magerdev1) — new programs and updates.
- **Support the development:** [DonatePay](https://donatepay.eu/don/34347) · [in hryvnias](https://donatello.to/magerdev1)

## License

MIT, see [LICENSE](LICENSE). The installer includes ffmpeg, which is distributed under the GPL; its license is installed as `FFMPEG-LICENSE.txt`. The face detection model is YuNet from OpenCV Zoo (MIT, `resources/models/YUNET-LICENSE.txt`).

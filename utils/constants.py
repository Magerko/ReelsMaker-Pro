APP_NAME = "ReelsMaker Pro"
APP_VERSION = "1.1.0"
LOG_FILE = "app.log"
FFMPEG_EXE_PATH = "ffmpeg/bin/ffmpeg.exe"

VIDEO_EXTENSIONS = ['.mp4', '.mov', '.avi', '.mkv', '.flv', '.wmv']
GIF_EXTENSIONS = ['.gif']
VALID_INPUT_EXTENSIONS = VIDEO_EXTENSIONS + GIF_EXTENSIONS

# Ключи словарей ниже — идентификаторы, а не подписи: подписи берутся из
# переводов (filter.<ключ>, position.<ключ> и т. д.), поэтому смена языка
# интерфейса не ломает сохранённые настройки и логику.
FILTERS = {
    "none": "",
    "random_color": "eq=brightness={br}:contrast={ct}:saturation={sat},hue=h={hue}",
    "grayscale": "hue=s=0",
    "sepia": "colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131:0",
    "invert": "negate",
    "blur_light": "gblur=sigma=2",
    "blur_strong": "gblur=sigma=10",
    "hflip": "hflip",
    "vflip": "vflip",
    "pixelate": "scale=iw/10:ih/10,scale=iw*10:ih*10:flags=neighbor",
    "vhs": "chromashift=1:1,noise=alls=20:allf=t+u",
    "contrast_up": "eq=contrast=1.5",
    "contrast_down": "eq=contrast=0.7",
    "saturation_up": "eq=saturation=1.5",
    "saturation_down": "eq=saturation=0.5",
    "brightness_up": "eq=brightness=0.15",
    "brightness_down": "eq=brightness=-0.15",
    "cold": "curves=b='0/0 0.4/0.5 1/1':g='0/0 0.4/0.4 1/1'",
    "warm": "curves=r='0/0 0.4/0.5 1/1':g='0/0 0.6/0.6 1/1'",
    "vignette": "vignette=PI/4",
    "vignette_strong": "vignette=PI/3",
    "lens": "lenscorrection=k1=-0.227:k2=-0.022",
    "rgb_shift": "chromashift=cbh=-2:crh=2",
    "noise": "noise=alls=12:allf=t",
    "noise_strong": "noise=alls=25:allf=t+u",
    "sharpen": "unsharp=5:5:1.0:5:5:0.0",
    "soft_focus": "smartblur=1.5:-0.35",
    "cyan_magenta": "colorbalance=rs=.3:gs=-.1:bs=-.2",
    "orange_teal": "colorbalance=rs=.15:bs=-.15",
    "random": "RANDOM_PLACEHOLDER",
}

# Порядок групп задаёт порядок в списке: тридцать фильтров подряд глазом не
# охватить, разбитые по смыслу — охватываются.
FILTER_GROUPS = (
    ("color", [
        "random_color", "grayscale", "sepia", "invert", "cold", "warm",
        "cyan_magenta", "orange_teal",
    ]),
    ("brightness", [
        "contrast_up", "contrast_down", "saturation_up", "saturation_down",
        "brightness_up", "brightness_down",
    ]),
    ("sharpness", [
        "sharpen", "soft_focus", "blur_light", "blur_strong",
    ]),
    ("film", [
        "vhs", "noise", "noise_strong", "rgb_shift", "vignette", "vignette_strong",
    ]),
    ("geometry", [
        "hflip", "vflip", "lens", "pixelate",
    ]),
    ("special", [
        "random",
    ]),
)

SUBTITLE_PRESETS = {
    "classic": {
        "font": "Arial",
        "size": 15,
        "color": "#FFFFFF",
        "outline_color": "#000000",
        "outline_width": 2,
        "shadow": 1,
        "bold": False,
        "position": 2
    },
    "tiktok": {
        "font": "Arial Black",
        "size": 17,
        "color": "#FFFFFF",
        "outline_color": "#000000",
        "outline_width": 3,
        "shadow": 2,
        "bold": True,
        "position": 5
    },
    "neon": {
        "font": "Impact",
        "size": 18,
        "color": "#00FF00",
        "outline_color": "#0000FF",
        "outline_width": 3,
        "shadow": 3,
        "bold": False,
        "position": 2
    },
    "minimal": {
        "font": "Calibri",
        "size": 14,
        "color": "#F0F0F0",
        "outline_color": "#1A1A1A",
        "outline_width": 1,
        "shadow": 0,
        "bold": False,
        "position": 2
    },
    "youtube": {
        "font": "Roboto",
        "size": 16,
        "color": "#FFFFFF",
        "outline_color": "#CC0000",
        "outline_width": 2,
        "shadow": 2,
        "bold": True,
        "position": 8
    }
}

ROTATION_RANGE = (-3, 3)
AUDIO_PITCH_RANGE = (0.95, 1.05)
CROP_RANDOM_OFFSET = 20

OVERLAY_POSITIONS = {
    "top_left": "x=20:y=70",
    "top_center": "x=(W-w)/2:y=10",
    "top_right": "x=W-w-10:y=10",
    "middle_left": "x=10:y=(H-h)/2",
    "middle_center": "x=(W-w)/2:y=(H-h)/2",
    "middle_right": "x=W-w-10:y=(H-h)/2",
    "bottom_left": "x=10:y=H-h-10",
    "bottom_center": "x=(W-w)/2:y=H-h-10",
    "bottom_right": "x=W-w-10:y=H-h-10"
}

REELS_WIDTH = 1080
REELS_HEIGHT = 1920
REELS_FORMAT_NAME = "reels"
ORIGINAL_FORMAT = "original"
OUTPUT_FORMATS = [ORIGINAL_FORMAT, REELS_FORMAT_NAME]

# Разделение экрана ("залипалка"): в одной половине кадра — исходное видео,
# в другой — зацикленный фоновый ролик. Значение словаря — высота панели с
# контентом; залипалке достаётся остаток от 1920 px.
SPLIT_LAYOUTS = {
    "square": 1080,
    "equal": 960,
    "more_content": 1280,
    "more_filler": 840,
}
SPLIT_CONTENT_TOP = "content_top"
SPLIT_CONTENT_BOTTOM = "content_bottom"
SPLIT_POSITIONS = [SPLIT_CONTENT_TOP, SPLIT_CONTENT_BOTTOM]

# Готовые фоновые ролики, лежащие в поставке.
PRESETS_DIR = "resources/presets"

# Метка «взять случайную»: настоящий файл выбирается для каждого видео
# отдельно, уже во время обработки. Если выбрать один раз в окне, вся партия
# получит одну и ту же залипалку — а нужно наоборот.
RANDOM_FILLER = "__random__"

# Сценарии: один выбор вместо обхода одиннадцати групп настроек.
# Ключи соответствуют элементам интерфейса, значения — разумные умолчания.
SCENARIOS = {
    "vertical": {
        "output_format": REELS_FORMAT_NAME,
        "blur_background": True,
        "auto_crop": True,
        "split": False,
        "subtitles": False,
    },
    "vertical_subtitles": {
        "output_format": REELS_FORMAT_NAME,
        "blur_background": True,
        "auto_crop": True,
        "split": False,
        "subtitles": True,
    },
    "split_screen": {
        "output_format": REELS_FORMAT_NAME,
        "blur_background": False,
        "auto_crop": False,
        "split": True,
        "subtitles": False,
    },
    "reencode": {
        "output_format": ORIGINAL_FORMAT,
        "blur_background": False,
        "auto_crop": False,
        "split": False,
        "subtitles": False,
    },
    "custom": {},
}

CODECS = {
    "CPU (H.264 | libx264)": "libx264",
    "NVIDIA (H.264 | h264_nvenc)": "h264_nvenc",
    "NVIDIA (H.265 | hevc_nvenc)": "hevc_nvenc",
    "Intel (H.264 | h264_qsv)": "h264_qsv",
    "Intel (H.265 | hevc_qsv)": "hevc_qsv",
    "AMD (H.264 | h264_amf)": "h264_amf",
    "AMD (H.265 | hevc_amf)": "hevc_amf",
}
DEFAULT_CODEC = "libx264"
# Picked on their own, in this order, if the probe shows they work. H.265 is
# left to the user: not every player and platform takes it. So is AMF: it ignores
# -cq, so I have no control over its quality yet.
AUTO_HARDWARE_CODECS = ("h264_nvenc", "h264_qsv")


def choose_codec(working, saved=None):
    """Кодек из рабочих: сохранённый выбор человека, иначе аппаратный, иначе CPU."""
    for codec in (saved, *AUTO_HARDWARE_CODECS, DEFAULT_CODEC):
        if codec in working:
            return codec
    return next(iter(working), DEFAULT_CODEC)

WHISPER_MODELS = ["tiny", "base", "small", "medium", "large"]
# Коды ISO 639-1, их понимает faster-whisper; "auto" — определить по речи.
WHISPER_LANGUAGES = ["auto", "ru", "en", "uk", "zh", "de", "fr", "es", "it"]

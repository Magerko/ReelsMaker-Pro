"""Стиль субтитров: от словаря из редактора до аргументов ffmpeg и файла ASS.

Позиция хранится в нумерации ASS v4+ (как на цифровой клавиатуре: 1 — низ
слева, 5 — центр, 9 — верх справа). Размеры — в единицах сцены 384x288,
которую ffmpeg задаёт для SRT по умолчанию: так размер, выбранный в
редакторе, одинаково выглядит и в обычном режиме, и с подсветкой слов.
"""
import json
import os
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .filter_graph import escape_filter_path

PLAY_RES_X = 384
PLAY_RES_Y = 288
MARGIN_H = 25
MARGIN_V = 70

# Arial не содержит иероглифов: libass подставит запасной шрифт, но какой —
# зависит от системы. Для китайского задаём шрифт явно.
CJK_FONT = "Microsoft YaHei"
DEFAULT_FONT = "Arial"
FONT_CHOICES = ["Arial", "Arial Black", "Impact", "Calibri", "Roboto", "Times New Roman", "Verdana",
                CJK_FONT, "SimHei"]

# On a 1080x1920 frame one unit of the 384x288 scene is 6.7 px, so the old 36
# was 240 px and cut "фундаментальные" on both sides. I measured 15 (about
# 100 px): a 15-letter word fits between the margins even in bold, and
# a 21-letter one ("достопримечательности") still fits the frame.
DEFAULT_STYLE = {
    "font": DEFAULT_FONT,
    "size": 15,
    "color": "#FFFFFF",
    "outline_color": "#000000",
    "outline_width": 2,
    "shadow": 1,
    "bold": False,
    "position": 2,
    "word_highlight": False,
    "highlight_color": "#FFD400",
}

# В force_style libass читает Alignment в старой нумерации SSA, а не v4+:
# там 5 — верх слева, 9 — середина слева. Проверено на ffmpeg 8.1.
_NUMPAD_TO_SSA = {1: 1, 2: 2, 3: 3, 4: 9, 5: 10, 6: 11, 7: 5, 8: 6, 9: 7}


def default_font_for(language: Optional[str]) -> str:
    return CJK_FONT if (language or "").lower().startswith("zh") else DEFAULT_FONT


def normalize_style(style: Optional[Dict], language: Optional[str] = None) -> Dict:
    """Полный стиль с проверенными значениями. Понимает старый ключ font_size."""
    result = dict(DEFAULT_STYLE)
    result["font"] = default_font_for(language)
    for key, value in (style if isinstance(style, dict) else {}).items():
        if key == "font_size":
            key = "size"
        if key in result and value is not None:
            result[key] = value
    result["size"] = min(max(_integer(result, "size"), 6), 200)
    result["outline_width"] = min(max(_integer(result, "outline_width"), 0), 10)
    result["shadow"] = min(max(_integer(result, "shadow"), 0), 10)
    position = _integer(result, "position")
    result["position"] = position if 1 <= position <= 9 else 2
    for key in ("color", "outline_color", "highlight_color"):
        result[key] = _normalize_hex(result[key], DEFAULT_STYLE[key])
    if not isinstance(result["font"], str):
        result["font"] = default_font_for(language)
    result["font"] = result["font"].replace(",", " ").replace("'", "").strip() or DEFAULT_FONT
    for key in ("bold", "word_highlight"):
        if not isinstance(result[key], bool):
            result[key] = DEFAULT_STYLE[key]
    return result


def _integer(style: Dict, key: str) -> int:
    try:
        return int(style[key])
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_STYLE[key]


def _normalize_hex(value, fallback: str) -> str:
    text = str(value or "").strip().lstrip("#")
    if len(text) == 6:
        try:
            int(text, 16)
            return "#" + text.upper()
        except ValueError:
            pass
    return fallback


def ass_colour(hex_color: str, alpha: int = 0) -> str:
    """'#RRGGBB' -> '&HAABBGGRR': в ASS байты идут в обратном порядке."""
    text = _normalize_hex(hex_color, "#FFFFFF")[1:]
    red, green, blue = text[0:2], text[2:4], text[4:6]
    return f"&H{alpha:02X}{blue}{green}{red}"


def _inline_colour(hex_color: str) -> str:
    text = _normalize_hex(hex_color, "#FFFFFF")[1:]
    return f"&H{text[4:6]}{text[2:4]}{text[0:2]}&"


def force_style(style: Dict) -> str:
    style = normalize_style(style)
    params = [
        f"FontName={style['font']}",
        f"FontSize={style['size']}",
        f"PrimaryColour={ass_colour(style['color'])}",
        f"OutlineColour={ass_colour(style['outline_color'])}",
        f"BackColour={ass_colour('#000000', 0x80)}",
        f"Bold={-1 if style['bold'] else 0}",
        "BorderStyle=1",
        f"Outline={style['outline_width']}",
        f"Shadow={style['shadow']}",
        f"Alignment={_NUMPAD_TO_SSA[style['position']]}",
        f"MarginL={MARGIN_H}",
        f"MarginR={MARGIN_H}",
        f"MarginV={MARGIN_V}",
    ]
    return ",".join(params)


def subtitle_filter(path: str, style: Optional[Dict]) -> str:
    """Фильтр для filter_complex. .ass рисуется со своими стилями, .srt — с force_style."""
    escaped = escape_filter_path(path)
    if path.lower().endswith(".ass"):
        return f"subtitles='{escaped}'"
    # Внутри одинарных кавычек запятые не делят граф на фильтры.
    return f"subtitles='{escaped}':force_style='{force_style(style or {})}'"


# --- ASS с подсветкой текущего слова ------------------------------------------

def _ass_time(seconds: float) -> str:
    centis = max(0, int(round(seconds * 100)))
    hours, rest = divmod(centis, 360000)
    minutes, rest = divmod(rest, 6000)
    secs, cs = divmod(rest, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def _ass_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", " ")


def _is_cjk(text: str) -> bool:
    return any("\u3000" <= ch <= "\u9fff" or "\uac00" <= ch <= "\ud7af" or "\uff00" <= ch <= "\uffef"
               for ch in text)


def _spaced(texts: List[str]) -> List[str]:
    """Пробелы между словами: как отдала модель, а если их нет — по языку.

    Whisper отдаёт слова с ведущим пробелом там, где он нужен, и без него в
    китайском и японском. Слова из других источников бывают без пробелов
    вовсе — тогда ставим их сами, кроме иероглифов.
    """
    if not texts:
        return texts
    result = list(texts)
    if not any(t[:1].isspace() for t in result[1:]) and not _is_cjk("".join(result)):
        result = [result[0]] + [" " + t for t in result[1:]]
    result[0] = result[0].lstrip()
    return result


def ass_header(style: Dict) -> str:
    style = normalize_style(style)
    fields = [
        "Default", style["font"], str(style["size"]),
        ass_colour(style["color"]), ass_colour(style["highlight_color"]),
        ass_colour(style["outline_color"]), ass_colour("#000000", 0x80),
        "-1" if style["bold"] else "0", "0", "0", "0", "100", "100", "0", "0", "1",
        str(style["outline_width"]), str(style["shadow"]), str(style["position"]),
        str(MARGIN_H), str(MARGIN_H), str(MARGIN_V), "1",
    ]
    return (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {PLAY_RES_X}\n"
        f"PlayResY: {PLAY_RES_Y}\n"
        "ScaledBorderAndShadow: yes\n"
        "WrapStyle: 0\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: {','.join(fields)}\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )


Word = Tuple[float, float, str]


def group_words(words: Sequence[Word], words_per_line: int) -> List[List[Word]]:
    size = max(1, int(words_per_line or 1))
    return [list(words[i:i + size]) for i in range(0, len(words), size) if words[i:i + size]]


def build_highlight_ass(lines: Iterable[Sequence[Word]], style: Dict) -> str:
    """Строка остаётся на экране целиком, а звучащее сейчас слово окрашено.

    На каждое слово — отдельное событие от его начала до начала следующего:
    так между словами строка не мигает, а подсветка не опережает речь.
    """
    style = normalize_style(style)
    highlight = _inline_colour(style["highlight_color"])
    events = []
    for line in lines:
        line = [w for w in line if str(w[2]).strip()]
        if not line:
            continue
        texts = _spaced([_ass_text(w[2]) for w in line])
        line_end = max(w[1] for w in line)
        for index, (start, end, _) in enumerate(line):
            stop = line[index + 1][0] if index + 1 < len(line) else line_end
            if stop <= start:
                stop = max(end, start + 0.05)
            events.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(stop)},Default,,0,0,0,,"
                          f"{_highlighted(texts, index, highlight)}")
    return ass_header(style) + "\n".join(events) + "\n"


def _highlighted(texts: List[str], index: int, colour: str) -> str:
    """Строка, где слово index окрашено; пробел перед словом остаётся вне тега."""
    parts = []
    for i, text in enumerate(texts):
        if i == index:
            stripped = text.lstrip()
            parts.append(f"{text[:len(text) - len(stripped)]}{{\\1c{colour}}}{stripped}{{\\r}}")
        else:
            parts.append(text)
    return "".join(parts)


def write_highlight_ass(words_json_path: str, ass_path: str, style: Dict, words_per_line: int) -> str:
    """Собирает .ass из слов, которые распознавание сохранило в JSON."""
    with open(words_json_path, encoding="utf-8") as handle:
        segments = json.load(handle)
    lines = []
    for segment in segments:
        words = [(float(w["start"]), float(w["end"]), str(w["word"])) for w in segment.get("words", [])]
        lines.extend(group_words(words, words_per_line))
    with open(ass_path, "w", encoding="utf-8") as handle:
        handle.write(build_highlight_ass(lines, style))
    return ass_path


def write_sample_subtitles(path: str, text: str, style: Dict, duration: float = 36000.0) -> str:
    """Образец для предпросмотра: одна строка на всё время, с подсветкой второго слова."""
    style = normalize_style(style)
    words = text.split() if not _is_cjk(text) else list(text.replace(" ", ""))
    if style["word_highlight"] and len(words) > 1:
        line = _highlighted(_spaced([_ass_text(w) for w in words]), 1, _inline_colour(style["highlight_color"]))
        body = ass_header(style) + f"Dialogue: 0,{_ass_time(0)},{_ass_time(duration)},Default,,0,0,0,,{line}\n"
        path = os.path.splitext(path)[0] + ".ass"
    else:
        body = f"1\n00:00:00,000 --> 10:00:00,000\n{text}\n"
        path = os.path.splitext(path)[0] + ".srt"
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(body)
    return path


def first_subtitle_text(srt_path: str) -> Optional[str]:
    """Первая реплика из SRT — для образца в предпросмотре стиля."""
    try:
        with open(srt_path, encoding="utf-8-sig", errors="replace") as handle:
            block = []
            for line in handle:
                line = line.strip()
                if not line:
                    if block:
                        break
                    continue
                if "-->" in line or (line.isdigit() and not block):
                    continue
                block.append(line)
        return " ".join(block) or None
    except OSError:
        return None

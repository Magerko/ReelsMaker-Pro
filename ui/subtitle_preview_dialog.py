import os
import shutil
import uuid

from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QCheckBox,
    QPushButton, QSpinBox, QGroupBox, QColorDialog, QFormLayout
)
from PyQt5.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QImage, QPixmap

from utils.constants import SUBTITLE_PRESETS
from utils.ffmpeg_utils import generate_preview
from utils.file_utils import make_temp_dir
from utils.i18n import current_language, tr
from utils.subtitle_style import FONT_CHOICES, normalize_style, write_sample_subtitles

POSITIONS = ("bottom_left", "bottom_center", "bottom_right",
             "middle_left", "middle_center", "middle_right",
             "top_left", "top_center", "top_right")


class SubtitlePreviewGenerator(QThread):
    finished_signal = pyqtSignal(str)
    error_signal = pyqtSignal(str)

    def __init__(self, params):
        super().__init__()
        self.params = params

    def run(self):
        try:
            generate_preview(**self.params)
            self.finished_signal.emit(self.params["out_path"])
        except Exception as e:
            self.error_signal.emit(str(e))


class SubtitlePreviewDialog(QDialog):
    """Редактор стиля субтитров с живым предпросмотром.

    Кадр собирается тем же графом, что и при обработке (формат, размытый
    фон, разделение экрана), поэтому размер и место текста совпадают с
    результатом. Текст образца — первая реплика из SRT или фраза-пример.
    """

    def __init__(self, video_path, preview_params, style, sample_text=None, parent=None):
        super().__init__(parent)
        self.video_path = video_path
        self.preview_params = dict(preview_params or {})
        # Поиск лица на каждую правку стиля — лишние секунды, а место текста
        # от кадрирования не зависит.
        self.preview_params.pop('face_crop', None)
        self.sample_text = sample_text or tr("style.sample_text")
        self.current_style = normalize_style(style, current_language())
        self.temp_dir = make_temp_dir("reelsmaker_style_")
        self.threads = []
        self.pending = False
        self._loading = False

        self.refresh_timer = QTimer(self)
        self.refresh_timer.setSingleShot(True)
        self.refresh_timer.setInterval(350)
        self.refresh_timer.timeout.connect(self.update_preview)

        self.setWindowTitle(tr("style.title"))
        self.setMinimumSize(900, 700)
        self.init_ui()
        self.load_style(self.current_style)
        self.update_preview()

    def init_ui(self):
        layout = QHBoxLayout(self)

        self.preview_label = QLabel()
        self.preview_label.setAlignment(Qt.AlignCenter)
        self.preview_label.setMinimumSize(360, 560)
        self.preview_label.setObjectName("previewLabel")
        layout.addWidget(self.preview_label, 1)

        side = QVBoxLayout()
        layout.addLayout(side)

        controls_group = QGroupBox(tr("style.group"))
        form = QFormLayout(controls_group)

        self.preset_combo = QComboBox()
        self.preset_combo.addItem(tr("style.preset_current"), "")
        for preset_id in SUBTITLE_PRESETS:
            self.preset_combo.addItem(tr(f"style.preset_{preset_id}"), preset_id)
        self.preset_combo.currentIndexChanged.connect(self.on_preset_changed)
        form.addRow(tr("style.preset"), self.preset_combo)

        self.font_combo = QComboBox()
        self.font_combo.setEditable(True)
        self.font_combo.addItems(FONT_CHOICES)
        self.font_combo.setToolTip(tr("style.font_tip"))
        self.font_combo.currentTextChanged.connect(self.on_style_changed)
        form.addRow(tr("style.font"), self.font_combo)

        self.size_spin = QSpinBox()
        self.size_spin.setRange(10, 100)
        self.size_spin.valueChanged.connect(self.on_style_changed)
        form.addRow(tr("style.size"), self.size_spin)

        self.bold_check = QCheckBox(tr("style.bold"))
        self.bold_check.toggled.connect(self.on_style_changed)
        form.addRow("", self.bold_check)

        colors = QHBoxLayout()
        self.color_btn = QPushButton(tr("style.text_color"))
        self.color_btn.clicked.connect(lambda: self.pick_color('color'))
        self.outline_color_btn = QPushButton(tr("style.outline_color"))
        self.outline_color_btn.clicked.connect(lambda: self.pick_color('outline_color'))
        colors.addWidget(self.color_btn)
        colors.addWidget(self.outline_color_btn)
        form.addRow(colors)

        self.outline_spin = QSpinBox()
        self.outline_spin.setRange(0, 5)
        self.outline_spin.valueChanged.connect(self.on_style_changed)
        form.addRow(tr("style.outline_width"), self.outline_spin)

        self.shadow_spin = QSpinBox()
        self.shadow_spin.setRange(0, 5)
        self.shadow_spin.valueChanged.connect(self.on_style_changed)
        form.addRow(tr("style.shadow"), self.shadow_spin)

        self.position_combo = QComboBox()
        for position in POSITIONS:
            self.position_combo.addItem(tr(f"position.{position}"))
        self.position_combo.currentIndexChanged.connect(self.on_style_changed)
        form.addRow(tr("style.position"), self.position_combo)

        self.highlight_check = QCheckBox(tr("style.word_highlight"))
        self.highlight_check.setToolTip(tr("style.word_highlight_tip"))
        self.highlight_check.toggled.connect(self.on_style_changed)
        self.highlight_color_btn = QPushButton(tr("style.highlight_color"))
        self.highlight_color_btn.clicked.connect(lambda: self.pick_color('highlight_color'))
        form.addRow(self.highlight_check)
        form.addRow(self.highlight_color_btn)

        side.addWidget(controls_group)
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        side.addWidget(self.status_label)
        side.addStretch()

        buttons_layout = QHBoxLayout()
        apply_btn = QPushButton(tr("style.apply"))
        apply_btn.setObjectName("ok_button")
        apply_btn.clicked.connect(self.accept)
        cancel_btn = QPushButton(tr("common.cancel"))
        cancel_btn.clicked.connect(self.reject)
        buttons_layout.addStretch()
        buttons_layout.addWidget(cancel_btn)
        buttons_layout.addWidget(apply_btn)
        side.addLayout(buttons_layout)

    def load_style(self, style):
        self._loading = True
        try:
            if self.font_combo.findText(style['font']) < 0:
                self.font_combo.addItem(style['font'])
            self.font_combo.setCurrentText(style['font'])
            self.size_spin.setValue(style['size'])
            self.bold_check.setChecked(style['bold'])
            self.outline_spin.setValue(style['outline_width'])
            self.shadow_spin.setValue(style['shadow'])
            self.position_combo.setCurrentIndex(style['position'] - 1)
            self.highlight_check.setChecked(style['word_highlight'])
            self.highlight_color_btn.setEnabled(style['word_highlight'])
        finally:
            self._loading = False

    def on_preset_changed(self, _index):
        preset_id = self.preset_combo.currentData()
        if not preset_id:
            return
        preset = dict(SUBTITLE_PRESETS[preset_id])
        # Подсветка — отдельный выбор человека, пресет её не сбрасывает.
        preset['word_highlight'] = self.current_style['word_highlight']
        preset['highlight_color'] = self.current_style['highlight_color']
        if current_language() == "zh":
            # Шрифты пресетов без иероглифов: для китайского оставляем свой.
            preset['font'] = self.current_style['font']
        self.current_style = normalize_style(preset, current_language())
        self.load_style(self.current_style)
        self.refresh_timer.start()

    def on_style_changed(self, *_):
        if self._loading:
            return
        self.current_style.update({
            'font': self.font_combo.currentText(),
            'size': self.size_spin.value(),
            'bold': self.bold_check.isChecked(),
            'outline_width': self.outline_spin.value(),
            'shadow': self.shadow_spin.value(),
            'position': self.position_combo.currentIndex() + 1,
            'word_highlight': self.highlight_check.isChecked(),
        })
        self.current_style = normalize_style(self.current_style)
        self.highlight_color_btn.setEnabled(self.current_style['word_highlight'])
        self.refresh_timer.start()

    def pick_color(self, color_type):
        current_color = QColor(self.current_style.get(color_type, '#FFFFFF'))
        color = QColorDialog.getColor(current_color, self, tr("style.choose_color"))
        if color.isValid():
            self.current_style[color_type] = color.name()
            self.refresh_timer.start()

    def _background(self):
        if self.video_path and os.path.exists(self.video_path):
            return self.video_path
        # Без видео рисуем на нейтральном кадре 16:9.
        path = os.path.join(self.temp_dir, "background.png")
        if not os.path.exists(path):
            image = QImage(1280, 720, QImage.Format_RGB32)
            image.fill(QColor("#3a3f47"))
            image.save(path)
        return path

    def update_preview(self):
        if any(thread.isRunning() for thread in self.threads):
            # Один ffmpeg за раз: следующий кадр соберём, когда этот готов.
            self.pending = True
            return
        self.pending = False
        token = uuid.uuid4().hex
        subtitles = write_sample_subtitles(
            os.path.join(self.temp_dir, f"sample_{token}.srt"), self.sample_text, self.current_style)
        params = dict(self.preview_params)
        params.update({
            'in_path': self._background(),
            'out_path': os.path.join(self.temp_dir, f"preview_{token}.png"),
            'srt_path': subtitles,
            'subtitle_style': dict(self.current_style),
        })
        self.status_label.setText(tr("preview.generating"))
        thread = SubtitlePreviewGenerator(params)
        thread.finished_signal.connect(self.on_preview_ready)
        thread.error_signal.connect(self.on_preview_error)
        thread.finished.connect(self.on_thread_done)
        self.threads.append(thread)
        thread.start()

    def on_thread_done(self):
        self.threads = [thread for thread in self.threads if thread.isRunning()]
        if self.pending:
            self.update_preview()

    def on_preview_ready(self, image_path):
        if os.path.exists(image_path):
            pixmap = QPixmap(image_path)
            self.preview_label.setPixmap(
                pixmap.scaled(self.preview_label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
            self.status_label.setText("")
        else:
            self.status_label.setText(tr("preview.file_missing"))

    def on_preview_error(self, error_msg):
        self.status_label.setText(tr("preview.failed", error=error_msg))

    def get_style(self):
        return normalize_style(self.current_style)

    def done(self, result):
        self.refresh_timer.stop()
        self.pending = False
        for thread in self.threads:
            thread.wait(15000)
        shutil.rmtree(self.temp_dir, ignore_errors=True)
        super().done(result)

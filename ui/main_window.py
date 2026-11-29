import os
import sys
import uuid
import shutil
import subprocess
import logging

from PyQt5.QtCore import Qt, QPoint, pyqtSignal, QThread
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QIcon, QPixmap
from PyQt5.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QListWidget, QAbstractItemView, QFileDialog, QSpinBox,
    QLineEdit, QMessageBox, QProgressBar, QComboBox,
    QGroupBox, QRadioButton, QButtonGroup, QCheckBox, QSplitter, QListWidgetItem,
    QTabWidget, QMenu, QFrame, QScrollArea, QSlider, QApplication, QDialog, QLayout
)
import qtawesome as qta

from workers.worker import Worker
from utils.file_utils import is_video_file, find_videos_in_folder, make_temp_dir, mark_temp_dir
from utils.constants import (
    FILTERS, FILTER_GROUPS, OVERLAY_POSITIONS, REELS_FORMAT_NAME, OUTPUT_FORMATS, CODECS,
    SPLIT_LAYOUTS, SPLIT_POSITIONS, SPLIT_CONTENT_TOP, SCENARIOS, RANDOM_FILLER,
    WHISPER_MODELS, WHISPER_LANGUAGES, APP_NAME, APP_VERSION, REELS_WIDTH, REELS_HEIGHT,
    choose_codec
)
from utils.ffmpeg_utils import (generate_preview, detect_crop_dimensions,
                                list_filler_presets, detect_available_codecs,
                                use_ffmpeg, user_presets_dir)
from utils.path_utils import resource_path
from utils import links
from utils.i18n import LANGUAGES, current_language, tr
from utils.settings_store import load_settings, save_settings
from utils.subtitle_style import first_subtitle_text, normalize_style
from ui.qt_texts import install_qt_texts
from ui.subtitle_preview_dialog import SubtitlePreviewDialog


class CodecProbeWorker(QThread):
    """Выясняет, какие видеокодировщики доступны на этой машине."""
    finished_signal = pyqtSignal(dict)

    def run(self):
        try:
            self.finished_signal.emit(detect_available_codecs(CODECS))
        except Exception as e:
            logging.getLogger(__name__).warning(f"Codec probe failed: {e}")
            self.finished_signal.emit({})


class PreviewWorker(QThread):
    finished_signal = pyqtSignal(str)
    error_signal = pyqtSignal(str)

    def __init__(self, params):
        super().__init__()
        self.params = params

    def run(self):
        try:
            generate_preview(**self.params)
            self.finished_signal.emit(self.params['out_path'])
        except Exception as e:
            self.error_signal.emit(str(e))


class DropListWidget(QListWidget):
    files_dropped = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setDragEnabled(False)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setContextMenuPolicy(Qt.CustomContextMenu)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            added_files = False
            for url in event.mimeData().urls():
                fp = url.toLocalFile()
                if os.path.isdir(fp):
                    vids = find_videos_in_folder(fp)
                    for v in vids:
                        if is_video_file(v) and not self.is_already_added(v):
                            it = QListWidgetItem(v)
                            it.setData(Qt.UserRole, v)
                            self.addItem(it)
                            added_files = True
                else:
                    if (is_video_file(fp) or fp.lower().endswith('.gif')) and not self.is_already_added(fp):
                        it = QListWidgetItem(fp)
                        it.setData(Qt.UserRole, fp)
                        self.addItem(it)
                        added_files = True
            if added_files:
                self.files_dropped.emit()
        else:
            event.ignore()

    def is_already_added(self, file_path):
        for i in range(self.count()):
            if self.item(i).data(Qt.UserRole) == file_path:
                return True
        return False


def select_data(combo, value):
    """Выбирает пункт по данным, а не по подписи: подписи зависят от языка."""
    index = combo.findData(value)
    if index >= 0:
        combo.setCurrentIndex(index)


class SettingsDialog(QDialog):
    def __init__(self, parent=None, current_settings=None):
        super().__init__(parent)
        self.current_settings = current_settings or {}
        self.init_ui()

    def init_ui(self):
        self.setWindowTitle(tr("settings.title"))
        self.setObjectName("settings_dialog")

        layout = QVBoxLayout(self)
        # The layout itself keeps the window from getting smaller than what is
        # in it: a fixed 520x320 left no room for the FFmpeg group.
        layout.setSizeConstraint(QLayout.SetMinimumSize)
        layout.setSpacing(20)
        layout.setContentsMargins(24, 24, 24, 24)

        # FFmpeg path
        ffmpeg_group = QGroupBox("FFmpeg")
        ffmpeg_layout = QHBoxLayout(ffmpeg_group)
        self.ffmpeg_path_edit = QLineEdit()
        self.ffmpeg_path_edit.setMinimumWidth(330)
        self.ffmpeg_path_edit.setPlaceholderText(tr("settings.ffmpeg_placeholder"))
        self.ffmpeg_path_edit.setText(self.current_settings.get('ffmpeg_path', ''))
        browse_btn = QPushButton(tr("common.browse"))
        browse_btn.clicked.connect(self.browse_ffmpeg)
        ffmpeg_layout.addWidget(self.ffmpeg_path_edit)
        ffmpeg_layout.addWidget(browse_btn)
        layout.addWidget(ffmpeg_group)

        # Metadata checkbox
        self.strip_meta_checkbox = QCheckBox(tr("settings.strip_metadata"))
        self.strip_meta_checkbox.setChecked(self.current_settings.get('strip_metadata', True))
        layout.addWidget(self.strip_meta_checkbox)

        # Theme selector
        theme_layout = QHBoxLayout()
        theme_layout.addWidget(QLabel(tr("settings.theme")))
        self.theme_combo = QComboBox()
        self.theme_combo.addItem(tr("settings.theme_dark"), "Dark")
        self.theme_combo.addItem(tr("settings.theme_light"), "Light")
        select_data(self.theme_combo, self.current_settings.get('theme', 'Dark'))
        theme_layout.addWidget(self.theme_combo)
        theme_layout.addStretch()
        layout.addLayout(theme_layout)

        device_layout = QHBoxLayout()
        device_layout.addWidget(QLabel(tr("settings.whisper_device")))
        self.device_combo = QComboBox()
        self.device_combo.addItem(tr("settings.whisper_auto"), "auto")
        self.device_combo.addItem(tr("settings.whisper_cpu"), "cpu")
        select_data(self.device_combo, self.current_settings.get('whisper_device', 'auto'))
        self.device_combo.setToolTip(tr("settings.whisper_device_tip"))
        device_layout.addWidget(self.device_combo)
        device_layout.addStretch()
        layout.addLayout(device_layout)

        language_layout = QHBoxLayout()
        language_layout.addWidget(QLabel(tr("settings.language")))
        self.language_combo = QComboBox()
        for code, name in LANGUAGES.items():
            self.language_combo.addItem(name, code)
        select_data(self.language_combo, self.current_settings.get('language') or current_language())
        self.language_combo.setToolTip(tr("settings.language_tip"))
        language_layout.addWidget(self.language_combo)
        language_layout.addStretch()
        layout.addLayout(language_layout)

        layout.addStretch()

        # Buttons
        buttons_layout = QHBoxLayout()
        buttons_layout.addStretch()
        cancel_btn = QPushButton(tr("common.cancel"))
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QPushButton(tr("common.save"))
        ok_btn.setObjectName("ok_button")
        ok_btn.clicked.connect(self.accept)
        buttons_layout.addWidget(cancel_btn)
        buttons_layout.addWidget(ok_btn)
        layout.addLayout(buttons_layout)

    def browse_ffmpeg(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("settings.choose_ffmpeg"), "", tr("filter.exe_files"))
        if path:
            self.ffmpeg_path_edit.setText(path)

    def get_settings(self):
        settings = dict(self.current_settings)
        settings.update({
            'ffmpeg_path': self.ffmpeg_path_edit.text(),
            'strip_metadata': self.strip_meta_checkbox.isChecked(),
            'theme': self.theme_combo.currentData(),
            'language': self.language_combo.currentData(),
            'whisper_device': self.device_combo.currentData(),
        })
        return settings


class ProcessingWidgetContent(QWidget):

    def __init__(self, parent_window):
        super().__init__(parent_window)
        self.parent_window = parent_window
        self.preview_thread = None
        self.processing_thread = None
        self.last_output_path = None
        self.last_report = None
        self.failed_count = 0
        self.subtitle_style = normalize_style(
            parent_window.settings.get('subtitle_style'), current_language())
        self.init_ui()

    def init_ui(self):
        main_layout = QHBoxLayout(self)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_splitter = QSplitter(Qt.Horizontal)
        main_layout.addWidget(main_splitter)

        left_widget = QWidget()
        self.left_panel = QVBoxLayout(left_widget)
        self.left_panel.setSpacing(12)

        right_widget = QWidget()
        self.right_panel = QVBoxLayout(right_widget)
        self.right_panel.setSpacing(12)

        main_splitter.addWidget(left_widget)
        main_splitter.addWidget(right_widget)
        main_splitter.setSizes([350, 750])

        # Add buttons
        add_buttons_layout = QHBoxLayout()
        btn_add = QPushButton(tr("main.add_videos"))
        btn_folder = QPushButton(tr("main.add_folder"))
        btn_clear = QPushButton(tr("main.clear"))
        add_buttons_layout.addWidget(btn_add)
        add_buttons_layout.addWidget(btn_folder)
        add_buttons_layout.addWidget(btn_clear)
        self.left_panel.addLayout(add_buttons_layout)

        # Video list
        self.video_list_widget = DropListWidget(parent=self)
        self.video_list_widget.customContextMenuRequested.connect(self.on_list_menu)
        self.left_panel.addWidget(self.video_list_widget)

        dnd_label = QLabel(tr("main.drop_hint"))
        dnd_label.setObjectName("dnd_label")
        dnd_label.setAlignment(Qt.AlignCenter)
        self.left_panel.addWidget(dnd_label)

        # Tabs
        tab_widget = QTabWidget()
        # Ширину вкладки Qt считает по шрифту виджета, а рисует полужирным из
        # стилей — на «Трансформации» разница в три пикселя срезала левый край
        # первой буквы. Ставим тот же вес и виджету.
        tab_font = tab_widget.tabBar().font()
        tab_font.setWeight(QFont.DemiBold)
        tab_widget.tabBar().setFont(tab_font)
        self.right_panel.addWidget(tab_widget)

        main_tab = QWidget()
        transform_tab = QWidget()
        audio_tab = QWidget()

        # Каждая вкладка внутри прокрутки: настроек много, а экраны бывают
        # 1366x768 — без неё нижние группы просто не помещались бы в окно.
        def add_scrollable_tab(page, title):
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QFrame.NoFrame)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            area.setWidget(page)
            tab_widget.addTab(area, title)

        add_scrollable_tab(main_tab, tr("tab.main"))
        add_scrollable_tab(transform_tab, tr("tab.transform"))
        # Вкладка «Наложение» убрана: разделение экрана и субтитры переехали на
        # первую, а баннер — к трансформациям.
        add_scrollable_tab(audio_tab, tr("tab.audio"))

        main_tab_layout = QVBoxLayout(main_tab)
        transform_tab_layout = QVBoxLayout(transform_tab)
        audio_tab_layout = QVBoxLayout(audio_tab)

        # === MAIN TAB ===
        # Одиннадцать групп настроек одинаковой важности пугают новичка.
        # Обязательное остаётся на виду, остальное открывается по требованию.
        density_row = QHBoxLayout()
        density_row.setSpacing(16)

        density_row.addWidget(QLabel(tr("main.scenario")))
        self.scenario_combo = QComboBox()
        for name in SCENARIOS:
            self.scenario_combo.addItem(tr(f"scenario.{name}"), name)
        self.scenario_combo.setToolTip(
            tr("main.scenario_tip"))
        density_row.addWidget(self.scenario_combo, 1)

        main_tab_layout.addLayout(density_row)

        self.output_format_group = QGroupBox(tr("format.group"))

        self.output_format_group.setToolTip(


            tr("format.group_tip"))
        ofg_layout = QVBoxLayout(self.output_format_group)
        ofg_layout.addWidget(QLabel(tr("format.output")))
        self.output_format_combo = QComboBox()
        for format_id in OUTPUT_FORMATS:
            self.output_format_combo.addItem(
                tr(f"format.{format_id}", width=REELS_WIDTH, height=REELS_HEIGHT), format_id)
        self.output_format_combo.currentIndexChanged.connect(self.on_output_format_changed)
        ofg_layout.addWidget(self.output_format_combo)
        self.blur_background_checkbox = QCheckBox(tr("format.blur"))
        self.blur_background_checkbox.setToolTip(tr("format.blur_tip"))
        self.blur_background_checkbox.setEnabled(False)
        ofg_layout.addWidget(self.blur_background_checkbox)
        self.face_crop_checkbox = QCheckBox(tr("format.face_crop"))
        self.face_crop_checkbox.setToolTip(tr("format.face_crop_tip"))
        self.face_crop_checkbox.setEnabled(False)
        ofg_layout.addWidget(self.face_crop_checkbox)
        ofg_layout.addWidget(QLabel(tr("format.codec")))
        self.codec_combo = QComboBox()
        for label, codec_value in CODECS.items():
            # Значение храним в данных пункта: подпись меняется после проверки.
            self.codec_combo.addItem(label, codec_value)
        self.codec_combo.setToolTip(tr("format.codec_checking"))
        select_data(self.codec_combo, self.parent_window.settings.get('codec'))
        # activated fires only for a choice made by hand, so I never save my own.
        self.codec_combo.activated.connect(self.on_codec_chosen)
        ofg_layout.addWidget(self.codec_combo)

        # Какие кодировщики реально работают, выясняем в фоне: каждая проверка
        # запускает ffmpeg, а на старте это заметная задержка.
        self.codec_probe = CodecProbeWorker()
        self.codec_probe.finished_signal.connect(self.on_codecs_detected)
        self.codec_probe.start()
        main_tab_layout.addWidget(self.output_format_group)

        preview_group = QGroupBox(tr("preview.group"))

        preview_group.setToolTip(


            tr("preview.group_tip"))
        preview_layout = QVBoxLayout(preview_group)
        self.preview_label = QLabel(tr("preview.hint"))
        self.preview_label.setObjectName("previewLabel")
        self.preview_label.setAlignment(Qt.AlignCenter)
        self.preview_label.setMinimumHeight(220)
        preview_layout.addWidget(self.preview_label)
        self.preview_button = QPushButton(tr("preview.refresh"))
        preview_layout.addWidget(self.preview_button)
        # Предпросмотр и группы первого уровня добавляются ниже, после того как
        # они созданы: разделение экрана и субтитры собираются на первой
        # вкладке, чтобы новичок видел всё нужное на одном экране.
        self.preview_group = preview_group

        # === TRANSFORM TAB ===
        self.crop_group = QGroupBox(tr("crop.group"))
        self.crop_group.setToolTip(

            tr("crop.group_tip"))
        crop_layout = QVBoxLayout(self.crop_group)
        self.auto_crop_checkbox = QCheckBox(tr("crop.auto"))
        self.auto_crop_checkbox.setToolTip(tr("crop.auto_tip"))
        crop_layout.addWidget(self.auto_crop_checkbox)
        transform_tab_layout.addWidget(self.crop_group)

        self.filter_group = QGroupBox(tr("filters.group"))

        self.filter_group.setToolTip(


            tr("filters.group_tip"))
        f_lay = QVBoxLayout(self.filter_group)
        self.filter_list = QListWidget()
        # Галочки вместо выделения: несколько фильтров можно было выбрать и
        # раньше, но только через Ctrl+клик, о чём никто не догадывался.
        self.filter_list.setSelectionMode(QAbstractItemView.NoSelection)
        # Клик по названию тоже переключает фильтр: попадать в квадратик
        # размером в двенадцать пикселей — лишняя работа для человека.
        self.filter_list.itemClicked.connect(self.on_filter_clicked)
        for group_name, names in FILTER_GROUPS:
            header = QListWidgetItem(tr(f"filter_group.{group_name}").upper())
            header.setFlags(Qt.NoItemFlags)
            font = header.font()
            font.setWeight(QFont.Bold)
            font.setPointSize(max(1, font.pointSize() - 1))
            header.setFont(font)
            # Заголовок группы отделяем цветом и фоном, а не только жирностью:
            # набранный тем же кеглем, он терялся среди самих фильтров.
            header.setForeground(QColor('#4ecdc4'))
            header.setBackground(QColor('#20242b'))
            self.filter_list.addItem(header)
            for name in names:
                if name not in FILTERS:
                    continue
                item = QListWidgetItem("    " + tr(f"filter.{name}"))
                item.setData(Qt.UserRole, name)
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Unchecked)
                self.filter_list.addItem(item)
        self.filter_list.setMinimumHeight(300)
        f_lay.addWidget(self.filter_list)

        clear_filters_btn = QPushButton(tr("filters.clear"))
        clear_filters_btn.clicked.connect(self.clear_filters)
        f_lay.addWidget(clear_filters_btn)
        transform_tab_layout.addWidget(self.filter_group)

        self.uniquify_group = QGroupBox(tr("uniq.group"))
        self.uniquify_group.setCheckable(True)
        self.uniquify_group.setChecked(False)
        self.uniquify_group.setToolTip(
            tr("uniq.group_tip"))
        uq_layout = QVBoxLayout(self.uniquify_group)
        uq_layout.setSpacing(10)

        self.uq_trim_cb = QCheckBox(tr("uniq.trim"))
        self.uq_trim_cb.setChecked(True)
        self.uq_trim_cb.setToolTip(
            tr("uniq.trim_tip"))

        self.uq_pitch_cb = QCheckBox(tr("uniq.pitch"))
        self.uq_pitch_cb.setChecked(True)
        self.uq_pitch_cb.setToolTip(
            tr("uniq.pitch_tip"))

        self.uq_speed_cb = QCheckBox(tr("uniq.speed"))
        self.uq_speed_cb.setChecked(False)
        self.uq_speed_cb.setToolTip(
            tr("uniq.speed_tip"))

        self.uq_encode_cb = QCheckBox(tr("uniq.encode"))
        self.uq_encode_cb.setChecked(True)
        self.uq_encode_cb.setToolTip(
            tr("uniq.encode_tip"))

        for cb in (self.uq_trim_cb, self.uq_pitch_cb,
                   self.uq_speed_cb, self.uq_encode_cb):
            uq_layout.addWidget(cb)

        transform_tab_layout.addWidget(self.uniquify_group)

        self.zoom_group = QGroupBox(tr("zoom.group"))

        self.zoom_group.setToolTip(


            tr("zoom.group_tip"))
        zg_lay = QVBoxLayout(self.zoom_group)
        z_mode = QHBoxLayout()
        self.zoom_static_radio = QRadioButton(tr("common.static_percent"))
        self.zoom_dynamic_radio = QRadioButton(tr("common.range_percent"))
        self.zoom_static_radio.setChecked(True)
        self.zoom_button_group = QButtonGroup()
        self.zoom_button_group.addButton(self.zoom_static_radio)
        self.zoom_button_group.addButton(self.zoom_dynamic_radio)
        self.zoom_button_group.buttonClicked.connect(self.on_zoom_mode_changed)
        z_mode.addWidget(self.zoom_static_radio)
        z_mode.addWidget(self.zoom_dynamic_radio)
        zg_lay.addLayout(z_mode)
        self.zoom_static_widget = QWidget()
        zsw_lay = QHBoxLayout(self.zoom_static_widget)
        zsw_lay.setContentsMargins(0, 0, 0, 0)
        self.zoom_static_spin = QSpinBox()
        self.zoom_static_spin.setRange(50, 300)
        self.zoom_static_spin.setValue(100)
        self.zoom_static_spin.setFixedWidth(80)
        zsw_lay.addWidget(self.zoom_static_spin)
        zsw_lay.addStretch()
        zg_lay.addWidget(self.zoom_static_widget)
        self.zoom_dynamic_widget = QWidget()
        zdd_lay = QHBoxLayout(self.zoom_dynamic_widget)
        zdd_lay.setContentsMargins(0, 0, 0, 0)
        self.zoom_min_spin = QSpinBox()
        self.zoom_min_spin.setRange(50, 300)
        self.zoom_min_spin.setValue(80)
        self.zoom_max_spin = QSpinBox()
        self.zoom_max_spin.setRange(50, 300)
        self.zoom_max_spin.setValue(120)
        zdd_lay.addWidget(QLabel(tr("common.min")))
        zdd_lay.addWidget(self.zoom_min_spin)
        zdd_lay.addWidget(QLabel(tr("common.max")))
        zdd_lay.addWidget(self.zoom_max_spin)
        zdd_lay.addStretch()
        zg_lay.addWidget(self.zoom_dynamic_widget)
        self.zoom_dynamic_widget.setVisible(False)
        transform_tab_layout.addWidget(self.zoom_group)

        self.speed_group = QGroupBox(tr("speed.group"))

        self.speed_group.setToolTip(


            tr("speed.group_tip"))
        sp_lay = QVBoxLayout(self.speed_group)
        sp_mode = QHBoxLayout()
        self.speed_static_radio = QRadioButton(tr("common.static_percent"))
        self.speed_dynamic_radio = QRadioButton(tr("common.range_percent"))
        self.speed_static_radio.setChecked(True)
        self.speed_button_group = QButtonGroup()
        self.speed_button_group.addButton(self.speed_static_radio)
        self.speed_button_group.addButton(self.speed_dynamic_radio)
        self.speed_button_group.buttonClicked.connect(self.on_speed_mode_changed)
        sp_mode.addWidget(self.speed_static_radio)
        sp_mode.addWidget(self.speed_dynamic_radio)
        sp_lay.addLayout(sp_mode)
        self.speed_static_widget = QWidget()
        ssw2 = QHBoxLayout(self.speed_static_widget)
        ssw2.setContentsMargins(0, 0, 0, 0)
        self.speed_static_spin = QSpinBox()
        self.speed_static_spin.setRange(50, 200)
        self.speed_static_spin.setValue(100)
        self.speed_static_spin.setFixedWidth(80)
        ssw2.addWidget(self.speed_static_spin)
        ssw2.addStretch()
        sp_lay.addWidget(self.speed_static_widget)
        self.speed_dynamic_widget = QWidget()
        sdy2 = QHBoxLayout(self.speed_dynamic_widget)
        sdy2.setContentsMargins(0, 0, 0, 0)
        self.speed_min_spin = QSpinBox()
        self.speed_min_spin.setRange(50, 200)
        self.speed_min_spin.setValue(90)
        self.speed_max_spin = QSpinBox()
        self.speed_max_spin.setRange(50, 200)
        self.speed_max_spin.setValue(110)
        sdy2.addWidget(QLabel(tr("common.min")))
        sdy2.addWidget(self.speed_min_spin)
        sdy2.addWidget(QLabel(tr("common.max")))
        sdy2.addWidget(self.speed_max_spin)
        sdy2.addStretch()
        sp_lay.addWidget(self.speed_dynamic_widget)
        self.speed_dynamic_widget.setVisible(False)
        transform_tab_layout.addWidget(self.speed_group)
        transform_tab_layout.addStretch()

        # === EFFECTS TAB ===
        self.split_group = QGroupBox(tr("split.group"))
        self.split_group.setToolTip(

            tr("split.group_tip"))
        self.split_group.setCheckable(True)
        self.split_group.setChecked(False)
        split_lay = QVBoxLayout(self.split_group)


        row_filler = QHBoxLayout()
        row_filler.addWidget(QLabel(tr("split.filler")))
        self.filler_combo = QComboBox()
        self.filler_combo.addItem(tr("split.random"), RANDOM_FILLER)
        for preset in list_filler_presets():
            self.filler_combo.addItem(os.path.splitext(os.path.basename(preset))[0], preset)
        self.filler_combo.addItem(tr("split.custom"), "")
        row_filler.addWidget(self.filler_combo, 1)

        # Библиотека пополняется своей папкой рядом с настройками: та, что в
        # поставке, лежит внутри программы и очищается при обновлении.
        self.filler_folder_btn = QPushButton(tr("split.folder"))
        self.filler_folder_btn.setToolTip(tr("split.folder_tip"))
        self.filler_folder_btn.clicked.connect(self.on_open_filler_folder)
        row_filler.addWidget(self.filler_folder_btn)
        split_lay.addLayout(row_filler)

        row_custom = QHBoxLayout()
        self.filler_path_edit = QLineEdit()
        self.filler_path_edit.setPlaceholderText(tr("split.custom_placeholder"))
        self.filler_browse_btn = QPushButton(tr("common.browse"))
        row_custom.addWidget(self.filler_path_edit)
        row_custom.addWidget(self.filler_browse_btn)
        self.filler_custom_widget = QWidget()
        self.filler_custom_widget.setLayout(row_custom)
        self.filler_custom_widget.setVisible(False)
        split_lay.addWidget(self.filler_custom_widget)

        row_split_layout = QHBoxLayout()
        row_split_layout.addWidget(QLabel(tr("split.layout")))
        self.split_layout_combo = QComboBox()
        for layout_name, content_height in SPLIT_LAYOUTS.items():
            self.split_layout_combo.addItem(
                tr(f"split.layout_{layout_name}", content=content_height,
                   filler=REELS_HEIGHT - content_height), content_height)
        row_split_layout.addWidget(self.split_layout_combo, 1)
        split_lay.addLayout(row_split_layout)

        row_split_order = QHBoxLayout()
        row_split_order.addWidget(QLabel(tr("split.order")))
        self.split_pos_combo = QComboBox()
        for position in SPLIT_POSITIONS:
            self.split_pos_combo.addItem(tr(f"split.{position}"), position)
        row_split_order.addWidget(self.split_pos_combo, 1)
        split_lay.addLayout(row_split_order)

        main_tab_layout.addWidget(self.split_group)

        self.overlay_group = QGroupBox(tr("overlay.group"))

        self.overlay_group.setToolTip(


            tr("overlay.group_tip"))
        ov_lay = QVBoxLayout(self.overlay_group)
        row_ol = QHBoxLayout()
        self.overlay_path = QLineEdit()
        self.overlay_path.setPlaceholderText(tr("overlay.placeholder"))
        btn_ol = QPushButton(tr("common.browse"))
        btn_clear_ol = QPushButton("X")
        btn_clear_ol.setFixedWidth(30)
        btn_clear_ol.setToolTip(tr("overlay.clear_tip"))
        row_ol.addWidget(QLabel(tr("common.file")))
        row_ol.addWidget(self.overlay_path)
        row_ol.addWidget(btn_ol)
        row_ol.addWidget(btn_clear_ol)
        ov_lay.addLayout(row_ol)
        row_pos = QHBoxLayout()
        row_pos.addWidget(QLabel(tr("overlay.position")))
        self.overlay_pos_combo = QComboBox()
        for pos in OVERLAY_POSITIONS:
            self.overlay_pos_combo.addItem(tr(f"position.{pos}"), pos)
        select_data(self.overlay_pos_combo, "middle_center")
        row_pos.addWidget(self.overlay_pos_combo)
        row_pos.addStretch()
        ov_lay.addLayout(row_pos)
        transform_tab_layout.addWidget(self.overlay_group)

        self.subs_group = QGroupBox(tr("subs.group"))

        self.subs_group.setToolTip(


            tr("subs.group_tip"))
        subs_main_layout = QVBoxLayout(self.subs_group)
        self.subs_mode_group = QButtonGroup()
        subs_mode_layout = QHBoxLayout()
        self.subs_off_radio = QRadioButton(tr("subs.off"))
        self.subs_from_file_radio = QRadioButton(tr("subs.from_file"))
        self.subs_generate_radio = QRadioButton(tr("subs.generate"))
        self.subs_off_radio.setChecked(True)
        self.subs_mode_group.addButton(self.subs_off_radio)
        self.subs_mode_group.addButton(self.subs_from_file_radio)
        self.subs_mode_group.addButton(self.subs_generate_radio)
        subs_mode_layout.addWidget(self.subs_off_radio)
        subs_mode_layout.addWidget(self.subs_from_file_radio)
        subs_mode_layout.addWidget(self.subs_generate_radio)
        subs_main_layout.addLayout(subs_mode_layout)
        self.subs_file_widget = QWidget()
        subs_file_layout = QHBoxLayout(self.subs_file_widget)
        subs_file_layout.setContentsMargins(0, 5, 0, 0)
        self.subs_srt_path = QLineEdit()
        self.subs_srt_path.setPlaceholderText(tr("subs.srt_placeholder"))
        btn_browse_srt = QPushButton(tr("common.browse"))
        subs_file_layout.addWidget(QLabel(tr("common.file")))
        subs_file_layout.addWidget(self.subs_srt_path)
        subs_file_layout.addWidget(btn_browse_srt)
        subs_main_layout.addWidget(self.subs_file_widget)
        self.subs_whisper_widget = QWidget()
        subs_whisper_layout = QVBoxLayout(self.subs_whisper_widget)
        subs_whisper_layout.setContentsMargins(0, 5, 0, 5)
        subs_whisper_layout.setSpacing(10)
        whisper_row1 = QHBoxLayout()
        whisper_row1.addWidget(QLabel(tr("subs.model")))
        self.subs_model_combo = QComboBox()
        self.subs_model_combo.addItems(WHISPER_MODELS)
        self.subs_model_combo.setCurrentText("base")
        whisper_row1.addWidget(self.subs_model_combo)
        subs_whisper_layout.addLayout(whisper_row1)
        whisper_row2 = QHBoxLayout()
        whisper_row2.addWidget(QLabel(tr("subs.language")))
        self.subs_lang_combo = QComboBox()
        for code in WHISPER_LANGUAGES:
            self.subs_lang_combo.addItem(tr(f"lang.{code}"), code)
        # По умолчанию — язык интерфейса: чаще всего человек снимает на нём же.
        select_data(self.subs_lang_combo, current_language())
        whisper_row2.addWidget(self.subs_lang_combo)
        subs_whisper_layout.addLayout(whisper_row2)
        whisper_row3 = QHBoxLayout()
        whisper_row3.addWidget(QLabel(tr("subs.words_per_line")))
        self.subs_words_spin = QSpinBox()
        self.subs_words_spin.setRange(1, 10)
        self.subs_words_spin.setValue(4)
        whisper_row3.addWidget(self.subs_words_spin)
        whisper_row3.addStretch()
        subs_whisper_layout.addLayout(whisper_row3)
        subs_main_layout.addWidget(self.subs_whisper_widget)

        self.subs_highlight_check = QCheckBox(tr("style.word_highlight"))
        self.subs_highlight_check.setToolTip(tr("style.word_highlight_tip"))
        self.subs_highlight_check.setChecked(self.subtitle_style['word_highlight'])
        self.subs_highlight_check.toggled.connect(self.on_highlight_toggled)
        subs_whisper_layout.addWidget(self.subs_highlight_check)

        common_style_layout = QHBoxLayout()
        common_style_layout.addWidget(QLabel(tr("subs.size")))
        self.subs_size_spin = QSpinBox()
        self.subs_size_spin.setRange(10, 100)
        self.subs_size_spin.setValue(self.subtitle_style['size'])
        self.subs_size_spin.valueChanged.connect(self.on_subtitle_size_changed)
        common_style_layout.addWidget(self.subs_size_spin)

        # Редактор открывается всегда: без своего SRT он показывает образец.
        self.subs_preview_btn = QPushButton(tr("subs.style_button"))
        self.subs_preview_btn.clicked.connect(self.on_subtitle_preview)
        common_style_layout.addWidget(self.subs_preview_btn)
        common_style_layout.addStretch(1)
        subs_main_layout.addLayout(common_style_layout)

        main_tab_layout.addWidget(self.subs_group)
        main_tab_layout.addWidget(self.preview_group)
        main_tab_layout.addStretch()

        # === AUDIO TAB ===
        self.mute_group = QGroupBox(tr("audio.group"))
        self.mute_group.setToolTip(

            tr("audio.group_tip"))
        mute_layout = QVBoxLayout(self.mute_group)
        self.mute_checkbox = QCheckBox(tr("audio.mute"))
        mute_layout.addWidget(self.mute_checkbox)

        orig_vol_layout = QHBoxLayout()
        self.orig_vol_slider = QSlider(Qt.Horizontal)
        self.orig_vol_slider.setRange(0, 150)
        self.orig_vol_slider.setValue(100)
        self.orig_vol_label = QLabel(tr("audio.original_volume", value=100))
        self.orig_vol_slider.valueChanged.connect(lambda v: self.orig_vol_label.setText(tr("audio.original_volume", value=v)))
        self.mute_checkbox.toggled.connect(lambda c: self.orig_vol_slider.setDisabled(c))
        orig_vol_layout.addWidget(self.orig_vol_label)
        orig_vol_layout.addWidget(self.orig_vol_slider)
        mute_layout.addLayout(orig_vol_layout)
        audio_tab_layout.addWidget(self.mute_group)

        self.overlay_audio_group = QGroupBox(tr("audio.overlay_group"))

        self.overlay_audio_group.setToolTip(


            tr("audio.overlay_group_tip"))
        overlay_audio_layout = QVBoxLayout(self.overlay_audio_group)

        ol_audio_path_layout = QHBoxLayout()
        self.overlay_audio_path_edit = QLineEdit()
        self.overlay_audio_path_edit.setPlaceholderText(tr("audio.overlay_placeholder"))
        browse_ol_audio_btn = QPushButton(tr("common.browse"))
        clear_ol_audio_btn = QPushButton("X")
        clear_ol_audio_btn.setFixedWidth(30)
        ol_audio_path_layout.addWidget(QLabel(tr("common.file")))
        ol_audio_path_layout.addWidget(self.overlay_audio_path_edit)
        ol_audio_path_layout.addWidget(browse_ol_audio_btn)
        ol_audio_path_layout.addWidget(clear_ol_audio_btn)
        overlay_audio_layout.addLayout(ol_audio_path_layout)

        over_vol_layout = QHBoxLayout()
        self.over_vol_slider = QSlider(Qt.Horizontal)
        self.over_vol_slider.setRange(0, 150)
        self.over_vol_slider.setValue(100)
        self.over_vol_label = QLabel(tr("audio.overlay_volume", value=100))
        self.over_vol_slider.valueChanged.connect(lambda v: self.over_vol_label.setText(tr("audio.overlay_volume", value=v)))
        over_vol_layout.addWidget(self.over_vol_label)
        over_vol_layout.addWidget(self.over_vol_slider)
        overlay_audio_layout.addLayout(over_vol_layout)
        self.overlay_audio_path_edit.textChanged.connect(lambda t: self.over_vol_slider.setDisabled(not t))
        self.over_vol_slider.setDisabled(True)

        audio_tab_layout.addWidget(self.overlay_audio_group)
        audio_tab_layout.addStretch()

        # === BOTTOM CONTROLS ===
        self.process_button = QPushButton(tr("main.process"))
        self.process_button.setObjectName("process_button")
        self.process_button.setFixedHeight(44)
        self.progress_label = QLabel("")
        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.status_label = QLabel("")
        self.status_label.setObjectName("status_label")
        progress_layout = QHBoxLayout()
        progress_layout.addWidget(self.progress_label)
        progress_layout.addWidget(self.progress_bar, 1)

        self.watermark_label = QLabel()
        self.watermark_label.setTextFormat(Qt.RichText)
        self.watermark_label.setWordWrap(True)
        self.watermark_label.setOpenExternalLinks(True)
        self.watermark_label.setAlignment(Qt.AlignCenter)

        bottom_controls_layout = QVBoxLayout()
        bottom_controls_layout.addWidget(self.process_button)
        bottom_controls_layout.addLayout(progress_layout)
        bottom_controls_layout.addWidget(self.status_label)
        bottom_controls_layout.addWidget(self.watermark_label)
        self.right_panel.addLayout(bottom_controls_layout)

        # Connect signals
        btn_add.clicked.connect(self.on_add_files)
        btn_folder.clicked.connect(self.on_add_folder)
        btn_clear.clicked.connect(self.on_clear_list)
        btn_ol.clicked.connect(self.on_select_overlay)
        btn_clear_ol.clicked.connect(lambda: self.overlay_path.clear())
        self.filler_combo.currentIndexChanged.connect(self.on_filler_choice_changed)
        self.filler_browse_btn.clicked.connect(self.on_browse_filler)

        self.scenario_combo.currentIndexChanged.connect(self.apply_scenario)
        # Новичок видит три группы и кнопку «Обработать»; остальное по запросу.
        self.apply_density()
        self.apply_scenario()
        self.preview_button.clicked.connect(self.on_update_preview)
        btn_browse_srt.clicked.connect(self.on_browse_srt)
        self.subs_mode_group.buttonClicked.connect(self.on_subs_mode_changed)
        browse_ol_audio_btn.clicked.connect(self.on_browse_overlay_audio)
        clear_ol_audio_btn.clicked.connect(self.overlay_audio_path_edit.clear)
        self.process_button.clicked.connect(self.on_process_clicked)

        self.on_subs_mode_changed()
        self.on_output_format_changed()
        self.on_zoom_mode_changed()
        self.on_speed_mode_changed()
        self.video_list_widget.files_dropped.connect(self.refresh_video_list_display)

    def update_footer(self, dark):
        # Qt colours links with the palette it had when the text was set, and
        # stylesheets do not reach them; dark blue on our dark theme is unreadable.
        text = tr("main.footer", telegram=links.TELEGRAM, donate=links.DONATE, donate_uah=links.DONATE_UAH)
        color = '#4ecdc4' if dark else '#0d7c72'
        self.watermark_label.setText(text.replace('<a ', f'<a style="color:{color}" '))

    def preview_settings(self):
        """Настройки кадра для предпросмотра — без входного и выходного файла."""
        return {
            'filters': self.selected_filters(),
            'zoom_p': self.zoom_static_spin.value(),
            'overlay_file': self.overlay_path.text().strip() or None,
            'overlay_pos': self.overlay_pos_combo.currentData(),
            'output_format': self.output_format_combo.currentData(),
            'blur_background': self.blur_background_checkbox.isChecked(),
            'filler_path': self.get_filler_path(),
            'split_content_height': self.split_layout_combo.currentData(),
            'content_on_top': self.split_pos_combo.currentData() == SPLIT_CONTENT_TOP,
            'face_crop': self.face_crop_checkbox.isChecked(),
        }

    def store_subtitle_style(self):
        self.parent_window.settings['subtitle_style'] = dict(self.subtitle_style)
        self.parent_window.save_settings()

    def on_subtitle_size_changed(self, value):
        self.subtitle_style['size'] = value
        self.store_subtitle_style()

    def on_highlight_toggled(self, checked):
        self.subtitle_style['word_highlight'] = checked
        self.store_subtitle_style()

    def on_subs_mode_changed(self):
        is_from_file = self.subs_from_file_radio.isChecked()
        is_generate = self.subs_generate_radio.isChecked()
        self.subs_file_widget.setVisible(is_from_file)
        self.subs_whisper_widget.setVisible(is_generate)

    def on_browse_srt(self):
        fs, _ = QFileDialog.getOpenFileName(self, tr("subs.choose_file"), "", tr("filter.srt_files"))
        if fs: self.subs_srt_path.setText(fs)

    def on_browse_overlay_audio(self):
        fs, _ = QFileDialog.getOpenFileName(self, tr("audio.choose_file"), "", tr("filter.audio_files"))
        if fs: self.overlay_audio_path_edit.setText(fs)

    def on_update_preview(self):
        selected_items = self.video_list_widget.selectedItems()
        if not selected_items:
            QMessageBox.warning(self, tr("preview.no_video_title"), tr("preview.no_video"))
            return

        in_path = selected_items[0].data(Qt.UserRole)
        # Another copy of the program may have cleaned this folder as a stale one.
        mark_temp_dir(self.parent_window.temp_dir)
        temp_preview_path = os.path.join(self.parent_window.temp_dir, f"preview_{uuid.uuid4()}.png")

        crop_filter = None
        if self.auto_crop_checkbox.isChecked():
            self.preview_label.setText(tr("preview.detecting_crop"))
            QApplication.processEvents()
            try:
                crop_filter = detect_crop_dimensions(in_path)
            except Exception as e:
                self.on_preview_error(tr("preview.crop_failed", error=e))
                return

        params = self.preview_settings()
        params.update({
            'in_path': in_path,
            'out_path': temp_preview_path,
            'crop_filter': crop_filter,
        })
        self.set_controls_enabled(False)
        self.preview_label.setText(tr("preview.generating"))
        self.parent_window.temp_files.append(temp_preview_path)

        self.preview_thread = PreviewWorker(params)
        self.preview_thread.finished_signal.connect(self.on_preview_finished)
        self.preview_thread.error_signal.connect(self.on_preview_error)
        self.preview_thread.start()

    def on_preview_finished(self, image_path):
        self.set_controls_enabled(True)
        if os.path.exists(image_path):
            pixmap = QPixmap(image_path)
            self.preview_label.setPixmap(
                pixmap.scaled(self.preview_label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            self.preview_label.setText(tr("preview.file_missing"))

    def on_preview_error(self, error_msg):
        self.set_controls_enabled(True)
        self.preview_label.setText(tr("preview.failed_short"))
        QMessageBox.critical(self, tr("preview.failed_title"), tr("preview.failed", error=error_msg))

    def set_controls_enabled(self, enabled):
        self.process_button.setEnabled(enabled)
        self.preview_button.setEnabled(enabled)
        self.video_list_widget.setEnabled(enabled)

    def on_output_format_changed(self, *_):
        is_reels = self.output_format_combo.currentData() == REELS_FORMAT_NAME
        self.blur_background_checkbox.setEnabled(is_reels)
        if not is_reels: self.blur_background_checkbox.setChecked(False)
        self.face_crop_checkbox.setEnabled(is_reels)
        if not is_reels: self.face_crop_checkbox.setChecked(False)

    def on_list_menu(self, pos: QPoint):
        menu = QMenu()
        act_del = menu.addAction(tr("list.delete_selected"))
        act_clear = menu.addAction(tr("list.clear"))
        chosen = menu.exec_(self.video_list_widget.viewport().mapToGlobal(pos))
        if chosen == act_del:
            selected_items = self.video_list_widget.selectedItems()
            if selected_items:
                for it in reversed(selected_items):
                    self.video_list_widget.takeItem(self.video_list_widget.row(it))
                self.refresh_video_list_display()
        elif chosen == act_clear:
            self.on_clear_list()

    def on_clear_list(self):
        self.video_list_widget.clear()
        self.refresh_video_list_display()

    # Уровень 1 остаётся на виду всегда: формат, разделение экрана и субтитры
    # определяют результат сильнее прочего. Уровень 2 — то, к чему обращаются
    # изредка. Уровень 3 — тонкая настройка, которая новичку только мешает.
    def _level_two_groups(self):
        return (self.crop_group, self.filter_group, self.speed_group,
                self.mute_group)

    def _level_three_groups(self):
        return (self.zoom_group, self.overlay_group, self.overlay_audio_group)

    def on_filter_clicked(self, item):
        if not item.data(Qt.UserRole):
            return
        item.setCheckState(Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked)

    def selected_filters(self):
        """Отмеченные фильтры в порядке их следования в списке."""
        names = []
        for row in range(self.filter_list.count()):
            item = self.filter_list.item(row)
            if item.data(Qt.UserRole) and item.checkState() == Qt.Checked:
                names.append(item.data(Qt.UserRole))
        return names

    def clear_filters(self):
        for row in range(self.filter_list.count()):
            item = self.filter_list.item(row)
            if item.data(Qt.UserRole):
                item.setCheckState(Qt.Unchecked)

    def apply_density(self):
        """Показывает все настройки: режим один, экспертный."""
        for group in self._level_two_groups() + self._level_three_groups():
            group.setVisible(True)

    def apply_scenario(self):
        """Заполнить настройки под выбранную площадку одним действием."""
        preset = SCENARIOS.get(self.scenario_combo.currentData(), {})
        if not preset:
            return

        if 'output_format' in preset:
            select_data(self.output_format_combo, preset["output_format"])
        if 'blur_background' in preset and self.blur_background_checkbox.isEnabled():
            self.blur_background_checkbox.setChecked(preset['blur_background'])
        if 'auto_crop' in preset:
            self.auto_crop_checkbox.setChecked(preset['auto_crop'])
        if 'split' in preset:
            self.split_group.setChecked(preset['split'])
        if 'subtitles' in preset:
            # У субтитров режим выбирается переключателями, поэтому включаем
            # распознавание только когда сценарий его действительно требует.
            if preset['subtitles']:
                self.subs_generate_radio.setChecked(True)
            else:
                self.subs_off_radio.setChecked(True)
            self.on_subs_mode_changed()

    def on_codec_chosen(self, *_):
        self.parent_window.settings['codec'] = self.codec_combo.currentData()
        self.parent_window.save_settings()

    def on_codecs_detected(self, availability):
        if not availability:
            self.codec_combo.setToolTip(
                tr("format.codec_check_failed"))
            return

        model = self.codec_combo.model()
        working = []
        for index in range(self.codec_combo.count()):
            label = self.codec_combo.itemText(index)
            if availability.get(label):
                working.append(index)
                continue
            # Оставляем пункт видимым, но невыбираемым: так понятно, что кодек
            # существует, просто это железо его не поддерживает.
            item = model.item(index)
            if item is not None:
                item.setEnabled(False)
            self.codec_combo.setItemText(index, tr("format.codec_unsupported", label=label))

        if working:
            select_data(self.codec_combo, choose_codec(
                [self.codec_combo.itemData(i) for i in working], self.parent_window.settings.get('codec')))

        hardware = [self.codec_combo.itemText(i) for i in working
                    if not self.codec_combo.itemText(i).startswith("CPU")]
        if hardware:
            self.codec_combo.setToolTip(tr("format.codec_hw_available", codecs=", ".join(hardware)))
        else:
            # Частая причина - не отсутствие видеокарты, а устаревший драйвер:
            # свежие сборки ffmpeg требуют более новую версию NVENC API.
            self.codec_combo.setToolTip(tr("format.codec_hw_unavailable"))

    def on_filler_choice_changed(self):
        # Пустые данные у пункта означают "Свой файл..."
        is_custom = not self.filler_combo.currentData()
        self.filler_custom_widget.setVisible(is_custom)

    def on_open_filler_folder(self):
        """Открывает папку со своими залипалками, создавая её при необходимости."""
        folder = user_presets_dir()
        try:
            os.makedirs(folder, exist_ok=True)
        except Exception as error:
            QMessageBox.warning(self, tr("split.folder_failed"), str(error))
            return
        if sys.platform.startswith('win'):
            os.startfile(folder)
        elif sys.platform == 'darwin':
            subprocess.Popen(['open', folder])
        else:
            subprocess.Popen(['xdg-open', folder])

    def on_browse_filler(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("split.choose_file"), "",
            tr("filter.video_files"))
        if path:
            self.filler_path_edit.setText(path)

    def get_filler_path(self):
        """Путь к фоновому ролику или None, если разделение экрана выключено."""
        if not self.split_group.isChecked():
            return None
        return self.filler_combo.currentData() or self.filler_path_edit.text().strip() or None

    def on_select_overlay(self):
        overlay_filter = tr("filter.overlay_files")
        fs, _ = QFileDialog.getOpenFileNames(self, tr("overlay.choose_file"), "", overlay_filter)
        if fs: self.overlay_path.setText(fs[0])

    def on_add_files(self):
        file_filter = tr("filter.video_gif_files")
        fs, _ = QFileDialog.getOpenFileNames(self, tr("main.choose_videos"), "", file_filter)
        if not fs: return
        added = False
        for f in fs:
            if (is_video_file(f) or f.lower().endswith('.gif')) and not self.video_list_widget.is_already_added(f):
                it = QListWidgetItem(f)
                it.setData(Qt.UserRole, f)
                self.video_list_widget.addItem(it)
                added = True
        if added: self.refresh_video_list_display()

    def on_add_folder(self):
        fol = QFileDialog.getExistingDirectory(self, tr("main.choose_folder"), "")
        if not fol: return
        vs = find_videos_in_folder(fol, include_gifs=True)
        added = False
        for v in vs:
            if not self.video_list_widget.is_already_added(v):
                it = QListWidgetItem(v)
                it.setData(Qt.UserRole, v)
                self.video_list_widget.addItem(it)
                added = True
        if added: self.refresh_video_list_display()

    def refresh_video_list_display(self):
        for i in range(self.video_list_widget.count()):
            it = self.video_list_widget.item(i)
            f = it.data(Qt.UserRole)
            base_name = os.path.basename(f)
            it.setText(f"{i + 1}. {base_name}")

    def on_zoom_mode_changed(self):
        is_dynamic = self.zoom_dynamic_radio.isChecked()
        self.zoom_static_widget.setVisible(not is_dynamic)
        self.zoom_dynamic_widget.setVisible(is_dynamic)

    def on_speed_mode_changed(self):
        is_dynamic = self.speed_dynamic_radio.isChecked()
        self.speed_static_widget.setVisible(not is_dynamic)
        self.speed_dynamic_widget.setVisible(is_dynamic)

    def start_processing(self):
        video_files = [self.video_list_widget.item(i).data(Qt.UserRole) for i in range(self.video_list_widget.count())]
        if not video_files:
            QMessageBox.warning(self, tr("main.no_files_title"), tr("main.no_files"))
            return
        out_dir = QFileDialog.getExistingDirectory(self, tr("main.choose_output"))
        if not out_dir: return

        subtitle_settings = {"mode": "none"}
        if self.subs_from_file_radio.isChecked():
            subtitle_settings["mode"] = "srt_file"
            subtitle_settings["srt_path"] = self.subs_srt_path.text()
        elif self.subs_generate_radio.isChecked():
            subtitle_settings["mode"] = "whisper"
            subtitle_settings["model"] = self.subs_model_combo.currentText()
            subtitle_settings["language"] = self.subs_lang_combo.currentData()
            subtitle_settings["words_per_line"] = self.subs_words_spin.value()
            subtitle_settings["device"] = self.parent_window.settings.get('whisper_device', 'auto')

        subtitle_settings["style"] = dict(self.subtitle_style)

        self.processing_thread = Worker(
            files=video_files,
            filters=self.selected_filters(),
            zoom_mode='dynamic' if self.zoom_dynamic_radio.isChecked() else 'static',
            zoom_static=self.zoom_static_spin.value(),
            zoom_min=self.zoom_min_spin.value(),
            zoom_max=self.zoom_max_spin.value(),
            speed_mode='dynamic' if self.speed_dynamic_radio.isChecked() else 'static',
            speed_static=self.speed_static_spin.value(),
            speed_min=self.speed_min_spin.value(),
            speed_max=self.speed_max_spin.value(),
            overlay_file=self.overlay_path.text().strip() or None,
            overlay_pos=self.overlay_pos_combo.currentData(),
            out_dir=out_dir,
            mute_audio=self.mute_checkbox.isChecked(),
            output_format=self.output_format_combo.currentData(),
            blur_background=self.blur_background_checkbox.isChecked(),
            strip_metadata=self.parent_window.settings.get('strip_metadata', True),
            codec=self.codec_combo.currentData() or "libx264",
            subtitle_settings=subtitle_settings,
            auto_crop=self.auto_crop_checkbox.isChecked(),
            overlay_audio=self.overlay_audio_path_edit.text().strip() or None,
            original_volume=self.orig_vol_slider.value(),
            overlay_volume=self.over_vol_slider.value(),
            filler_path=self.get_filler_path(),
            split_content_height=self.split_layout_combo.currentData(),
            content_on_top=self.split_pos_combo.currentData() == SPLIT_CONTENT_TOP,
            uniquify=self.uniquify_group.isChecked(),
            uniquify_methods={
                'trim': self.uq_trim_cb.isChecked(),
                'pitch': self.uq_pitch_cb.isChecked(),
                'speed': self.uq_speed_cb.isChecked(),
                'encode': self.uq_encode_cb.isChecked(),
            },
            face_crop=self.face_crop_checkbox.isChecked(),
        )

        worker = self.processing_thread
        worker.progress.connect(self.on_prog)
        worker.batch_progress.connect(self.progress_bar.setValue)
        worker.status_update.connect(self.on_status_update)
        worker.file_failed.connect(self.on_file_failed)
        worker.batch_finished.connect(self.on_batch_finished)
        # Ссылку на поток отпускаем только по настоящему QThread.finished:
        # до него воркер ещё дорабатывает и чистит временные файлы.
        worker.finished.connect(self.on_thread_finished)

        self.failed_count = 0
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("%p%")
        self.progress_bar.setTextVisible(True)
        self.progress_label.setText(f"0 / {len(video_files)}")
        self.status_label.setText(tr("status.preparing"))
        self.set_controls_enabled(False)
        self.set_processing_state(True)
        worker.start()

    def on_process_clicked(self):
        if self.processing_thread and self.processing_thread.isRunning():
            self.stop_processing()
        else:
            self.start_processing()

    def stop_processing(self):
        if self.processing_thread and self.processing_thread.isRunning():
            self.processing_thread.stop()
            self.process_button.setEnabled(False)
            self.status_label.setText(tr("status.stopping"))

    def set_processing_state(self, running):
        self.process_button.setText(tr("main.stop") if running else tr("main.process"))
        self.process_button.setEnabled(True)

    def on_prog(self, done, total):
        text = f"{done} / {total}"
        if self.failed_count:
            text += "  " + tr("status.failed_count", count=self.failed_count)
        self.progress_label.setText(text)

    def on_file_failed(self, name, message):
        # Ошибка одного файла не останавливает пакет и не требует ответа:
        # подробности будут в итоговом отчёте.
        self.failed_count += 1
        logging.getLogger(__name__).warning("File failed: %s: %s", name, message)

    def on_status_update(self, message: str):
        fm = QFontMetrics(self.status_label.font())
        self.status_label.setText(
            fm.elidedText(message, Qt.ElideMiddle, max(100, self.status_label.width() - 20)))

    def on_batch_finished(self, report):
        self.progress_bar.setValue(100 if report.ok else self.progress_bar.value())
        self.status_label.setText(report.summary())
        self.last_report = report
        if self.parent_window.is_closing:
            # The user has already chosen "stop and quit": a box here would
            # keep the window open until someone presses OK.
            return
        if report.ok and not report.notes:
            QMessageBox.information(self, tr("report.title_done"), report.summary())
            return
        box = QMessageBox(self)
        if report.ok:
            box.setWindowTitle(tr("report.title_done"))
        else:
            box.setWindowTitle(tr("report.title_stopped") if report.cancelled and not report.failed
                               else tr("report.title_problems"))
        box.setIcon(QMessageBox.Warning if (report.failed or report.fatal) else QMessageBox.Information)
        box.setText(report.summary())
        if report.failed or report.notes:
            box.setInformativeText(tr("report.see_details"))
            box.setDetailedText(report.details())
        box.exec_()

    def on_thread_finished(self):
        thread = self.processing_thread
        self.processing_thread = None
        if thread is not None:
            thread.deleteLater()
        self.set_controls_enabled(True)
        self.set_processing_state(False)

    def recover_controls(self):
        """Возвращает кнопки после сбоя, если ничего на самом деле не выполняется."""
        for thread in (self.processing_thread, self.preview_thread):
            if thread is not None and thread.isRunning():
                return
        self.set_controls_enabled(True)
        self.set_processing_state(False)

    def on_subtitle_preview(self):
        selected_items = self.video_list_widget.selectedItems()
        if selected_items:
            video_path = selected_items[0].data(Qt.UserRole)
        elif self.video_list_widget.count():
            video_path = self.video_list_widget.item(0).data(Qt.UserRole)
        else:
            video_path = None

        sample_text = None
        srt_path = self.subs_srt_path.text().strip()
        if self.subs_from_file_radio.isChecked() and srt_path and os.path.exists(srt_path):
            sample_text = first_subtitle_text(srt_path)

        dialog = SubtitlePreviewDialog(video_path, self.preview_settings(), self.subtitle_style,
                                       sample_text, self)
        if dialog.exec_() == QDialog.Accepted:
            self.subtitle_style = dialog.get_style()
            self.subs_size_spin.blockSignals(True)
            self.subs_size_spin.setValue(self.subtitle_style['size'])
            self.subs_size_spin.blockSignals(False)
            self.subs_highlight_check.blockSignals(True)
            self.subs_highlight_check.setChecked(self.subtitle_style['word_highlight'])
            self.subs_highlight_check.blockSignals(False)
            self.store_subtitle_style()


class VideoUnicApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.temp_dir = make_temp_dir("reels_maker_")
        self.temp_files = []
        self._close_requested = False
        self.settings = {
            'ffmpeg_path': '',
            'strip_metadata': True,
            'theme': 'Dark',
            'language': current_language(),
            'whisper_device': 'auto',
        }
        # Сохранённое поверх умолчаний: раньше настройки жили до закрытия окна.
        self.settings.update(load_settings())
        use_ffmpeg(self.settings['ffmpeg_path'])
        install_qt_texts(QApplication.instance())
        self.init_ui()

    def init_ui(self):
        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION}")
        # Подгоняемся под экран: 1150x800 не помещается на HD-ноутбуке, где
        # рабочая область около 1366x730.
        available = QApplication.primaryScreen().availableGeometry()
        # Занимаем большую часть экрана. Жёсткий потолок в 800 px оставлял на
        # мониторе 2560x1440 половину высоты пустой, и окно приходилось тянуть
        # руками каждый запуск.
        width = min(1400, int(available.width() * 0.70))
        height = max(560, int(available.height() * 0.88))
        self.resize(width, height)
        self.move(available.left() + (available.width() - width) // 2,
                  available.top() + (available.height() - height) // 2)
        self.setMinimumSize(900, 560)

        icon_path = resource_path(os.path.join('resources', 'icon.png'))
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))

        self.central_widget = QWidget()
        self.setCentralWidget(self.central_widget)
        self.main_layout = QVBoxLayout(self.central_widget)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(0)

        # Header bar
        header = QFrame()
        header.setObjectName("header_bar")
        header.setFixedHeight(56)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(20, 0, 20, 0)

        # App title
        title = QLabel(APP_NAME)
        title.setObjectName("app_title")

        # Settings button
        self.settings_btn = QPushButton()
        self.settings_btn.setObjectName("settings_btn")
        self.settings_btn.setIcon(qta.icon('fa5s.cog', color='#a3a3a3'))
        self.settings_btn.setFixedSize(40, 40)
        self.settings_btn.setToolTip(tr("settings.title"))
        self.settings_btn.clicked.connect(self.show_settings_dialog)

        header_layout.addWidget(title)
        header_layout.addStretch()
        header_layout.addWidget(self.settings_btn)

        self.main_layout.addWidget(header)

        # Main content
        self.processing_widget = ProcessingWidgetContent(self)
        self.main_layout.addWidget(self.processing_widget)

        self.apply_stylesheet(self.settings.get('theme', 'Dark'))

    def show_settings_dialog(self):
        dialog = SettingsDialog(self, self.settings)
        if dialog.exec_() == QDialog.Accepted:
            new_settings = dialog.get_settings()
            old_theme = self.settings.get('theme', 'Dark')
            old_language = self.settings.get('language')
            self.settings = new_settings
            self.save_settings()
            use_ffmpeg(new_settings['ffmpeg_path'])
            if new_settings['theme'] != old_theme:
                self.apply_stylesheet(new_settings['theme'])
            if new_settings.get('language') != old_language:
                # Подписи собираются при построении окна; перестраивать его на
                # ходу значит потерять список файлов и выбранные настройки.
                QMessageBox.information(self, tr("settings.title"), tr("settings.language_restart"))

    @property
    def is_closing(self):
        return self._close_requested

    def save_settings(self):
        save_settings(self.settings)

    def apply_stylesheet(self, mode):
        QApplication.setStyle('Fusion')

        dark = mode.lower() == "dark"
        self.processing_widget.update_footer(dark)
        style_filename = "styles_dark.qss" if dark else "styles_light.qss"
        path = resource_path(os.path.join('resources', style_filename))

        try:
            with open(path, "r", encoding="utf-8") as f:
                style = f.read()
                self.setStyleSheet(style)
        except FileNotFoundError:
            print(f"Stylesheet not found at {path}")
            self.setStyleSheet("")

    def _cleanup_temp_files(self):
        print("Cleaning up temporary files...")
        for f in self.temp_files:
            try:
                if os.path.exists(f): os.remove(f)
            except OSError as e:
                print(f"Error removing temp file {f}: {e}")
        self.temp_files.clear()
        try:
            if os.path.exists(self.temp_dir): shutil.rmtree(self.temp_dir)
        except OSError as e:
            print(f"Error removing temp directory {self.temp_dir}: {e}")

    def closeEvent(self, event):
        proc_thread = self.processing_widget.processing_thread
        if proc_thread is not None and proc_thread.isRunning():
            if not self._close_requested:
                reply = QMessageBox.question(
                    self, tr("dialog.confirm"), tr("dialog.quit_while_processing"),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if reply != QMessageBox.Yes:
                    event.ignore()
                    return
                self._close_requested = True
                # Окно закроется, когда поток действительно завершится: стоп
                # убивает ffmpeg и распознавание, но воркеру ещё нужно убрать
                # недописанный файл и временную папку.
                proc_thread.finished.connect(self.close)
                self.processing_widget.stop_processing()
            event.ignore()
            return

        for thread in (self.processing_widget.preview_thread, self.processing_widget.codec_probe):
            # Короткие потоки: предпросмотр — один кадр, проверка кодеков —
            # несколько запусков ffmpeg на долю секунды.
            if thread is not None and thread.isRunning():
                thread.wait(15000)
        self._cleanup_temp_files()
        event.accept()

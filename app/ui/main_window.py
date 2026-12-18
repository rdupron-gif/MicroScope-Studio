"""Fenêtre principale de MicroScope Studio."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices, QGuiApplication, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QScrollArea,
    QCheckBox,
    QListWidget,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from ..core.capture import CameraWorker
from ..core.devices import DEFAULT_BACKEND, CameraInfo, is_virtual_camera, scan_cameras
from ..core.library import CaptureStore, MediaItem
from ..core.recorder import VideoRecorder
from ..core.settings import APP_NAME, APP_VERSION, Settings
from ..core.thermal import (
    PALETTE_LABELS,
    PALETTES,
    encoding_short,
    ThermalFrame,
    ThermalProfile,
    ThermalSettings,
    ThermalWorker,
    box_mean,
)
from .annotator import AnnotatorDialog
from .dialogs import (
    CalibrationDialog,
    DiagnosticWorker,
    HelpDialog,
    SettingsDialog,
    ThermalDiagnosticDialog,
    format_diagnostic,
)
from .gallery import GalleryDialog
from .image_view import ImageView
from .theme import THEMES, apply_theme as switch_theme, colors, hint_label, separator, title_label, vertical_separator

RESOLUTIONS = [
    ("Automatique (pilote)", 0, 0),
    ("640 x 480", 640, 480),
    ("800 x 600", 800, 600),
    ("1024 x 768", 1024, 768),
    ("1280 x 720", 1280, 720),
    ("1280 x 1024", 1280, 1024),
    ("1920 x 1080", 1920, 1080),
    ("2560 x 1440", 2560, 1440),
]


class ScanWorker(QThread):
    """Détection des caméras hors du fil graphique."""

    done = Signal(list)

    def run(self) -> None:
        try:
            cameras = scan_cameras(max_index=6)
        except Exception:
            cameras = []
        self.done.emit(cameras)


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings, autoscan: bool = True):
        super().__init__()
        self.settings = settings
        self.store = CaptureStore(settings.capture_dir)

        self.micro_worker: CameraWorker | None = None
        self.thermal_worker: ThermalWorker | None = None
        self.scan_worker: ScanWorker | None = None
        self.recorder: VideoRecorder | None = None
        self.last_photo: MediaItem | None = None
        self.last_thermal: ThermalFrame | None = None
        self.calibration_dialog: CalibrationDialog | None = None
        self._gallery: GalleryDialog | None = None
        self._measure_points: list[tuple[int, int]] = []
        self._cameras: list[CameraInfo] = []
        self._recording_started: datetime | None = None
        self._last_thermal_meta: dict = {}
        self._fullscreen = False
        self._thermal_search = False
        self._micro_to_restore = -1
        self._report_running = False
        self._report_shown = False
        self._report_written = False
        self._report_worker = None
        self._report_reason = ""

        self.setWindowTitle(f"{APP_NAME} {APP_VERSION}")
        self.resize(1480, 900)
        self.setMinimumSize(1000, 640)

        self._build_actions()
        self._build_ui()
        self._build_statusbar()

        self._rec_timer = QTimer(self)
        self._rec_timer.setInterval(500)
        self._rec_timer.timeout.connect(self._update_recording_label)

        self._micro_watchdog = QTimer(self)
        self._micro_watchdog.setSingleShot(True)
        self._micro_watchdog.timeout.connect(self._on_micro_timeout)

        self._thermal_watchdog = QTimer(self)
        self._thermal_watchdog.setSingleShot(True)
        self._thermal_watchdog.timeout.connect(self._on_thermal_timeout)

        QTimer.singleShot(150, self.refresh_devices) if autoscan else None

    # ================================================================ UI
    def _build_actions(self) -> None:
        self.action_photo = QAction("Photo", self)
        self.action_photo.setShortcut(QKeySequence("F2"))
        self.action_photo.setToolTip("Prendre une photo horodatée (F2)")
        self.action_photo.triggered.connect(self.take_photo)

        self.action_video = QAction("Vidéo", self)
        self.action_video.setShortcut(QKeySequence("F3"))
        self.action_video.setCheckable(True)
        self.action_video.setToolTip("Démarrer / arrêter l'enregistrement (F3)")
        self.action_video.triggered.connect(self.toggle_recording)

        self.action_thermal_photo = QAction("Photo thermique", self)
        self.action_thermal_photo.setShortcut(QKeySequence("F4"))
        self.action_thermal_photo.setToolTip("Capture thermique avec mesures (F4)")
        self.action_thermal_photo.triggered.connect(self.take_thermal_photo)

        self.action_annotate = QAction("Annoter", self)
        self.action_annotate.setShortcut(QKeySequence("Ctrl+E"))
        self.action_annotate.setToolTip("Annoter la dernière photo (Ctrl+E)")
        self.action_annotate.triggered.connect(self.annotate_last)

        self.action_gallery = QAction("Galerie", self)
        self.action_gallery.setShortcut(QKeySequence("Ctrl+G"))
        self.action_gallery.triggered.connect(self.open_gallery)

        self.action_fullscreen = QAction("Plein écran", self)
        self.action_fullscreen.setShortcut(QKeySequence("F11"))
        self.action_fullscreen.setCheckable(True)
        self.action_fullscreen.triggered.connect(self.toggle_fullscreen)

        self.action_settings = QAction("Réglages…", self)
        self.action_settings.triggered.connect(self.open_settings)

        self.action_driver = QAction("Réglages du pilote caméra…", self)
        self.action_driver.triggered.connect(self.open_driver_settings)

        self.action_calibrate = QAction("Calibrer la thermique…", self)
        self.action_calibrate.triggered.connect(self.open_calibration)

        self.action_diagnostic = QAction("Diagnostic thermique…", self)
        self.action_diagnostic.triggered.connect(self.open_diagnostic)

        self.action_find_thermal = QAction("Rechercher la caméra thermique", self)
        self.action_find_thermal.setToolTip(
            "Ouvre chaque caméra à tour de rôle et garde celle qui transmet des mesures."
        )
        self.action_find_thermal.triggered.connect(self.find_thermal)

        self.action_open_folder = QAction("Ouvrir le dossier des captures", self)
        self.action_open_folder.triggered.connect(self.open_capture_folder)

        self.action_help = QAction("Aide", self)
        self.action_help.setShortcut(QKeySequence("F1"))
        self.action_help.triggered.connect(lambda: HelpDialog(self).exec())

        self.action_quit = QAction("Quitter", self)
        self.action_quit.setShortcut(QKeySequence("Ctrl+Q"))
        self.action_quit.triggered.connect(self.close)

        self.action_zoom_in = QAction("Zoom avant", self)
        self.action_zoom_in.setShortcut(QKeySequence("Ctrl++"))
        self.action_zoom_in.triggered.connect(lambda: self.micro_view.zoom_in())
        self.action_zoom_out = QAction("Zoom arrière", self)
        self.action_zoom_out.setShortcut(QKeySequence("Ctrl+-"))
        self.action_zoom_out.triggered.connect(lambda: self.micro_view.zoom_out())
        self.action_zoom_fit = QAction("Ajuster l'image", self)
        self.action_zoom_fit.setShortcut(QKeySequence("Ctrl+0"))
        self.action_zoom_fit.triggered.connect(lambda: self.micro_view.reset_view())

        self.action_thermal_panel = QAction("Afficher le panneau thermique", self)
        self.action_thermal_panel.setCheckable(True)
        self.action_thermal_panel.setChecked(bool(self.settings["show_thermal_panel"]))
        self.action_thermal_panel.triggered.connect(self._toggle_thermal_panel)

    def _build_ui(self) -> None:
        menu = self.menuBar()
        file_menu = menu.addMenu("Fichier")
        file_menu.addAction(self.action_open_folder)
        file_menu.addSeparator()
        file_menu.addAction(self.action_settings)
        file_menu.addSeparator()
        file_menu.addAction(self.action_quit)

        capture_menu = menu.addMenu("Capture")
        capture_menu.addAction(self.action_photo)
        capture_menu.addAction(self.action_video)
        capture_menu.addAction(self.action_thermal_photo)
        capture_menu.addSeparator()
        capture_menu.addAction(self.action_annotate)
        capture_menu.addAction(self.action_gallery)

        camera_menu = menu.addMenu("Caméra")
        camera_menu.addAction(self.action_find_thermal)
        camera_menu.addSeparator()
        camera_menu.addAction(self.action_driver)
        camera_menu.addAction(self.action_calibrate)
        camera_menu.addAction(self.action_diagnostic)

        view_menu = menu.addMenu("Affichage")
        view_menu.addAction(self.action_fullscreen)
        view_menu.addAction(self.action_thermal_panel)
        view_menu.addSeparator()
        view_menu.addAction(self.action_zoom_in)
        view_menu.addAction(self.action_zoom_out)
        view_menu.addAction(self.action_zoom_fit)

        theme_menu = view_menu.addMenu("Thème")
        self._theme_actions: list[QAction] = []
        group = QActionGroup(self)
        group.setExclusive(True)
        for key, theme in THEMES.items():
            action = QAction(theme.label, self)
            action.setCheckable(True)
            action.setChecked(key == colors().key)
            action.setData(key)
            action.triggered.connect(lambda _checked=False, choisi=key: self.change_theme(choisi))
            group.addAction(action)
            theme_menu.addAction(action)
            self._theme_actions.append(action)

        screen_menu = view_menu.addMenu("Placer sur l'écran")
        for index, screen in enumerate(QGuiApplication.screens()):
            action = QAction(f"Écran {index + 1} — {screen.name()}", self)
            action.triggered.connect(lambda _checked=False, i=index: self.move_to_screen(i))
            screen_menu.addAction(action)

        help_menu = menu.addMenu("Aide")
        help_menu.addAction(self.action_help)

        toolbar = self.addToolBar("Principale")
        toolbar.setMovable(False)
        toolbar.setIconSize(QSize(18, 18))
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.toolbar = toolbar
        toolbar.addAction(self.action_photo)
        toolbar.addAction(self.action_video)
        self._mark_recording_button()
        toolbar.addAction(self.action_thermal_photo)
        toolbar.addSeparator()
        toolbar.addAction(self.action_annotate)
        toolbar.addAction(self.action_gallery)
        toolbar.addSeparator()
        toolbar.addAction(self.action_calibrate)
        toolbar.addAction(self.action_diagnostic)
        toolbar.addSeparator()
        toolbar.addAction(self.action_fullscreen)
        toolbar.addAction(self.action_settings)

        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(8)

        self.device_bar = self._build_device_bar()
        root.addWidget(self.device_bar)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(6)

        # --- microscope
        micro_card = QFrame()
        micro_card.setObjectName("card")
        micro_layout = QVBoxLayout(micro_card)
        micro_layout.setContentsMargins(8, 8, 8, 8)
        micro_layout.setSpacing(6)
        micro_header = QHBoxLayout()
        micro_header.addWidget(title_label("Microscope"))
        self.micro_info = hint_label("Hors ligne")
        self.micro_info.setWordWrap(False)
        micro_header.addWidget(self.micro_info)
        micro_header.addStretch(1)
        self.zoom_hint = hint_label("molette : zoom · glisser : déplacer")
        micro_header.addWidget(self.zoom_hint)
        micro_layout.addLayout(micro_header)

        self.micro_view = ImageView("Branchez le microscope puis sélectionnez-le ci-dessus")
        self.micro_view.setToolTip("Molette : zoom · glisser : déplacer · double-clic : ajuster")
        self.micro_view.set_colorbar(None, None, "ironbow")
        micro_header.addWidget(self._zoom_bar(self.micro_view))
        micro_layout.addWidget(self.micro_view, 1)
        splitter.addWidget(micro_card)

        # --- thermique
        self.thermal_card = self._build_thermal_panel()
        splitter.addWidget(self.thermal_card)
        splitter.setSizes([1000, 420])
        self.splitter = splitter
        root.addWidget(splitter, 1)

        self.setCentralWidget(central)
        self.thermal_card.setVisible(self.action_thermal_panel.isChecked())

    def _mark_recording_button(self) -> None:
        widget = self.toolbar.widgetForAction(self.action_video)
        if widget is not None:
            widget.setObjectName("recButton")

    def _build_device_bar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("card")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(8)

        layout.addWidget(QLabel("Microscope"))
        self.micro_combo = QComboBox()
        self.micro_combo.setMinimumWidth(260)
        self.micro_combo.currentIndexChanged.connect(self._on_micro_selected)
        layout.addWidget(self.micro_combo)

        self.res_combo = QComboBox()
        self.res_combo.addItems([name for name, _w, _h in RESOLUTIONS])
        layout.addWidget(self.res_combo)

        self.driver_button = QPushButton("Réglages pilote")
        self.driver_button.setObjectName("ghost")
        self.driver_button.clicked.connect(self.open_driver_settings)
        layout.addWidget(self.driver_button)

        layout.addWidget(vertical_separator())

        layout.addWidget(QLabel("Thermique"))
        self.thermal_combo = QComboBox()
        self.thermal_combo.setMinimumWidth(240)
        self.thermal_combo.currentIndexChanged.connect(self._on_thermal_selected)
        layout.addWidget(self.thermal_combo)

        self.thermal_calibrate_button = QPushButton("Calibrer")
        self.thermal_calibrate_button.setObjectName("ghost")
        self.thermal_calibrate_button.clicked.connect(self.open_calibration)
        layout.addWidget(self.thermal_calibrate_button)

        self.thermal_state = hint_label("")
        layout.addWidget(self.thermal_state)
        layout.addStretch(1)

        self.refresh_button = QPushButton("Rafraîchir les caméras")
        self.refresh_button.clicked.connect(self.refresh_devices)
        layout.addWidget(self.refresh_button)
        return bar

    def _zoom_bar(self, view) -> QWidget:
        """Petits boutons de zoom (−, facteur, +) pour une vue."""
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        minus = QPushButton("−")
        minus.setObjectName("ghost")
        minus.setFixedWidth(26)
        minus.setToolTip("Zoom arrière (molette vers le bas)")
        minus.clicked.connect(view.zoom_out)
        label = QPushButton("100 %")
        label.setObjectName("ghost")
        label.setToolTip("Clic : ajuster l'image au cadre")
        label.clicked.connect(view.reset_view)
        plus = QPushButton("+")
        plus.setObjectName("ghost")
        plus.setFixedWidth(26)
        plus.setToolTip("Zoom avant (molette vers le haut)")
        plus.clicked.connect(view.zoom_in)
        for widget in (minus, label, plus):
            widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            row.addWidget(widget)

        def refresh(factor: float) -> None:
            label.setText("100 %" if factor <= 1.01 else f"×{factor:.1f}")

        view.zoomChanged.connect(refresh)
        return box

    def _build_thermal_panel(self) -> QWidget:
        card = QFrame()
        card.setObjectName("card")
        card.setMinimumWidth(420)
        outer = QVBoxLayout(card)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Le panneau est défilable : si la fenêtre est courte, le contenu garde
        # sa taille et une barre apparaît, au lieu que Qt tasse les widgets les
        # uns sur les autres.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().setAutoFillBackground(False)
        holder = QWidget()
        holder.setAutoFillBackground(False)
        layout = QVBoxLayout(holder)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        header = QHBoxLayout()
        header.addWidget(title_label("Caméra thermique"))
        header.addStretch(1)
        self.thermal_badge = hint_label("hors ligne")
        header.addWidget(self.thermal_badge)
        layout.addLayout(header)

        self.thermal_view = ImageView("Sélectionnez la caméra thermique")
        self.thermal_view.set_crosshair(True)
        self.thermal_view.set_aspect_lock(4.0 / 3.0)
        self.thermal_view.hovered.connect(self._on_thermal_hover)
        self.thermal_view.clicked.connect(self._on_thermal_click)
        self.thermal_view.setToolTip("Molette : zoom · glisser : déplacer · double-clic : ajuster")
        header.addWidget(self._zoom_bar(self.thermal_view))
        # L'image prend la place restante : c'est elle qu'on vient regarder.
        layout.addWidget(self.thermal_view, 1)

        # mesures
        measure_card = QFrame()
        measure_card.setObjectName("card")
        grid = QGridLayout(measure_card)
        grid.setContentsMargins(8, 6, 8, 6)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(2)

        self._value_labels: dict[str, QLabel] = {}
        cells = [
            ("curseur", "Curseur"),
            ("centre", "Centre"),
            ("min", "Minimum"),
            ("max", "Maximum"),
            ("moyenne", "Zone (9×9)"),
        ]
        # Deux couples (libellé / valeur) par ligne : le tableau tient sur trois
        # lignes au lieu de cinq et laisse la place à l'image.
        for position, (key, label) in enumerate(cells):
            row, column = divmod(position, 2)
            caption = hint_label(label)
            value = QLabel("—")
            value.setObjectName("valueBig" if key == "curseur" else "value")
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(caption, row, column * 2)
            grid.addWidget(value, row, column * 2 + 1)
            self._value_labels[key] = value
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        layout.addWidget(measure_card)

        # réglages d'affichage
        controls = QHBoxLayout()
        controls.setSpacing(6)
        self.palette_box = QComboBox()
        self.palette_box.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.palette_box.setMinimumWidth(110)
        for code in PALETTES:
            self.palette_box.addItem(PALETTE_LABELS.get(code, code), code)
        position = self.palette_box.findData(str(self.settings["thermal_palette"]))
        self.palette_box.setCurrentIndex(max(0, position))
        self.palette_box.currentIndexChanged.connect(self._on_palette_changed)
        controls.addWidget(QLabel("Palette"))
        controls.addWidget(self.palette_box, 1)
        controls.addWidget(QLabel("Cadre"))
        self.stack_box = QComboBox()
        self.stack_box.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.stack_box.setMinimumWidth(110)
        self.stack_box.setToolTip(
            "Flux empilé (160x240) : « auto » garde la moitié qui ressemble à une "
            "image, « haut » / « bas » forcent la moitié, « entier » montre tout."
        )
        for code, label in (
            ("auto", "Auto"),
            ("haut", "Moitié haute"),
            ("bas", "Moitié basse"),
            ("entier", "Entier"),
        ):
            self.stack_box.addItem(label, code)
        position = self.stack_box.findData(str(self.settings["thermal_stack"]))
        self.stack_box.setCurrentIndex(max(0, position))
        self.stack_box.currentIndexChanged.connect(self._on_stack_changed)
        controls.addWidget(self.stack_box, 1)
        layout.addLayout(controls)

        adjust = QHBoxLayout()
        adjust.setSpacing(6)
        adjust.addWidget(QLabel("Rotation"))
        self.rotation_box = QComboBox()
        self.rotation_box.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.rotation_box.setMinimumWidth(80)
        self.rotation_box.setToolTip("Faire pivoter l'image thermique")
        for degrees in (0, 90, 180, 270):
            self.rotation_box.addItem(f"{degrees}°", degrees)
        position = self.rotation_box.findData(int(self.settings["thermal_rotation"]))
        self.rotation_box.setCurrentIndex(max(0, position))
        self.rotation_box.currentIndexChanged.connect(self._on_rotation_changed)
        adjust.addWidget(self.rotation_box, 1)
        self.enhance_box = QCheckBox("Contraste")
        self.enhance_box.setToolTip(
            "Renforce le contraste local (CLAHE) : utile quand la dynamique du "
            "flux est écrasée par le pilote."
        )
        self.enhance_box.setChecked(bool(self.settings["thermal_enhance"]))
        self.enhance_box.toggled.connect(self._on_enhance_changed)
        adjust.addWidget(self.enhance_box, 1)
        layout.addLayout(adjust)

        range_row = QHBoxLayout()
        range_row.setSpacing(6)
        self.auto_range_box = QCheckBox("Échelle auto")
        self.auto_range_box.setToolTip(
            "Coché : l'échelle suit les valeurs de l'image. Décoché : les bornes "
            "saisies ci-dessous sont utilisées."
        )
        self.auto_range_box.setChecked(bool(self.settings["thermal_auto_range"]))
        self.auto_range_box.toggled.connect(self._on_range_changed)
        range_row.addWidget(self.auto_range_box)
        self.vmin_spin = QDoubleSpinBox()
        self.vmin_spin.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.vmin_spin.setMinimumWidth(96)
        self.vmin_spin.setRange(-40, 1000)
        self.vmin_spin.setDecimals(1)
        self.vmin_spin.setValue(float(self.settings["thermal_min"]))
        self.vmin_spin.setSuffix(" °C")
        self.vmax_spin = QDoubleSpinBox()
        self.vmax_spin.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.vmax_spin.setMinimumWidth(96)
        self.vmax_spin.setRange(-40, 1500)
        self.vmax_spin.setDecimals(1)
        self.vmax_spin.setValue(float(self.settings["thermal_max"]))
        self.vmax_spin.setSuffix(" °C")
        self.vmin_spin.valueChanged.connect(self._on_range_changed)
        self.vmax_spin.valueChanged.connect(self._on_range_changed)
        range_row.addWidget(self.vmin_spin, 1)
        range_row.addWidget(QLabel("→"))
        range_row.addWidget(self.vmax_spin, 1)
        layout.addLayout(range_row)
        self._update_range_enabled()

        points_header = QHBoxLayout()
        points_header.setSpacing(6)
        points_header.addWidget(title_label("Points de mesure"))
        points_header.addStretch(1)
        clear_points = QPushButton("Effacer")
        clear_points.setToolTip("Effacer tous les points de mesure")
        clear_points.setObjectName("ghost")
        clear_points.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        clear_points.clicked.connect(self._clear_points)
        points_header.addWidget(clear_points)
        layout.addLayout(points_header)

        self.points_list = QListWidget()
        self.points_list.setMaximumHeight(110)
        self.points_list.setMinimumHeight(64)
        layout.addWidget(self.points_list)

        self.thermal_bottom = hint_label("Cliquez sur l'image pour poser un point de mesure.")
        self.thermal_bottom.setWordWrap(True)
        layout.addWidget(self.thermal_bottom)
        scroll.setWidget(holder)
        outer.addWidget(scroll)
        return card

    def _build_statusbar(self) -> None:
        bar = QStatusBar()
        self.setStatusBar(bar)
        self.rec_label = QLabel("")
        self.rec_label.setObjectName("rec")
        self.info_label = QLabel("Prêt")
        self.folder_label = QLabel("")
        self.folder_label.setToolTip("Dossier des captures")
        bar.addWidget(self.info_label, 1)
        bar.addPermanentWidget(self.rec_label)
        bar.addPermanentWidget(self.folder_label)
        self._update_folder_label()

    # ======================================================= périphériques
    def refresh_devices(self) -> None:
        if self.scan_worker is not None and self.scan_worker.isRunning():
            return
        self._disconnect_all()
        self.refresh_button.setEnabled(False)
        self.refresh_button.setText("Recherche…")
        self.micro_combo.clear()
        self.thermal_combo.clear()
        self.micro_combo.addItem("Recherche des caméras…", -1)
        self.scan_worker = ScanWorker(self)
        self.scan_worker.done.connect(self._on_scan_done)
        self.scan_worker.start()

    def _on_scan_done(self, cameras: list) -> None:
        self._cameras = cameras
        self.refresh_button.setEnabled(True)
        self.refresh_button.setText("Rafraîchir les caméras")
        self.micro_combo.blockSignals(True)
        self.thermal_combo.blockSignals(True)
        self.micro_combo.clear()
        self.thermal_combo.clear()
        self.micro_combo.addItem("— Aucune —", -1)
        self.thermal_combo.addItem("— Aucune —", -1)

        for camera in cameras:
            prefix = "caméra virtuelle · " if is_virtual_camera(camera.name) else ""
            label = f"{camera.index} · {prefix}{camera.name}"
            self.micro_combo.addItem(label, camera.index)
            self.thermal_combo.addItem(label, camera.index)

        if not cameras:
            self.micro_view.set_empty_text(
                "Aucune caméra détectée.\n\n"
                "Branchez le microscope USB,\n"
                "puis cliquez sur « Rafraîchir les caméras »."
            )
            self.micro_info.setText("Aucune caméra")
            self.info_label.setText("Aucune caméra détectée.")
            self.micro_combo.blockSignals(False)
            self.thermal_combo.blockSignals(False)
            return

        # On ne devine jamais : seuls les appareils déjà choisis une fois sont ouverts.
        # Ouvrir une caméra inconnue peut bloquer dans le pilote sans retour possible.
        saved_micro = int(self.settings["microscope_index"])
        saved_thermal = int(self.settings["thermal_index"])
        # Le microscope est ouvert en DirectShow : son nom y désigne un
        # périphérique stable, même si l'ordre des index a changé.
        saved_micro_name = str(self.settings["microscope_name"] or "")
        known_micro = next(
            (c.index for c in cameras if saved_micro_name and c.name == saved_micro_name), -1
        )
        if known_micro < 0:
            known_micro = next((c.index for c in cameras if c.index == saved_micro), -1)
        known_thermal = next((c.index for c in cameras if c.index == saved_thermal), -1)

        self._select_combo_value(self.micro_combo, known_micro)
        self._select_combo_value(self.thermal_combo, known_thermal)
        self.micro_combo.blockSignals(False)
        self.thermal_combo.blockSignals(False)

        if known_micro >= 0:
            micro_to_connect = known_micro
        else:
            micro_to_connect = -1
            self.micro_info.setText("Choisissez votre caméra")
            self.micro_view.set_empty_text(
                "Sélectionnez votre microscope dans la liste « Microscope » ci-dessus.\n\n"
                "Le choix est mémorisé : les prochains démarrages seront automatiques."
            )

        # La thermique passe en premier : sur un PC où les deux caméras
        # partagent un contrôleur USB, ouvrir le microscope en 720p avant elle
        # peut lui prendre sa bande passante.
        if known_thermal >= 0 and known_thermal != known_micro:
            self._connect_thermal(known_thermal)
        elif known_thermal == known_micro and known_thermal >= 0:
            self.thermal_state.setText("périphérique déjà utilisé")

        if micro_to_connect >= 0:
            self._connect_microscope(int(micro_to_connect))

        names = ", ".join(camera.name for camera in cameras)
        self.info_label.setText(f"{len(cameras)} caméra(s) : {names}")
    @staticmethod
    def _select_combo_value(combo: QComboBox, value: int) -> None:
        position = combo.findData(value)
        combo.setCurrentIndex(position if position >= 0 else 0)

    def _device_name(self, index: int) -> str:
        for camera in self._cameras:
            if camera.index == index:
                return camera.name
        return f"Caméra {index}"

    def _on_micro_selected(self, _position: int) -> None:
        index = self.micro_combo.currentData()
        if index is None:
            return
        if index < 0:
            self._stop_microscope()
            return
        self.settings["microscope_index"] = int(index)
        self.settings["microscope_name"] = self._device_name(int(index))
        self.settings.save()
        self._connect_microscope(int(index))

    def _on_thermal_selected(self, _position: int) -> None:
        index = self.thermal_combo.currentData()
        if index is None:
            return
        if index < 0:
            self._stop_thermal()
            return
        self.settings["thermal_index"] = int(index)
        self.settings.save()
        self._connect_thermal(int(index))

    # --------------------------------------------------------- microscope
    def _connect_microscope(self, index: int) -> None:
        self._stop_microscope()
        label = self._device_name(index)
        name, width, height = RESOLUTIONS[self.res_combo.currentIndex()]
        if width == 0:
            width = int(self.settings["microscope_width"])
            height = int(self.settings["microscope_height"])

        worker = CameraWorker(index, width, height, self.settings["microscope_fps"], "DirectShow")
        worker.frame_ready.connect(self._on_micro_frame)
        worker.opened.connect(self._on_micro_opened)
        worker.failed.connect(self._on_micro_failed)
        worker.closed.connect(self._on_micro_closed)
        self.micro_worker = worker
        self.micro_info.setText(f"{label} — connexion…")
        self.micro_view.set_empty_text("Connexion à la caméra…")
        worker.start()
        self._micro_watchdog.start(12000)

    def _stop_microscope(self) -> None:
        if self.recorder is not None:
            self.stop_recording()
        worker = self.micro_worker
        self.micro_worker = None
        if worker is not None:
            worker.stop()
        self.micro_info.setText("Hors ligne")

    def _on_micro_opened(self, description: str) -> None:
        self._micro_watchdog.stop()
        self.micro_info.setText(description)
        self.info_label.setText(f"Microscope connecté · {description}")

    def _on_micro_failed(self, message: str) -> None:
        self._micro_watchdog.stop()
        self.micro_info.setText("Erreur")
        self.micro_view.set_empty_text(message)
        self.info_label.setText(message.splitlines()[0])

    def _on_micro_timeout(self) -> None:
        if self.micro_worker is None:
            return
        self.micro_info.setText("Pas de réponse")
        self.micro_view.set_empty_text(
            "La caméra ne répond pas.\n\n"
            "Elle est peut-être utilisée par une autre application,\n"
            "bloquée par les paramètres de confidentialité Windows,\n"
            "ou le câble USB est défectueux.\n\n"
            "Débranchez puis rebranchez, puis « Rafraîchir les caméras »."
        )
        self.info_label.setText(
            "Caméra muette : vérifiez qu'aucune autre application ne l'utilise, "
            "puis rafraîchissez la détection."
        )

    # ------------------------------------------------- rapport automatique
    def _save_thermal_report(self, reason: str) -> None:
        """Écrit un rapport de ce que chaque caméra diffuse réellement.

        Enchaîné automatiquement quand la thermique ne répond pas : sans cela,
        il faut demander à l'utilisateur d'aller chercher le diagnostic au fin
        fond d'un menu, et la panne reste invisible.
        """
        if self._report_running or self._report_written:
            return
        indices = [camera.index for camera in self._cameras]
        if not indices:
            return
        # Le journal d'essais est relevé avant d'arrêter le worker, et le
        # périphérique est libéré pour que l'analyse puisse l'ouvrir.
        worker = self.thermal_worker
        self._report_notes = list(worker.notes) if worker is not None else []
        self._stop_thermal()
        self._report_running = True
        self._report_reason = reason
        report_worker = DiagnosticWorker(indices, DEFAULT_BACKEND, self)
        report_worker.finished_report.connect(self._on_thermal_report)
        self._report_worker = report_worker
        report_worker.start()

    def _on_thermal_report(self, results: dict) -> None:
        self._report_running = False
        self._report_written = True
        path = self._write_thermal_report(results)
        if path is None:
            return
        self.info_label.setText(f"Rapport écrit : {path.name}")
        self._show_report_message(path, path.parent)

    def _write_thermal_report(self, results: dict) -> Path | None:
        """Écrit le rapport sur disque et renvoie son chemin (None si échec)."""
        folder = self.settings.capture_dir / "_diagnostic"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            path = folder / f"thermique_{stamp}.txt"
            worker = self.thermal_worker
            header = [
                f"{APP_NAME} {APP_VERSION} — rapport automatique",
                f"Date : {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}",
                f"Motif : {getattr(self, '_report_reason', '')}",
                f"Caméras énumérées : "
                + ", ".join(f"{c.index}={c.name}" for c in self._cameras),
                f"Choix thermique : index {self.settings['thermal_index']}, "
                f"backend {self.settings['thermal_backend']}, "
                f"nom {self.settings['thermal_name'] or '(inconnu)'}",
                f"Choix microscope : index {self.settings['microscope_index']}, "
                f"nom {self.settings['microscope_name'] or '(inconnu)'}",
            ]
            notes = list(getattr(self, "_report_notes", []) or [])
            if not notes and worker is not None:
                notes = list(worker.notes)
            if notes:
                header.append("Essais de connexion :")
                header.extend(f"  - {note}" for note in notes)
            path.write_text(
                "\n".join(header) + "\n\n" + format_diagnostic(results) + "\n",
                encoding="utf-8",
            )
        except Exception:
            return None
        return path

    def _show_report_message(self, path: Path, folder: Path) -> None:
        if getattr(self, "_report_shown", False):
            return
        self._report_shown = True
        box = QMessageBox(self)
        box.setWindowTitle("Caméra thermique : rapport enregistré")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText("La caméra thermique ne répond pas.")
        box.setInformativeText(
            "Un rapport décrivant ce que chaque caméra diffuse réellement a été "
            f"enregistré :\n\n{path}\n\n"
            "Ouvrez le dossier et transmettez ce fichier : il contient de quoi "
            "corriger le décodage ou l'ouverture."
        )
        open_button = box.addButton("Ouvrir le dossier", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Fermer", QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        if box.clickedButton() is open_button:
            self._reveal_folder(folder)

    def _reveal_folder(self, folder: Path) -> None:
        try:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        except Exception:
            pass

    def _on_thermal_timeout(self) -> None:
        if self.thermal_worker is None:
            return
        self.thermal_state.setText("pas de réponse")
        self.thermal_view.set_empty_text(
            "La caméra thermique ne répond pas.\n\n"
            "L'application analyse les caméras et enregistre un rapport : "
            "c'est ce fichier qu'il faut transmettre.\n\n"
            "Vérifiez aussi le branchement (port USB direct de préférence) "
            "et fermez l'application qui l'utiliserait déjà."
        )
        self.info_label.setText("Caméra thermique muette : analyse en cours…")
        self._save_thermal_report("aucune image reçue (chien de garde)")

    def _on_micro_closed(self) -> None:
        if self.micro_worker is None:
            self.micro_view.clear()
            self.micro_view.set_empty_text("Caméra déconnectée")

    def _on_micro_frame(self, frame: np.ndarray) -> None:
        self.micro_view.set_image(frame)
        worker = self.micro_worker
        moment = datetime.now()
        if worker is not None:
            self.micro_view.set_overlay("haut-gauche", [self._device_name(worker.index)])
            self.micro_view.set_overlay(
                "haut-droite",
                [f"{frame.shape[1]}x{frame.shape[0]}", f"{worker.measured_fps:.0f} i/s"],
            )
        self.micro_view.set_overlay("bas-droite", [moment.strftime("%d/%m/%Y %H:%M:%S")])
        if self.recorder is not None and self.recorder.active:
            if not self.recorder.write(frame, moment) and self.recorder.error:
                message = self.recorder.error
                self.stop_recording()
                self._warn(message)

    # ----------------------------------------------------------- thermique
    def _thermal_candidates(self, selected: int, force: bool = False) -> list[tuple[int, str, bool]]:
        """Périphériques à essayer en plus de la caméra choisie.

        DirectShow et Media Foundation numérotent les caméras séparément : un
        index juste dans l'un peut désigner une autre caméra dans l'autre. On
        essaie donc aussi les autres périphériques, en n'acceptant qu'un flux
        qui transporte réellement une mesure.
        """
        if not force and not bool(self.settings["thermal_autodetect"]):
            return []
        microscope = int(self.settings["microscope_index"] if self.settings["microscope_index"] is not None else -1)
        candidates: list[tuple[int, str, bool]] = []
        for camera in list(self._cameras):
            if camera.index == selected and not force:
                continue
            if not force and camera.index != selected and camera.index == microscope:
                continue
            if is_virtual_camera(camera.name):
                continue
            for backend in ("Media Foundation", "DirectShow"):
                candidates.append((camera.index, backend, True))
        return candidates

    def find_thermal(self) -> None:
        """Cherche la thermique dans toutes les caméras brancées."""
        if not self._cameras:
            self.refresh_devices()
            self.info_label.setText("Recherche des caméras, puis à relancer si besoin.")
            return
        selected = int(self.thermal_combo.currentData() or -1)
        microscope = int(self.settings["microscope_index"] or -1)
        if microscope >= 0 and self.micro_worker is not None:
            # Le microscope est libéré le temps de la recherche : une caméra
            # déjà ouverte ne peut pas être interrogée sur l'autre backend.
            self._micro_to_restore = microscope
            self._stop_microscope()
        self.info_label.setText("Recherche de la caméra thermique…")
        self._thermal_search = True
        self._connect_thermal(selected, force=True)

    def _connect_thermal(self, index: int, force: bool = False) -> None:
        self._stop_thermal()
        if not force:
            self._thermal_search = False
        device_key = f"{self._device_name(index)}#{index}"
        saved = self.settings.thermal_profile(device_key)
        profile = ThermalProfile(
            a=float(saved.get("a") or 0.0),
            b=float(saved.get("b") or 0.0),
            calibrated=bool(saved.get("calibrated")),
            points=list(saved.get("points") or []),
        )
        options = ThermalSettings(
            index=index,
            width=0,
            height=0,
            backend=str(self.settings["thermal_backend"] or "Media Foundation"),
            encoding=str(self.settings["thermal_encoding"]),
            palette=str(self.settings["thermal_palette"]),
            vmin=float(self.settings["thermal_min"]),
            vmax=float(self.settings["thermal_max"]),
            auto_range=bool(self.settings["thermal_auto_range"]),
            emissivity=float(self.settings["thermal_emissivity"]),
            profile=profile,
            candidates=self._thermal_candidates(index, force=force),
            strict=force,
            stack=str(self.settings["thermal_stack"]),
            rotation=int(self.settings["thermal_rotation"] or 0),
            enhance=bool(self.settings["thermal_enhance"]),
        )
        worker = ThermalWorker(options, self)
        worker.frame_ready.connect(self._on_thermal_frame)
        worker.opened.connect(self._on_thermal_opened)
        worker.failed.connect(self._on_thermal_failed)
        worker.probing.connect(self._on_thermal_probing)
        self.thermal_worker = worker
        self.thermal_state.setText("connexion…")
        self.thermal_view.set_empty_text("Connexion à la caméra thermique…")
        worker.start()
        self._thermal_watchdog.start(25000)

    def _stop_thermal(self) -> None:
        worker = self.thermal_worker
        self.thermal_worker = None
        if worker is not None:
            worker.stop()
        self.thermal_state.setText("")
        self.thermal_badge.setText("hors ligne")
        self.last_thermal = None
        self._clear_measure_values()
        self._measure_points.clear()
        if hasattr(self, "points_list"):
            self.points_list.clear()

    def _on_thermal_probing(self, message: str) -> None:
        # Une recherche ouvre plusieurs caméras : le chien de garde est relancé
        # à chaque essai pour ne pas crier au silence pendant ce temps.
        self._thermal_watchdog.start(25000)
        self.thermal_state.setText("recherche…")
        self.info_label.setText(message)

    def _remember_thermal(self) -> None:
        """Retient la caméra et le backend qui ont réellement fonctionné."""
        worker = self.thermal_worker
        if worker is None:
            return
        index = int(worker.active_index)
        backend = str(worker.active_backend)
        if index < 0:
            return
        changed = int(self.settings["thermal_index"] if self.settings["thermal_index"] is not None else -1) != index
        self.settings["thermal_index"] = index
        self.settings["thermal_backend"] = backend
        if backend == "DirectShow":
            # Seul DirectShow sait associer un nom à un index.
            self.settings["thermal_name"] = self._device_name(index)
        self.settings.save()
        position = self.thermal_combo.findData(index)
        if position >= 0 and self.thermal_combo.currentIndex() != position:
            self.thermal_combo.blockSignals(True)
            self.thermal_combo.setCurrentIndex(position)
            self.thermal_combo.blockSignals(False)
        if changed or getattr(self, "_thermal_search", False):
            self.info_label.setText(
                f"Caméra thermique : {index} · {self._device_name(index)} ({backend})"
            )

    def _restore_microscope(self) -> None:
        index = int(self._micro_to_restore or -1)
        self._micro_to_restore = -1
        if index >= 0 and self.micro_worker is None:
            self._connect_microscope(index)

    def _on_thermal_opened(self, description: str) -> None:
        self._thermal_watchdog.stop()
        self._remember_thermal()
        self._thermal_search = False
        self._restore_microscope()
        worker = self.thermal_worker
        if worker is not None and not worker.thermal_ok:
            # La caméra répond, mais ne transporte pas de mesure (flux converti
            # par le pilote, ou simple image). On le dit, plutôt que d'afficher
            # des « niveaux » qui ressemblent à des températures.
            self.thermal_state.setText("flux non thermique")
            self.thermal_bottom.setText(
                "Cette caméra ne livre pas de mesure exploitable : le pilote "
                "convertit le flux. Essayez « Rechercher la caméra thermique » "
                "ou transmettez le rapport automatique."
            )
            self.info_label.setText("Flux non thermique : mesures indisponibles.")
        else:
            self.thermal_state.setText("en ligne")
        self.thermal_view.set_empty_text("Démarrage du capteur thermique (environ 3 secondes)…")
        self.thermal_badge.setText(description.split("(")[0].strip())

    def _on_thermal_failed(self, message: str) -> None:
        self._thermal_watchdog.stop()
        self._thermal_search = False
        self.thermal_state.setText("erreur")
        self.thermal_view.set_empty_text(
            "Caméra thermique injoignable.\n\n"
            "Menu « Caméra → Rechercher la caméra thermique » : l'application "
            "ouvre chaque caméra à tour de rôle et garde celle qui transmet "
            "vraiment des mesures."
        )
        self.info_label.setText(message.splitlines()[0])
        self._save_thermal_report(message.splitlines()[0])
        self._restore_microscope()

    def _on_thermal_frame(self, frame: ThermalFrame) -> None:
        self.last_thermal = frame
        self.thermal_view.set_image(frame.image)
        unit = frame.unit
        stats = frame.stats
        state = "mesures calibrées" if frame.calibrated else "mesures non calibrées"
        self.thermal_view.set_overlay("haut-gauche", [f"Thermique · {encoding_short(frame.encoding)}", state])
        self.thermal_view.set_aspect_lock(frame.image.shape[1] / max(1, frame.image.shape[0]))
        self.thermal_view.set_overlay("bas-gauche", [frame.moment.strftime("%d/%m/%Y %H:%M:%S")])
        self.thermal_view.set_colorbar(frame.vmin, frame.vmax, str(self.settings["thermal_palette"]), unit)

        self._value_labels["centre"].setText(self._fmt(stats["center"], unit))
        self._value_labels["min"].setText(self._fmt(stats["min"], unit))
        self._value_labels["max"].setText(self._fmt(stats["max"], unit))

        markers = []
        max_x, max_y = stats["max_pos"]
        min_x, min_y = stats["min_pos"]
        markers.append({"x": max_x, "y": max_y, "text": f"max {stats['max']:.1f}", "kind": "max", "style": "circle"})
        markers.append({"x": min_x, "y": min_y, "text": f"min {stats['min']:.1f}", "kind": "min", "style": "circle"})
        for px, py in self._measure_points:
            markers.append(
                {
                    "x": px,
                    "y": py,
                    "text": self._fmt(self._value_at(px, py), unit),
                    "kind": "point",
                    "style": "square",
                }
            )
        self.thermal_view.set_markers(markers)
        self._refresh_points_list()

        if not self.auto_range_box.isChecked():
            self.vmin_spin.blockSignals(True)
            self.vmax_spin.blockSignals(True)
            self.vmin_spin.setValue(frame.vmin)
            self.vmax_spin.setValue(frame.vmax)
            self.vmin_spin.blockSignals(False)
            self.vmax_spin.blockSignals(False)

        if stats.get("warming"):
            self.thermal_bottom.setText("Le capteur thermique démarre (obturateur interne)…")
        elif frame.unit != "°C":
            self.thermal_bottom.setText(
                "Pas d'échelle absolue dans ce flux : les valeurs sont des niveaux. "
                "Utilisez « Calibrer » pour obtenir des °C."
            )
        else:
            self.thermal_bottom.setText("Cliquez sur l'image pour poser un point de mesure.")

    @staticmethod
    def _fmt(value: float, unit: str) -> str:
        if unit == "°C":
            return f"{value:.1f} °C"
        return f"niv. {value:.0f}"

    def _value_at(self, x: int, y: int) -> float:
        frame = self.last_thermal
        if frame is None or frame.values is None or frame.values.size == 0:
            return 0.0
        height, width = frame.values.shape[:2]
        x = min(max(0, int(x)), width - 1)
        y = min(max(0, int(y)), height - 1)
        return float(frame.values[y, x])

    def _level_at(self, x: int, y: int) -> float:
        frame = self.last_thermal
        if frame is None or frame.levels is None or frame.levels.size == 0:
            return float("nan")
        height, width = frame.levels.shape[:2]
        x = min(max(0, int(x)), width - 1)
        y = min(max(0, int(y)), height - 1)
        return float(frame.levels[y, x])

    def _on_thermal_hover(self, position: QPointF, inside: bool) -> None:
        frame = self.last_thermal
        if frame is None or not inside:
            self._value_labels["curseur"].setText("—")
            self._value_labels["moyenne"].setText("—")
            return
        x, y = int(position.x()), int(position.y())
        self._value_labels["curseur"].setText(self._fmt(self._value_at(x, y), frame.unit))
        if frame.values is not None:
            self._value_labels["moyenne"].setText(self._fmt(box_mean(frame.values, x, y, 4), frame.unit))

    def _on_thermal_click(self, position: QPointF) -> None:
        frame = self.last_thermal
        if frame is None:
            return
        x, y = int(position.x()), int(position.y())
        if self.calibration_dialog is not None:
            level = self._level_at(x, y)
            if np.isfinite(level):
                self.calibration_dialog.add_point_from_level(level)
            return
        self._measure_points.append((x, y))
        if len(self._measure_points) > 6:
            self._measure_points.pop(0)
        self._refresh_points_list()

    def _clear_points(self) -> None:
        self._measure_points.clear()
        self.points_list.clear()

    def _refresh_points_list(self) -> None:
        frame = self.last_thermal
        unit = frame.unit if frame is not None else "°C"
        while self.points_list.count() > len(self._measure_points):
            self.points_list.takeItem(self.points_list.count() - 1)
        for index, (x, y) in enumerate(self._measure_points):
            text = f"P{index + 1}   {self._fmt(self._value_at(x, y), unit)}   ·   ({x}, {y})"
            entry = self.points_list.item(index)
            if entry is None:
                self.points_list.addItem(text)
            else:
                entry.setText(text)

    def _clear_measure_values(self) -> None:
        for label in self._value_labels.values():
            label.setText("—")

    def _on_rotation_changed(self, _position: int) -> None:
        degrees = int(self.rotation_box.currentData() or 0)
        self.settings["thermal_rotation"] = degrees
        self.settings.save()
        # La rotation change la géométrie : les points posés ne veulent plus
        # rien dire, on les efface.
        self._measure_points.clear()
        if hasattr(self, "points_list"):
            self.points_list.clear()
        worker = self.thermal_worker
        if worker is not None:
            worker.update_display(rotation=degrees)

    def _on_enhance_changed(self, checked: bool) -> None:
        self.settings["thermal_enhance"] = bool(checked)
        self.settings.save()
        worker = self.thermal_worker
        if worker is not None:
            worker.update_display(enhance=bool(checked))

    def _on_stack_changed(self, _position: int) -> None:
        code = str(self.stack_box.currentData() or "auto")
        self.settings["thermal_stack"] = code
        self.settings.save()
        worker = self.thermal_worker
        if worker is not None:
            worker.update_display(stack=code)

    def _on_palette_changed(self, _index: int) -> None:
        palette = self.palette_box.currentData() or "ironbow"
        if str(self.settings["thermal_palette"]) == palette:
            return
        self.settings["thermal_palette"] = palette
        self.settings.save()
        if self.thermal_worker is not None:
            self.thermal_worker.update_display(palette=palette)

    def _on_range_changed(self, *_args) -> None:
        auto = self.auto_range_box.isChecked()
        self._update_range_enabled()
        self.settings.update(
            thermal_auto_range=auto,
            thermal_min=self.vmin_spin.value(),
            thermal_max=self.vmax_spin.value(),
        )
        self.settings.save()
        if self.thermal_worker is not None:
            self.thermal_worker.update_display(
                auto_range=auto,
                vmin=self.vmin_spin.value(),
                vmax=self.vmax_spin.value(),
                palette=self.palette_box.currentData() or "ironbow",
            )

    def _update_range_enabled(self) -> None:
        auto = self.auto_range_box.isChecked()
        self.vmin_spin.setEnabled(not auto)
        self.vmax_spin.setEnabled(not auto)

    def _on_encoding_changed(self, code: str) -> None:
        self.settings["thermal_encoding"] = code
        self.settings.save()
        if self.thermal_worker is not None:
            self.thermal_worker.update_encoding(code)

    # ============================================================ captures
    def take_photo(self) -> None:
        worker = self.micro_worker
        if worker is None:
            self._warn("Aucun microscope connecté.")
            return
        frame, moment = worker.latest()
        if frame is None:
            self._warn("Aucune image disponible pour le moment.")
            return
        meta = {
            "device": self._device_name(worker.index),
            "resolution": f"{frame.shape[1]}x{frame.shape[0]}",
            "fps": round(worker.measured_fps, 1),
            "source": "microscope",
        }
        item = self.store.save_photo(
            frame,
            meta=meta,
            moment=moment,
            burn_stamp=bool(self.settings["burn_timestamp_photo"]),
            stamp_position=str(self.settings["stamp_position"]),
            quality=int(self.settings["photo_quality"]),
            extension=".png" if self.settings["photo_format"] == "png" else ".jpg",
            prefix="micro",
            extra_lines=[self._device_name(worker.index)],
        )
        if item is None:
            self._warn("L'enregistrement de la photo a échoué.")
            return
        self.last_photo = item
        self.info_label.setText(f"Photo enregistrée : {item.path.name}")
        self._flash_status()

    def take_thermal_photo(self) -> None:
        frame = self.last_thermal
        if frame is None:
            self._warn("Aucune image thermique. Connectez la caméra thermique.")
            return
        image = frame.image
        if image.shape[1] < 320:
            factor = max(2, int(np.ceil(320 / image.shape[1])))
            image = cv2.resize(
                frame.image, None, fx=factor, fy=factor, interpolation=cv2.INTER_LINEAR
            )
        stats = dict(frame.stats)
        stats["calibrated"] = frame.calibrated
        stats["unit"] = frame.unit
        meta = {
            "device": self._device_name(self.thermal_combo.currentData() or -1),
            "resolution": f"{frame.image.shape[1]}x{frame.image.shape[0]}",
            "encoding": frame.encoding,
            "palette": str(self.settings["thermal_palette"]),
            "echelle": [round(frame.vmin, 2), round(frame.vmax, 2)],
            "emissivite": float(self.settings["thermal_emissivity"]),
            "mesures": stats,
            "source": "thermique",
        }
        item = self.store.save_thermal(
            image,
            frame.values,
            stats=stats,
            meta=meta,
            moment=frame.moment,
            burn_stamp=bool(self.settings["burn_timestamp_photo"]),
            stamp_position=str(self.settings["stamp_position"]),
        )
        if item is None:
            self._warn("L'enregistrement de la photo thermique a échoué.")
            return
        self.info_label.setText(f"Capture thermique enregistrée : {item.path.name}")
        self._flash_status()

    def toggle_recording(self) -> None:
        if self.recorder is None:
            self.start_recording()
        else:
            self.stop_recording()

    def start_recording(self) -> None:
        worker = self.micro_worker
        if worker is None:
            self._warn("Aucun microscope connecté.")
            self.action_video.setChecked(False)
            return
        fps = worker.measured_fps or float(self.settings["video_fps"])
        fps = max(5.0, min(60.0, round(fps)))
        path = self.store.video_path(datetime.now(), ".mp4", "video")
        self.recorder = VideoRecorder(
            path,
            fps=fps,
            burn_stamp=bool(self.settings["burn_timestamp_video"]),
            stamp_position=str(self.settings["stamp_position"]),
            extra_lines=[self._device_name(worker.index)],
        )
        self._recording_started = datetime.now()
        self.action_video.setChecked(True)
        self.action_video.setText("Arrêter")
        self._rec_timer.start()
        self.info_label.setText(f"Enregistrement : {path.name}")

    def stop_recording(self) -> None:
        recorder = self.recorder
        self.recorder = None
        self._rec_timer.stop()
        self.rec_label.setText("")
        self.action_video.setChecked(False)
        self.action_video.setText("Vidéo")
        if recorder is None:
            return
        info = recorder.close()
        self.store.write_sidecar(
            recorder.path,
            {
                "kind": "video",
                "device": self._device_name(self.micro_worker.index) if self.micro_worker else "",
                "resolution": info.get("size", ""),
                "fps": info.get("fps"),
                "duree": info.get("duration"),
                "created": info.get("started"),
                "comment": "",
            },
        )
        if info.get("error"):
            self._warn(info["error"])
        self.info_label.setText(
            f"Vidéo enregistrée : {recorder.path.name} ({info['duration']:.1f} s)"
        )

    def _update_recording_label(self) -> None:
        if self._recording_started is None:
            self.rec_label.setText("")
            return
        elapsed = (datetime.now() - self._recording_started).total_seconds()
        self.rec_label.setText(f"● REC  {int(elapsed // 60):02d}:{int(elapsed % 60):02d}")

    def annotate_last(self) -> None:
        item = self.last_photo
        if item is None or not item.path.exists():
            items = [entry for entry in self.store.list_items(30) if entry.kind in ("photo", "thermique")]
            if not items:
                self._warn("Aucune photo à annoter pour l'instant.")
                return
            item = items[0]
        self.open_annotator(item)

    def open_annotator(self, item: MediaItem) -> None:
        try:
            dialog = AnnotatorDialog(item, self.store, self)
        except RuntimeError as exc:
            self._warn(str(exc))
            return
        if dialog.exec() and dialog.saved_item is not None:
            self.last_photo = dialog.saved_item
            self.info_label.setText(f"Annotations enregistrées : {dialog.saved_item.path.name}")
            if self._gallery is not None:
                self._gallery.reload()

    def open_gallery(self) -> None:
        if self._gallery is None:
            self._gallery = GalleryDialog(self.store, self)
            self._gallery.annotate_requested.connect(self._annotate_from_gallery)
        self._gallery.reload()
        self._gallery.show()
        self._gallery.raise_()
        self._gallery.activateWindow()

    def _annotate_from_gallery(self, item: MediaItem) -> None:
        self.open_annotator(item)

    # ============================================================== outils
    def open_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec():
            self.store = CaptureStore(self.settings.capture_dir)
            if self._gallery is not None:
                self._gallery.close()
                self._gallery = None
            self._update_folder_label()
            self.palette_box.blockSignals(True)
            position = self.palette_box.findData(str(self.settings["thermal_palette"]))
            self.palette_box.setCurrentIndex(max(0, position))
            self.palette_box.blockSignals(False)
            self.auto_range_box.blockSignals(True)
            self.auto_range_box.setChecked(bool(self.settings["thermal_auto_range"]))
            self.auto_range_box.blockSignals(False)
            self.vmin_spin.blockSignals(True)
            self.vmin_spin.setValue(float(self.settings["thermal_min"]))
            self.vmin_spin.blockSignals(False)
            self.vmax_spin.blockSignals(True)
            self.vmax_spin.setValue(float(self.settings["thermal_max"]))
            self.vmax_spin.blockSignals(False)
            self._update_range_enabled()
            if self.thermal_worker is not None:
                self.thermal_worker.update_encoding(str(self.settings["thermal_encoding"]))
                self.thermal_worker.update_display(
                    palette=str(self.settings["thermal_palette"]),
                    auto_range=bool(self.settings["thermal_auto_range"]),
                    vmin=float(self.settings["thermal_min"]),
                    vmax=float(self.settings["thermal_max"]),
                    emissivity=float(self.settings["thermal_emissivity"]),
                )
            if self.micro_worker is not None:
                self._connect_microscope(self.micro_worker.index)

    def open_driver_settings(self) -> None:
        if self.micro_worker is None:
            self._warn("Aucune caméra microscope connectée.")
            return
        self.micro_worker.open_settings_page()
        self.info_label.setText("Fenêtre de réglages du pilote demandée…")

    def open_calibration(self) -> None:
        index = self.thermal_combo.currentData()
        if index is None or index < 0:
            self._warn("Sélectionnez d'abord la caméra thermique.")
            return
        key = f"{self._device_name(index)}#{index}"
        dialog = CalibrationDialog(self.settings, key, self._device_name(index), self)
        dialog.finished.connect(lambda _result: self._on_calibration_closed(dialog))
        self.calibration_dialog = dialog
        dialog.show()
        dialog.raise_()
        self.info_label.setText("Mode calibration : cliquez sur l'image thermique.")

    def _on_calibration_closed(self, dialog: CalibrationDialog) -> None:
        if dialog.profile is not None and dialog.result() == CalibrationDialog.DialogCode.Accepted:
            if self.thermal_worker is not None:
                self.thermal_worker.update_profile(dialog.profile)
            self.info_label.setText(
                f"Calibration appliquée : T = {dialog.profile.a:.4f} × niveau {dialog.profile.b:+.2f}"
            )
        if self.calibration_dialog is dialog:
            self.calibration_dialog = None

    def open_diagnostic(self) -> None:
        index = self.thermal_combo.currentData() or -1
        # l'analyse ouvre le périphérique : il faut d'abord le libérer
        if self.thermal_worker is not None:
            self._stop_thermal()
            self.thermal_view.set_empty_text("Caméra libérée pour le diagnostic…")
        ThermalDiagnosticDialog(self, default_index=int(index)).exec()
        if index >= 0:
            self._connect_thermal(int(index))

    def open_capture_folder(self) -> None:
        self._reveal_folder(self.store.root)

    def _update_folder_label(self) -> None:
        self.folder_label.setText(f"📁 {self.store.root}")

    def _flash_status(self) -> None:
        self.statusBar().setStyleSheet(f"QStatusBar {{ background-color: {colors().flash}; }}")
        QTimer.singleShot(500, lambda: self.statusBar().setStyleSheet(""))

    def _warn(self, message: str) -> None:
        self.info_label.setText(message.splitlines()[0])
        QMessageBox.warning(self, APP_NAME, message)

    # ============================================================== affichage
    def toggle_fullscreen(self, checked: bool | None = None) -> None:
        if checked is None:
            checked = not self.isFullScreen()
        self._fullscreen = bool(checked)
        self.action_fullscreen.setChecked(self._fullscreen)
        if self._fullscreen:
            self.menuBar().hide()
            self.toolbar.hide()
            self.device_bar.hide()
            self.statusBar().hide()
            self.showFullScreen()
        else:
            self.showNormal()
            self.menuBar().show()
            self.toolbar.show()
            self.device_bar.show()
            self.statusBar().show()

    def move_to_screen(self, index: int) -> None:
        screens = QGuiApplication.screens()
        if 0 <= index < len(screens):
            geometry = screens[index].availableGeometry()
            self.setGeometry(geometry)
            if self.isFullScreen():
                self.showFullScreen()
            self.info_label.setText(f"Fenêtre déplacée sur l'écran {index + 1}")

    def change_theme(self, key: str) -> None:
        theme = switch_theme(QApplication.instance(), key)
        self.settings["theme"] = theme.key
        self.settings.save()
        for action in getattr(self, "_theme_actions", []):
            action.setChecked(action.data() == theme.key)
        self.micro_view.update()
        self.thermal_view.update()
        if self._gallery is not None:
            self._gallery.reload()
        self.info_label.setText(f"Thème {theme.label.lower()} appliqué.")

    def _toggle_thermal_panel(self, checked: bool) -> None:
        self.thermal_card.setVisible(checked)
        self.settings["show_thermal_panel"] = bool(checked)
        self.settings.save()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self.isFullScreen():
            self.toggle_fullscreen(False)
            return
        super().keyPressEvent(event)

    # ================================================================ fermeture
    def closeEvent(self, event) -> None:  # noqa: N802
        if self.recorder is not None:
            self.stop_recording()
        if self._gallery is not None:
            self._gallery.close()
        self._disconnect_all()
        self.settings.save()
        super().closeEvent(event)

    def _disconnect_all(self) -> None:
        self._stop_microscope()
        self._stop_thermal()

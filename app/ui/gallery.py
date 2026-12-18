"""Galerie des captures : vignettes, métadonnées et commentaires."""

from __future__ import annotations

from pathlib import Path

import cv2
from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.library import CaptureStore, MediaItem
from ..core.imageio import imread
from .image_view import numpy_to_qimage
from .theme import hint_label, separator, title_label

FILTERS = {
    "Tout": None,
    "Photos": {"photo"},
    "Thermiques": {"thermique"},
    "Vidéos": {"video"},
}


def thumbnail(path: Path, width: int = 320) -> QPixmap | None:
    suffix = path.suffix.lower()
    if suffix in {".mp4", ".avi", ".mkv", ".mov"}:
        return None
    image = imread(path, cv2.IMREAD_REDUCED_COLOR_4)
    if image is None:
        image = imread(path, cv2.IMREAD_COLOR)
    if image is None:
        return None
    height, w = image.shape[:2]
    if w > width:
        ratio = width / w
        image = cv2.resize(image, (width, max(1, int(height * ratio))), interpolation=cv2.INTER_AREA)
    qimage = numpy_to_qimage(image)
    return QPixmap.fromImage(qimage) if qimage is not None else None


class GalleryDialog(QDialog):
    """Parcourir, commenter, annoter et ouvrir les captures."""

    annotate_requested = Signal(object)   # MediaItem
    items_changed = Signal()

    def __init__(self, store: CaptureStore, parent=None):
        super().__init__(parent)
        self.store = store
        self._items: list[MediaItem] = []
        self._current: MediaItem | None = None

        self.setWindowTitle("Galerie des captures")
        self.resize(1180, 740)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.addWidget(title_label("Captures"))
        self.count_label = hint_label("")
        header.addWidget(self.count_label)
        header.addStretch(1)
        self.filter_box = QComboBox()
        self.filter_box.addItems(list(FILTERS.keys()))
        self.filter_box.currentTextChanged.connect(lambda _t: self.reload())
        header.addWidget(QLabel("Afficher :"))
        header.addWidget(self.filter_box)
        refresh = QPushButton("Rafraîchir")
        refresh.clicked.connect(self.reload)
        header.addWidget(refresh)
        layout.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(12)

        self.list_widget = QListWidget()
        self.list_widget.setViewMode(QListWidget.ViewMode.IconMode)
        self.list_widget.setIconSize(QSize(168, 126))
        self.list_widget.setGridSize(QSize(188, 168))
        self.list_widget.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list_widget.setSpacing(6)
        self.list_widget.setMovement(QListWidget.Movement.Static)
        self.list_widget.currentItemChanged.connect(self._on_selection)
        self.list_widget.itemDoubleClicked.connect(lambda _item: self._annotate())
        body.addWidget(self.list_widget, 1)

        side = QWidget()
        side.setFixedWidth(330)
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.setSpacing(8)

        self.preview = QLabel("Sélectionnez une capture")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumHeight(220)
        self.preview.setObjectName("preview")
        self.preview.setWordWrap(True)
        side_layout.addWidget(self.preview)

        self.meta_label = hint_label("")
        self.meta_label.setWordWrap(True)
        side_layout.addWidget(self.meta_label)

        side_layout.addWidget(separator())
        side_layout.addWidget(title_label("Commentaire"))
        self.comment_edit = QPlainTextEdit()
        self.comment_edit.setPlaceholderText("Ajouter une observation à cette capture…")
        self.comment_edit.setMinimumHeight(110)
        side_layout.addWidget(self.comment_edit)

        save_comment = QPushButton("Enregistrer le commentaire")
        save_comment.setObjectName("primary")
        save_comment.clicked.connect(self._save_comment)
        side_layout.addWidget(save_comment)

        buttons_row = QHBoxLayout()
        annotate_button = QPushButton("Annoter")
        annotate_button.clicked.connect(self._annotate)
        open_button = QPushButton("Ouvrir")
        open_button.clicked.connect(self._open_external)
        buttons_row.addWidget(annotate_button)
        buttons_row.addWidget(open_button)
        side_layout.addLayout(buttons_row)

        folder_button = QPushButton("Afficher dans l'explorateur")
        folder_button.clicked.connect(self._open_folder)
        side_layout.addWidget(folder_button)

        delete_button = QPushButton("Supprimer")
        delete_button.setObjectName("danger")
        delete_button.clicked.connect(self._delete)
        side_layout.addWidget(delete_button)
        side_layout.addStretch(1)

        close_button = QPushButton("Fermer")
        close_button.clicked.connect(self.accept)
        side_layout.addWidget(close_button)

        body.addWidget(side)
        layout.addLayout(body, 1)

        self.reload()

    # ------------------------------------------------------------- contenu
    def reload(self) -> None:
        allowed = FILTERS.get(self.filter_box.currentText())
        self.list_widget.clear()
        self._items = [item for item in self.store.list_items() if allowed is None or item.kind in allowed]
        self.count_label.setText(f"{len(self._items)} fichier(s) dans {self.store.root}")
        for item in self._items:
            widget_item = QListWidgetItem()
            pixmap = thumbnail(item.path)
            if pixmap is not None:
                widget_item.setIcon(QIcon(pixmap))
            else:
                widget_item.setText(f"▶\n{item.path.stem}")
            widget_item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            widget_item.setToolTip(f"{item.kind_label} — {item.created_text}\n{item.path.name}")
            widget_item.setData(Qt.ItemDataRole.UserRole, str(item.path))
            self.list_widget.addItem(widget_item)
        if self._items:
            self.list_widget.setCurrentRow(0)
        else:
            self._current = None
            self.preview.setText("Aucune capture pour ce filtre")
            self.meta_label.setText("")
            self.comment_edit.clear()

    def _on_selection(self, current: QListWidgetItem | None, _previous=None) -> None:
        if current is None:
            return
        path = Path(current.data(Qt.ItemDataRole.UserRole))
        self._current = next((item for item in self._items if item.path == path), None)
        if self._current is None:
            return
        item = self._current
        pixmap = thumbnail(item.path, 300)
        if pixmap is not None:
            self.preview.setPixmap(pixmap)
        else:
            self.preview.setText(f"🎬\n{item.path.name}")
        self.comment_edit.setPlainText(item.comment)

        details = [
            f"<b>{item.kind_label}</b> — {item.created_text}",
            f"Fichier : {item.path.name}",
        ]
        meta = item.meta or {}
        if meta.get("device"):
            details.append(f"Appareil : {meta['device']}")
        if meta.get("resolution"):
            details.append(f"Résolution : {meta['resolution']}")
        mesures = meta.get("mesures") or {}
        if mesures:
            unit = mesures.get("unit", "°C")
            details.append(
                f"Min {mesures.get('min', 0):.1f} {unit} · Max {mesures.get('max', 0):.1f} {unit}"
                f" · Centre {mesures.get('center', 0):.1f} {unit}"
            )
            if mesures.get("calibrated") is False:
                details.append("<i>Mesures non calibrées</i>")
        if meta.get("annotee"):
            details.append("<i>Version annotée</i>")
        self.meta_label.setText("<br>".join(details))

    # ------------------------------------------------------------- actions
    def _save_comment(self) -> None:
        if self._current is None:
            return
        text = self.comment_edit.toPlainText().strip()
        self.store.set_comment(self._current.path, text)
        self._current.meta = self.store.read_meta(self._current.path)
        self.items_changed.emit()

    def _annotate(self) -> None:
        if self._current is None:
            return
        if self._current.kind == "video":
            QMessageBox.information(self, "Vidéo", "Seules les images peuvent être annotées.")
            return
        self.annotate_requested.emit(self._current)

    def _open_external(self) -> None:
        if self._current is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._current.path)))

    def _open_folder(self) -> None:
        folder = self._current.path.parent if self._current else self.store.root
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _delete(self) -> None:
        if self._current is None:
            return
        answer = QMessageBox.question(
            self,
            "Supprimer",
            f"Supprimer définitivement {self._current.path.name} ?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.store.delete(self._current.path)
        self.items_changed.emit()
        self.reload()

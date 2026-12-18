"""Éditeur d'annotations : dessins libres et commentaires sur une photo."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.library import CaptureStore, MediaItem
from ..core.imageio import imread, imwrite
from ..core.overlay import stamp_text
from .image_view import numpy_to_qimage
from .theme import colors, hint_label, separator, title_label

COLORS = ["#ff3b30", "#ffcc00", "#34c759", "#0a84ff", "#ffffff", "#111111"]
TOOLS = [
    ("pen", "Crayon"),
    ("line", "Ligne"),
    ("arrow", "Flèche"),
    ("rect", "Rectangle"),
    ("ellipse", "Ellipse"),
    ("text", "Texte"),
]
WIDTHS = {"Fin": 2, "Moyen": 4, "Épais": 7, "Très épais": 11}


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))


def hex_to_bgr(value: str) -> tuple[int, int, int]:
    red, green, blue = hex_to_rgb(value)
    return (blue, green, red)


def render_shapes(image: np.ndarray, shapes: list[dict]) -> np.ndarray:
    """Dessine les annotations sur l'image pleine résolution."""
    out = image.copy()
    height, width = out.shape[:2]
    ref = max(width, height)
    for shape in shapes:
        points = [(int(round(x)), int(round(y))) for x, y in shape.get("points", [])]
        if not points and shape["type"] != "text":
            continue
        color = hex_to_bgr(shape.get("color", "#ff3b30"))
        thickness = max(1, int(round(shape.get("width", 2) * ref / 900.0)))
        kind = shape["type"]
        if kind == "pen":
            if len(points) > 1:
                cv2.polylines(out, [np.array(points, np.int32)], False, color, thickness, cv2.LINE_AA)
            elif points:
                cv2.circle(out, points[0], max(2, thickness // 2), color, -1, cv2.LINE_AA)
        elif kind == "line" and len(points) >= 2:
            cv2.line(out, points[0], points[-1], color, thickness, cv2.LINE_AA)
        elif kind == "arrow" and len(points) >= 2:
            cv2.arrowedLine(out, points[0], points[-1], color, thickness, cv2.LINE_AA, tipLength=0.22)
        elif kind == "rect" and len(points) >= 2:
            cv2.rectangle(out, points[0], points[-1], color, thickness, cv2.LINE_AA)
        elif kind == "ellipse" and len(points) >= 2:
            center = ((points[0][0] + points[-1][0]) // 2, (points[0][1] + points[-1][1]) // 2)
            axes = (abs(points[-1][0] - points[0][0]) // 2, abs(points[-1][1] - points[0][1]) // 2)
            if axes[0] > 0 and axes[1] > 0:
                cv2.ellipse(out, center, axes, 0, 0, 360, color, thickness, cv2.LINE_AA)
        elif kind == "text":
            text = shape.get("text") or ""
            if not text:
                continue
            scale = max(0.55, ref / 900.0) * (0.9 + shape.get("width", 2) * 0.12)
            font_thickness = max(1, int(round(scale * 2)))
            (tw, th), baseline = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, font_thickness)
            x, y = points[0] if points else (10, th + 10)
            pad = max(4, int(round(scale * 8)))
            cv2.rectangle(out, (x - pad, y - th - pad), (x + tw + pad, y + baseline + pad), (12, 12, 14), -1)
            cv2.putText(out, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, color, font_thickness, cv2.LINE_AA)
    return out


class AnnotationCanvas(QWidget):
    """Zone de dessin : image + annotations, coordonnées image."""

    text_requested = Signal(QPointF)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(520, 380)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._image: QImage | None = None
        self._size = (1, 1)
        self.shapes: list[dict] = []
        self.tool = "pen"
        self.color = COLORS[0]
        self.width_value = 4
        self._draft: dict | None = None

    def set_frame(self, frame: np.ndarray) -> None:
        self._image = numpy_to_qimage(frame)
        if self._image is not None:
            self._size = (self._image.width(), self._image.height())
        self.update()

    # ------------------------------------------------------------ géométrie
    def image_rect(self) -> QRectF:
        if self._image is None:
            return QRectF(0, 0, 1, 1)
        available_w = max(1, self.width() - 16)
        available_h = max(1, self.height() - 16)
        scale = min(available_w / self._image.width(), available_h / self._image.height())
        width = self._image.width() * scale
        height = self._image.height() * scale
        return QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height)

    def to_image(self, position: QPointF) -> QPointF:
        rect = self.image_rect()
        return QPointF(
            (position.x() - rect.x()) / max(1e-6, rect.width()) * self._size[0],
            (position.y() - rect.y()) / max(1e-6, rect.height()) * self._size[1],
        )

    def to_widget(self, x: float, y: float) -> QPointF:
        rect = self.image_rect()
        return QPointF(
            rect.x() + x / self._size[0] * rect.width(),
            rect.y() + y / self._size[1] * rect.height(),
        )

    # -------------------------------------------------------------- dessin
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        theme = colors()
        painter.fillRect(self.rect(), QColor(theme.canvas))
        if self._image is None:
            painter.setPen(QColor(theme.placeholder))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Aucune image")
            return
        rect = self.image_rect()
        painter.drawImage(rect, self._image)
        painter.setPen(QPen(QColor(theme.canvas_border), 1))
        painter.drawRect(rect)
        for shape in self.shapes + ([self._draft] if self._draft else []):
            self._draw_shape(painter, shape)

    def _draw_shape(self, painter: QPainter, shape: dict) -> None:
        points = [self.to_widget(x, y) for x, y in shape.get("points", [])]
        if not points:
            return
        rect = self.image_rect()
        scale = rect.width() / max(1, self._size[0])
        pen = QPen(QColor(shape.get("color", COLORS[0])), max(1.0, shape.get("width", 2) * scale))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        kind = shape["type"]
        if kind == "pen":
            if len(points) > 1:
                painter.drawPolyline(QPolygonF(points))
            else:
                painter.drawPoint(points[0])
        elif kind == "line":
            if len(points) >= 2:
                painter.drawLine(points[0], points[-1])
        elif kind == "arrow":
            if len(points) >= 2:
                start, end = points[0], points[-1]
                painter.drawLine(start, end)
                import math

                angle = math.atan2(end.y() - start.y(), end.x() - start.x())
                size = max(8.0, 10.0 + shape.get("width", 2) * 2)
                for delta in (2.6, -2.6):
                    painter.drawLine(
                        end,
                        QPointF(end.x() + size * math.cos(angle + delta), end.y() + size * math.sin(angle + delta)),
                    )
        elif kind == "rect":
            if len(points) >= 2:
                painter.drawRect(QRectF(points[0], points[-1]).normalized())
        elif kind == "ellipse":
            if len(points) >= 2:
                painter.drawEllipse(QRectF(points[0], points[-1]).normalized())
        elif kind == "text":
            text = shape.get("text") or ""
            if text:
                font = painter.font()
                font.setPointSizeF(max(9.0, 14 * shape.get("width", 4) / 4.0))
                font.setBold(True)
                painter.setFont(font)
                painter.drawText(points[0], text)

    # -------------------------------------------------------------- souris
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self._image is None or event.button() != Qt.MouseButton.LeftButton:
            return
        position = self.to_image(event.position())
        if self.tool == "text":
            self.text_requested.emit(position)
            return
        self._draft = {
            "type": self.tool,
            "points": [(position.x(), position.y())],
            "color": self.color,
            "width": self.width_value,
        }
        self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._draft is None:
            return
        position = self.to_image(event.position())
        if self.tool == "pen":
            self._draft["points"].append((position.x(), position.y()))
        else:
            if len(self._draft["points"]) == 1:
                self._draft["points"].append((position.x(), position.y()))
            else:
                self._draft["points"][-1] = (position.x(), position.y())
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._draft is None:
            return
        if len(self._draft["points"]) >= 2 or self._draft["type"] == "pen":
            self.shapes.append(self._draft)
        self._draft = None
        self.update()

    # ------------------------------------------------------------- outils
    def add_text(self, position: QPointF, text: str) -> None:
        self.shapes.append(
            {"type": "text", "points": [(position.x(), position.y())], "color": self.color, "width": self.width_value, "text": text}
        )
        self.update()

    def undo(self) -> None:
        if self.shapes:
            self.shapes.pop()
            self.update()

    def clear_shapes(self) -> None:
        self.shapes.clear()
        self.update()


class AnnotatorDialog(QDialog):
    """Fenêtre d'annotation d'une photo existante."""

    def __init__(self, item: MediaItem, store: CaptureStore, parent=None):
        super().__init__(parent)
        self.item = item
        self.store = store
        self.saved_item: MediaItem | None = None

        frame = imread(item.path, cv2.IMREAD_COLOR)
        if frame is None:
            raise RuntimeError(f"Image illisible : {item.path.name}")
        self._frame = frame
        self._saved = False

        self.setWindowTitle(f"Annoter — {item.path.name}")
        self.resize(1180, 760)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)

        self.canvas = AnnotationCanvas()
        self.canvas.set_frame(frame)
        self.canvas.text_requested.connect(self._ask_text)
        layout.addWidget(self.canvas, 1)

        side = QWidget()
        side.setFixedWidth(280)
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.setSpacing(10)

        side_layout.addWidget(title_label("Annotations"))

        grid = QGridLayout()
        grid.setSpacing(6)
        self._tool_group = QButtonGroup(self)
        self._tool_group.setExclusive(True)
        for index, (code, label) in enumerate(TOOLS):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setProperty("tool", code)
            if code == "pen":
                button.setChecked(True)
            button.clicked.connect(lambda _checked, c=code: self._set_tool(c))
            self._tool_group.addButton(button)
            grid.addWidget(button, index // 2, index % 2)
        side_layout.addLayout(grid)

        color_row = QHBoxLayout()
        color_row.setSpacing(6)
        self._color_widgets: list[QPushButton] = []
        for color in COLORS:
            button = QPushButton()
            button.setFixedSize(30, 26)
            button.setProperty("baseColor", color)
            button.setStyleSheet(
                f"background-color: {color}; border: 2px solid {'#8fa6c2' if color == COLORS[0] else '#2a3442'}; border-radius: 6px;"
            )
            button.clicked.connect(lambda _checked=False, c=color: self._set_color(c))
            color_row.addWidget(button)
            self._color_widgets.append(button)
        color_row.addStretch(1)
        side_layout.addWidget(hint_label("Couleur"))
        side_layout.addLayout(color_row)

        self._width_box = QComboBox()
        self._width_box.addItems(list(WIDTHS.keys()))
        self._width_box.setCurrentText("Moyen")
        self._width_box.currentTextChanged.connect(lambda name: setattr(self.canvas, "width_value", WIDTHS.get(name, 4)))
        side_layout.addWidget(hint_label("Épaisseur du trait"))
        side_layout.addWidget(self._width_box)

        row = QHBoxLayout()
        undo_button = QPushButton("Annuler")
        undo_button.clicked.connect(self.canvas.undo)
        clear_button = QPushButton("Tout effacer")
        clear_button.clicked.connect(self.canvas.clear_shapes)
        row.addWidget(undo_button)
        row.addWidget(clear_button)
        side_layout.addLayout(row)

        side_layout.addWidget(separator())
        side_layout.addWidget(title_label("Commentaire"))
        self.comment_edit = QPlainTextEdit()
        self.comment_edit.setPlaceholderText(
            "Observation, grossissement, échantillon, hypothèse, référence de lame…"
        )
        self.comment_edit.setPlainText(item.comment)
        side_layout.addWidget(self.comment_edit, 1)

        self._meta_hint = hint_label("")
        side_layout.addWidget(self._meta_hint)
        side_layout.addWidget(separator())

        save_button = QPushButton("Enregistrer")
        save_button.setObjectName("primary")
        save_button.setToolTip("Crée une copie annotée à côté de l'original (Ctrl+S)")
        save_button.clicked.connect(self.save)
        save_as_button = QPushButton("Enregistrer sous…")
        save_as_button.clicked.connect(self.save_as)
        close_button = QPushButton("Fermer")
        close_button.clicked.connect(self.reject)
        side_layout.addWidget(save_button)
        side_layout.addWidget(save_as_button)
        side_layout.addWidget(close_button)

        layout.addWidget(side)
        self._refresh_hint()
        self.comment_edit.textChanged.connect(self._refresh_hint)

    # ------------------------------------------------------------- outils
    def _set_tool(self, code: str) -> None:
        self.canvas.tool = code

    def _set_color(self, color: str) -> None:
        self.canvas.color = color
        for widget in self._color_widgets:
            base = widget.property("baseColor") or color
            border = "#8fa6c2" if base == color else "#2a3442"
            widget.setStyleSheet(
                f"background-color: {base}; border: 2px solid {border}; border-radius: 6px;"
            )

    def _ask_text(self, position: QPointF) -> None:
        from PySide6.QtWidgets import QInputDialog

        text, ok = QInputDialog.getText(self, "Ajouter un texte", "Texte à afficher :")
        if ok and text.strip():
            self.canvas.add_text(position, text.strip())

    def _refresh_hint(self) -> None:
        count = len(self.canvas.shapes)
        parts = [f"{count} annotation(s)" if count else "Aucun dessin"]
        if self.canvas.shapes:
            parts.append("l'original n'est pas modifié")
        self._meta_hint.setText(" · ".join(parts))

    # ------------------------------------------------------------ sortie
    def save(self, target: Path | None = None) -> None:
        image = render_shapes(self._frame, self.canvas.shapes)
        comment = self.comment_edit.toPlainText().strip()

        if target is None:
            if not self.canvas.shapes:
                self.store.set_comment(self.item.path, comment)
                QMessageBox.information(
                    self,
                    "Commentaire enregistré",
                    f"Le commentaire a été attaché à :\n{self.item.path.name}\n\n"
                    "Aucun dessin n'a été ajouté, l'image reste inchangée.",
                )
                self._saved = True
                return
            self.saved_item = self.store.save_annotation(image, self.item.path, comment, self.canvas.shapes)
        else:
            if not imwrite(target, image, [int(cv2.IMWRITE_JPEG_QUALITY), 95]):
                QMessageBox.warning(self, "Échec", "Impossible d'écrire le fichier.")
                return
            meta = self.store.read_meta(self.item.path)
            meta.update(
                {
                    "comment": comment,
                    "annotations": self.canvas.shapes,
                    "annotee": True,
                    "created": datetime.now().isoformat(timespec="seconds"),
                }
            )
            self.store.write_sidecar(target, meta)
            self.saved_item = MediaItem(path=target, kind="photo", created=datetime.now(), meta=meta)

        if self.saved_item is None:
            QMessageBox.warning(self, "Échec", "L'enregistrement de l'image annotée a échoué.")
            return
        self._saved = True
        self.accept()

    def save_as(self) -> None:
        suggested = self.item.path.with_name(f"{self.item.path.stem}_annote.jpg")
        target, _ = QFileDialog.getSaveFileName(self, "Enregistrer l'image annotée", str(suggested), "Images (*.jpg *.png)")
        if target:
            path = Path(target)
            if path.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
                path = path.with_suffix(".jpg")
            self.save(path)

    def reject(self) -> None:
        if not self._saved and self.canvas.shapes:
            answer = QMessageBox.question(
                self,
                "Annotations non enregistrées",
                "Fermer sans enregistrer les annotations ?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        super().reject()

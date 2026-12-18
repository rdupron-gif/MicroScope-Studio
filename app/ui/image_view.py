"""Vue d'image : affichage letterbox, zoom, panoramique, surimpressions."""

from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..core.thermal import palette_lut
from .theme import colors

MARGIN = 10


def numpy_to_qimage(frame: np.ndarray) -> QImage | None:
    """Convertit une trame OpenCV (BGR ou gris) en QImage indépendante."""
    if frame is None or frame.size == 0:
        return None
    array = np.ascontiguousarray(frame)
    height, width = array.shape[:2]
    if array.dtype != np.uint8:
        array = np.clip(array, 0, 255).astype(np.uint8)
    if array.ndim == 2:
        image = QImage(array.data, width, height, array.strides[0], QImage.Format.Format_Grayscale8)
    elif array.shape[2] == 3:
        image = QImage(array.data, width, height, array.strides[0], QImage.Format.Format_BGR888)
    elif array.shape[2] == 4:
        image = QImage(array.data, width, height, array.strides[0], QImage.Format.Format_BGRA8888)
    else:
        return None
    return image.copy()


class ImageView(QWidget):
    """Affiche une image en conservant ses proportions, avec zoom au besoin."""

    hovered = Signal(QPointF, bool)   # position en coordonnées image, dans l'image ?
    clicked = Signal(QPointF)
    zoomChanged = Signal(float)       # facteur de zoom (1.0 = ajusté au cadre)

    def __init__(self, empty_text: str = "Aucun signal vidéo", parent=None):
        super().__init__(parent)
        # Minimum modeste : une taille plancher trop grande (360x260) empêche
        # les panneaux étroits de se mettre en page, et Qt finit par poser les
        # widgets les uns sur les autres.
        self.setMinimumSize(240, 150)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

        self._pixmap: QPixmap | None = None
        self._image_size = QSize(1, 1)
        self._empty_text = empty_text
        self._zoom = 1.0
        self._pan = QPointF(0.0, 0.0)
        self._drag_origin: QPointF | None = None
        self._drag_pan = QPointF(0.0, 0.0)
        self._overlays: dict[str, list[str]] = {}
        self._markers: list[dict] = []
        self._hover: QPointF | None = None
        self._show_crosshair = False
        self._colorbar: tuple[float, float, str, str] | None = None
        self._aspect: float | None = None
        policy = self.sizePolicy()
        policy.setHeightForWidth(False)
        policy.setVerticalPolicy(QSizePolicy.Policy.Expanding)
        policy.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
        self.setSizePolicy(policy)

    # ------------------------------------------------------------- contenu
    def set_image(self, frame: np.ndarray | None) -> None:
        image = numpy_to_qimage(frame) if frame is not None else None
        if image is None:
            self._pixmap = None
        else:
            self._image_size = image.size()
            self._pixmap = QPixmap.fromImage(image)
        self.update()

    def clear(self) -> None:
        self._pixmap = None
        self._markers.clear()
        self._overlays.clear()
        self.update()

    def set_empty_text(self, text: str) -> None:
        self._empty_text = text
        self.update()

    def has_image(self) -> bool:
        return self._pixmap is not None

    @property
    def image_size(self) -> QSize:
        return self._image_size

    # ------------------------------------------------------- surimpressions
    def set_overlay(self, corner: str, lines: list[str]) -> None:
        if lines:
            self._overlays[corner] = list(lines)
        else:
            self._overlays.pop(corner, None)
        self.update()

    def set_markers(self, markers: list[dict]) -> None:
        """markers : {x, y, text, color, style} en coordonnées image."""
        self._markers = markers
        self.update()

    def set_crosshair(self, enabled: bool) -> None:
        self._show_crosshair = enabled
        self.update()

    def set_aspect_lock(self, ratio: float | None) -> None:
        """Mémorise le rapport largeur/hauteur de l'image affichée.

        L'image est déjà ajustée à son cadre par ``image_rect()``, qui conserve
        le rapport : il ne faut **pas** passer par ``heightForWidth``, sinon une
        image en portrait (160x240) réclame une hauteur supérieure à la place
        disponible et la mise en page se retrouve avec des widgets qui se
        chevauchent (le tableau des mesures par-dessus l'image).
        """
        if ratio is not None and ratio <= 0:
            ratio = None
        if ratio == self._aspect:
            return
        self._aspect = ratio
        self.update()

    def set_colorbar(self, vmin: float | None, vmax: float | None, palette: str, unit: str = "°C") -> None:
        self._colorbar = None if vmin is None or vmax is None else (float(vmin), float(vmax), palette, unit)
        self.update()

    def reset_view(self) -> None:
        self._zoom = 1.0
        self._pan = QPointF(0.0, 0.0)
        self.zoomChanged.emit(self._zoom)
        self.update()

    # --------------------------------------------------------------- zoom
    def zoom(self) -> float:
        return self._zoom

    def set_zoom(self, value: float) -> None:
        self._zoom = float(min(12.0, max(1.0, value)))
        if self._zoom <= 1.01:
            self.reset_view()
            return
        self.zoomChanged.emit(self._zoom)
        self.update()

    def zoom_in(self) -> None:
        self.set_zoom(self._zoom * 1.25)

    def zoom_out(self) -> None:
        self.set_zoom(self._zoom / 1.25)

    # --------------------------------------------------------- géométrie
    def image_rect(self) -> QRectF:
        width = max(1, self.width())
        height = max(1, self.height())
        iw = max(1, self._image_size.width())
        ih = max(1, self._image_size.height())
        scale = min(width / iw, height / ih) * self._zoom
        w = iw * scale
        h = ih * scale
        x = (width - w) / 2.0 + self._pan.x()
        y = (height - h) / 2.0 + self._pan.y()
        return QRectF(x, y, w, h)

    def widget_to_image(self, position: QPointF) -> QPointF | None:
        if self._pixmap is None:
            return None
        rect = self.image_rect()
        if not rect.contains(position) or rect.width() <= 0 or rect.height() <= 0:
            return None
        ix = (position.x() - rect.x()) / rect.width() * self._image_size.width()
        iy = (position.y() - rect.y()) / rect.height() * self._image_size.height()
        return QPointF(ix, iy)

    def image_to_widget(self, x: float, y: float) -> QPointF:
        rect = self.image_rect()
        return QPointF(
            rect.x() + (x + 0.5) / max(1, self._image_size.width()) * rect.width(),
            rect.y() + (y + 0.5) / max(1, self._image_size.height()) * rect.height(),
        )

    # ------------------------------------------------------------- peinture
    def paintEvent(self, event) -> None:  # noqa: N802 (API Qt)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        # Une image agrandie (thermique 160x120) reste nette en plus proche
        # voisin ; une image réduite (microscope 1280x720) profite du lissage.
        scale = 1.0
        if self._pixmap is not None and self._image_size.width() > 0:
            rect = self.image_rect()
            scale = rect.width() / max(1, self._image_size.width())
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, scale < 1.0)
        theme = colors()
        painter.fillRect(self.rect(), QColor(theme.canvas))

        if self._pixmap is None:
            painter.setPen(QColor(theme.placeholder))
            painter.setFont(QFont("Segoe UI", 12))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._empty_text)
            return

        rect = self.image_rect()
        painter.drawPixmap(rect, self._pixmap, QRectF(self._pixmap.rect()))
        painter.setPen(QPen(QColor(theme.canvas_border), 1))
        painter.drawRect(rect)

        self._draw_markers(painter)
        if self._show_crosshair and self._hover is not None:
            self._draw_crosshair(painter)
        self._draw_overlays(painter)
        if self._colorbar is not None:
            self._draw_colorbar(painter)
        painter.end()

    def _draw_markers(self, painter: QPainter) -> None:
        theme = colors()
        if not self._markers:
            return
        font = QFont("Segoe UI", 8)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        for marker in self._markers:
            kind = marker.get("kind")
            if kind and hasattr(theme, f"marker_{kind}"):
                color = QColor(getattr(theme, f"marker_{kind}"))
            else:
                color = QColor(marker.get("color", theme.marker_point))
            point = self.image_to_widget(marker.get("x", 0), marker.get("y", 0))
            style = marker.get("style", "circle")
            painter.setPen(QPen(color, 1.6))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if style == "circle":
                painter.drawEllipse(point, 7.0, 7.0)
                painter.drawLine(QPointF(point.x() - 12, point.y()), QPointF(point.x() - 8, point.y()))
                painter.drawLine(QPointF(point.x() + 8, point.y()), QPointF(point.x() + 12, point.y()))
                painter.drawLine(QPointF(point.x(), point.y() - 12), QPointF(point.x(), point.y() - 8))
                painter.drawLine(QPointF(point.x(), point.y() + 8), QPointF(point.x(), point.y() + 12))
            elif style == "square":
                painter.drawRect(QRectF(point.x() - 6, point.y() - 6, 12, 12))

            text = marker.get("text")
            if text:
                tw = metrics.horizontalAdvance(text)
                th = metrics.height()
                box = QRectF(point.x() + 12, point.y() - th - 4, tw + 12, th + 6)
                if box.right() > self.width() - 4:
                    box.moveLeft(point.x() - tw - 24)
                if box.top() < 4:
                    box.moveTop(4)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(*theme.overlay_bg))
                painter.drawRoundedRect(box, 4, 4)
                painter.setPen(color)
                painter.drawText(box.adjusted(6, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)

    def _draw_crosshair(self, painter: QPainter) -> None:
        theme = colors()
        position = self._hover
        if position is None:
            return
        painter.save()
        pen = QPen(QColor(theme.crosshair), 1, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawLine(QPointF(position.x(), 0), QPointF(position.x(), self.height()))
        painter.drawLine(QPointF(0, position.y()), QPointF(self.width(), position.y()))
        painter.setPen(QPen(QColor(theme.crosshair), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(position, 5.0, 5.0)
        painter.restore()

    def _draw_overlays(self, painter: QPainter) -> None:
        theme = colors()
        if not self._overlays:
            return
        font = QFont("Segoe UI", 9)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        for corner, lines in self._overlays.items():
            if not lines:
                continue
            text_width = max(metrics.horizontalAdvance(line) for line in lines)
            box_w = text_width + 18
            box_h = metrics.height() * len(lines) + 10
            left = corner.endswith("gauche")
            top = corner.startswith("haut")
            x = MARGIN if left else self.width() - box_w - MARGIN
            y = MARGIN if top else self.height() - box_h - MARGIN
            box = QRectF(x, y, box_w, box_h)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(*theme.overlay_bg))
            painter.drawRoundedRect(box, 6, 6)
            for index, line in enumerate(lines):
                painter.setPen(QColor(theme.accent) if index == 0 else QColor(theme.overlay_text))
                rect = QRectF(box.x() + 9, box.y() + 5 + index * metrics.height(), text_width + 4, metrics.height())
                painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, line)

    def _draw_colorbar(self, painter: QPainter) -> None:
        theme = colors()
        vmin, vmax, palette, unit = self._colorbar  # type: ignore[misc]
        area = self.image_rect()
        top = max(area.top() + 34.0, MARGIN + 34.0)
        bottom = min(area.bottom() - 12.0, self.height() - MARGIN - 12.0)
        height = max(48.0, bottom - top)
        bar = QRectF(min(self.width() - MARGIN - 24, area.right() - 24), top, 12, height)
        lut = palette_lut(palette)
        steps = 96
        for index in range(steps):
            ratio = 1.0 - index / (steps - 1)
            color = lut[min(255, int(ratio * 255))]
            painter.fillRect(
                QRectF(bar.x(), bar.y() + index * bar.height() / steps, bar.width(), bar.height() / steps + 1),
                QColor(int(color[2]), int(color[1]), int(color[0])),
            )
        # drawRect remplit avec la brosse courante : sans cela la barre serait
        # recouverte par la teinte translucide des surimpressions.
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(theme.colorbar_border), 1))
        painter.drawRect(bar)
        painter.setFont(QFont("Segoe UI", 8))
        painter.setPen(QColor(theme.colorbar_text))
        painter.drawText(
            QRectF(bar.x() - 62, bar.y() - 2, 58, 14),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"{vmax:.1f} {unit}",
        )
        painter.drawText(
            QRectF(bar.x() - 62, bar.bottom() - 12, 58, 14),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"{vmin:.1f} {unit}",
        )

    # -------------------------------------------------------------- souris
    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        position = event.position()
        if self._drag_origin is not None:
            delta = position - self._drag_origin
            self._pan = self._drag_pan + delta
            self.update()
        self._hover = position
        image_position = self.widget_to_image(position)
        self.hovered.emit(image_position if image_position is not None else QPointF(0, 0), image_position is not None)
        if self._show_crosshair:
            self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            if self._zoom > 1.01:
                self._drag_origin = event.position()
                self._drag_pan = QPointF(self._pan)
            image_position = self.widget_to_image(event.position())
            if image_position is not None:
                self.clicked.emit(image_position)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_origin = None

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = None
        self.hovered.emit(QPointF(0, 0), False)
        self.update()

    def wheelEvent(self, event) -> None:  # noqa: N802
        if self._pixmap is None:
            return
        delta = event.angleDelta().y() / 120.0
        if delta == 0:
            return
        cursor = event.position()
        before = self.widget_to_image(cursor)
        self._zoom = float(min(12.0, max(1.0, self._zoom * math.pow(1.25, delta))))
        if self._zoom <= 1.01:
            self.reset_view()
            return
        after = self.widget_to_image(cursor)
        if before is not None and after is not None:
            rect = self.image_rect()
            dx = (after.x() - before.x()) / max(1, self._image_size.width()) * rect.width()
            dy = (after.y() - before.y()) / max(1, self._image_size.height()) * rect.height()
            self._pan = QPointF(self._pan.x() + dx, self._pan.y() + dy)
        self.zoomChanged.emit(self._zoom)
        self.update()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self.reset_view()

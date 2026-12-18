"""Thèmes de l'application : palettes Qt, feuilles de style et couleurs des vues.

Trois sources de couleurs coexistent :
* la feuille de style (`.qss`) pour les widgets standards ;
* la QPalette Fusion, pour les éléments que Qt dessine lui-même ;
* ce module, pour les zones peintes à la main (image, surimpressions, curseur).
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QWidget


def resource_path(relative: str) -> Path:
    """Chemin d'une ressource, en développement comme dans l'exécutable.

    `relative` part de la racine du projet (ex. « app/ui/theme_clair.qss »).
    """
    base = getattr(sys, "_MEIPASS", None)
    if base:
        candidate = Path(base) / relative
        if candidate.exists():
            return candidate
    return Path(__file__).resolve().parent.parent.parent / relative


@dataclass(frozen=True)
class Theme:
    key: str
    label: str
    stylesheet: str
    canvas: str                     # fond de la zone image
    canvas_border: str
    placeholder: str                # texte « aucun signal »
    overlay_bg: tuple[int, int, int, int]
    overlay_text: str
    accent: str
    colorbar_border: str
    colorbar_text: str
    crosshair: str
    marker_max: str
    marker_min: str
    marker_point: str
    rec: str
    flash: str
    separator: str
    preview_bg: str
    window_bg: str
    text: str


SOMBRE = Theme(
    key="sombre",
    label="Sombre",
    stylesheet="app/ui/theme_sombre.qss",
    canvas="#07090c",
    canvas_border="#1e2733",
    placeholder="#3f4c5f",
    overlay_bg=(9, 12, 17, 185),
    overlay_text="#e4ebf4",
    accent="#5ac8ff",
    colorbar_border="#3d4a5c",
    colorbar_text="#dbe4ef",
    crosshair="#5ac8ff",
    marker_max="#ff5d5d",
    marker_min="#5ac8ff",
    marker_point="#ffd166",
    rec="#ff5d5d",
    flash="#173a1f",
    separator="#222b37",
    preview_bg="#0b0e13",
    window_bg="#0c0f14",
    text="#e7ecf3",
)

CLAIR = Theme(
    key="clair",
    label="Clair",
    stylesheet="app/ui/theme_clair.qss",
    canvas="#e8ecf2",
    canvas_border="#c2ccda",
    placeholder="#8a97a8",
    overlay_bg=(255, 255, 255, 220),
    overlay_text="#1c2632",
    accent="#0f66d0",
    colorbar_border="#7d8b9c",
    colorbar_text="#1c2632",
    crosshair="#0f66d0",
    marker_max="#c62828",
    marker_min="#0f66d0",
    marker_point="#a86400",
    rec="#c62828",
    flash="#d8f0dd",
    separator="#d6dee8",
    preview_bg="#f6f8fb",
    window_bg="#e9eef5",
    text="#1b2430",
)

THEMES: dict[str, Theme] = {theme.key: theme for theme in (SOMBRE, CLAIR)}
DEFAULT_THEME = SOMBRE.key

_active: Theme = SOMBRE


def colors() -> Theme:
    """Thème actif (utilisé par les widgets qui peignent à la main)."""
    return _active


def _palette(theme: Theme) -> QPalette:
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(theme.window_bg))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(theme.text))
    palette.setColor(QPalette.ColorRole.Base, QColor("#ffffff" if theme.key == "clair" else "#0e131a"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#f6f8fb" if theme.key == "clair" else "#161c25"))
    palette.setColor(QPalette.ColorRole.Text, QColor(theme.text))
    palette.setColor(QPalette.ColorRole.Button, QColor("#ffffff" if theme.key == "clair" else "#1b2230"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(theme.text))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#1f66e0" if theme.key == "clair" else "#2f6fed"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor("#ffffff" if theme.key == "clair" else "#1c2431"))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(theme.text))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(theme.placeholder))
    return palette


def apply_theme(app: QApplication, key: str) -> Theme:
    """Applique un thème à toute l'application (commutable à chaud)."""
    global _active
    theme = THEMES.get(key, SOMBRE)
    app.setStyle("Fusion")
    app.setPalette(_palette(theme))
    path = resource_path(theme.stylesheet)
    assets = str(resource_path("app/assets")).replace("\\", "/")
    try:
        style = path.read_text(encoding="utf-8").replace("__ASSETS__", assets)
    except OSError:
        style = ""
    app.setStyleSheet(style)
    _active = theme
    return theme


def load_theme(app: QApplication, key: str = DEFAULT_THEME) -> Theme:
    return apply_theme(app, key)


def app_font(size: int = 10, bold: bool = False) -> QFont:
    font = QFont("Segoe UI")
    font.setPointSize(size)
    font.setBold(bold)
    return font


def title_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("title")
    return label


def hint_label(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setObjectName("hint")
    label.setWordWrap(True)
    return label


def separator() -> QFrame:
    line = QFrame()
    line.setObjectName("separator")
    line.setFrameShape(QFrame.Shape.HLine)
    line.setFixedHeight(1)
    return line


def vertical_separator() -> QFrame:
    line = QFrame()
    line.setObjectName("vsep")
    line.setFixedWidth(1)
    return line


def card() -> QFrame:
    frame = QFrame()
    frame.setObjectName("card")
    return frame


def sized(widget: QWidget, width: int | None = None, height: int | None = None) -> QWidget:
    if width is not None:
        widget.setFixedWidth(width)
    if height is not None:
        widget.setFixedHeight(height)
    return widget

"""Rendu de l'interface dans un fichier PNG (vérification visuelle).

Lancement :  python tools/screenshot.py <dossier_sortie>

Les fenêtres sont rendues hors écran (WA_DontShowOnScreen) : rien ne s'affiche
à l'écran et aucune caméra n'est ouverte.
"""

from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core.library import CaptureStore  # noqa: E402
from app.core.settings import Settings  # noqa: E402
from app.core.thermal import (  # noqa: E402
    ThermalFrame,
    ThermalProfile,
    colorize,
    decode_temperature,
    frame_levels,
    matrix_stats,
)
from app.ui.annotator import AnnotatorDialog  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.theme import apply_theme, load_theme  # noqa: E402


def microscope_frame(width: int = 1280, height: int = 720) -> np.ndarray:
    """Image de synthèse évoquant une préparation microscopique."""
    frame = np.zeros((height, width, 3), np.uint8)
    gradient = np.tile(np.linspace(18, 42, width, dtype=np.float32), (height, 1))
    frame[:, :, 0] = np.clip(gradient, 0, 255)
    frame[:, :, 1] = np.clip(gradient * 1.15, 0, 255)
    frame[:, :, 2] = np.clip(gradient * 0.7, 0, 255)
    rng = np.random.default_rng(7)
    for _ in range(36):
        center = (int(rng.integers(40, width - 40)), int(rng.integers(40, height - 40)))
        axes = (int(rng.integers(24, 62)), int(rng.integers(18, 46)))
        angle = float(rng.integers(0, 180))
        color = (int(rng.integers(90, 190)), int(rng.integers(120, 210)), int(rng.integers(150, 240)))
        overlay = frame.copy()
        cv2.ellipse(overlay, center, axes, angle, 0, 360, color, -1, cv2.LINE_AA)
        cv2.ellipse(overlay, center, axes, angle, 0, 360, (30, 40, 60), 2, cv2.LINE_AA)
        frame = cv2.addWeighted(overlay, 0.55, frame, 0.45, 0)
    noise = rng.normal(0, 4, frame.shape).astype(np.float32)
    return np.clip(frame.astype(np.float32) + noise, 0, 255).astype(np.uint8)


def thermal_field(width: int = 160, height: int = 120) -> np.ndarray:
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float32)
    base = 22.0 + 6.0 * np.sin(xs / 24.0) + 4.0 * np.cos(ys / 18.0)
    hot = 62.0 * np.exp(-(((xs - 96) / 22.0) ** 2 + ((ys - 44) / 16.0) ** 2))
    cold = -8.0 * np.exp(-(((xs - 40) / 18.0) ** 2 + ((ys - 82) / 18.0) ** 2))
    return (base + hot + cold).astype(np.float32)


def real_thermal_frame() -> ThermalFrame | None:
    """Rejoue une trame réellement capturée par le KIPRIM MT160."""
    source = BASE / "docs" / "trame_mt160.npy"
    if not source.exists():
        return None
    flat = np.load(source).reshape(-1)
    levels, kind = frame_levels(flat.reshape(1, -1))
    values, unit, calibrated = decode_temperature(levels, kind, "auto", ThermalProfile())
    low = float(np.percentile(values, 2))
    high = float(np.percentile(values, 98))
    image = colorize(values, low, high, "ironbow")
    stats = matrix_stats(values, unit)
    stats.update({"kind": kind, "encoding": "packed_div64", "calibrated": calibrated})
    return ThermalFrame(
        image=image,
        values=values,
        encoding="packed_div64",
        unit=unit,
        calibrated=calibrated,
        vmin=low,
        vmax=high,
        stats=stats,
        moment=datetime.now(),
        levels=levels,
    )


def build_thermal_frame() -> ThermalFrame:
    values = thermal_field()
    image = colorize(values, 15.0, 90.0, "ironbow")
    stats = matrix_stats(values, "°C")
    stats.update({"kind": "y16", "encoding": "y16_centikelvin", "calibrated": True})
    return ThermalFrame(
        image=image,
        values=values,
        encoding="y16_centikelvin",
        unit="°C",
        calibrated=True,
        vmin=15.0,
        vmax=90.0,
        stats=stats,
        moment=datetime.now(),
        levels=values,
    )


def prepare(widget, app: QApplication, width: int, height: int):
    widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    widget.resize(width, height)
    widget.show()
    for _ in range(6):
        app.processEvents()


def main() -> int:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp())
    out_dir.mkdir(parents=True, exist_ok=True)
    depart = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] in ("sombre", "clair") else "sombre"

    app = QApplication(sys.argv)
    load_theme(app, depart)

    settings = Settings(Path(tempfile.mkdtemp()) / "settings.json")
    settings["capture_dir"] = str(out_dir / "captures")
    settings["theme"] = depart
    window = MainWindow(settings, autoscan=False)
    prepare(window, app, 1680, 980)

    frame = microscope_frame()
    window.micro_view.set_image(frame)
    window.micro_view.set_overlay("haut-gauche", ["Microscope USB · caméra 0"])
    window.micro_view.set_overlay("haut-droite", ["1280x720", "30 i/s"])
    window.micro_view.set_overlay("bas-droite", [datetime.now().strftime("%d/%m/%Y %H:%M:%S")])
    window.micro_info.setText("Caméra 0 — 1280x720 (DirectShow)")

    thermal = real_thermal_frame() or build_thermal_frame()
    window._on_thermal_frame(thermal)
    window.thermal_state.setText("en ligne")
    window.thermal_badge.setText("160x120 · KIPRIM MT160")
    window._measure_points = [(62, 74), (124, 96)]
    window._on_thermal_frame(thermal)
    window._on_thermal_hover(QPointF(84, 58), True)
    window.info_label.setText("Prêt · 2 caméras détectées")
    for _ in range(4):
        app.processEvents()

    def capture_window(suffix: str, label: str) -> None:
        for _ in range(6):
            app.processEvents()
        target = out_dir / f"apercu_fenetre{suffix}.png"
        window.grab().save(str(target))
        print(f"{label} : {target}")

    if depart == "clair":
        capture_window("_clair", "fenêtre claire")
        window.change_theme("sombre")
        capture_window("", "fenêtre sombre")
    else:
        capture_window("", "fenêtre sombre")
        window.change_theme("clair")
        capture_window("_clair", "fenêtre claire")

    store = CaptureStore(out_dir / "captures")
    item = store.save_photo(frame, meta={"device": "Microscope USB"}, burn_stamp=True, extra_lines=["Microscope USB"])
    if item is not None:
        dialog = AnnotatorDialog(item, store)
        prepare(dialog, app, 1340, 860)
        dialog.canvas.shapes = [
            {"type": "rect", "points": [(300, 180), (620, 420)], "color": "#ffcc00", "width": 6},
            {"type": "arrow", "points": [(900, 200), (640, 300)], "color": "#34c759", "width": 5},
            {"type": "text", "points": [(320, 470)], "color": "#ffffff", "width": 4, "text": "noyau en division"},
            {"type": "ellipse", "points": [(700, 380), (980, 600)], "color": "#0a84ff", "width": 4},
        ]
        dialog.comment_edit.setPlainText(
            "Coloration au bleu de méthylène, grossissement 400×. "
            "La cellule centrale semble en anaphase."
        )
        dialog._refresh_hint()
        for _ in range(4):
            app.processEvents()
        apply_theme(app, "sombre")
        for _ in range(4):
            app.processEvents()
        annotator_png = out_dir / "apercu_annotations.png"
        dialog.grab().save(str(annotator_png))
        print(f"annotations : {annotator_png}")

        apply_theme(app, "clair")
        for _ in range(4):
            app.processEvents()
        clair_annotator = out_dir / "apercu_annotations_clair.png"
        dialog.grab().save(str(clair_annotator))
        print(f"annotations claires : {clair_annotator}")

    window.close()
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main())

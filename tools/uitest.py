"""Tests d'interface (hors écran) : annotations, galerie, réglages, calibration.

Lancement :  python tools/uitest.py
Aucune fenêtre ne s'affiche et aucune caméra n'est ouverte.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core.library import CaptureStore  # noqa: E402
from app.core.devices import CameraInfo
from app.core.settings import Settings  # noqa: E402
from app.core.thermal import fit_linear  # noqa: E402
from app.ui.annotator import AnnotatorDialog  # noqa: E402
from app.ui.dialogs import CalibrationDialog, SettingsDialog, ThermalDiagnosticDialog  # noqa: E402
from app.ui.gallery import GalleryDialog  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.theme import colors, load_theme  # noqa: E402

FAILURES = 0


def check(label: str, condition: bool, detail: str = "") -> None:
    global FAILURES
    print(f"[{'OK ' if condition else 'ÉCHEC'}] {label}{(' — ' + detail) if detail else ''}")
    if not condition:
        FAILURES += 1


def offscreen(widget, width: int = 1200, height: int = 800) -> None:
    widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    widget.resize(width, height)
    widget.show()


def main() -> int:
    app = QApplication(sys.argv)
    load_theme(app)

    tmp = Path(tempfile.mkdtemp(prefix="microscope_ui_"))
    settings = Settings(tmp / "settings.json")
    settings["capture_dir"] = str(tmp / "Captures Rémy")
    store = CaptureStore(settings.capture_dir)

    frame = np.full((600, 800, 3), 45, np.uint8)
    cv2.circle(frame, (400, 300), 120, (190, 170, 80), -1)
    item = store.save_photo(frame, meta={"device": "Microscope test"}, burn_stamp=True)
    check("photo de départ", item is not None)
    if item is None:
        return 1

    # ---------------------------------------------------------- annotations
    dialog = AnnotatorDialog(item, store)
    offscreen(dialog)
    dialog.canvas.shapes = [
        {"type": "rect", "points": [(120, 120), (360, 300)], "color": "#ffcc00", "width": 6},
        {"type": "text", "points": [(140, 360)], "color": "#ffffff", "width": 4, "text": "paroi cellulaire"},
    ]
    dialog.comment_edit.setPlainText("Observation : membrane intacte, noyau visible.")
    dialog.save()
    saved = dialog.saved_item
    check("copie annotée produite", saved is not None and saved.path.exists())
    if saved is not None:
        meta = store.read_meta(saved.path)
        check("commentaire attaché", meta.get("comment", "").startswith("Observation"))
        check("annotations décrites", len(meta.get("annotations") or []) == 2)
        check("original conservé", item.path.exists())
        check("nom explicite", saved.path.stem.endswith("_annote"), saved.path.name)
    dialog.close()

    # --------------------------------------------------------------- galerie
    gallery = GalleryDialog(store)
    offscreen(gallery)
    check("galerie peuplée", gallery.list_widget.count() >= 2, f"{gallery.list_widget.count()} vignettes")
    gallery.comment_edit.setPlainText("Lame n°4, grossissement 1000×")
    gallery._save_comment()
    check("commentaire galerie enregistré", store.read_meta(gallery._current.path).get("comment", "").startswith("Lame n°4"))
    before = gallery.list_widget.count()
    gallery.filter_box.setCurrentText("Vidéos")
    check("filtre vidéos vide", gallery.list_widget.count() == 0, f"{before} → {gallery.list_widget.count()}")
    gallery.filter_box.setCurrentText("Tout")
    check("retour au filtre complet", gallery.list_widget.count() == before)
    gallery.close()

    # --------------------------------------------------------------- réglages
    dialog_settings = SettingsDialog(settings)
    offscreen(dialog_settings, 600, 700)
    dialog_settings.fps_spin.setValue(25)
    dialog_settings.burn_photo.setChecked(False)
    dialog_settings._apply()
    check("réglages appliqués", settings["video_fps"] == 25 and settings["burn_timestamp_photo"] is False)
    saved_json = (tmp / "settings.json").exists()
    check("réglages écrits sur disque", saved_json)
    dialog_settings.close()

    # ------------------------------------------------------------- calibration
    calibration = CalibrationDialog(settings, "MT160#3", "KIPRIM MT160")
    offscreen(calibration, 560, 620)
    calibration.points = [(1000.0, 20.0), (3000.0, 60.0)]
    calibration._refresh()
    check("loi calculée", calibration.profile is not None)
    if calibration.profile is not None:
        a, b = fit_linear(calibration.points)
        check("pente cohérente", abs(calibration.profile.a - a) < 1e-9, f"a={a:.5f} b={b:.2f}")
    calibration._apply()
    profile = settings.thermal_profile("MT160#3")
    check("profil mémorisé", bool(profile.get("calibrated")) and len(profile.get("points") or []) == 2)
    calibration.close()

    # ----------------------------------------------------------- diagnostic
    diagnostic = ThermalDiagnosticDialog(None, default_index=-1)
    offscreen(diagnostic, 800, 700)
    check("diagnostic construit", diagnostic.device_box.count() >= 1)
    diagnostic.close()

    # ------------------------------------------------------ fenêtre principale
    window = MainWindow(settings, autoscan=False)
    offscreen(window, 1500, 900)
    check("fenêtre principale construite", window.micro_view is not None)
    check(
        "action « Rechercher la caméra thermique »",
        window.action_find_thermal.text() == "Rechercher la caméra thermique",
        window.action_find_thermal.text(),
    )

    window._cameras = [
        CameraInfo(index=0, name="Integrated Camera"),
        CameraInfo(index=1, name="Portable Rémy (Caméra virtuelle Windows)"),
        CameraInfo(index=2, name="USB Camera"),
        CameraInfo(index=3, name="USB CAMERA"),
    ]
    window.settings["microscope_index"] = 3
    window.settings["thermal_index"] = 2
    candidates = window._thermal_candidates(2)
    check(
        "candidats thermiques : les autres caméras, vérifiées",
        {item[0] for item in candidates} == {0}
        and all(item[2] for item in candidates)
        and all(item[1] in ("Media Foundation", "DirectShow") for item in candidates),
        str(candidates),
    )
    forces = window._thermal_candidates(2, force=True)
    check(
        "recherche forcée : toutes les caméras réelles",
        {item[0] for item in forces} == {0, 2, 3},
        str(sorted({item[0] for item in forces})),
    )

    # ------------- mise en page du panneau thermique (image en portrait)
    from PySide6.QtWidgets import QSplitter
    from app.core.thermal import ThermalFrame

    image_portrait = np.zeros((240, 160, 3), np.uint8)
    image_portrait[120:] = (np.random.RandomState(7).randint(0, 255, (120, 160, 3))).astype(np.uint8)
    window._on_thermal_frame(
        ThermalFrame(
            image=image_portrait,
            values=np.zeros((240, 160), np.float32),
            encoding="y8",
            unit="niveau",
            calibrated=False,
            vmin=0.0,
            vmax=255.0,
            stats={"min": 0.0, "max": 253.0, "center": 138.0, "mean": 120.0,
                   "min_pos": (0, 0), "max_pos": (70, 160)},
        )
    )
    splitter = window.findChild(QSplitter)
    if splitter is not None:
        splitter.setSizes([520, 420])
    app.processEvents()

    vue = window.thermal_view
    mesures = window._value_labels["centre"].parentWidget()
    check(
        "panneau thermique : pas de chevauchement",
        vue.geometry().bottom() <= mesures.geometry().top(),
        f"image {vue.geometry().bottom()} / mesures {mesures.geometry().top()}",
    )
    rect = vue.image_rect()
    check(
        "image thermique en portrait respectée",
        rect.height() > 0 and abs(rect.width() / rect.height() - 160 / 240) < 0.02,
        f"rapport {rect.width() / max(1.0, rect.height()):.3f}",
    )
    check(
        "Image thermique : minimum raisonnable",
        vue.minimumHeight() <= 200 and vue.minimumWidth() <= 260,
        f"{vue.minimumWidth()}x{vue.minimumHeight()}",
    )

    # ------------------------------------------------- zoom et rotation
    vue = window.micro_view
    vue.reset_view()
    vue.zoom_in()
    check("zoom avant microscope", vue.zoom() > 1.05, f"×{vue.zoom():.2f}")
    vue.zoom_out()
    vue.zoom_out()
    check("zoom arrière revient à l'ajustement", vue.zoom() <= 1.01, f"×{vue.zoom():.2f}")
    window.action_zoom_in.trigger()
    check("raccourci de zoom avant", vue.zoom() > 1.05, f"×{vue.zoom():.2f}")
    window.action_zoom_fit.trigger()
    check("raccourci d'ajustement", vue.zoom() <= 1.01, f"×{vue.zoom():.2f}")

    window.rotation_box.setCurrentIndex(window.rotation_box.findData(90))
    app.processEvents()
    check(
        "rotation thermique mémorisée",
        int(settings["thermal_rotation"]) == 90,
        str(settings["thermal_rotation"]),
    )
    window.enhance_box.setChecked(True)
    check("contraste thermique mémorisé", bool(settings["thermal_enhance"]))
    window.rotation_box.setCurrentIndex(window.rotation_box.findData(0))
    window.enhance_box.setChecked(False)

    rapport = window._write_thermal_report(
        {
            0: {
                "attempts": [
                    {"backend": "Media Foundation", "convert_rgb": False, "ouverture": "échec"},
                    {"backend": "DirectShow", "convert_rgb": False, "ouverture": "ok",
                     "description": "160x240 2 canaux uint8", "dtype": "uint8",
                     "type_detecte": "packed", "min": 0, "max": 8000, "mediane": 5000,
                     "ecart_type": 900, "interprétations": ["flux empilé"]},
                ],
                "frames": [],
            }
        }
    )
    check(
        "rapport automatique écrit",
        rapport is not None and rapport.exists() and "rapport automatique" in rapport.read_text(encoding="utf-8"),
        str(rapport),
    )

    window.change_theme("clair")
    check(
        "thème clair appliqué",
        colors().key == "clair" and "#f2f5f9" in app.styleSheet(),
        f"clé={colors().key}",
    )
    window.change_theme("sombre")
    check(
        "retour au thème sombre",
        colors().key == "sombre" and "#10141a" in app.styleSheet(),
        f"clé={colors().key}",
    )
    window.close()

    print()
    print(f"Dossier de test : {tmp}")
    if FAILURES:
        print(f"{FAILURES} vérification(s) en échec")
        return 1
    print("Toutes les vérifications d'interface passent.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

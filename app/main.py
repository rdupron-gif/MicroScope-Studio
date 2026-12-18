"""MicroScope Studio — point d'entrée.

Lancement normal :  python app/main.py
Diagnostic rapide :  python app/main.py --smoke   (ouvre, vérifie, ferme)
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR.parent) not in sys.path:
    sys.path.insert(0, str(BASE_DIR.parent))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtGui import QIcon  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core.settings import APP_NAME, APP_VERSION, Settings  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.theme import load_theme, resource_path  # noqa: E402


def run_selftest() -> int:
    """Écrit un rapport de diagnostic (utile pour l'exécutable sans console)."""
    from app.core.devices import scan_cameras
    from app.core.settings import APP_VERSION, default_capture_dir

    lines = [f"MicroScope Studio {APP_VERSION}", f"Python {sys.version.split()[0]}"]
    try:
        import cv2

        lines.append(f"OpenCV {cv2.__version__}")
    except Exception as exc:
        lines.append(f"OpenCV indisponible : {exc}")
    try:
        import PySide6

        lines.append(f"PySide6 {PySide6.__version__}")
    except Exception as exc:
        lines.append(f"PySide6 indisponible : {exc}")

    try:
        cameras = scan_cameras()
        lines.append(f"Caméras détectées : {len(cameras)}")
        for camera in cameras:
            lines.append(f"  [{camera.index}] {camera.name}")
    except Exception as exc:
        lines.append(f"Échec de l'énumération : {exc}")

    lines.append(f"Dossier des captures : {default_capture_dir()}")

    target = default_capture_dir() / "_diagnostic"
    target.mkdir(parents=True, exist_ok=True)
    report = target / "autotest.txt"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        if sys.stdout is not None:
            print("\n".join(lines))
    except Exception:
        pass
    return 0


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setOrganizationName("MicroScope")
    if "--selftest" in sys.argv:
        return run_selftest()

    settings = Settings()
    load_theme(app, str(settings["theme"]))
    icon_path = resource_path("app/assets/icon.png")
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    window = MainWindow(settings)
    window.show()

    if "--smoke" in sys.argv:
        # vérification automatique : on laisse le temps de détecter les caméras puis on ferme
        QTimer.singleShot(3500, app.quit)

    code = app.exec()
    # un pilote de caméra bloqué ne doit jamais empêcher le processus de se terminer
    # (sous PyInstaller en mode fenêtré, stdout et stderr valent None)
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None:
                stream.flush()
        except Exception:
            pass
    os._exit(int(code))


if __name__ == "__main__":
    sys.exit(main())

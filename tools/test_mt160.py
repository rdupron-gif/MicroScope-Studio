"""Vérifie la chaîne thermique complète sur la vraie caméra (KIPRIM MT160).

Lancement :  python tools/test_mt160.py [index] [dossier]

Ouvre le périphérique en brut, passe chaque trame dans le décodeur de
l'application et contrôle que les températures obtenues sont plausibles.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import cv2
import numpy as np

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from PySide6.QtCore import QCoreApplication  # noqa: E402

from app.core.imageio import imwrite  # noqa: E402
from app.core.thermal import ThermalProfile, ThermalSettings, ThermalWorker, colorize, frame_levels  # noqa: E402


def main() -> int:
    index = int(sys.argv[1]) if len(sys.argv) > 1 else 2
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("diagnostics/mt160")
    out.mkdir(parents=True, exist_ok=True)

    app = QCoreApplication(sys.argv)  # noqa: F841 (nécessaire aux signaux Qt)

    cap = cv2.VideoCapture(index, cv2.CAP_MSMF)
    if not cap.isOpened():
        print("ouverture impossible")
        return 1
    cap.set(cv2.CAP_PROP_CONVERT_RGB, 0.0)

    worker = ThermalWorker(ThermalSettings(index=index, encoding="auto", palette="ironbow"))
    seen_warming = 0
    valid = 0
    first_valid_at = None
    last = None
    start = time.time()

    while time.time() - start < 12 and valid < 20:
        ok, frame = cap.read()
        if not ok or frame is None:
            time.sleep(0.02)
            continue
        worker._process(frame)  # noqa: SLF001 (test volontaire du chemin interne)
        result = worker.latest()
        if result is None:
            seen_warming += 1
            continue
        if result.stats.get("warming"):
            seen_warming += 1
            continue
        valid += 1
        if first_valid_at is None:
            first_valid_at = time.time() - start
            print(
                f"première trame exploitable après {first_valid_at:.1f} s — "
                f"type {result.stats.get('kind')} · encodage {result.encoding} · unité {result.unit}"
            )
        last = result

    cap.release()

    if last is None:
        print("aucune trame exploitable")
        return 1

    print(f"trames valables : {valid}   ·   trames de démarrage ignorées : {seen_warming}")
    print(f"image : {last.image.shape}   matrice : {None if last.values is None else last.values.shape}")
    print(f"unité : {last.unit}   calibré : {last.calibrated}   encodage : {last.encoding}")
    stats = last.stats
    print(
        f"min {stats['min']:.2f} °C   centre {stats['center']:.2f} °C   "
        f"max {stats['max']:.2f} °C   moyenne {stats['mean']:.2f} °C"
    )
    imwrite(out / f"mt160_{int(time.time())}.png", colorize(last.values, last.vmin, last.vmax, "ironbow"))
    imwrite(out / "mt160_derniere.png", last.image)

    checks = [
        ("type de flux identifié", stats.get("kind") == "packed"),
        ("unité en °C", last.unit == "°C"),
        ("matrice 160x120", last.values is not None and last.values.shape == (120, 160)),
        ("températures plausibles", -10.0 <= stats["center"] <= 60.0),
        ("contraste réel", (stats["max"] - stats["min"]) > 0.5),
    ]
    failures = 0
    for label, condition in checks:
        print(f"[{'OK ' if condition else 'ÉCHEC'}] {label}")
        if not condition:
            failures += 1
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

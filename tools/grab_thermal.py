"""Récupère une trame exploitable de la caméra thermique et la décompose.

Lancement :  python tools/grab_thermal.py <index> <dossier>

Capture plusieurs trames, décrit leur évolution dans le temps, puis écrit le
plan Y complet, ses moitiés, les interprétations 16 bits et la vue BGR.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from app.core.imageio import imwrite  # noqa: E402


def preview(values: np.ndarray, path: Path) -> None:
    array = values.astype(np.float32)
    low = float(np.percentile(array, 1))
    high = float(np.percentile(array, 99))
    if high <= low:
        high = low + 1.0
    normalized = np.clip((array - low) / (high - low) * 255.0, 0, 255).astype(np.uint8)
    imwrite(path, cv2.applyColorMap(normalized, cv2.COLORMAP_INFERNO))


def y_of(frame: np.ndarray) -> np.ndarray:
    """Extrait le plan de luminance d'une trame YUY2 brute."""
    buffer = frame.reshape(-1)
    height = buffer.size // 320
    return buffer[0::2].reshape(height, 160)


def main() -> int:
    index = int(sys.argv[1]) if len(sys.argv) > 1 else 2
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("diagnostics/y")
    out.mkdir(parents=True, exist_ok=True)
    report: dict = {}

    cap = cv2.VideoCapture(index, cv2.CAP_MSMF)
    if not cap.isOpened():
        print("ouverture impossible (application encore ouverte ?)")
        return 1
    cap.set(cv2.CAP_PROP_CONVERT_RGB, 0.0)

    frames: list[np.ndarray] = []
    evolution: list[dict] = []
    debut = time.time()
    while time.time() - debut < 8.0 and len(frames) < 150:
        ok, frame = cap.read()
        if not ok or frame is None:
            time.sleep(0.02)
            continue
        frames.append(frame.copy())
        plane = y_of(frame)
        evolution.append(
            {
                "n": len(frames),
                "t": round(time.time() - debut, 2),
                "max": int(plane.max()),
                "moyenne": round(float(plane.mean()), 1),
                "ecart_type": round(float(plane.std()), 1),
            }
        )
    cap.release()
    if not frames:
        print("aucune trame")
        return 1

    report["evolution"] = evolution[:40] + (["..."] if len(evolution) > 40 else [])
    report["nb_trames"] = len(frames)

    # trame la plus riche : celle qui a le plus de contraste
    scores = [(float(y_of(f).std()), i) for i, f in enumerate(frames)]
    scores.sort(reverse=True)
    best_index = scores[0][1]
    best = frames[best_index]
    report["trame_retenue"] = best_index + 1

    y_plane = y_of(best)
    buffer = best.reshape(-1)
    chroma = buffer[1::2].reshape(y_plane.shape)
    report["plan_Y"] = {
        "forme": list(y_plane.shape),
        "min": int(y_plane.min()),
        "max": int(y_plane.max()),
        "moyenne": round(float(y_plane.mean()), 1),
        "distinctes": int(np.unique(y_plane).size),
    }
    report["plan_chroma"] = {
        "min": int(chroma.min()),
        "max": int(chroma.max()),
        "moyenne": round(float(chroma.mean()), 1),
        "distinctes": int(np.unique(chroma).size),
    }
    row_means = y_plane.mean(axis=1)
    report["moyennes_lignes"] = {
        "debut": [round(float(v), 1) for v in row_means[:6]],
        "milieu": [round(float(v), 1) for v in row_means[117:123]],
        "fin": [round(float(v), 1) for v in row_means[-6:]],
    }
    report["lignes_identiques_consecutives"] = int(
        sum(1 for i in range(1, y_plane.shape[0]) if np.array_equal(y_plane[i], y_plane[i - 1]))
    )
    report["colonnes_identiques_consecutives"] = int(
        sum(1 for i in range(1, y_plane.shape[1]) if np.array_equal(y_plane[:, i], y_plane[:, i - 1]))
    )

    imwrite(out / "planY_complet.png", y_plane)
    imwrite(out / "planY_haut.png", y_plane[: y_plane.shape[0] // 2])
    imwrite(out / "planY_bas.png", y_plane[y_plane.shape[0] // 2 :])
    preview(y_plane, out / "planY_fausses_couleurs.png")
    preview(y_plane[: y_plane.shape[0] // 2], out / "planY_haut_couleurs.png")
    preview(y_plane[y_plane.shape[0] // 2 :], out / "planY_bas_couleurs.png")
    imwrite(out / "chroma.png", chroma)

    # interprétation 16 bits (octets consécutifs du plan Y)
    contiguous = np.ascontiguousarray(y_plane).reshape(-1)
    pairs = contiguous.view(np.uint16).reshape(-1, 160)
    report["uint16_planY"] = {
        "forme": list(pairs.shape),
        "min": int(pairs.min()),
        "max": int(pairs.max()),
        "mediane": float(np.median(pairs)),
        "centikelvin": round(float(np.median(pairs)) * 0.01 - 273.15, 2),
        "div64": round(float(np.median(pairs)) / 64.0 - 273.15, 2),
    }
    preview(pairs.astype(np.float32), out / "uint16_planY.png")

    for number, position in enumerate((0, len(frames) // 3, (2 * len(frames)) // 3)):
        imwrite(out / f"echantillon_{number}.png", y_of(frames[position]))

    np.save(out / "buffer_brut.npy", best)

    # comparaison : vue convertie par le pilote
    cap = cv2.VideoCapture(index, cv2.CAP_MSMF)
    if cap.isOpened():
        cap.set(cv2.CAP_PROP_CONVERT_RGB, 1.0)
        last_bgr = None
        for _ in range(30):
            ok, frame = cap.read()
            if ok and frame is not None:
                last_bgr = frame
        cap.release()
        if last_bgr is not None:
            imwrite(out / "vue_bgr.png", last_bgr)
            report["bgr"] = list(last_bgr.shape)

    (out / "rapport.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

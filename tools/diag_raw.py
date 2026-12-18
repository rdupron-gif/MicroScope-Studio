"""Analyse brute d'une caméra UVC : ce que le périphérique transmet réellement.

Lancement :  python tools/diag_raw.py <index> <backend> <dossier>

Écrit un rapport JSON, les trames .npy et des aperçus PNG.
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

from app.core.devices import open_capture  # noqa: E402
from app.core.imageio import imwrite  # noqa: E402
from app.core.thermal import colorize, frame_levels  # noqa: E402


def fourcc_text(cap: cv2.VideoCapture) -> str:
    try:
        code = int(cap.get(cv2.CAP_PROP_FOURCC))
    except Exception:
        return "?"
    if code <= 0:
        return "0"
    return "".join(chr((code >> (8 * i)) & 0xFF) for i in range(4))


def stats(values: np.ndarray) -> dict:
    flat = values.reshape(-1).astype(np.float64)
    return {
        "min": float(np.min(flat)),
        "max": float(np.max(flat)),
        "moyenne": float(np.mean(flat)),
        "mediane": float(np.median(flat)),
        "ecart_type": float(np.std(flat)),
        "p1": float(np.percentile(flat, 1)),
        "p99": float(np.percentile(flat, 99)),
        "valeurs_distinctes": int(np.unique(values).size),
    }


def preview(values: np.ndarray, path: Path) -> None:
    array = values.astype(np.float32)
    low = float(np.percentile(array, 1))
    high = float(np.percentile(array, 99))
    if high <= low:
        high = low + 1.0
    image = np.clip((array - low) / (high - low) * 255.0, 0, 255).astype(np.uint8)
    colored = cv2.applyColorMap(image, cv2.COLORMAP_INFERNO)
    imwrite(path, colored)


def analyse(index: int, backend: str, out_dir: Path) -> dict:
    result: dict = {"index": index, "backend": backend, "tentatives": []}
    for convert in (False, None):
        label = f"{backend}_convert{convert}"
        entry: dict = {"backend": backend, "convert_rgb": convert}
        cap = open_capture(index, 0, 0, 0, backend, convert_rgb=convert, fourcc=None)
        if cap is None:
            entry["ouverture"] = "echec"
            result["tentatives"].append(entry)
            continue
        entry["fourcc_negocie"] = fourcc_text(cap)
        entry["largeur_propriete"] = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        entry["hauteur_propriete"] = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        entry["fps_propriete"] = float(cap.get(cv2.CAP_PROP_FPS))

        frames = []
        deadline = time.time() + 4.0
        while time.time() < deadline and len(frames) < 25:
            ok, frame = cap.read()
            if not ok or frame is None:
                time.sleep(0.03)
                continue
            frames.append(frame)
        cap.release()

        if not frames:
            entry["ouverture"] = "aucune trame"
            result["tentatives"].append(entry)
            continue

        last = frames[-1]
        entry["ouverture"] = "ok"
        entry["forme"] = list(last.shape)
        entry["dtype"] = str(last.dtype)
        entry["nb_trames"] = len(frames)

        levels, kind = frame_levels(last)
        entry["type_detecte"] = kind
        entry["forme_niveaux"] = list(levels.shape)
        entry["statistiques"] = stats(levels)
        entry["hex_debut"] = last.reshape(-1)[:24].tobytes().hex()
        entry["variation_entre_trames"] = float(np.abs(frames[-1].astype(np.float32) - frames[0].astype(np.float32)).mean())

        np.save(out_dir / f"{label}.npy", last)
        preview(levels, out_dir / f"{label}.png")
        if kind == "y16":
            low = float(np.percentile(levels, 1))
            high = float(np.percentile(levels, 99))
            imwrite(out_dir / f"{label}_couleur.png", colorize(levels, low, high, "ironbow"))
        result["tentatives"].append(entry)
    return result


def main() -> int:
    if len(sys.argv) < 4:
        print("usage: diag_raw.py <index> <backend> <dossier>")
        return 2
    index = int(sys.argv[1])
    backend = sys.argv[2]
    out_dir = Path(sys.argv[3])
    out_dir.mkdir(parents=True, exist_ok=True)
    report = analyse(index, backend, out_dir)
    target = out_dir / f"rapport_{backend}_{index}.json"
    target.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"rapport écrit : {target}")
    for entry in report["tentatives"]:
        print(json.dumps(entry, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

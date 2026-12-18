"""Essaie les formats UVC d'une caméra thermique pour trouver le flux de mesure.

Lancement :  python tools/probe_formats.py <index> <dossier>

Pour chaque format demandé, on relève forme, type, statistiques et on garde une
trame brute. Permet d'identifier le mode qui transporte réellement la mesure.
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

FORMATS: list[tuple[str, str | None]] = [
    ("defaut", None),
    ("YUY2", "YUY2"),
    ("Y16", "Y16 "),
    ("GREY", "GREY"),
    ("Y800", "Y800"),
    ("NV12", "NV12"),
    ("YV12", "YV12"),
    ("MJPG", "MJPG"),
]


def fourcc_text(cap: cv2.VideoCapture) -> str:
    code = int(cap.get(cv2.CAP_PROP_FOURCC) or 0)
    if code <= 0:
        return "0"
    return "".join(chr((code >> (8 * i)) & 0xFF) for i in range(4))


def describe(frame: np.ndarray) -> dict:
    flat = frame.reshape(-1)
    values = flat.astype(np.float64)
    if frame.dtype == np.uint16:
        levels = flat.astype(np.float64)
    else:
        levels = values
    return {
        "forme": list(frame.shape),
        "dtype": str(frame.dtype),
        "min": float(values.min()),
        "max": float(values.max()),
        "moyenne": float(values.mean()),
        "mediane": float(np.median(values)),
        "ecart_type": float(values.std()),
        "distinctes": int(np.unique(flat).size),
        "hex_debut": flat[:16].tobytes().hex(),
    }


def attempt(index: int, name: str, fourcc: str | None, out: Path, convert: bool = False) -> dict:
    entry = {"format": name, "fourcc_demande": fourcc, "convert_rgb": convert}
    cap = cv2.VideoCapture(index, cv2.CAP_MSMF)
    if not cap.isOpened():
        entry["etat"] = "ouverture impossible"
        cap.release()
        return entry
    if fourcc:
        try:
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*fourcc))
        except Exception as exc:
            entry["erreur_fourcc"] = str(exc)
    try:
        cap.set(cv2.CAP_PROP_CONVERT_RGB, 1.0 if convert else 0.0)
    except Exception:
        pass

    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 256)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 192)

    frames = []
    deadline = time.time() + 4.0
    while time.time() < deadline and len(frames) < 40:
        ok, frame = cap.read()
        if not ok or frame is None:
            time.sleep(0.03)
            continue
        frames.append(frame)

    entry["fourcc_negocie"] = fourcc_text(cap)
    entry["largeur"] = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    entry["hauteur"] = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if frames:
        entry["nb_trames"] = len(frames)
        entry["etat"] = "ok"
        entry["derniere"] = describe(frames[-1])
        # est-ce que ça bouge ?
        if len(frames) > 1:
            reference = frames[0].astype(np.float32)
            entry["variation"] = float(np.abs(frames[-1].astype(np.float32) - reference).mean())
        np.save(out / f"trame_{name}.npy", frames[-1])
        if frames[0].shape != frames[-1].shape:
            entry["forme_change"] = [list(frames[0].shape), list(frames[-1].shape)]
    else:
        entry["etat"] = "aucune trame"
    cap.release()
    return entry


def main() -> int:
    index = int(sys.argv[1]) if len(sys.argv) > 1 else 2
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("diagnostics/formats")
    out.mkdir(parents=True, exist_ok=True)

    report = []
    for name, fourcc in FORMATS:
        entry = attempt(index, name, fourcc, out)
        report.append(entry)
        print(json.dumps(entry, ensure_ascii=False), flush=True)

    (out / "formats.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print("terminé", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

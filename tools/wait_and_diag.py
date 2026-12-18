"""Attend que la caméra thermique soit libre puis analyse ses octets bruts.

Lancement :  python tools/wait_and_diag.py <index> <dossier> [timeout_s]

Le script attend (sans jamais bloquer l'utilisateur) que le périphérique puisse
être ouvert — c'est-à-dire que MicroScope Studio ait été fermé — puis il essaie
toutes les interprétations plausibles du flux et écrit un rapport complet.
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


def log(path: Path, text: str) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(text + "\n")
        handle.flush()


def try_open(index: int, backend_name: str, convert_rgb: bool | None):
    api = cv2.CAP_MSMF if backend_name == "Media Foundation" else cv2.CAP_DSHOW
    cap = cv2.VideoCapture(index, api)
    if not cap.isOpened():
        cap.release()
        return None
    try:
        if convert_rgb is not None:
            cap.set(cv2.CAP_PROP_CONVERT_RGB, 1.0 if convert_rgb else 0.0)
    except Exception:
        pass
    ok, frame = cap.read()
    if not ok or frame is None or frame.size == 0:
        cap.release()
        return None
    return cap, frame


def stats(values: np.ndarray) -> dict:
    flat = values.reshape(-1).astype(np.float64)
    median = float(np.median(flat))
    return {
        "forme": list(values.shape),
        "dtype": str(values.dtype),
        "min": float(np.min(flat)),
        "max": float(np.max(flat)),
        "mediane": median,
        "ecart_type": float(np.std(flat)),
        "p1": float(np.percentile(flat, 1)),
        "p99": float(np.percentile(flat, 99)),
        "distinctes": int(np.unique(values).size),
        "lecture_centikelvin": round(median * 0.01 - 273.15, 2) if values.dtype != np.uint8 else None,
        "lecture_div64": round(median / 64.0 - 273.15, 2) if values.dtype != np.uint8 else None,
    }


def preview(values: np.ndarray, path: Path, palette: str = "ironbow") -> None:
    array = values.astype(np.float32)
    low = float(np.percentile(array, 1))
    high = float(np.percentile(array, 99))
    if high <= low:
        high = low + 1.0
    normalized = np.clip((array - low) / (high - low) * 255.0, 0, 255).astype(np.uint8)
    imwrite(path, cv2.applyColorMap(normalized, cv2.COLORMAP_INFERNO))


def analyse_frame(frame: np.ndarray, out: Path, tag: str, report: dict) -> None:
    report[f"{tag}_brut"] = {
        "forme": list(frame.shape),
        "dtype": str(frame.dtype),
        "hex_debut": frame.reshape(-1)[:32].tobytes().hex(),
        "hex_ligne0": frame[0].tobytes()[:64].hex() if frame.ndim >= 1 else "",
    }
    imwrite(out / f"{tag}_brut.png", frame if frame.ndim == 2 else frame)

    # Reconstitution d'un tampon d'octets : (lignes, octets par ligne)
    if frame.ndim == 3 and frame.shape[2] == 2:
        flat = frame.reshape(frame.shape[0], frame.shape[1] * 2)
    elif frame.ndim == 2 and frame.dtype == np.uint8:
        flat = frame
    else:
        flat = None

    if flat is not None and flat.dtype == np.uint8:
        rows, columns = flat.shape
        report[f"{tag}_geometrie"] = {"lignes": int(rows), "octets_par_ligne": int(columns)}

        candidates = {}

        # A. réinterprétation directe en uint16 (petit-boutiste)
        if columns % 2 == 0:
            candidates["A_uint16_direct"] = np.ascontiguousarray(flat).view(np.uint16).copy()

        # B / C. plans Y et chrominance
        candidates["B_plan_Y"] = np.ascontiguousarray(flat[:, 0::2])
        candidates["C_plan_chroma"] = np.ascontiguousarray(flat[:, 1::2])

        # D. moitié haute en uint16, moitié basse
        if columns % 2 == 0:
            values = np.ascontiguousarray(flat).view(np.uint16)
            half = values.shape[0] // 2
            candidates["D_uint16_moitie_haute"] = values[:half].copy()
            candidates["E_uint16_moitie_basse"] = values[half:].copy()
            candidates["F_uint16_colonnes_paires"] = np.ascontiguousarray(values[:, 0::2])
            candidates["G_uint16_colonnes_impaires"] = np.ascontiguousarray(values[:, 1::2])

        # H. plan Y réinterprété en uint16
        y_plane = np.ascontiguousarray(flat[:, 0::2])
        if y_plane.shape[1] % 2 == 0:
            candidates["H_planY_uint16"] = y_plane.view(np.uint16).copy()

        for name, values in candidates.items():
            if values.size < 16:
                continue
            report[f"{tag}_{name}"] = stats(values)
            preview(values, out / f"{tag}_{name}.png")

    # Différence temporelle
    if frame.ndim >= 2:
        report[f"{tag}_luminance"] = stats(
            frame if (frame.ndim == 2 and frame.dtype != np.uint8) else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            if frame.ndim == 3 and frame.shape[2] >= 3
            else frame.reshape(frame.shape[0], -1)
        )


def main() -> int:
    index = int(sys.argv[1]) if len(sys.argv) > 1 else 2
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("diagnostics/thermal")
    timeout = float(sys.argv[3]) if len(sys.argv) > 3 else 600.0
    out.mkdir(parents=True, exist_ok=True)
    journal = out / "attente.log"
    journal.write_text("", encoding="utf-8")

    log(journal, f"attente de la caméra {index} (max {timeout:.0f}s)")
    deadline = time.time() + timeout
    opened = None
    while time.time() < deadline:
        for backend in ("Media Foundation", "DirectShow"):
            attempt = try_open(index, backend, False)
            if attempt is not None:
                opened = (backend, attempt)
                break
        if opened is not None:
            break
        time.sleep(2.0)

    if opened is None:
        log(journal, "délai dépassé : la caméra n'a jamais été libre")
        return 1

    backend, (cap, first) = opened
    log(journal, f"ouverte via {backend} : {first.shape} {first.dtype}")

    report: dict = {"index": index, "backend": backend}
    frames = [first]
    for _ in range(40):
        ok, frame = cap.read()
        if not ok:
            time.sleep(0.04)
            continue
        frames.append(frame)
        if len(frames) >= 12:
            break
    analyse_frame(frames[-1], out, "raw", report)
    if len(frames) > 1:
        report["variation_moyenne_entre_trames"] = float(
            np.abs(frames[-1].astype(np.float32) - frames[0].astype(np.float32)).mean()
        )
    report["nb_trames"] = len(frames)
    report["fourcc"] = int(cap.get(cv2.CAP_PROP_FOURCC))
    report["largeur"] = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    report["hauteur"] = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    report["fps"] = float(cap.get(cv2.CAP_PROP_FPS))
    np.save(out / "trame_brute.npy", frames[-1])
    cap.release()

    (out / "rapport.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    log(journal, "rapport écrit")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

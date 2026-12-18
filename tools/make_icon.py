"""Génère l'icône de l'application (PNG + ICO) sans dépendance externe.

Lancement :  python tools/make_icon.py
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

import cv2
import numpy as np

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from app.core.imageio import imwrite  # noqa: E402

ASSETS = BASE / "app" / "assets"


def draw_icon(size: int = 256) -> np.ndarray:
    image = np.zeros((size, size, 4), np.uint8)
    radius = int(size * 0.22)
    cv2.rectangle(image, (0, 0), (size - 1, size - 1), (20, 16, 12, 255), -1, cv2.LINE_AA)

    # fond dégradé sombre
    gradient = np.linspace(0.0, 1.0, size, dtype=np.float32).reshape(size, 1)
    for channel, (start, end) in enumerate(((34, 18), (30, 16), (26, 14))):
        image[:, :, channel] = np.clip(start + (end - start) * gradient, 0, 255).astype(np.uint8)

    center = (size // 2, size // 2)
    cv2.circle(image, center, int(size * 0.36), (24, 30, 40, 255), -1, cv2.LINE_AA)
    cv2.circle(image, center, int(size * 0.36), (46, 58, 74, 255), max(2, size // 64), cv2.LINE_AA)
    cv2.circle(image, center, int(size * 0.30), (8, 12, 18, 255), -1, cv2.LINE_AA)

    # lentille
    cv2.circle(image, center, int(size * 0.24), (120, 80, 20, 255), -1, cv2.LINE_AA)
    cv2.circle(image, center, int(size * 0.20), (60, 160, 240, 255), -1, cv2.LINE_AA)
    cv2.circle(image, center, int(size * 0.13), (200, 230, 255, 255), -1, cv2.LINE_AA)
    cv2.circle(image, center, int(size * 0.24), (90, 70, 30, 255), max(2, size // 90), cv2.LINE_AA)

    # réticule
    tick = int(size * 0.40)
    gap = int(size * 0.28)
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        start = (center[0] + dx * gap, center[1] + dy * gap)
        end = (center[0] + dx * tick, center[1] + dy * tick)
        cv2.line(image, start, end, (255, 200, 120, 255), max(2, size // 72), cv2.LINE_AA)

    # coins arrondis
    mask = np.zeros((size, size), np.uint8)
    cv2.rectangle(mask, (radius // 2, 0), (size - radius // 2, size), 255, -1)
    cv2.rectangle(mask, (0, radius // 2), (size, size - radius // 2), 255, -1)
    image[:, :, 3] = mask
    return image


def draw_arrow(direction: str, color: tuple[int, int, int], size: tuple[int, int] = (18, 11)) -> np.ndarray:
    """Petit triangle pour les champs numériques (fond transparent)."""
    width, height = size
    canvas = np.zeros((height, width, 4), np.uint8)
    margin = 3
    if direction == "up":
        points = np.array(
            [[width // 2, margin], [width - margin, height - margin], [margin, height - margin]],
            np.int32,
        )
    else:
        points = np.array(
            [[margin, margin], [width - margin, margin], [width // 2, height - margin]],
            np.int32,
        )
    cv2.fillPoly(canvas, [points], (color[2], color[1], color[0], 255), cv2.LINE_AA)
    return canvas


def main() -> int:
    ASSETS.mkdir(parents=True, exist_ok=True)
    master = draw_icon(256)
    png_path = ASSETS / "icon.png"
    imwrite(png_path, master, [int(cv2.IMWRITE_PNG_COMPRESSION), 6])

    sizes = [256, 128, 64, 48, 32, 16]
    frames = []
    for size in sizes:
        resized = cv2.resize(master, (size, size), interpolation=cv2.INTER_AREA)
        ok, buffer = cv2.imencode(".png", resized)
        if not ok:
            raise RuntimeError("encodage PNG impossible")
        frames.append(buffer.tobytes())

    arrows = {
        "sombre": (214, 223, 235),
        "clair": (96, 110, 128),
    }
    for theme, rgB in arrows.items():
        for direction in ("up", "down"):
            imwrite(ASSETS / f"fleche_{direction}_{theme}.png", draw_arrow(direction, rgB))

    ico_path = ASSETS / "icon.ico"
    header = struct.pack("<HHH", 0, 1, len(sizes))
    entries = b""
    payload = b""
    offset = 6 + 16 * len(sizes)
    for size, data in zip(sizes, frames):
        width = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", width, width, 0, 0, 1, 32, len(data), offset + len(payload))
        payload += data
    ico_path.write_bytes(header + entries + payload)

    print(f"icône PNG : {png_path}")
    print(f"icône ICO : {ico_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

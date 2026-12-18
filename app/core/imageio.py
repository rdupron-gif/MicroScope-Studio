"""Lecture et écriture d'images robustes aux chemins accentués.

`cv2.imread` et `cv2.imwrite` passent le chemin en ASCII : sur Windows, un
dossier comme « C:\\Users\\Rémy\\Pictures\\… » fait échouer l'appel sans erreur
visible. On encode/décode donc en mémoire et on laisse Python écrire le fichier.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


def imwrite(path: Path | str, image: np.ndarray | None, params: list[int] | None = None) -> bool:
    """Écrit une image sur disque, quel que soit le chemin."""
    if image is None or not isinstance(image, np.ndarray) or image.size == 0:
        return False
    target = Path(path)
    suffix = target.suffix.lower() or ".png"
    try:
        ok, buffer = cv2.imencode(suffix, image, list(params or []))
    except cv2.error:
        return False
    if not ok:
        return False
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(buffer.tobytes())
    except OSError:
        return False
    return True


def imread(path: Path | str, flags: int = cv2.IMREAD_COLOR) -> np.ndarray | None:
    """Lit une image sur disque, quel que soit le chemin."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    if not data:
        return None
    buffer = np.frombuffer(data, np.uint8)
    try:
        return cv2.imdecode(buffer, flags)
    except cv2.error:
        return None

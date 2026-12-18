"""Détection et ouverture des caméras USB (UVC) sous Windows.

Le microscope et la caméra thermique sont tous deux des périphériques UVC,
vus par Windows comme des webcams. On les ouvre via OpenCV / DirectShow.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import cv2
import numpy as np

BACKENDS: dict[str, int] = {
    "DirectShow": cv2.CAP_DSHOW,
    "Media Foundation": cv2.CAP_MSMF,
}

DEFAULT_BACKEND = "DirectShow"


@dataclass
class CameraInfo:
    index: int
    name: str
    width: int = 0
    height: int = 0
    backend: str = DEFAULT_BACKEND
    ok: bool = True
    extra: dict = field(default_factory=dict)

    @property
    def label(self) -> str:
        if self.width and self.height:
            return f"{self.name} ({self.width}x{self.height})"
        return self.name

    @property
    def key(self) -> str:
        """Clé stable pour mémoriser les profils de calibration."""
        return f"{self.name}#{self.index}"


def friendly_names() -> list[str]:
    """Noms DirectShow des périphériques, dans l'ordre des index OpenCV."""
    try:
        from pygrabber.dshow_graph import FilterGraph

        graph = FilterGraph()
        names = list(graph.get_input_devices())
        del graph
        return names
    except Exception:
        return []


def open_capture(
    index: int,
    width: int = 0,
    height: int = 0,
    fps: float = 0,
    backend: str = DEFAULT_BACKEND,
    convert_rgb: bool | None = None,
    fourcc: str | None = "MJPG",
) -> cv2.VideoCapture | None:
    """Ouvre une caméra en essayant proprement les réglages demandés."""
    if index < 0:
        return None
    api = BACKENDS.get(backend, cv2.CAP_DSHOW)
    cap = cv2.VideoCapture(index, api)
    if not cap.isOpened():
        cap.release()
        return None
    try:
        # MJPG est idéal pour le microscope (720p fluide) mais interdit pour la
        # thermique : cela remplacerait le flux Y16 brut par du JPEG 8 bits.
        if fourcc:
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*fourcc))
        if width:
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, float(width))
        if height:
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, float(height))
        if fps:
            cap.set(cv2.CAP_PROP_FPS, float(fps))
        if convert_rgb is not None:
            cap.set(cv2.CAP_PROP_CONVERT_RGB, 1.0 if convert_rgb else 0.0)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    except Exception:
        pass
    return cap


def probe(index: int, backend: str = DEFAULT_BACKEND, timeout: float = 0.8) -> CameraInfo:
    """Vérifie qu'une caméra répond et relève sa résolution réelle."""
    api = BACKENDS.get(backend, cv2.CAP_DSHOW)
    cap = cv2.VideoCapture(index, api)
    if not cap.isOpened():
        cap.release()
        return CameraInfo(index=index, name=f"Caméra {index}", backend=backend, ok=False)
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    ok_frame = False
    deadline = time.time() + timeout
    while time.time() < deadline:
        ok, frame = cap.read()
        if ok and frame is not None and frame.size:
            ok_frame = True
            height, width = frame.shape[:2]
            break
        time.sleep(0.05)
    cap.release()
    return CameraInfo(
        index=index,
        name=f"Caméra {index}",
        width=width,
        height=height,
        backend=backend,
        ok=ok_frame,
    )


VIRTUAL_KEYWORDS = (
    "virtual", "virtuelle", "obs", "snap camera", "xsplit", "manycam",
    "droidcam", "iriun", "e2esoft", "splitcam",
)


def is_virtual_camera(name: str) -> bool:
    lowered = (name or "").lower()
    return any(word in lowered for word in VIRTUAL_KEYWORDS)


def scan_cameras(
    max_index: int = 8,
    backend: str = DEFAULT_BACKEND,
    names: bool = True,
    budget: float = 5.0,
) -> list[CameraInfo]:
    """Énumère les caméras présentes sans jamais bloquer l'interface.

    L'énumération passe par DirectShow (COM) : elle liste les périphériques
    présents sans les ouvrir. C'est volontaire — ouvrir une caméra peut rester
    bloqué plusieurs minutes dans le pilote si elle est déjà utilisée ailleurs.

    Si COM n'est pas disponible (comtypes absent), on retombe sur une ouverture
    d'essai, bornée par un budget de temps global.
    """
    labels = friendly_names() if names else []
    if labels:
        return [
            CameraInfo(index=index, name=name, backend=backend, ok=True, extra={"source": "directshow"})
            for index, name in enumerate(labels)
        ]

    found: list[CameraInfo] = []
    deadline = time.time() + budget
    for index in range(max_index):
        if time.time() > deadline:
            break
        info = probe(index, backend=backend, timeout=0.6)
        if info.ok:
            found.append(info)
    return found


def is_thermal_candidate(camera: CameraInfo) -> bool:
    """Heuristique de repérage de la caméra thermique dans la liste."""
    lowered = camera.name.lower()
    keywords = (
        "thermal", "thermique", "infrared", "kiprim", "mt160",
        "p2 pro", "t2l", "ht-30", "ht301", "ht-301", "seek", "flir",
    )
    return any(word in lowered for word in keywords)


def read_matrix_shape(cap: cv2.VideoCapture, tries: int = 30) -> tuple[int, int, int]:
    """Lit une trame brute et renvoie (largeur, hauteur, canaux/dtype)."""
    for _ in range(tries):
        ok, frame = cap.read()
        if ok and frame is not None and frame.size:
            if frame.ndim == 2:
                return frame.shape[1], frame.shape[0], 1
            return frame.shape[1], frame.shape[0], frame.shape[2]
        time.sleep(0.02)
    return 0, 0, 0


def describe_frame(frame: np.ndarray) -> str:
    if frame is None or frame.size == 0:
        return "trame vide"
    dtype = frame.dtype.name
    if frame.ndim == 2:
        return f"{frame.shape[1]}x{frame.shape[0]} 1 canal {dtype}"
    return f"{frame.shape[1]}x{frame.shape[0]} {frame.shape[2]} canaux {dtype}"

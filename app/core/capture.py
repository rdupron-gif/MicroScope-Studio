"""Thread de capture d'une caméra UVC et accès à la dernière image."""

from __future__ import annotations

import threading
import time
from datetime import datetime

import cv2
import numpy as np
from PySide6.QtCore import QThread, Signal

from .devices import DEFAULT_BACKEND, open_capture


class CameraWorker(QThread):
    """Lit en continu une caméra et publie les trames à l'interface."""

    frame_ready = Signal(object)   # np.ndarray BGR
    opened = Signal(str)           # description du flux
    failed = Signal(str)
    closed = Signal()

    def __init__(
        self,
        index: int,
        width: int = 0,
        height: int = 0,
        fps: float = 0,
        backend: str = DEFAULT_BACKEND,
        parent=None,
    ):
        super().__init__(parent)
        self.index = index
        self.width = width
        self.height = height
        self.requested_fps = fps
        self.backend = backend

        self._lock = threading.Lock()
        self._latest: np.ndarray | None = None
        self._latest_moment = datetime.now()
        self._running = False
        self._want_settings = False
        self._last_error = ""
        self.measured_fps = 0.0
        self.description = ""

    # ------------------------------------------------------------- cycle
    def run(self) -> None:
        cap = open_capture(self.index, self.width, self.height, self.requested_fps, self.backend)
        if cap is None:
            self.failed.emit(
                f"Impossible d'ouvrir la caméra {self.index} ({self.backend}).\n"
                "Vérifiez qu'elle n'est pas déjà utilisée par une autre application."
            )
            return

        actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        self.description = f"Caméra {self.index} — {actual_w}x{actual_h} ({self.backend})"
        self.opened.emit(self.description)

        self._running = True
        missing = 0
        frames = 0
        window_start = time.time()

        while self._running:
            if self._want_settings:
                self._want_settings = False
                try:
                    cap.set(cv2.CAP_PROP_SETTINGS, 1)
                except Exception:
                    pass

            ok, frame = cap.read()
            if not ok or frame is None:
                missing += 1
                if missing > 60:
                    self._last_error = "Flux vidéo interrompu (câble débranché ou périphérique occupé)."
                    break
                self.msleep(15)
                continue

            missing = 0
            frames += 1
            now = datetime.now()
            with self._lock:
                self._latest = frame
                self._latest_moment = now

            elapsed = time.time() - window_start
            if elapsed >= 1.0:
                self.measured_fps = frames / elapsed
                frames = 0
                window_start = time.time()

            self.frame_ready.emit(frame)

        cap.release()
        with self._lock:
            self._latest = None
        self._running = False
        if self._last_error:
            self.failed.emit(self._last_error)
        self.closed.emit()

    # ------------------------------------------------------------ sortie
    def stop(self) -> None:
        self._running = False
        if self.isRunning():
            self.wait(2500)

    def is_live(self) -> bool:
        return self._running

    def latest(self) -> tuple[np.ndarray | None, datetime]:
        with self._lock:
            if self._latest is None:
                return None, self._latest_moment
            return self._latest.copy(), self._latest_moment

    def open_settings_page(self) -> None:
        """Ouvre la boîte de réglages DirectShow du pilote (exposition, gain...)."""
        self._want_settings = True

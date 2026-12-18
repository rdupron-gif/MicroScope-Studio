"""Enregistrement vidéo des captures (MP4) avec horodatage optionnel."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from .overlay import stamp_frame


class VideoRecorder:
    """Écrit les trames reçues dans un fichier vidéo, à la volée."""

    def __init__(
        self,
        path: Path,
        fps: float = 20.0,
        burn_stamp: bool = True,
        stamp_position: str = "bas-gauche",
        extra_lines: list[str] | None = None,
        fourcc: str = "mp4v",
    ):
        self.path = Path(path)
        self.fps = max(1.0, float(fps))
        self.burn_stamp = burn_stamp
        self.stamp_position = stamp_position
        self.extra_lines = list(extra_lines or [])
        self.fourcc = fourcc

        self._writer: cv2.VideoWriter | None = None
        self._size: tuple[int, int] = (0, 0)
        self.frames = 0
        self.started = datetime.now()
        self.ended: datetime | None = None
        self.error = ""
        self._last_write = 0.0
        self._skipped = 0

    # ------------------------------------------------------------------
    @property
    def active(self) -> bool:
        return self._writer is not None and not self.error

    @property
    def size(self) -> tuple[int, int]:
        return self._size

    @property
    def duration(self) -> float:
        end = self.ended or datetime.now()
        return max(0.0, (end - self.started).total_seconds())

    def _open(self, frame: np.ndarray) -> bool:
        height, width = frame.shape[:2]
        # certaines caméras UVC ne sortent que des dimensions paires : on sécurise
        width -= width % 2
        height -= height % 2
        self._size = (width, height)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            writer = cv2.VideoWriter(
                str(self.path), cv2.VideoWriter_fourcc(*self.fourcc), self.fps, (width, height)
            )
        except Exception as exc:  # pragma: no cover - dépend du build OpenCV
            self.error = f"Impossible de créer la vidéo : {exc}"
            return False
        if not writer.isOpened():
            self.error = (
                "Le codec vidéo n'a pas pu être ouvert. "
                "Essayez le format AVI dans les réglages."
            )
            writer.release()
            return False
        self._writer = writer
        return True

    # ------------------------------------------------------------------
    def write(self, frame: np.ndarray, moment: datetime | None = None) -> bool:
        if frame is None or frame.size == 0 or self.error:
            return False
        moment = moment or datetime.now()
        if self._writer is None and not self._open(frame):
            return False

        width, height = self._size
        if frame.shape[1] != width or frame.shape[0] != height:
            frame = cv2.resize(frame, (width, height), interpolation=cv2.INTER_LINEAR)

        if self.burn_stamp:
            lines = list(self.extra_lines)
            lines.append(f"Enregistrement — {self.duration:5.1f} s")
            frame = stamp_frame(frame, moment, lines, self.stamp_position, copy=True)

        if frame.ndim == 2:
            frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
        try:
            self._writer.write(frame)
        except Exception as exc:
            self.error = f"Écriture vidéo interrompue : {exc}"
            return False
        self.frames += 1
        return True

    def close(self) -> dict:
        if self._writer is not None:
            self._writer.release()
            self._writer = None
        self.ended = datetime.now()
        return {
            "path": str(self.path),
            "frames": self.frames,
            "duration": round(self.duration, 2),
            "fps": self.fps,
            "size": f"{self._size[0]}x{self._size[1]}",
            "started": self.started.isoformat(timespec="seconds"),
            "ended": (self.ended or datetime.now()).isoformat(timespec="seconds"),
            "error": self.error,
        }

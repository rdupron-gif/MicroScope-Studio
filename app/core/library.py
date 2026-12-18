"""Bibliothèque des captures : rangement par date, métadonnées, commentaires."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from .overlay import stamp_frame
from .imageio import imwrite

PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp"}
VIDEO_EXTENSIONS = {".mp4", ".avi", ".mkv", ".mov"}
KINDS = {"photo": "Photo", "video": "Vidéo", "thermique": "Thermique"}


@dataclass
class MediaItem:
    path: Path
    kind: str
    created: datetime
    meta: dict = field(default_factory=dict)

    @property
    def title(self) -> str:
        return self.path.name

    @property
    def comment(self) -> str:
        return str(self.meta.get("comment") or "")

    @property
    def created_text(self) -> str:
        return self.created.strftime("%d/%m/%Y %H:%M:%S")

    @property
    def kind_label(self) -> str:
        return KINDS.get(self.kind, self.kind)

    @property
    def has_annotation(self) -> bool:
        return bool(self.meta.get("annotee")) or self.path.stem.endswith("_annote")


class CaptureStore:
    """Écrit photos, vidéos et mesures dans un dossier rangé par jour."""

    def __init__(self, root: Path):
        self.root = Path(root)
        try:
            self.root.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    # -------------------------------------------------------------- chemins
    def day_dir(self, moment: datetime | None = None) -> Path:
        moment = moment or datetime.now()
        path = self.root / moment.strftime("%Y-%m-%d")
        path.mkdir(parents=True, exist_ok=True)
        return path

    def unique_path(self, stem: str, extension: str, moment: datetime | None = None) -> Path:
        moment = moment or datetime.now()
        folder = self.day_dir(moment)
        candidate = folder / f"{stem}{extension}"
        counter = 2
        while candidate.exists():
            candidate = folder / f"{stem}_{counter}{extension}"
            counter += 1
        return candidate

    @staticmethod
    def sidecar_path(path: Path) -> Path:
        return path.with_suffix(".json")

    # --------------------------------------------------------------- photos
    def save_photo(
        self,
        frame: np.ndarray,
        meta: dict | None = None,
        moment: datetime | None = None,
        burn_stamp: bool = True,
        stamp_position: str = "bas-gauche",
        quality: int = 95,
        extension: str = ".jpg",
        prefix: str = "micro",
        extra_lines: list[str] | None = None,
    ) -> MediaItem | None:
        if frame is None or frame.size == 0:
            return None
        moment = moment or datetime.now()
        stem = f"{prefix}_{moment.strftime('%Y-%m-%d_%H-%M-%S')}"
        path = self.unique_path(stem, extension, moment)

        image = frame
        if burn_stamp:
            image = stamp_frame(frame, moment, list(extra_lines or []), stamp_position, copy=True)

        params = []
        if path.suffix.lower() in {".jpg", ".jpeg"}:
            params = [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)]
        ok = imwrite(path, image, params)
        if not ok:
            return None

        payload = {
            "kind": prefix,
            "created": moment.isoformat(timespec="seconds"),
            "source_file": path.name,
            "width": int(image.shape[1]),
            "height": int(image.shape[0]),
            "device": "",
            "comment": "",
        }
        payload.update(meta or {})
        self.write_sidecar(path, payload)
        return MediaItem(path=path, kind="photo", created=moment, meta=payload)

    def save_thermal(
        self,
        color_frame: np.ndarray,
        temperature: np.ndarray | None,
        stats: dict | None = None,
        meta: dict | None = None,
        moment: datetime | None = None,
        burn_stamp: bool = True,
        stamp_position: str = "bas-gauche",
        quality: int = 95,
        export_csv: bool = True,
    ) -> MediaItem | None:
        """Enregistre l'image thermique, sa matrice de mesures et ses métadonnées."""
        if color_frame is None or color_frame.size == 0:
            return None
        moment = moment or datetime.now()
        stem = f"therm_{moment.strftime('%Y-%m-%d_%H-%M-%S')}"
        path = self.unique_path(stem, ".png", moment)

        image = color_frame
        if burn_stamp:
            extra = []
            if stats:
                extra.append(f"Min {stats.get('min', 0):.1f}   Max {stats.get('max', 0):.1f}   {stats.get('unit', '°C')}")
            image = stamp_frame(color_frame, moment, extra, stamp_position, copy=True)

        ok = imwrite(path, image, [int(cv2.IMWRITE_PNG_COMPRESSION), 4])
        if not ok:
            return None

        if temperature is not None and export_csv:
            try:
                csv_path = path.with_name(path.stem + "_mesure.csv")
                with csv_path.open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.writer(handle, delimiter=";")
                    writer.writerow([f"# {moments_label(moment)}", "# valeurs en °C"])
                    for row in temperature:
                        writer.writerow([f"{float(value):.2f}" for value in row])
            except OSError:
                pass

        payload = {
            "kind": "thermique",
            "created": moment.isoformat(timespec="seconds"),
            "source_file": path.name,
            "width": int(image.shape[1]),
            "height": int(image.shape[0]),
            "device": "",
            "comment": "",
            "mesures": stats or {},
        }
        payload.update(meta or {})
        self.write_sidecar(path, payload)
        return MediaItem(path=path, kind="thermique", created=moment, meta=payload)

    def save_annotation(self, image: np.ndarray, source: Path, comment: str, shapes: list | None = None) -> MediaItem | None:
        """Enregistre une version annotée d'une photo, sans écraser l'original."""
        if image is None or image.size == 0:
            return None
        target = source.with_name(f"{source.stem}_annote.jpg")
        counter = 2
        while target.exists():
            target = source.with_name(f"{source.stem}_annote_{counter}.jpg")
            counter += 1
        if not imwrite(target, image, [int(cv2.IMWRITE_JPEG_QUALITY), 95]):
            return None
        meta = self.read_meta(source)
        meta.update(
            {
                "kind": "photo",
                "comment": comment,
                "annotee": True,
                "source_originale": source.name,
                "annotations": shapes or [],
                "created": datetime.now().isoformat(timespec="seconds"),
            }
        )
        self.write_sidecar(target, meta)
        return MediaItem(path=target, kind="photo", created=datetime.now(), meta=meta)

    def video_path(self, moment: datetime | None = None, extension: str = ".mp4", prefix: str = "video") -> Path:
        moment = moment or datetime.now()
        stem = f"{prefix}_{moment.strftime('%Y-%m-%d_%H-%M-%S')}"
        return self.unique_path(stem, extension, moment)

    # ----------------------------------------------------------- métadonnées
    def write_sidecar(self, path: Path, payload: dict) -> None:
        try:
            self.sidecar_path(path).write_text(
                json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        except (OSError, TypeError):
            pass

    def read_meta(self, path: Path) -> dict:
        sidecar = self.sidecar_path(path)
        try:
            data = json.loads(sidecar.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def set_comment(self, path: Path, comment: str) -> dict:
        meta = self.read_meta(path)
        meta["comment"] = comment
        meta["comment_updated"] = datetime.now().isoformat(timespec="seconds")
        self.write_sidecar(path, meta)
        return meta

    # ------------------------------------------------------------- inventaire
    def list_items(self, limit: int = 600) -> list[MediaItem]:
        items: list[MediaItem] = []
        if not self.root.exists():
            return items
        for path in self.root.rglob("*"):
            if not path.is_file():
                continue
            suffix = path.suffix.lower()
            if suffix == ".json" or suffix == ".csv":
                continue
            if suffix in PHOTO_EXTENSIONS:
                kind = "thermique" if path.stem.startswith("therm_") else "photo"
            elif suffix in VIDEO_EXTENSIONS:
                kind = "video"
            else:
                continue
            meta = self.read_meta(path)
            created = _parse_created(meta.get("created"), path)
            items.append(MediaItem(path=path, kind=kind, created=created, meta=meta))
        items.sort(key=lambda item: item.created, reverse=True)
        return items[:limit]

    @staticmethod
    def delete(path: Path) -> None:
        for candidate in (path, CaptureStore.sidecar_path(path)):
            try:
                candidate.unlink(missing_ok=True)
            except OSError:
                pass
        csv_path = path.with_name(path.stem + "_mesure.csv")
        try:
            csv_path.unlink(missing_ok=True)
        except OSError:
            pass


def _parse_created(raw: object, path: Path) -> datetime:
    if isinstance(raw, str):
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            pass
    try:
        return datetime.fromtimestamp(path.stat().st_mtime)
    except OSError:
        return datetime.now()


def moments_label(moment: datetime) -> str:
    return moment.strftime("%d/%m/%Y %H:%M:%S")

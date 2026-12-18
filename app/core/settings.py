"""Réglages persistants de l'application.

Les réglages vivent dans %APPDATA%\\MicroScopeStudio\\settings.json.
Les captures vivent par défaut dans %USERPROFILE%\\Pictures\\Microscope.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

APP_NAME = "MicroScope Studio"
APP_VERSION = "1.5.0"
APP_DIR_NAME = "MicroScopeStudio"


def app_data_dir() -> Path:
    """Dossier de configuration de l'application."""
    base = os.environ.get("APPDATA") or str(Path.home())
    path = Path(base) / APP_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_capture_dir() -> Path:
    """Dossier d'enregistrement par défaut : Images\\Microscope."""
    return Path.home() / "Pictures" / "Microscope"


DEFAULTS: dict[str, Any] = {
    # Stockage
    "capture_dir": str(default_capture_dir()),
    "photo_format": "jpg",          # jpg | png
    "photo_quality": 95,
    # Microscope
    "microscope_index": -1,
    "microscope_width": 1280,
    "microscope_height": 720,
    "microscope_fps": 30,
    "microscope_name": "",
    # Caméra thermique
    "thermal_enabled": True,
    "thermal_index": -1,
    "thermal_name": "",
    "thermal_backend": "Media Foundation",  # backend qui a effectivement ouvert la caméra
    "thermal_stack": "auto",                # flux empilé : auto | haut | bas | entier
    "thermal_rotation": 0,                  # 0 | 90 | 180 | 270
    "thermal_enhance": False,               # contraste local (CLAHE)
    "thermal_autodetect": True,             # laisser l'application retrouver la thermique
    "thermal_width": 0,
    "thermal_height": 0,
    "thermal_encoding": "auto",      # auto | y16_centikelvin | y16_div64 | y8 | bgr
    "thermal_scale": 0.0,            # 0 = inconnu, la calibration prend le relais
    "thermal_offset": 0.0,
    "thermal_palette": "ironbow",
    "thermal_min": 15.0,
    "thermal_max": 120.0,
    "thermal_auto_range": True,
    "thermal_emissivity": 1.0,
    "thermal_profiles": {},          # {clé_périphérique: {a, b, points, calibrated}}
    # Horodatage
    "burn_timestamp_photo": True,
    "burn_timestamp_video": True,
    "stamp_position": "bas-gauche",  # bas-gauche | bas-droite | haut-gauche | haut-droite
    # Vidéo
    "video_fps": 20,
    "video_fourcc": "mp4v",
    # Interface
    "theme": "sombre",              # sombre | clair
    "show_thermal_panel": True,
    "window_geometry": "",
    "fullscreen": False,
}


class Settings:
    """Petit conteneur JSON typé, tolérant aux erreurs de fichier."""

    def __init__(self, path: Path | None = None):
        self.path = path or (app_data_dir() / "settings.json")
        self.data: dict[str, Any] = dict(DEFAULTS)
        self.load()

    # ------------------------------------------------------------------ IO
    def load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        for key, value in raw.items():
            if key in DEFAULTS:
                self.data[key] = value
            elif key == "thermal_profiles" and isinstance(value, dict):
                self.data[key] = value

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        except OSError:
            pass

    # -------------------------------------------------------------- accès
    def __getitem__(self, key: str) -> Any:
        return self.data.get(key, DEFAULTS.get(key))

    def __setitem__(self, key: str, value: Any) -> None:
        self.data[key] = value

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def update(self, **kwargs: Any) -> None:
        self.data.update(kwargs)

    # ------------------------------------------------------- thermique
    def thermal_profile(self, device_key: str) -> dict[str, Any]:
        profiles = self.data.setdefault("thermal_profiles", {})
        profile = profiles.get(device_key)
        if not isinstance(profile, dict):
            profile = {"a": 0.0, "b": 0.0, "points": [], "calibrated": False}
            profiles[device_key] = profile
        return profile

    def set_thermal_profile(self, device_key: str, **values: Any) -> None:
        profile = self.thermal_profile(device_key)
        profile.update(values)

    @property
    def capture_dir(self) -> Path:
        path = Path(str(self["capture_dir"]))
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError:
            path = default_capture_dir()
            path.mkdir(parents=True, exist_ok=True)
            self.data["capture_dir"] = str(path)
        return path

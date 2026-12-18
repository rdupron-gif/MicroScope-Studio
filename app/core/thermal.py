"""Chaîne de traitement de la caméra thermique.

Une caméra thermique UVC bon marché n'expose pas une API : elle diffuse une
image dont les valeurs de pixels encodent la mesure. Trois familles existent :

* **Y16** : 16 bits par pixel, valeurs déjà en kelvin (x100 ou x64) ;
* **8 bits** : luminance 0-255 proportionnelle au rayonnement, sans échelle
  absolue (une calibration deux points est nécessaire) ;
* **YUY2 packagé** : le poids fort de la mesure est glissé dans la chrominance.

Le module gère les trois, propose une calibration linéaire par appareil, et
sait retomber proprement sur un affichage « niveau » quand aucune échelle
absolue n'est disponible.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import datetime

import cv2
import numpy as np
from PySide6.QtCore import QThread, Signal

from .devices import BACKENDS, DEFAULT_BACKEND, open_capture
from .discovery import signature_of

# ---------------------------------------------------------------------------
# Palettes thermiques
# ---------------------------------------------------------------------------

_PALETTE_POINTS: dict[str, list[tuple[float, tuple[int, int, int]]]] = {
    # points de contrôle (position 0-1, couleur RGB)
    "ironbow": [
        (0.00, (0, 0, 10)),
        (0.15, (30, 0, 80)),
        (0.32, (80, 0, 140)),
        (0.50, (140, 20, 130)),
        (0.66, (195, 60, 60)),
        (0.80, (235, 120, 20)),
        (0.92, (255, 200, 40)),
        (1.00, (255, 255, 210)),
    ],
    "arc-en-ciel": [
        (0.00, (10, 10, 70)),
        (0.20, (0, 90, 200)),
        (0.40, (0, 200, 190)),
        (0.60, (90, 220, 60)),
        (0.80, (250, 210, 30)),
        (1.00, (250, 40, 30)),
    ],
    "blanc-chaud": [
        (0.00, (0, 0, 0)),
        (1.00, (255, 255, 255)),
    ],
    "noir-chaud": [
        (0.00, (255, 255, 255)),
        (1.00, (0, 0, 0)),
    ],
    "arctique": [
        (0.00, (0, 0, 60)),
        (0.35, (0, 90, 190)),
        (0.65, (90, 200, 230)),
        (0.85, (200, 240, 250)),
        (1.00, (255, 255, 255)),
    ],
    "lave": [
        (0.00, (10, 0, 0)),
        (0.35, (140, 20, 0)),
        (0.65, (230, 90, 0)),
        (0.85, (255, 190, 40)),
        (1.00, (255, 255, 220)),
    ],
}

PALETTES = list(_PALETTE_POINTS.keys())

PALETTE_LABELS = {
    "ironbow": "Ironbow",
    "arc-en-ciel": "Arc-en-ciel",
    "blanc-chaud": "Blanc chaud",
    "noir-chaud": "Noir chaud",
    "arctique": "Arctique",
    "lave": "Lave",
}


def palette_label(name: str) -> str:
    return PALETTE_LABELS.get(name, name)


def palette_lut(name: str) -> np.ndarray:
    """Table de conversion 256 couleurs en BGR (pour OpenCV / Qt)."""
    points = _PALETTE_POINTS.get(name) or _PALETTE_POINTS["ironbow"]
    positions = np.array([p[0] for p in points]) * 255.0
    channels = []
    for channel in range(3):
        values = np.array([p[1][channel] for p in points], dtype=float)
        channels.append(np.interp(np.arange(256), positions, values))
    rgb = np.stack(channels, axis=1).clip(0, 255).astype(np.uint8)
    return rgb[:, ::-1].copy()  # RGB -> BGR


_LUT_CACHE: dict[str, np.ndarray] = {}


def _lut(name: str) -> np.ndarray:
    if name not in _LUT_CACHE:
        _LUT_CACHE[name] = palette_lut(name)
    return _LUT_CACHE[name]


def colorize(levels: np.ndarray, vmin: float, vmax: float, palette: str = "ironbow") -> np.ndarray:
    """Convertit une matrice de valeurs en image BGR colorisée."""
    if levels is None or levels.size == 0:
        return np.zeros((2, 2, 3), np.uint8)
    vmax = float(vmax)
    vmin = float(vmin)
    if not np.isfinite(vmin) or not np.isfinite(vmax) or vmax <= vmin:
        vmin, vmax = float(np.min(levels)), float(np.max(levels)) or 1.0
        if vmax <= vmin:
            vmax = vmin + 1.0
    scale = 255.0 / (vmax - vmin)
    indices = np.clip((levels.astype(np.float32) - vmin) * scale, 0, 255).astype(np.uint8)
    return _lut(palette)[indices]


# ---------------------------------------------------------------------------
# Encodages
# ---------------------------------------------------------------------------

ENCODINGS: list[tuple[str, str]] = [
    ("auto", "Automatique"),
    ("packed_div64", "Flux empilé YUY2 — kelvin ×64 (KIPRIM MT160…)"),
    ("packed_centikelvin", "Flux empilé YUY2 — centi-kelvin"),
    ("y16_centikelvin", "Y16 — centi-kelvin (T = v/100 - 273.15)"),
    ("y16_div64", "Y16 — kelvin x64 (T = v/64 - 273.15)"),
    ("y16_linear", "Y16 — linéaire calibré (T = a·v + b)"),
    ("yuyv16", "YUY2 — 16 bits répartis (octet bas + octet haut)"),
    ("y8", "8 bits — niveau calibré (T = a·v + b)"),
]
ENCODING_CODES = [code for code, _ in ENCODINGS]

ENCODING_SHORT = {
    "auto": "auto",
    "packed_div64": "empilé · K×64",
    "packed_centikelvin": "empilé · K×100",
    "y16_centikelvin": "Y16 · K×100",
    "y16_div64": "Y16 · K×64",
    "y16_linear": "Y16 · calibré",
    "yuyv16": "YUY2 · 16 bits",
    "y8": "8 bits",
}


def encoding_short(code: str) -> str:
    return ENCODING_SHORT.get(code, code)


@dataclass
class ThermalProfile:
    """Loi de conversion niveau brut -> °C pour un appareil donné."""

    a: float = 0.0
    b: float = 0.0
    calibrated: bool = False
    points: list = field(default_factory=list)

    def apply(self, values: np.ndarray) -> np.ndarray:
        return values.astype(np.float32) * np.float32(self.a) + np.float32(self.b)

    @property
    def valid(self) -> bool:
        return self.calibrated and self.a != 0.0


def fit_linear(points: list[list[float]] | list[tuple[float, float]]) -> tuple[float, float] | None:
    """Régression linéaire sur des couples (niveau, température)."""
    clean = [(float(x), float(y)) for x, y in points if x is not None and y is not None]
    if len(clean) < 2:
        return None
    xs = np.array([p[0] for p in clean], dtype=float)
    ys = np.array([p[1] for p in clean], dtype=float)
    if np.ptp(xs) < 1e-6:
        return None
    a, b = np.polyfit(xs, ys, 1)
    return float(a), float(b)


def apply_emissivity(temps: np.ndarray, emissivity: float, ambient_c: float = 20.0) -> np.ndarray:
    """Correction d'émissivité (inversion radiance, approximation corps gris)."""
    if temps is None or temps.size == 0:
        return temps
    emissivity = float(np.clip(emissivity, 0.05, 1.0))
    if emissivity >= 0.995:
        return temps
    tk = temps.astype(np.float32) + 273.15
    ta = np.float32(ambient_c + 273.15)
    radiance = np.maximum(tk**4 - (1.0 - emissivity) * ta**4, 1e-3)
    corrected = np.power(radiance / emissivity, 0.25) - 273.15
    return corrected.astype(np.float32)


def rotate_levels(values: np.ndarray, degrees: int) -> np.ndarray:
    """Fait pivoter une matrice de mesures (0, 90, 180 ou 270 degrés)."""
    degrees = int(degrees) % 360
    if degrees == 90:
        return cv2.rotate(values, cv2.ROTATE_90_CLOCKWISE)
    if degrees == 180:
        return cv2.rotate(values, cv2.ROTATE_180)
    if degrees == 270:
        return cv2.rotate(values, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return values


def enhance_levels(values: np.ndarray) -> np.ndarray:
    """Renforce le contraste local (CLAHE) d'une image de niveaux.

    Utile quand un pilote livre un flux déjà converti : la dynamique est
    écrasée et les détails se distinguent mal.
    """
    if values is None or values.size == 0:
        return values
    low = float(np.min(values))
    high = float(np.max(values))
    if high - low < 1e-6:
        return values
    normalized = ((values - low) / (high - low) * 255.0).clip(0, 255).astype(np.uint8)
    clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
    boosted = clahe.apply(normalized).astype(np.float32)
    return boosted / 255.0 * (high - low) + low


@dataclass
class ThermalFrame:
    image: np.ndarray                     # image colorisée BGR prête à l'affichage
    values: np.ndarray | None             # matrice de températures (°C) ou de niveaux
    encoding: str
    unit: str                             # "°C" ou "niveau"
    calibrated: bool
    vmin: float
    vmax: float
    stats: dict = field(default_factory=dict)
    moment: datetime = field(default_factory=datetime.now)
    levels: np.ndarray | None = None      # niveaux bruts (pour la calibration)


def stack_halves(gray: np.ndarray, mode: str = "auto") -> tuple[np.ndarray, str]:
    """Découpe un flux « empilé » et garde une seule moitié.

    Certains modules diffusent une trame de 160x240 alors que l'image utile fait
    160x120 : l'autre moitié contient le tampon de mesure brut (ou du bourrage).
    L'afficher donne une image coupée en deux, deux fois trop haute.

    ``mode`` : ``auto`` (garde la moitié qui ressemble le plus à une image),
    ``haut``, ``bas`` ou ``entier`` (aucun recadrage).
    """
    height, width = gray.shape[:2]
    if mode == "entier" or height < 8 or height % 2 or height * 2 != width * 3:
        return gray, ""
    half = height // 2
    top = gray[:half]
    bottom = gray[half:]
    if mode == "haut":
        return top, "moitié haute"
    if mode == "bas":
        return bottom, "moitié basse"

    def structure(block: np.ndarray) -> float:
        """Une vraie image a des contours ; un tampon brut ou un aplat n'en a pas."""
        return float(cv2.Laplacian(block, cv2.CV_32F).var())

    top_score, bottom_score = structure(top), structure(bottom)
    if bottom_score >= top_score * 1.5:
        return bottom, "moitié basse"
    return top, "moitié haute"


def frame_levels(frame: np.ndarray, stack: str = "auto") -> tuple[np.ndarray, str]:
    """Extrait la matrice numérique exploitable d'une trame brute OpenCV."""
    if frame is None or frame.size == 0:
        return np.zeros((1, 1), np.float32), "vide"

    if frame.dtype == np.uint16:
        if frame.ndim == 3:
            frame = frame[:, :, 0]
        return frame.astype(np.float32), "y16"

    # Tampon brut renvoyé par Media Foundation pour un flux YUY2 non converti :
    # une seule ligne de N octets (160 px x 2 octets x 240 lignes pour le MT160).
    if frame.dtype == np.uint8 and frame.ndim == 2 and frame.shape[0] == 1 and frame.shape[1] >= 320:
        return decode_packed_buffer(frame.reshape(-1))

    if frame.ndim == 3 and frame.shape[2] == 2:
        # YUY2 rendu en paires : colonnes paires = Y (octet bas), impaires = chrominance
        height, width = frame.shape[:2]
        raw = frame.reshape(height, width * 2).astype(np.uint32)
        low = raw[:, 0::2]
        high = raw[:, 1::2]
        block = (low | (high << 8)).astype(np.uint16)
        # Modules empilés : la moitié du tampon est du bourrage, on l'écarte.
        if height % 2 == 0 and height >= 4:
            half = height // 2
            top_padding = _is_padding(block[:half])
            bottom_padding = _is_padding(block[half:])
            if top_padding != bottom_padding:
                useful = block[half:] if top_padding else block[:half]
                return useful.astype(np.float32), "packed"
        return block.astype(np.float32), "yuyv16"

    if frame.ndim == 3 and frame.shape[2] in (3, 4):
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY if frame.shape[2] == 3 else cv2.COLOR_BGRA2GRAY)
        useful, _where = stack_halves(gray, stack)
        return useful.astype(np.float32), "y8"

    return frame.astype(np.float32), "y8"


def _is_padding(block: np.ndarray) -> bool:
    """Une moitié de bourrage garde ses octets hauts à 0x80 (chroma neutre)."""
    if block is None or block.size == 0:
        return True
    high = (block >> 8).astype(np.uint8)
    return int(np.unique(high).size) == 1 and int(high.flat[0]) == 0x80


def decode_packed_buffer(buffer: np.ndarray) -> tuple[np.ndarray, str]:
    """Décode un tampon YUY2 compacté qui transporte des mesures 16 bits.

    Plusieurs modules bas coût (KIPRIM MT160, clones InfiRay) diffusent un flux
    UVC annoncé « YUY2 160x240 » qui contient en réalité une image de 160x120
    mesures 16 bits petit-boutistes : l'octet bas occupe la luminance, l'octet
    haut la chrominance, et la seconde moitié du tampon est laissée noire.

    On relit donc le tampon en uint16, puis on garde la moitié qui porte
    réellement une image (l'autre vaut uniformément 0x8000, soit Y=0 / U=V=128).
    """
    flat = np.ascontiguousarray(buffer).reshape(-1)
    if flat.size % 320 != 0:
        return flat.astype(np.float32), "y8"

    rows = flat.size // 320
    values = flat.view(np.uint16).reshape(rows, 160)
    if rows >= 4 and rows % 2 == 0:
        half = rows // 2
        top, bottom = values[:half], values[half:]
        top_padding = _is_padding(top)
        bottom_padding = _is_padding(bottom)
        if top_padding and not bottom_padding:
            return bottom.astype(np.float32), "packed"
        if bottom_padding and not top_padding:
            return top.astype(np.float32), "packed"
        if top_padding and bottom_padding:
            # démarrage du capteur : on garde la géométrie de l'image utile
            return bottom.astype(np.float32), "packed"
    return values.astype(np.float32), "packed"


def decode_temperature(levels: np.ndarray, kind: str, encoding: str, profile: ThermalProfile) -> tuple[np.ndarray, str, bool]:
    """Convertit des niveaux bruts en °C selon l'encodage choisi.

    Renvoie (valeurs, unité, calibré).
    """
    encoding = encoding if encoding in ENCODING_CODES else "auto"

    # 1. encodage effectif
    if encoding == "auto":
        if kind == "packed":
            # les modules qui compactent la mesure en 16 bits le font en kelvin x64
            encoding = "packed_div64"
        elif kind == "y16":
            median = float(np.median(levels))
            candidates = {
                "y16_centikelvin": median * 0.01 - 273.15,
                "y16_div64": median / 64.0 - 273.15,
            }
            plausible = {key: value for key, value in candidates.items() if -30.0 <= value <= 200.0}
            if "y16_centikelvin" in plausible:
                encoding = "y16_centikelvin"
            elif "y16_div64" in plausible:
                encoding = "y16_div64"
            elif profile.valid:
                encoding = "y16_linear"
            else:
                encoding = "y16_centikelvin"
        elif kind == "yuyv16":
            encoding = "y16_linear" if profile.valid else "yuyv16"
        else:
            encoding = "y8"

    # 2. flux empilé (YUY2 compactant des mesures 16 bits)
    if encoding in ("packed_div64", "packed_centikelvin"):
        if kind == "packed":
            if encoding == "packed_div64":
                return levels * np.float32(1.0 / 64.0) - np.float32(273.15), "°C", True
            return levels * np.float32(0.01) - np.float32(273.15), "°C", True
        if profile.valid:
            return profile.apply(levels), "°C", True
        return levels, "niveau", False

    # 3. Y16 radiométrique
    if encoding == "y16_centikelvin" and kind == "y16":
        return levels * np.float32(0.01) - np.float32(273.15), "°C", True
    if encoding == "y16_div64" and kind == "y16":
        return levels * np.float32(1.0 / 64.0) - np.float32(273.15), "°C", True
    if encoding == "y16_linear" and profile.valid:
        return profile.apply(levels), "°C", True

    # 4. YUY2 avec mesure répartie sur deux octets
    if encoding == "yuyv16" and kind == "yuyv16":
        if profile.valid:
            return profile.apply(levels), "°C", True
        guess = levels / np.float32(64.0) - np.float32(273.15)
        if float(np.median(guess)) > -20.0:
            return guess, "°C", False
        return levels, "niveau", False

    # 5. huit bits, ou repli quand rien ne correspond
    if profile.valid:
        return profile.apply(levels), "°C", True
    return levels, "niveau", False


def matrix_stats(values: np.ndarray, unit: str) -> dict:
    if values is None or values.size == 0:
        return {"min": 0.0, "max": 0.0, "mean": 0.0, "center": 0.0, "min_pos": (0, 0), "max_pos": (0, 0), "unit": unit}
    height, width = values.shape[:2]
    min_val = float(np.min(values))
    max_val = float(np.max(values))
    min_y, min_x = np.unravel_index(int(np.argmin(values)), values.shape)
    max_y, max_x = np.unravel_index(int(np.argmax(values)), values.shape)
    return {
        "min": min_val,
        "max": max_val,
        "mean": float(np.mean(values)),
        "center": float(values[height // 2, width // 2]),
        "min_pos": (int(min_x), int(min_y)),
        "max_pos": (int(max_x), int(max_y)),
        "unit": unit,
    }


def box_mean(values: np.ndarray, cx: int, cy: int, radius: int = 4) -> float:
    if values is None or values.size == 0:
        return 0.0
    height, width = values.shape[:2]
    x0, x1 = max(0, cx - radius), min(width, cx + radius + 1)
    y0, y1 = max(0, cy - radius), min(height, cy + radius + 1)
    if x0 >= x1 or y0 >= y1:
        return 0.0
    return float(np.mean(values[y0:y1, x0:x1]))


# ---------------------------------------------------------------------------
# Thread de capture thermique
# ---------------------------------------------------------------------------

@dataclass
class ThermalSettings:
    index: int = -1
    width: int = 0
    height: int = 0
    backend: str = DEFAULT_BACKEND
    encoding: str = "auto"
    palette: str = "ironbow"
    vmin: float = 15.0
    vmax: float = 120.0
    auto_range: bool = True
    emissivity: float = 1.0
    profile: ThermalProfile = field(default_factory=ThermalProfile)
    #: Couples (index, backend) à essayer, dans l'ordre. Le dernier champ indique
    #: si la trame doit obligatoirement porter une mesure (recherche automatique).
    candidates: list[tuple[int, str, bool]] = field(default_factory=list)
    #: recadrage d'un flux empilé : auto | haut | bas | entier
    stack: str = "auto"
    #: rotation appliquée à l'image (0, 90, 180, 270)
    rotation: int = 0
    #: renforcement du contraste local
    enhance: bool = False
    #: N'accepte que les flux reconnus comme thermiques (aucun repli).
    strict: bool = False


@dataclass(frozen=True)
class Attempt:
    """Une façon d'ouvrir une caméra : index, backend, format, conversion."""

    index: int
    backend: str
    verified: bool = False
    convert: bool | None = False
    fourcc: str | None = None
    width: int = 0
    height: int = 0


def thermal_attempts(options: ThermalSettings) -> list[Attempt]:
    """Façons d'ouvrir la caméra, dans l'ordre où elles ont le plus de chances.

    Les premières tentatives portent sur la caméra choisie par l'utilisateur :
    d'abord le réglage qui a déjà fonctionné, puis le même flux demandé
    explicitement en **YUY2 non compressé** — beaucoup de modules annoncent
    aussi du MJPG, et un pilote qui négocie du MJPG livre une image convertie
    dans laquelle la mesure 16 bits est détruite. Les tentatives marquées
    « vérifiées » explorent ensuite les autres périphériques : sur un PC où
    DirectShow et Media Foundation ne numérotent pas les caméras dans le même
    ordre, c'est ce qui retrouve la thermique.
    """
    index = options.index
    pairs: list[Attempt] = []
    if index >= 0:
        pairs.append(Attempt(index, options.backend, convert=False))
        pairs.append(Attempt(index, "Media Foundation", convert=False))
        pairs.append(Attempt(index, "DirectShow", convert=False))
        pairs.append(Attempt(index, "Media Foundation", convert=False, fourcc="YUY2"))
        pairs.append(Attempt(index, "DirectShow", convert=False, fourcc="YUY2"))
        pairs.append(Attempt(index, "Media Foundation", convert=False, fourcc="YUY2", width=160, height=240))
        if not options.strict:
            pairs.append(Attempt(index, options.backend, convert=None))
            pairs.append(Attempt(index, "Media Foundation", convert=None))
    for candidate in options.candidates:
        pairs.append(Attempt(candidate[0], candidate[1], verified=bool(candidate[2]), convert=False))
    seen: set[tuple[int, str, bool | None, str | None, int, int]] = set()
    ordered: list[Attempt] = []
    for item in pairs:
        key = (item.index, item.backend, item.convert, item.fourcc, item.width, item.height)
        if item.index < 0 or item.backend not in BACKENDS or key in seen:
            continue
        seen.add(key)
        ordered.append(item)
    if options.strict:
        ordered = [item for item in ordered if item.verified]
    return ordered


class ThermalWorker(QThread):
    frame_ready = Signal(object)     # ThermalFrame
    opened = Signal(str)
    failed = Signal(str)
    closed = Signal()
    probing = Signal(str)            # message d'avancement de la recherche

    def __init__(self, options: ThermalSettings, parent=None):
        super().__init__(parent)
        self.options = options
        self._lock = threading.Lock()
        self._running = False
        self._latest: ThermalFrame | None = None
        self._summary = ""
        self._raw_shape = ""
        self._valid_seen = False
        self._started = time.time()
        self.active_index = options.index
        self.active_backend = options.backend
        self.signature_text = ""
        self._stop_requested = False
        #: journal des essais, repris dans le rapport de diagnostic
        self.notes: list[str] = []
        #: un flux converti par le pilote a été vu (mesure perdue)
        self.converted_seen = False
        #: la caméra retenue transporte-t-elle vraiment une mesure ?
        self.thermal_ok = False

    # ------------------------------------------------------------- contrôle
    def update_display(self, **kwargs) -> None:
        with self._lock:
            for key in ("palette", "vmin", "vmax", "auto_range", "emissivity", "stack",
                        "rotation", "enhance"):
                if key in kwargs and kwargs[key] is not None:
                    setattr(self.options, key, kwargs[key])

    def update_profile(self, profile: ThermalProfile) -> None:
        with self._lock:
            self.options.profile = profile

    def update_encoding(self, encoding: str) -> None:
        with self._lock:
            self.options.encoding = encoding

    def latest(self) -> ThermalFrame | None:
        with self._lock:
            return self._latest

    def stop(self) -> None:
        self._running = False
        self._stop_requested = True
        if self.isRunning():
            self.wait(2500)

    @property
    def raw_shape(self) -> str:
        return self._raw_shape

    # ------------------------------------------------------------------ run
    def _attempts(self) -> list[Attempt]:
        return thermal_attempts(self.options)

    def _first_frame(self, cap, patience: float = 4.0):
        """Lit la première trame utile, en laissant au pilote le temps de démarrer.

        Une seule lecture ne suffit pas : Media Foundation renvoie souvent deux
        ou trois échecs avant la première image, et le MT160 reste muet environ
        3 secondes (obturateur interne). On réessaie donc jusqu'à ``patience``,
        en signalant l'attente pour que le chien de garde ne crie pas.
        """
        deadline = time.time() + max(0.2, patience)
        last_notice = 0.0
        while time.time() < deadline:
            if self._stopping():
                return None
            ok, frame = cap.read()
            if ok and frame is not None and getattr(frame, "size", 0):
                return frame
            if time.time() - last_notice > 1.0:
                last_notice = time.time()
                self.probing.emit("Attente de la première image…")
            time.sleep(0.05)
        return None

    def _open(self):
        """Ouvre la première caméra qui répond, en préférant une vraie thermique."""
        fallback: Attempt | None = None
        for attempt in self._attempts():
            if self._stopping():
                break
            index, backend = attempt.index, attempt.backend
            details = f"{'YUY2' if attempt.fourcc else 'auto'}" + (
                f" {attempt.width}x{attempt.height}" if attempt.width else ""
            )
            self.probing.emit(f"Essai caméra {index} · {backend} · {details}…")
            cap = open_capture(
                index,
                attempt.width or self.options.width,
                attempt.height or self.options.height,
                0,
                backend,
                convert_rgb=attempt.convert,
                fourcc=attempt.fourcc,
            )
            if cap is None:
                self.notes.append(f"{index} · {backend} · {details} : ouverture impossible")
                continue
            frame = self._first_frame(cap)
            if frame is None:
                self.notes.append(f"{index} · {backend} · {details} : aucune image")
                cap.release()
                continue
            came_from = signature_of(frame)
            self.notes.append(f"{index} · {backend} · {details} : {came_from.text}")
            if came_from.thermal:
                self.active_index = index
                self.active_backend = backend
                self.signature_text = came_from.text
                self.thermal_ok = True
                return cap, frame, backend, index
            cap.release()
            if came_from.kind == "converti":
                self.converted_seen = True
            if attempt.verified or came_from.kind == "converti":
                # Un flux converti par le pilote n'est pas une solution de
                # repli : il afficherait une image coupée en deux avec des
                # « niveaux » qui ne veulent rien dire.
                continue
            # Périphérique qui répond mais ne transporte pas de mesure : on le
            # garde en réserve et on continue à chercher mieux.
            if fallback is None:
                fallback = attempt
        if fallback is not None and not self.options.strict:
            cap = open_capture(
                fallback.index,
                fallback.width or self.options.width,
                fallback.height or self.options.height,
                0,
                fallback.backend,
                convert_rgb=fallback.convert,
                fourcc=fallback.fourcc,
            )
            if cap is not None:
                frame = self._first_frame(cap)
                if frame is not None:
                    self.active_index = fallback.index
                    self.active_backend = fallback.backend
                    self.signature_text = signature_of(frame).text
                    return cap, frame, fallback.backend, fallback.index
                cap.release()
        return None, None, "", -1

    def _stopping(self) -> bool:
        return getattr(self, "_stop_requested", False)

    def run(self) -> None:
        cap, first, backend, index = self._open()
        if cap is None:
            if not self._stop_requested:
                if self.converted_seen:
                    detail = (
                        "Le pilote livre le flux déjà converti en couleurs (image "
                        "coupée en deux) : la mesure 16 bits est perdue. "
                    )
                else:
                    detail = "Aucune caméra branchée ne transmet de mesure. "
                self.failed.emit(
                    "Caméra thermique injoignable.\n"
                    + detail
                    + "Essayez « Rechercher la caméra thermique » dans le menu Caméra, "
                    "puis transmettez le rapport automatique."
                )
            return
        if index >= 0:
            self.options.index = index
        self.options.backend = backend
        self._raw_shape = _describe(first)
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        self._summary = f"Thermique — {_describe(first)} ({backend}, caméra {index})"
        self.opened.emit(self._summary)

        self._running = True
        frame = first
        missing = 0
        throttle_until = 0.0

        while self._running:
            if frame is None:
                ok, frame = cap.read()
                if not ok or frame is None:
                    missing += 1
                    if missing > 60:
                        self.failed.emit("Flux thermique interrompu.")
                        break
                    self.msleep(15)
                    continue
                missing = 0

            try:
                self._process(frame)
            except Exception as exc:  # on ne tue pas le flux pour une trame bizarre
                self.failed.emit(f"Erreur de décodage thermique : {exc}")
                break
            frame = None

            # la thermique tourne souvent à 25 Hz : on laisse respirer le CPU
            throttle_until = time.time() + 1.0 / 30.0
            while self._running and time.time() < throttle_until:
                self.msleep(4)
            if not self._running:
                break
            ok, frame = cap.read()
            if not ok:
                frame = None
                missing += 1

        cap.release()
        self._running = False
        self.closed.emit()

    # -------------------------------------------------------------- analyse
    def _process(self, frame: np.ndarray) -> None:
        levels, kind = frame_levels(frame, self.options.stack)
        with self._lock:
            options = self.options
            encoding = options.encoding
            palette = options.palette
            vmin = float(options.vmin)
            vmax = float(options.vmax)
            auto_range = bool(options.auto_range)
            emissivity = float(options.emissivity)
            profile = options.profile
            rotation = int(options.rotation)
            enhance = bool(options.enhance)

        values, unit, calibrated = decode_temperature(levels, kind, encoding, profile)

        # Démarrage du capteur : l'obturateur interne impose des trames uniformes
        # pendant quelques secondes. On garde la dernière image valable plutôt que
        # d'afficher un aplat à -273 °C.
        spread = float(np.ptp(values)) if values.size else 0.0
        warming = spread < 0.35
        if warming:
            # pendant l'obturateur interne on ne publie rien : l'écran garde le
            # message de démarrage. Passé 8 s, on affiche quand même (objectif bouché).
            if self._valid_seen or (time.time() - self._started) < 8.0:
                return
        else:
            self._valid_seen = True

        if unit == "°C":
            values = apply_emissivity(values, emissivity)
            if not np.all(np.isfinite(values)):
                values = np.nan_to_num(values, nan=0.0, posinf=0.0, neginf=0.0)

        # Rotation demandée : on tourne les mesures avant tout calcul, pour que
        # le curseur, les marqueurs et les statistiques restent cohérents.
        values = rotate_levels(values, rotation)

        if enhance:
            values = enhance_levels(values)

        if auto_range and values.size:
            low = float(np.percentile(values, 1.0))
            high = float(np.percentile(values, 99.0))
            spread = max(high - low, 1e-3)
            vmin, vmax = low - spread * 0.05, high + spread * 0.05

        image = colorize(values, vmin, vmax, palette)
        stats = matrix_stats(values, unit)
        stats.update({"kind": kind, "encoding": encoding, "calibrated": calibrated, "warming": warming})
        frame_out = ThermalFrame(
            image=image,
            values=values,
            encoding=encoding,
            unit=unit,
            calibrated=calibrated,
            vmin=vmin,
            vmax=vmax,
            stats=stats,
            moment=datetime.now(),
            levels=levels,
        )
        with self._lock:
            self._latest = frame_out
        self.frame_ready.emit(frame_out)


def _describe(frame: np.ndarray) -> str:
    if frame is None:
        return "flux vide"
    if frame.ndim == 2:
        return f"{frame.shape[1]}x{frame.shape[0]} · {frame.dtype.name} · 1 canal"
    return f"{frame.shape[1]}x{frame.shape[0]} · {frame.dtype.name} · {frame.shape[2]} canaux"


# ---------------------------------------------------------------------------
# Diagnostic : comprendre ce que diffuse réellement l'appareil
# ---------------------------------------------------------------------------

def diagnose_device(index: int, backend: str = DEFAULT_BACKEND, sample_count: int = 12) -> dict:
    """Ouvre l'appareil en brut et décrit précisément le flux reçu.

    Sert à identifier le format d'une caméra inconnue (températures comprises).
    """
    report: dict = {"index": index, "backend": backend, "attempts": [], "frames": []}
    for attempt_backend in (backend, "Media Foundation", "DirectShow"):
        if attempt_backend not in BACKENDS:
            continue
        cap = open_capture(index, 0, 0, 0, attempt_backend, convert_rgb=False, fourcc=None)
        if cap is None:
            report["attempts"].append({"backend": attempt_backend, "convert_rgb": False, "ouverture": "échec"})
            continue
        samples = []
        deadline = time.time() + 3.0
        while len(samples) < sample_count and time.time() < deadline:
            ok, frame = cap.read()
            if not ok or frame is None:
                time.sleep(0.05)
                continue
            samples.append(frame)
        cap.release()
        if not samples:
            report["attempts"].append({"backend": attempt_backend, "convert_rgb": False, "ouverture": "ok mais aucune trame"})
            continue

        frame = samples[-1]
        levels, kind = frame_levels(frame)
        info = {
            "backend": attempt_backend,
            "convert_rgb": False,
            "description": _describe(frame),
            "forme": list(frame.shape),
            "dtype": frame.dtype.name,
            "type_detecte": kind,
            "min": float(np.min(levels)),
            "max": float(np.max(levels)),
            "mediane": float(np.median(levels)),
            "moyenne": float(np.mean(levels)),
            "ecart_type": float(np.std(levels)),
            "interprétations": _interpret(levels, kind),
            "trames": [sample.copy() for sample in samples[-4:]],
        }
        report["attempts"].append(info)
        report["frames"] = info["trames"]
        report["kind"] = kind
        report["nb_tentatives_reussies"] = report.get("nb_tentatives_reussies", 0) + 1
        if report.get("nb_tentatives_reussies", 0) >= 2:
            break
    return report


def _interpret(levels: np.ndarray, kind: str) -> list[str]:
    """Propose une lecture des valeurs observées."""
    notes: list[str] = []
    if kind == "y16":
        median = float(np.median(levels))
        centi = median * 0.01 - 273.15
        div64 = median / 64.0 - 273.15
        notes.append(f"centi-kelvin → {centi:.1f} °C")
        notes.append(f"kelvin x64 → {div64:.1f} °C")
        if 1000 <= median <= 40000:
            notes.append("plage compatible avec un encodage Kelvin (Y16 radiométrique)")
        else:
            notes.append("valeurs inhabituelles pour du Kelvin : probable brut non linéaire")
    elif kind == "yuyv16":
        notes.append("flux YUY2 : la mesure semble répartie sur deux octets")
        notes.append(f"niveau médian reconstruit : {float(np.median(levels)):.0f}")
    else:
        notes.append("flux 8 bits : pas d'échelle absolue sans calibration deux points")
        notes.append(f"niveaux observés de {float(np.min(levels)):.0f} à {float(np.max(levels)):.0f}")
        if float(np.max(levels)) - float(np.min(levels)) < 2:
            notes.append("image quasi uniforme : cache peut-être encore fermé ou objectif obturé")
    return notes

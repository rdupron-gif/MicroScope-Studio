"""Reconnaissance des caméras par ce qu'elles diffusent, pas par leur numéro.

Un nom Windows ne suffit pas : beaucoup de modules bon marché s'appellent tous
« USB Camera ». Surtout, l'ordre des index change d'un PC à l'autre *et d'un
backend à l'autre* : DirectShow et Media Foundation numérotent leurs
périphériques séparément. Ouvrir « l'index 2 » sur Media Foundation parce que
DirectShow plaçait la thermique en 2 tombe donc sur une autre caméra — le
microscope par exemple, déjà occupé, et la connexion échoue.

On juge donc le flux lui-même :

* **MT160 et clones** : tampon YUY2 de 76 800 octets dont une moitié est du
  bourrage (octets hauts à 0x80), l'autre porte des mesures 16 bits ;
* **autres thermiques** : une matrice ``uint16`` (flux Y16) ;
* **webcam / microscope** : image couleur 8 bits, ou tampon NV12 compacté.

Ce module ne dépend pas de l'interface : il sert au diagnostic comme à
l'application.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

#: Taille du tampon brut d'un MT160 : 160 x 240 x 2 octets.
MT160_BUFFER = 76800


@dataclass(frozen=True)
class Signature:
    """Ce qu'une caméra diffuse réellement."""

    kind: str            # mt160 | y16 | mono8 | couleur | vide | inconnu
    label: str           # description courte, pour l'interface
    thermal: bool        # transporte-t-elle une mesure ?
    confidence: float
    detail: str = ""

    @property
    def text(self) -> str:
        return f"{self.label} ({self.detail})" if self.detail else self.label


UNKNOWN = Signature("inconnu", "flux non identifié", False, 0.0)


def _is_padding(block: np.ndarray) -> bool:
    """Vrai si toute la moitié garde ses octets hauts à 0x80 (chroma neutre)."""
    if block is None or block.size == 0:
        return True
    high = (block >> 8).astype(np.uint8)
    return bool(np.all(high == 0x80))


def signature_of(frame: np.ndarray | None) -> Signature:
    """Classe une trame brute (lue sans conversion RGB)."""
    if frame is None or not getattr(frame, "size", 0):
        return Signature("vide", "aucune trame", False, 0.0)

    if frame.dtype == np.uint16:
        height, width = frame.shape[:2]
        return Signature("y16", "mesures 16 bits", True, 0.95, f"{width}x{height} uint16")

    if frame.dtype != np.uint8:
        return Signature("inconnu", f"format {frame.dtype.name}", False, 0.1)

    flat = np.ascontiguousarray(frame).reshape(-1)

    # Tampon compacté : le MT160 annonce du YUY2 160x240 et livre en réalité
    # 240 lignes de 160 mesures 16 bits, dont la moitié est du bourrage.
    if flat.size % 320 == 0 and flat.size >= 320 * 8:
        rows = flat.size // 320
        values = flat.view(np.uint16).reshape(rows, 160)
        if rows % 2 == 0:
            half = rows // 2
            top = _is_padding(values[:half])
            bottom = _is_padding(values[half:])
            if top != bottom:
                padded = "haute" if top else "basse"
                return Signature(
                    "mt160",
                    "mesures 16 bits compactées (YUY2)",
                    True,
                    0.98,
                    f"{flat.size} octets, moitié {padded} de bourrage",
                )
            if top and bottom and flat.size == MT160_BUFFER:
                # Démarrage du capteur : obturateur fermé, tout est à zéro.
                return Signature(
                    "mt160",
                    "mesures 16 bits compactées (démarrage)",
                    True,
                    0.9,
                    f"{flat.size} octets, deux moitiés de bourrage",
                )

    if frame.ndim == 3 and frame.shape[2] == 2:
        height, width = frame.shape[:2]
        raw = frame.reshape(height, width * 2)
        if height % 2 == 0 and height >= 64:
            # Tampon rendu en paires de pixels : une moitié peut être du bourrage.
            values = raw.astype(np.uint32)
            block = (values[:, 0::2] | (values[:, 1::2] << 8)).astype(np.uint16)
            half = height // 2
            top = _is_padding(block[:half])
            bottom = _is_padding(block[half:])
            if top != bottom:
                return Signature(
                    "mt160",
                    "mesures 16 bits compactées (YUY2)",
                    True,
                    0.98,
                    f"{width}x{height}, moitié {'haute' if top else 'basse'} de bourrage",
                )

    if frame.ndim == 3 and frame.shape[2] in (3, 4):
        channels = "BGR" if frame.shape[2] == 3 else "BGRA"
        # Image « coupée en deux » ou doublée : le pilote a livré le tampon brut
        # converti en couleurs (souvent via MJPG). La conversion détruit la
        # mesure 16 bits : ce flux n'est pas exploitable, il ne faut pas
        # l'afficher comme si c'était de la température.
        if frame.dtype == np.uint8 and frame.shape[2] == 3:
            height, width = frame.shape[:2]
            if height % 2 == 0 and height >= 64 and width >= 32:
                half = height // 2
                top_std = float(np.std(frame[:half], axis=(0, 1)).mean())
                bottom_std = float(np.std(frame[half:], axis=(0, 1)).mean())
                # Une image toute plate n'est pas un flux dégradé : c'est une
                # image ordinaire (ou un cache fermé), on ne la rejette pas.
                # Le seuil tolère le bruit de compression JPEG du pilote.
                split = (top_std < 8.0) != (bottom_std < 8.0) and max(top_std, bottom_std) >= 8.0
                duplicated = False
                if not split and top_std >= 8.0 and bottom_std >= 8.0:
                    gap = np.abs(
                        frame[:half].astype(np.int16) - frame[half:].astype(np.int16)
                    )
                    duplicated = float(np.mean(gap)) < 3.0
                if split or duplicated:
                    aspect = "coupée" if split else "doublée"
                    return Signature(
                        "converti",
                        f"image {aspect} en deux (flux converti par le pilote)",
                        False,
                        0.9,
                        f"{width}x{height} BGR",
                    )
        return Signature(
            "couleur",
            "image couleur 8 bits",
            False,
            0.1,
            f"{frame.shape[1]}x{frame.shape[0]} {channels}",
        )

    if frame.ndim == 2 and frame.shape[0] == 1:
        return Signature(
            "mono8",
            "tampon brut 8 bits",
            False,
            0.2,
            f"{flat.size} octets sur une ligne",
        )

    height, width = frame.shape[:2]
    return Signature("mono8", "image 8 bits", False, 0.2, f"{width}x{height}")


def looks_thermal(frame: np.ndarray | None) -> bool:
    """Raccourci : la trame porte-t-elle une mesure de température ?"""
    return signature_of(frame).thermal

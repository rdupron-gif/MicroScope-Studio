"""Incrustation de l'horodatage et des informations de capture dans l'image."""

from __future__ import annotations

from datetime import datetime

import cv2
import numpy as np

FONT = cv2.FONT_HERSHEY_SIMPLEX

POSITIONS = ("haut-gauche", "haut-droite", "bas-gauche", "bas-droite")


def stamp_text(moment: datetime | None = None) -> str:
    moment = moment or datetime.now()
    return moment.strftime("%d/%m/%Y  %H:%M:%S")


def _text_size(text: str, scale: float, thickness: int) -> tuple[int, int, int]:
    return cv2.getTextSize(text, FONT, scale, thickness)


def draw_caption(
    image: np.ndarray,
    lines: list[str],
    position: str = "bas-gauche",
    scale: float | None = None,
    color: tuple[int, int, int] = (245, 245, 245),
    accent: tuple[int, int, int] = (90, 200, 255),
) -> np.ndarray:
    """Écrit un bloc de texte lisible sur l'image (modifie l'image en place).

    La première ligne est mise en valeur (accent), les suivantes sont plus discrètes.
    """
    if image is None or image.size == 0 or not lines:
        return image

    height, width = image.shape[:2]
    if scale is None:
        scale = max(0.42, min(width, height) / 760.0)
    thickness = max(1, int(round(scale * 2)))
    pad = max(6, int(round(scale * 12)))
    gap = max(3, int(round(scale * 8)))

    # (texte, hauteur mesurée, échelle, épaisseur) par ligne
    measured: list[tuple[str, int, float, int]] = []
    for index, line in enumerate(lines):
        line_scale = scale * (1.0 if index == 0 else 0.82)
        line_thick = thickness if index == 0 else max(1, thickness - 1)
        (tw, th), baseline = _text_size(line, line_scale, line_thick)
        measured.append((line, th + baseline, line_scale, line_thick))

    block_w = max(_text_size(line, s, t)[0][0] for line, _h, s, t in measured) + pad * 2
    block_h = sum(m[1] for m in measured) + gap * (len(measured) - 1) + pad * 2

    top = position.startswith("haut")
    left = position.endswith("gauche")
    x0 = pad if left else width - block_w - pad
    y0 = pad if top else height - block_h - pad
    x0 = max(0, min(x0, width - block_w))
    y0 = max(0, min(y0, height - block_h))

    overlay = image.copy()
    cv2.rectangle(overlay, (x0, y0), (x0 + block_w, y0 + block_h), (12, 12, 14), -1)
    cv2.addWeighted(overlay, 0.55, image, 0.45, 0, image)

    cursor_y = y0 + pad
    for index, (line, line_height, line_scale, line_thick) in enumerate(measured):
        cursor_y += line_height
        text_color = accent if index == 0 else color
        # ombre légère pour rester lisible sur fond clair
        cv2.putText(image, line, (x0 + pad + 1, cursor_y + 1), FONT, line_scale, (0, 0, 0), line_thick + 1, cv2.LINE_AA)
        cv2.putText(image, line, (x0 + pad, cursor_y), FONT, line_scale, text_color, line_thick, cv2.LINE_AA)
        cursor_y += gap
    return image


def stamp_frame(
    frame: np.ndarray,
    moment: datetime | None = None,
    extra: list[str] | None = None,
    position: str = "bas-gauche",
    copy: bool = True,
) -> np.ndarray:
    """Renvoie une copie de la trame avec l'horodatage incrusté."""
    if frame is None or frame.size == 0:
        return frame
    target = frame.copy() if copy else frame
    lines = [stamp_text(moment)]
    for line in extra or []:
        if line:
            lines.append(line)
    return draw_caption(target, lines, position)


def resize_keep_ratio(image: np.ndarray, max_side: int) -> np.ndarray:
    height, width = image.shape[:2]
    longest = max(height, width)
    if longest <= max_side:
        return image
    ratio = max_side / float(longest)
    return cv2.resize(image, (max(1, int(width * ratio)), max(1, int(height * ratio))), interpolation=cv2.INTER_AREA)

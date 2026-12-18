"""Vérifications fonctionnelles du noyau (hors interface).

Lancement :  python tools/autotest.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from app.core import thermal as thermal_module  # noqa: E402
from app.ui.dialogs import format_diagnostic  # noqa: E402
from app.core.discovery import looks_thermal, signature_of  # noqa: E402
from app.core.library import CaptureStore  # noqa: E402
from app.core.imageio import imread
from app.core.recorder import VideoRecorder  # noqa: E402
from app.core.thermal import (  # noqa: E402
    ThermalProfile,
    ThermalSettings,
    thermal_attempts,
    apply_emissivity,
    colorize,
    decode_temperature,
    fit_linear,
    enhance_levels,
    frame_levels,
    matrix_stats,
    rotate_levels,
    palette_lut,
)


def check(label: str, condition: bool, detail: str = "") -> None:
    status = "OK " if condition else "ÉCHEC"
    print(f"[{status}] {label}{(' — ' + detail) if detail else ''}")
    if not condition:
        global FAILURES
        FAILURES += 1


FAILURES = 0


class _FakeCap:
    """Fausse caméra : renvoie toujours la trame fournie."""

    def __init__(self, frame):
        self.frame = frame
        self.released = False

    def read(self):
        return True, self.frame

    def get(self, _prop):
        return 0

    def release(self):
        self.released = True


def _mt160(open_shutter: bool = False):
    if open_shutter:
        values = np.full((120, 160), 0x8000, np.uint16)
    else:
        temps = np.linspace(20.0, 40.0, 120 * 160).reshape(120, 160).astype(np.float32)
        values = ((temps + 273.15) * 64).astype(np.uint16)
    padding = np.full((120, 160), 0x8000, np.uint16)
    return np.vstack([padding, values]).reshape(-1).view(np.uint8).reshape(240, 160, 2)


def _open_case(frames: dict, options, attendu):
    """Ouvre avec de fausses caméras et renvoie (index, backend) retenu.

    Les clés de ``frames`` sont (index, backend, fourcc) : la même caméra peut
    livrer une image ordinaire en MJPG et ses mesures en YUY2.
    """

    def fake_open(index, width=0, height=0, fps=0, backend="DirectShow", convert_rgb=None, fourcc=None):
        for fourcc_key in (fourcc, None):
            if (index, backend, fourcc_key) in frames:
                return _FakeCap(frames[(index, backend, fourcc_key)])
        return None

    original = thermal_module.open_capture
    thermal_module.open_capture = fake_open
    try:
        worker = thermal_module.ThermalWorker(options)
        cap, _frame, backend, index = worker._open()
    finally:
        thermal_module.open_capture = original
    return ((index, backend) if cap is not None else None) == attendu



def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="microscope_test_"))
    store = CaptureStore(tmp / "captures")

    # ---------------------------------------------------------- photos
    frame = np.full((480, 640, 3), 40, np.uint8)
    cv2.circle(frame, (320, 240), 80, (200, 180, 90), -1)
    item = store.save_photo(frame, meta={"device": "test"}, burn_stamp=True, extra_lines=["caméra test"])
    check("photo enregistrée", item is not None and item.path.exists())
    if item is None:
        return 1
    saved = imread(item.path)
    sidecar = json.loads(item.path.with_suffix(".json").read_text(encoding="utf-8"))
    check("métadonnées présentes", sidecar.get("device") == "test", sidecar.get("created", ""))
    corner = saved[-90:, :260]
    check("horodatage incrusté", int(corner.max()) - int(corner.min()) > 40, f"contraste {int(corner.max() - corner.min())}")
    check("image intacte par ailleurs", abs(int(saved[240, 320, 0]) - 199) <= 1, f"pixel central BGR {saved[240, 320].tolist()}")

    listing = store.list_items()
    check("inventaire", len(listing) == 1 and listing[0].kind == "photo")

    store.set_comment(item.path, "hypothèse : amibe")
    meta = store.read_meta(item.path)
    check("commentaire enregistré", meta.get("comment") == "hypothèse : amibe")

    # ------------------------------------------------- annotation
    from app.ui.annotator import render_shapes

    shapes = [
        {"type": "rect", "points": [(100, 100), (300, 260)], "color": "#ff3b30", "width": 6},
        {"type": "arrow", "points": [(400, 400), (200, 150)], "color": "#34c759", "width": 4},
        {"type": "text", "points": [(120, 380)], "color": "#ffcc00", "width": 4, "text": "noyau"},
    ]
    annotated = render_shapes(saved, shapes)
    check("rendu des annotations", annotated.shape == saved.shape and int(annotated.sum()) != int(saved.sum()))
    saved_annotated = store.save_annotation(annotated, item.path, "annotée", shapes)
    check("copie annotée écrite", saved_annotated is not None and saved_annotated.path.exists())
    check(
        "original préservé",
        item.path.exists() and saved_annotated is not None and saved_annotated.path != item.path,
    )

    # ---------------------------------------------------------- vidéo
    video_path = store.video_path()
    recorder = VideoRecorder(video_path, fps=15, burn_stamp=True)
    for index in range(45):
        recorder.write(frame)
    info = recorder.close()
    check("vidéo finalisée sans erreur", not info["error"], info["error"])
    check("fichier vidéo présent", video_path.exists() and video_path.stat().st_size > 1000)
    capture = cv2.VideoCapture(str(video_path))
    read_back = 0
    while True:
        ok, _ = capture.read()
        if not ok:
            break
        read_back += 1
    capture.release()
    check("lecture de la vidéo", read_back >= 40, f"{read_back} images relues pour {info['frames']} écrites")

    # -------------------------------------------------------- thermique
    lut = palette_lut("ironbow")
    check("palette 256 couleurs", lut.shape == (256, 3) and lut.dtype == np.uint8)

    temps = np.linspace(20.0, 80.0, 160 * 120).reshape(120, 160).astype(np.float32)
    raw16 = ((temps + 273.15) * 100).astype(np.uint16)
    levels, kind = frame_levels(raw16)
    decoded, unit, calibrated = decode_temperature(levels, kind, "auto", ThermalProfile())
    error = float(np.max(np.abs(decoded - temps)))
    check("décodage Y16 automatique", unit == "°C" and error < 0.05, f"{kind}, erreur max {error:.3f} °C")
    check("encodage retenu", decoded[0, 0] > 0, f"{float(decoded[0, 0]):.1f} °C")

    raw64 = ((temps + 273.15) * 64).astype(np.uint16)
    d2, u2, _ = decode_temperature(frame_levels(raw64)[0], "y16", "y16_div64", ThermalProfile())
    check("décodage Y16 /64", u2 == "°C" and float(np.max(np.abs(d2 - temps))) < 0.05)

    eight = np.linspace(0, 255, 160 * 120).reshape(120, 160).astype(np.uint8)
    levels8, kind8 = frame_levels(eight)
    d8, u8, cal8 = decode_temperature(levels8, kind8, "y8", ThermalProfile())
    check("flux 8 bits signalé non calibré", u8 == "niveau" and not cal8)

    a, b = fit_linear([(0.0, 20.0), (255.0, 120.0)])
    profile = ThermalProfile(a=a, b=b, calibrated=True)
    d9, u9, cal9 = decode_temperature(levels8, kind8, "y8", profile)
    check("calibration linéaire appliquée", u9 == "°C" and cal9 and abs(float(d9[0, 0]) - 20.0) < 0.5, f"T0={float(d9[0, 0]):.1f} °C")

    stats = matrix_stats(decoded, "°C")
    check("statistiques cohérentes", abs(stats["min"] - 20.0) < 0.2 and abs(stats["max"] - 80.0) < 0.2, f"{stats['min']:.1f} → {stats['max']:.1f}")

    image = colorize(decoded, 20, 80, "ironbow")
    check("colorisation", image.shape == (120, 160, 3) and image.dtype == np.uint8)

    same = apply_emissivity(temps, 1.0)
    check("émissivité neutre", np.allclose(same, temps, atol=1e-3))
    hotter = apply_emissivity(np.array([30.0], np.float32), 0.8)
    check("émissivité appliquée", float(hotter[0]) > 30.0, f"{float(hotter[0]):.2f} °C")

    thermal_item = store.save_thermal(
        cv2.applyColorMap(eight, cv2.COLORMAP_INFERNO),
        decoded,
        stats=stats,
        meta={"device": "MT160 test"},
        burn_stamp=True,
    )
    check("capture thermique écrite", thermal_item is not None and thermal_item.path.exists())
    if thermal_item is not None:
        csv_file = thermal_item.path.with_name(thermal_item.path.stem + "_mesure.csv")
        check("matrice de mesures exportée", csv_file.exists() and csv_file.stat().st_size > 1000)

    # ------------------------------------------------ chemins accentués
    accented = CaptureStore(tmp / "Captures Rémy été")
    item_accent = accented.save_photo(frame, meta={"device": "accent"}, burn_stamp=False)
    check("écriture dans un chemin accentué", item_accent is not None and item_accent.path.exists())
    if item_accent is not None:
        reloaded = imread(item_accent.path)
        check(
            "relecture dans un chemin accentué",
            reloaded is not None and reloaded.shape == frame.shape,
        )
        video_accent = accented.video_path()
        rec_accent = VideoRecorder(video_accent, fps=10, burn_stamp=False)
        for _ in range(12):
            rec_accent.write(frame)
        info_accent = rec_accent.close()
        check(
            "vidéo dans un chemin accentué",
            not info_accent["error"] and video_accent.exists() and video_accent.stat().st_size > 500,
            info_accent["error"],
        )

    # ------------------------------- flux empilé (KIPRIM MT160 et clones)
    temps_ref = np.linspace(20.0, 40.0, 120 * 160).reshape(120, 160).astype(np.float32)
    valeurs = ((temps_ref + 273.15) * 64).astype(np.uint16)
    bourrage = np.full((120, 160), 0x8000, np.uint16)
    brut = np.vstack([bourrage, valeurs]).reshape(-1).view(np.uint8).reshape(1, -1)
    niveaux_p, type_p = frame_levels(brut)
    check("flux empilé reconnu", type_p == "packed" and niveaux_p.shape == (120, 160), f"{niveaux_p.shape}")
    decode_p, unite_p, calib_p = decode_temperature(niveaux_p, type_p, "auto", ThermalProfile())
    erreur_p = float(np.max(np.abs(decode_p - temps_ref)))
    check("décodage empilé kelvin x64", unite_p == "°C" and calib_p and erreur_p < 0.03, f"erreur max {erreur_p:.3f} °C")

    demarrage = np.full((240, 160), 0x8000, np.uint16).reshape(-1).view(np.uint8).reshape(1, -1)
    niveaux_d, type_d = frame_levels(demarrage)
    check(
        "bourrage de démarrage écarté",
        type_d == "packed" and niveaux_d.shape == (120, 160) and float(np.ptp(niveaux_d)) == 0.0,
        f"{niveaux_d.shape}",
    )

    # ------------------------------------------- reconnaissance par le contenu
    sig_mt160 = signature_of(brut.reshape(240, 160, 2))
    check(
        "signature MT160 reconnue",
        sig_mt160.kind == "mt160" and sig_mt160.thermal,
        sig_mt160.text,
    )
    sig_warm = signature_of(demarrage.reshape(240, 160, 2))
    check(
        "signature MT160 pendant l'obturateur",
        sig_warm.kind == "mt160" and sig_warm.thermal,
        sig_warm.text,
    )
    sig_y16 = signature_of(np.full((120, 160), 5000, np.uint16))
    check("signature Y16 reconnue", sig_y16.kind == "y16" and sig_y16.thermal, sig_y16.text)
    sig_color = signature_of(np.full((480, 640, 3), 30, np.uint8))
    check(
        "image couleur refusée comme thermique",
        sig_color.kind == "couleur" and not sig_color.thermal,
        sig_color.text,
    )
    check("trame vide sans mesure", not looks_thermal(np.zeros((0, 0), np.uint8)))
    check(
        "tampon 8 bits sans mesure",
        not looks_thermal(np.full((480, 640), 128, np.uint8)),
    )

    ordre = thermal_attempts(
        ThermalSettings(
            index=2,
            backend="Media Foundation",
            candidates=[(3, "DirectShow", True), (1, "Media Foundation", True)],
        )
    )
    check(
        "la caméra choisie est essayée en premier",
        [item.index for item in ordre[:3]] == [2, 2, 2] and ordre[0].backend == "Media Foundation",
        str(ordre[:3]),
    )
    check(
        "le format YUY2 est demandé explicitement",
        [item.fourcc for item in ordre[:6]].count("YUY2") == 3,
        str([(item.backend, item.fourcc) for item in ordre[:6]]),
    )
    check(
        "les autres caméras suivent, vérifiées",
        [(item.index, item.verified) for item in ordre if item.verified] == [(3, True), (1, True)],
        str([item for item in ordre if item.verified]),
    )
    strict = thermal_attempts(
        ThermalSettings(
            index=2,
            backend="Media Foundation",
            strict=True,
            candidates=[(3, "DirectShow", True)],
        )
    )
    check(
        "recherche stricte : seuls les flux vérifiés",
        [(item.index, item.verified) for item in strict] == [(3, True)],
        str(strict),
    )
    check(
        "aucun doublon d'essai",
        len(ordre) == len({(i.index, i.backend, i.convert, i.fourcc, i.width, i.height) for i in ordre}),
    )

    # ------------------------- choix de la caméra quand les index ne concordent pas
    couleur = np.full((480, 640, 3), 40, np.uint8)
    check(
        "index faux : thermique retrouvée ailleurs",
        _open_case(
            {(2, "Media Foundation", None): couleur, (3, "DirectShow", None): _mt160()},
            ThermalSettings(index=2, backend="Media Foundation", candidates=[(3, "DirectShow", True)]),
            (3, "DirectShow"),
        ),
    )
    check(
        "thermique reconnue pendant l'obturateur",
        _open_case(
            {(2, "Media Foundation", None): _mt160(open_shutter=True)},
            ThermalSettings(index=2, backend="Media Foundation"),
            (2, "Media Foundation"),
        ),
    )
    check(
        "sans thermique : repli sur la caméra choisie",
        _open_case(
            {(2, "Media Foundation", None): couleur, (1, "DirectShow", None): couleur},
            ThermalSettings(index=2, backend="Media Foundation", candidates=[(1, "DirectShow", True)]),
            (2, "Media Foundation"),
        ),
    )
    check(
        "recherche stricte sans thermique : rien",
        _open_case(
            {(2, "Media Foundation", None): couleur, (1, "DirectShow", None): couleur},
            ThermalSettings(
                index=2,
                backend="Media Foundation",
                strict=True,
                candidates=[(1, "DirectShow", True)],
            ),
            None,
        ),
    )
    check(
        "caméra choisie correcte",
        _open_case(
            {(2, "Media Foundation", None): _mt160()},
            ThermalSettings(index=2, backend="Media Foundation"),
            (2, "Media Foundation"),
        ),
    )
    convertie = np.zeros((240, 160, 3), np.uint8)
    convertie[120:] = np.random.RandomState(4).randint(0, 255, (120, 160, 3)).astype(np.uint8)
    check(
        "MJPG converti contourné par une demande YUY2",
        _open_case(
            {
                (2, "Media Foundation", None): convertie,
                (2, "Media Foundation", "YUY2"): _mt160(),
            },
            ThermalSettings(index=2, backend="Media Foundation"),
            (2, "Media Foundation"),
        ),
    )
    check(
        "flux converti jamais gardé comme repli",
        _open_case(
            {(2, "Media Foundation", None): convertie, (2, "DirectShow", None): convertie},
            ThermalSettings(index=2, backend="Media Foundation"),
            None,
        ),
    )
    # ------------------- rotation et contraste de l'image thermique
    base = np.arange(12, dtype=np.float32).reshape(3, 4)
    tourne = rotate_levels(base, 90)
    check(
        "rotation 90 degrés",
        tourne.shape == (4, 3) and float(tourne[0, 0]) == 8.0 and float(tourne[0, -1]) == 0.0,
        f"{tourne.shape} coins {float(tourne[0, 0])}/{float(tourne[0, -1])}",
    )
    check(
        "rotation 180 = deux fois 90",
        np.array_equal(rotate_levels(base, 180), rotate_levels(rotate_levels(base, 90), 90)),
    )
    check("rotation 0 inchangée", np.array_equal(rotate_levels(base, 0), base))
    check("rotation 270 cohérente", np.array_equal(rotate_levels(base, 270), rotate_levels(base, -90)))

    motif = np.zeros((120, 160), np.float32)
    motif[20:40, 20:60] = 0.4
    motif[70:100, 90:140] = 1.0
    motif += np.linspace(0.0, 0.2, 160).astype(np.float32)
    motif = motif + np.random.RandomState(0).normal(0, 0.02, motif.shape).astype(np.float32)
    releve = enhance_levels(motif)

    def detail(image) -> float:
        return float(cv2.Laplacian(image.astype(np.float32), cv2.CV_32F).var())

    check(
        "contraste local renforcé",
        releve.shape == motif.shape
        and detail(releve) > detail(motif) * 1.5
        and float(releve.max()) <= float(motif.max()) + 1e-3,
        f"détail local {detail(motif):.4f} → {detail(releve):.4f}",
    )
    check("contraste laisse un aplat intact", np.array_equal(enhance_levels(np.full((8, 8), 5.0, np.float32)), np.full((8, 8), 5.0, np.float32)))

    # ------------------- flux empilé en couleurs (160x240 -> 160x120)
    empile = np.zeros((240, 160, 3), np.uint8)
    empile[120:] = (
        np.add.outer(np.linspace(20, 220, 120), np.linspace(10, 90, 160)).astype(np.uint8)[:, :, None]
    )
    niveaux_stack, type_stack = frame_levels(empile)
    check(
        "flux empilé recadré sur la bonne moitié",
        type_stack == "y8" and niveaux_stack.shape == (120, 160),
        f"{niveaux_stack.shape} {type_stack}",
    )
    haut_actif = empile.copy()
    haut_actif[:120] = empile[120:]
    haut_actif[120:] = 0
    niveaux_haut, _ = frame_levels(haut_actif)
    check(
        "moitié haute retenue quand c'est elle qui porte l'image",
        niveaux_haut.shape == (120, 160) and float(np.std(niveaux_haut)) > 10.0,
        f"{niveaux_haut.shape} écart-type {float(np.std(niveaux_haut)):.1f}",
    )
    niveaux_entier, _ = frame_levels(empile, "entier")
    check("mode entier conservé", niveaux_entier.shape == (240, 160), str(niveaux_entier.shape))
    niveaux_force, _ = frame_levels(empile, "bas")
    check("moitié basse forcée", niveaux_force.shape == (120, 160), str(niveaux_force.shape))
    photo = np.random.RandomState(9).randint(0, 255, (480, 640, 3)).astype(np.uint8)
    niveaux_photo, _ = frame_levels(photo)
    check("image normale non recadrée", niveaux_photo.shape == (480, 640), str(niveaux_photo.shape))

    niveaux_pairs, type_pairs = frame_levels(_mt160())
    check(
        "tampon YUY2 livré en paires de pixels",
        type_pairs == "packed" and niveaux_pairs.shape == (120, 160),
        f"{niveaux_pairs.shape} {type_pairs}",
    )

    # ------------------- lecture patiente : le pilote ne donne pas tout de suite
    class _SlowCap:
        def __init__(self, failures, frame):
            self.failures = failures
            self.frame = frame
            self.reads = 0

        def read(self):
            self.reads += 1
            if self.reads <= self.failures:
                return False, None
            return True, self.frame

    slow = _SlowCap(3, _mt160())
    got = thermal_module.ThermalWorker(ThermalSettings(index=2))._first_frame(slow, patience=2.0)
    check(
        "première image attendue plusieurs lectures",
        got is not None and slow.reads == 4,
        f"{slow.reads} lectures",
    )
    silent = _SlowCap(10**6, None)
    absent = thermal_module.ThermalWorker(ThermalSettings(index=2))._first_frame(silent, patience=0.4)
    check("caméra muette rendue en un temps borné", absent is None and silent.reads > 1, f"{silent.reads} lectures")

    rapport = format_diagnostic(
        {1: {"attempts": [{"backend": "Media Foundation", "convert_rgb": False,
                           "ouverture": "échec"}], "frames": []}}
    )
    check("rapport de diagnostic mis en forme", "Media Foundation" in rapport and "1" in rapport)

    # ------------------------------------------------------- inventaire général
    items = store.list_items()
    kinds = sorted({entry.kind for entry in items})
    check("inventaire complet", set(kinds) == {"photo", "thermique", "video"}, str(kinds))

    print()
    print(f"Dossier de test : {tmp}")
    if FAILURES:
        print(f"{FAILURES} vérification(s) en échec")
        return 1
    print("Toutes les vérifications passent.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

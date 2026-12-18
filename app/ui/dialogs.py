"""Boîtes de dialogue : réglages, calibration thermique, diagnostic, aide."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import numpy as np
from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..core.devices import DEFAULT_BACKEND, scan_cameras
from ..core.discovery import signature_of
from ..core.settings import Settings
from ..core.thermal import (
    ENCODINGS,
    PALETTE_LABELS,
    PALETTES,
    ThermalProfile,
    diagnose_device,
    fit_linear,
)
from .theme import hint_label, separator, title_label


# ---------------------------------------------------------------------------
# Réglages
# ---------------------------------------------------------------------------

class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Réglages")
        self.resize(560, 640)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        # --- stockage
        storage = QGroupBox("Enregistrement")
        storage_form = QFormLayout(storage)
        row = QHBoxLayout()
        self.dir_edit = QLineEdit(str(settings.capture_dir))
        browse = QPushButton("Parcourir…")
        browse.clicked.connect(self._choose_dir)
        row.addWidget(self.dir_edit, 1)
        row.addWidget(browse)
        holder = QWidget()
        holder.setLayout(row)
        storage_form.addRow("Dossier des captures", holder)

        self.format_box = QComboBox()
        self.format_box.addItems(["jpg", "png"])
        self.format_box.setCurrentText(str(settings["photo_format"]))
        storage_form.addRow("Format des photos", self.format_box)

        self.quality_spin = QSpinBox()
        self.quality_spin.setRange(60, 100)
        self.quality_spin.setValue(int(settings["photo_quality"]))
        self.quality_spin.setSuffix(" %")
        storage_form.addRow("Qualité JPEG", self.quality_spin)
        layout.addWidget(storage)

        # --- horodatage
        stamping = QGroupBox("Horodatage")
        stamp_form = QFormLayout(stamping)
        self.burn_photo = QCheckBox("Incruster la date et l'heure dans les photos")
        self.burn_photo.setChecked(bool(settings["burn_timestamp_photo"]))
        stamp_form.addRow(self.burn_photo)
        self.burn_video = QCheckBox("Incruster la date, l'heure et la durée dans les vidéos")
        self.burn_video.setChecked(bool(settings["burn_timestamp_video"]))
        stamp_form.addRow(self.burn_video)
        self.position_box = QComboBox()
        self.position_box.addItems(["bas-gauche", "bas-droite", "haut-gauche", "haut-droite"])
        self.position_box.setCurrentText(str(settings["stamp_position"]))
        stamp_form.addRow("Position", self.position_box)
        stamp_form.addRow(hint_label("La date exacte et les métadonnées restent aussi enregistrées à côté du fichier."))
        layout.addWidget(stamping)

        # --- vidéo
        video = QGroupBox("Vidéo")
        video_form = QFormLayout(video)
        self.fps_spin = QSpinBox()
        self.fps_spin.setRange(5, 60)
        self.fps_spin.setValue(int(settings["video_fps"]))
        self.fps_spin.setSuffix(" i/s")
        video_form.addRow("Images par seconde", self.fps_spin)
        layout.addWidget(video)

        # --- thermique
        thermal = QGroupBox("Caméra thermique")
        thermal_form = QFormLayout(thermal)
        self.encoding_box = QComboBox()
        for code, label in ENCODINGS:
            self.encoding_box.addItem(label, code)
        index = self.encoding_box.findData(str(settings["thermal_encoding"]))
        self.encoding_box.setCurrentIndex(max(0, index))
        thermal_form.addRow("Encodage du flux", self.encoding_box)

        self.palette_box = QComboBox()
        for code in PALETTES:
            self.palette_box.addItem(PALETTE_LABELS.get(code, code), code)
        self.palette_box.setCurrentIndex(max(0, self.palette_box.findData(str(settings["thermal_palette"]))))
        thermal_form.addRow("Palette", self.palette_box)

        self.auto_range = QCheckBox("Ajuster automatiquement l'échelle des couleurs")
        self.auto_range.setChecked(bool(settings["thermal_auto_range"]))
        thermal_form.addRow(self.auto_range)

        self.min_spin = QDoubleSpinBox()
        self.min_spin.setRange(-40, 1000)
        self.min_spin.setDecimals(1)
        self.min_spin.setValue(float(settings["thermal_min"]))
        self.min_spin.setSuffix(" °C")
        self.max_spin = QDoubleSpinBox()
        self.max_spin.setRange(-40, 1500)
        self.max_spin.setDecimals(1)
        self.max_spin.setValue(float(settings["thermal_max"]))
        self.max_spin.setSuffix(" °C")
        range_row = QHBoxLayout()
        range_row.addWidget(self.min_spin)
        range_row.addWidget(QLabel("→"))
        range_row.addWidget(self.max_spin)
        range_holder = QWidget()
        range_holder.setLayout(range_row)
        thermal_form.addRow("Échelle manuelle", range_holder)

        self.emissivity_spin = QDoubleSpinBox()
        self.emissivity_spin.setRange(0.10, 1.00)
        self.emissivity_spin.setSingleStep(0.01)
        self.emissivity_spin.setDecimals(2)
        self.emissivity_spin.setValue(float(settings["thermal_emissivity"]))
        thermal_form.addRow("Émissivité", self.emissivity_spin)
        thermal_form.addRow(
            hint_label("1,00 = mesure brute du capteur. Baissez pour les métaux polis ou les surfaces brillantes.")
        )
        layout.addWidget(thermal)

        layout.addStretch(1)
        layout.addWidget(separator())
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Annuler")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Enregistrer")
        save.setObjectName("primary")
        save.clicked.connect(self._apply)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addLayout(buttons)

    def _choose_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Dossier des captures", self.dir_edit.text())
        if chosen:
            self.dir_edit.setText(chosen)

    def _apply(self) -> None:
        self.settings.update(
            capture_dir=self.dir_edit.text().strip() or str(self.settings["capture_dir"]),
            photo_format=self.format_box.currentText(),
            photo_quality=self.quality_spin.value(),
            burn_timestamp_photo=self.burn_photo.isChecked(),
            burn_timestamp_video=self.burn_video.isChecked(),
            stamp_position=self.position_box.currentText(),
            video_fps=self.fps_spin.value(),
            thermal_encoding=self.encoding_box.currentData(),
            thermal_palette=self.palette_box.currentData() or "ironbow",
            thermal_auto_range=self.auto_range.isChecked(),
            thermal_min=self.min_spin.value(),
            thermal_max=self.max_spin.value(),
            thermal_emissivity=self.emissivity_spin.value(),
        )
        self.settings.save()
        self.accept()


# ---------------------------------------------------------------------------
# Calibration thermique
# ---------------------------------------------------------------------------

class CalibrationDialog(QDialog):
    """Calibration en deux points : on associe un niveau brut à une vraie température.

    Le principe : visez une surface dont vous connaissez la température (verre
    d'eau glacée ~0 °C, eau bouillante ~100 °C, thermomètre à côté de la cible),
    cliquez sur l'image thermique, saisissez la valeur réelle.
    """

    def __init__(self, settings: Settings, device_key: str, device_label: str, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.device_key = device_key
        self.points: list[tuple[float, float]] = []
        self.profile: ThermalProfile | None = None

        self.setWindowTitle("Calibration de la caméra thermique")
        self.resize(520, 560)
        self.setModal(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        layout.addWidget(title_label(device_label or "Caméra thermique"))
        layout.addWidget(
            hint_label(
                "1. Visez une surface dont la température est connue.\n"
                "2. Cliquez sur cette zone dans l'image thermique.\n"
                "3. Saisissez la température réelle mesurée par un thermomètre.\n"
                "4. Répétez avec une seconde cible plus chaude, puis appliquez."
            )
        )

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("Les points de calibration apparaîtront ici.")
        layout.addWidget(self.log, 1)

        self.result_label = QLabel("Aucune calibration")
        self.result_label.setObjectName("value")
        layout.addWidget(self.result_label)

        buttons = QHBoxLayout()
        manual = QPushButton("Ajouter un point manuellement")
        manual.clicked.connect(self._manual_point)
        clear = QPushButton("Réinitialiser")
        clear.clicked.connect(self._clear)
        buttons.addWidget(manual)
        buttons.addWidget(clear)
        layout.addLayout(buttons)

        layout.addWidget(separator())
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        close = QPushButton("Fermer")
        close.clicked.connect(self.reject)
        self.apply_button = QPushButton("Appliquer la calibration")
        self.apply_button.setObjectName("primary")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self._apply)
        bottom.addWidget(close)
        bottom.addWidget(self.apply_button)
        layout.addLayout(bottom)

        existing = settings.thermal_profile(device_key)
        if existing.get("calibrated"):
            self.result_label.setText(
                f"Calibration existante : T = {existing['a']:.4f} × niveau {existing['b']:+.2f}"
            )

    # ------------------------------------------------------------------
    def add_point_from_level(self, level: float, unit: str = "") -> None:
        if not np.isfinite(level):
            return
        suffix = f" (niveau {level:.0f}{' ' + unit if unit else ''})"
        value, ok = QInputDialog.getDouble(
            self,
            "Température réelle",
            f"Température mesurée sur cette zone{suffix}, en °C :",
            25.0,
            -40.0,
            1500.0,
            1,
        )
        if ok:
            self.points.append((float(level), float(value)))
            self._refresh()

    def _manual_point(self) -> None:
        level, ok = QInputDialog.getDouble(self, "Niveau brut", "Niveau lu dans le flux (valeur numérique) :", 0.0, -1e6, 1e6, 0)
        if ok:
            self.add_point_from_level(level)

    def _clear(self) -> None:
        self.points.clear()
        self.profile = None
        self.log.clear()
        self.result_label.setText("Aucune calibration")
        self.apply_button.setEnabled(False)

    def _refresh(self) -> None:
        lines = [f"Point {index + 1} : niveau {level:.2f} → {temp:.1f} °C" for index, (level, temp) in enumerate(self.points)]
        self.log.setPlainText("\n".join(lines))
        fitted = fit_linear(self.points)
        if fitted is None:
            self.result_label.setText("Ajoutez au moins deux points à des températures différentes.")
            self.apply_button.setEnabled(False)
            return
        a, b = fitted
        self.profile = ThermalProfile(a=a, b=b, calibrated=True, points=[list(p) for p in self.points])
        self.result_label.setText(f"Loi : T = {a:.4f} × niveau {b:+.2f}")
        self.apply_button.setEnabled(True)

    def _apply(self) -> None:
        if self.profile is None:
            return
        self.settings.set_thermal_profile(
            self.device_key,
            a=self.profile.a,
            b=self.profile.b,
            calibrated=True,
            points=[list(p) for p in self.points],
            updated=datetime.now().isoformat(timespec="seconds"),
        )
        self.settings.save()
        self.accept()


# ---------------------------------------------------------------------------
# Diagnostic thermique
# ---------------------------------------------------------------------------

def format_diagnostic(results: dict) -> str:
    """Met en forme un rapport de diagnostic.

    Utilisé par le dialogue et par le rapport automatique écrit quand la caméra
    thermique ne répond pas.
    """
    lines: list[str] = []
    for index, report in results.items():
        lines.append(f"=== Périphérique {index} ===")
        if "erreur" in report:
            lines.append(f"Erreur : {report['erreur']}")
            continue
        frames = report.get("frames") or []
        if frames:
            best = max((signature_of(frame) for frame in frames), key=lambda s: s.confidence)
            verdict = "porte une mesure" if best.thermal else "image simple, pas une mesure"
            lines.append(f"Signature : {best.text} — {verdict}")
        attempts = report.get("attempts") or []
        if not attempts:
            lines.append("Aucune trame n'a pu être lue.")
            continue
        for attempt in attempts:
            lines.append(f"- backend {attempt.get('backend')} · convert_rgb={attempt.get('convert_rgb')}")
            if attempt.get("ouverture") and attempt["ouverture"] != "ok":
                lines.append(f"  {attempt['ouverture']}")
                continue
            lines.append(f"  flux      : {attempt.get('description')}")
            lines.append(f"  dtype     : {attempt.get('dtype')} · type détecté : {attempt.get('type_detecte')}")
            lines.append(
                f"  valeurs   : min {attempt.get('min')} · max {attempt.get('max')} "
                f"· médiane {attempt.get('mediane')} · écart-type {attempt.get('ecart_type')}"
            )
            for note in attempt.get("interprétations", []):
                lines.append(f"  → {note}")
        lines.append("")
    return "\n".join(lines)


class DiagnosticWorker(QThread):
    finished_report = Signal(dict)
    single_device = Signal(dict)

    def __init__(self, indices: list[int], backend: str = DEFAULT_BACKEND, parent=None):
        super().__init__(parent)
        self.indices = indices
        self.backend = backend

    def run(self) -> None:
        results = {}
        for index in self.indices:
            try:
                results[index] = diagnose_device(index, self.backend)
            except Exception as exc:  # pragma: no cover - dépend du matériel
                results[index] = {"index": index, "erreur": str(exc)}
        self.finished_report.emit(results)


class ThermalDiagnosticDialog(QDialog):
    """Inspecte le flux brut d'une caméra pour comprendre son encodage."""

    def __init__(self, parent=None, default_index: int = -1):
        super().__init__(parent)
        self.setWindowTitle("Diagnostic de la caméra thermique")
        self.resize(780, 680)
        self._results: dict = {}
        self._worker: DiagnosticWorker | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        layout.addWidget(title_label("Que diffuse réellement la caméra ?"))
        layout.addWidget(
            hint_label(
                "L'analyse lit le flux brut (sans conversion RGB) et décrit les valeurs reçues. "
                "Elle indique si la température est déjà en kelvin (Y16), répartie sur deux octets (YUY2) "
                "ou seulement proportionnelle à l'image (8 bits, calibration nécessaire)."
            )
        )

        row = QHBoxLayout()
        self.device_box = QComboBox()
        refresh = QPushButton("Détecter les caméras")
        refresh.clicked.connect(self._scan)
        row.addWidget(QLabel("Périphérique :"))
        row.addWidget(self.device_box, 1)
        row.addWidget(refresh)
        layout.addLayout(row)

        self.run_button = QPushButton("Analyser le flux")
        self.run_button.setObjectName("primary")
        self.run_button.clicked.connect(self._analyse)
        self.all_button = QPushButton("Analyser toutes les caméras")
        self.all_button.clicked.connect(self._analyse_all)
        buttons = QHBoxLayout()
        buttons.addWidget(self.run_button, 1)
        buttons.addWidget(self.all_button)
        layout.addLayout(buttons)

        self.report_view = QPlainTextEdit()
        self.report_view.setReadOnly(True)
        self.report_view.setPlaceholderText("Le rapport d'analyse s'affichera ici.")
        layout.addWidget(self.report_view, 1)

        bottom = QHBoxLayout()
        self.save_button = QPushButton("Enregistrer le rapport et les trames")
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self._save)
        close = QPushButton("Fermer")
        close.clicked.connect(self.accept)
        bottom.addStretch(1)
        bottom.addWidget(self.save_button)
        bottom.addWidget(close)
        layout.addLayout(bottom)

        self._scan()
        if default_index >= 0:
            position = self.device_box.findData(default_index)
            if position >= 0:
                self.device_box.setCurrentIndex(position)

    # ------------------------------------------------------------------
    def _scan(self) -> None:
        self.device_box.clear()
        try:
            cameras = scan_cameras(max_index=6)
        except Exception:
            cameras = []
        if not cameras:
            self.device_box.addItem("Aucune caméra détectée", -1)
            return
        for camera in cameras:
            self.device_box.addItem(f"{camera.index} — {camera.label}", camera.index)

    def _analyse(self) -> None:
        index = self.device_box.currentData()
        if index is None or index < 0:
            QMessageBox.warning(self, "Diagnostic", "Aucune caméra sélectionnée.")
            return
        self._start([int(index)])

    def _analyse_all(self) -> None:
        indices = [
            int(self.device_box.itemData(position))
            for position in range(self.device_box.count())
            if int(self.device_box.itemData(position) or -1) >= 0
        ]
        if not indices:
            QMessageBox.warning(self, "Diagnostic", "Aucune caméra détectée.")
            return
        self._start(indices)

    def _start(self, indices: list[int]) -> None:
        self.run_button.setEnabled(False)
        self.all_button.setEnabled(False)
        self.report_view.setPlainText("Analyse en cours…")
        self._worker = DiagnosticWorker(indices, DEFAULT_BACKEND, self)
        self._worker.finished_report.connect(self._on_report)
        self._worker.start()

    def _on_report(self, results: dict) -> None:
        self._results = results
        self.run_button.setEnabled(True)
        self.all_button.setEnabled(True)
        self.save_button.setEnabled(True)
        self.report_view.setPlainText(self._format(results))

    def _format(self, results: dict) -> str:
        return format_diagnostic(results)

    def _save(self) -> None:
        if not self._results:
            return
        folder = Path.home() / "Pictures" / "Microscope" / "_diagnostic"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        report_path = folder / f"diagnostic_{stamp}.txt"
        summary: dict = {}
        for index, report in self._results.items():
            frames = report.get("frames") or []
            for number, frame in enumerate(frames):
                np.save(folder / f"trame_{index}_{number}_{stamp}.npy", frame)
            summary[str(index)] = {
                key: value
                for key, value in report.items()
                if key not in {"frames"}
            }
        report_path.write_text(self._format(self._results), encoding="utf-8")
        (folder / f"diagnostic_{stamp}.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
        )
        QMessageBox.information(
            self,
            "Diagnostic enregistré",
            f"Rapport écrit dans :\n{folder}\n\n"
            "Transmettez ce dossier pour affiner le décodage de la caméra.",
        )


# ---------------------------------------------------------------------------
# Aide
# ---------------------------------------------------------------------------

HELP_HTML = """
<h2>MicroScope Studio — mode d'emploi</h2>
<p><b>Brancher</b> le microscope et/ou la caméra thermique, puis choisir le périphérique
dans les listes en haut de la fenêtre. Un clic sur « Rafraîchir » relance la détection.</p>

<h3>Travailler</h3>
<ul>
<li><b>F2</b> — photo horodatée (le fichier part dans Images\\Microscope\\AAAA-MM-JJ).</li>
<li><b>F3</b> — démarre / arrête l'enregistrement vidéo.</li>
<li><b>F4</b> — photo thermique avec la matrice de mesures (CSV) à côté du PNG.</li>
<li><b>Ctrl+E</b> — annoter la dernière photo : crayon, lignes, flèches, rectangles, textes et commentaire.</li>
<li><b>Ctrl+G</b> — galerie : relire, commenter, annoter, ouvrir ou supprimer une capture.</li>
<li><b>F11</b> — plein écran sur le grand écran (Échap pour revenir).</li>
<li>Molette = zoom, glisser = déplacer, double-clic = réinitialiser la vue.</li>
</ul>

<h3>Mesures thermiques</h3>
<p>Survolez l'image thermique : température au curseur, valeur centrale, minimum, maximum
et moyenne d'une petite zone. Cliquez pour poser un point de mesure.</p>
<p>Si aucune échelle absolue n'est transmise par la caméra, l'affichage indique un
<b>niveau</b> et non des °C : « Calibrer » permet alors d'associer deux températures connues
à deux niveaux, ce qui rend les mesures réelles pour cet appareil.</p>

<h3>Bon à savoir</h3>
<ul>
<li>Chaque capture a un fichier <code>.json</code> jumeau : commentaire, appareil, réglages, mesures.</li>
<li>L'image thermique conserve la matrice de températures (<code>_mesure.csv</code>) pour l'analyse ultérieure.</li>
<li>Si l'image du microscope est trop sombre ou trop claire : « Réglages pilote » ouvre les réglages
DirectShow de la caméra (exposition, gain, balance des blancs).</li>
</ul>
"""


class HelpDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Aide")
        self.resize(700, 620)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setPlainText(_html_to_text(HELP_HTML))
        layout.addWidget(view, 1)
        close = QPushButton("Fermer")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        layout.addLayout(row)


def _html_to_text(html: str) -> str:
    import re

    text = re.sub(r"<li>", "• ", html)
    text = re.sub(r"</?(ul|ol|p|h2|h3|br)[^>]*>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("&nbsp;", " ")
    return "\n".join(line.rstrip() for line in text.splitlines() if line.strip())

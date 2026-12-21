"""Tab „Text & Look“: Schrift, Zone, Technik und Licht – mit Vorschlägen aus der Analyse."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from qt_splash.bake import FONTS, TECHNIQUES, Look, TextContent, TextSpec
from qt_splash.bake.text import ALIGNS, VERTICALS

ALIGN_NAMES = {"left": "links", "center": "mittig", "right": "rechts"}
VERTICAL_NAMES = {"top": "oben", "center": "Mitte", "bottom": "unten"}
DEFAULT_SAMPLE = {"name": "Gallery Downloader", "version": "v1.0.0", "line": "", "link": "Commit 0000000"}


def _spin(low: float, high: float, step: float, decimals: int = 2, suffix: str = "") -> QDoubleSpinBox:
    spin = QDoubleSpinBox()
    spin.setRange(low, high)
    spin.setSingleStep(step)
    spin.setDecimals(decimals)
    if suffix:
        spin.setSuffix(suffix)
    return spin


class ColorEdit(QWidget):
    changed = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.edit = QLineEdit()
        self.swatch = QPushButton()
        self.swatch.setFixedWidth(32)
        self.swatch.clicked.connect(self._pick)
        self.edit.textChanged.connect(self._update)
        self.edit.textChanged.connect(self.changed)
        layout.addWidget(self.edit, 1)
        layout.addWidget(self.swatch)

    def text(self) -> str:
        return self.edit.text().strip()

    def set_text(self, color: str) -> None:
        self.edit.setText(color)

    def _update(self) -> None:
        color = QColor(self.text())
        self.swatch.setStyleSheet(f"background-color: {color.name()};" if color.isValid() else "")

    def _pick(self) -> None:
        color = QColorDialog.getColor(QColor(self.text()), self, "Farbe wählen")
        if color.isValid():
            self.set_text(color.name())


class SampleText(QWidget):
    """Name, Version, Zusatzzeile, Link-Text – im Tab „Text & Look“ und im Tab „Splash“ dieselben Werte.

    Beim Build kommen sie aus der Build-Info; hier sind sie Beispiel für Vorschau und Testlauf.
    Eine leere Zusatzzeile steht für die Build-Zeit (Platzhalter = jetzt).
    """

    changed = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.name_edit, self.version_edit = QLineEdit(), QLineEdit()
        self.line_edit, self.link_edit = QLineEdit(), QLineEdit()
        self.line_edit.setPlaceholderText(datetime.now().strftime("%Y-%m-%d %H:%M"))
        self.line_edit.setToolTip("Leer = Build-Zeit (hier: jetzt)")
        self._loading = False
        for label, edit in (("Name:", self.name_edit), ("Version:", self.version_edit),
                            ("Zusatzzeile:", self.line_edit), ("Link-Text:", self.link_edit)):
            edit.textChanged.connect(self._edited)
            form.addRow(label, edit)
        self.set_sample(DEFAULT_SAMPLE)

    def sample(self) -> dict[str, str]:
        return {"name": self.name_edit.text(), "version": self.version_edit.text(),
                "line": self.line_edit.text(), "link": self.link_edit.text()}

    def set_sample(self, sample: dict[str, Any] | None) -> None:
        """Werte setzen, ohne ``changed`` zu melden; fehlende Felder bekommen den Standard."""
        merged = {**DEFAULT_SAMPLE, **{k: str(v) for k, v in (sample or {}).items() if k in DEFAULT_SAMPLE}}
        if merged == self.sample():
            return
        self._loading = True
        try:
            self.name_edit.setText(merged["name"])
            self.version_edit.setText(merged["version"])
            self.line_edit.setText(merged["line"])
            self.link_edit.setText(merged["link"])
        finally:
            self._loading = False

    def content(self, version_format: str = "Version {version}") -> TextContent:
        """Der Text, wie ihn der Build rechnen würde. :raises ValueError: Versions-Format kaputt."""
        try:
            version_format.format(version="1.0")
        except (KeyError, IndexError, ValueError) as exc:
            raise ValueError(f"Versions-Format {version_format!r} geht nicht – Platzhalter ist {{version}}") from exc
        line = self.line_edit.text().strip() or self.line_edit.placeholderText()
        return TextContent(
            self.name_edit.text().strip() or "Programm",
            self.version_edit.text().strip() or None,
            (line,) if line else (),
            self.link_edit.text().strip() or None,
            version_format,
        )

    def _edited(self, *_: object) -> None:
        if not self._loading:
            self.changed.emit()


class LookPanel(QScrollArea):
    """Alle Einstellungen für den gerechneten Text. Meldet jede Änderung über ``settings_changed``."""

    settings_changed = pyqtSignal()
    content_changed = pyqtSignal()
    apply_suggestions = pyqtSignal()
    reanalyse = pyqtSignal()
    frame_requested = pyqtSignal(int)

    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        self.setWidget(body)
        layout = QVBoxLayout(body)
        self._loading = False

        # --- Analyse --------------------------------------------------------------
        analysis = QGroupBox("Fläche gemessen")
        a_layout = QVBoxLayout(analysis)
        self.analysis_label = QLabel("Noch nicht analysiert – erst die Fläche vollständig verfolgen.")
        self.analysis_label.setWordWrap(True)
        a_layout.addWidget(self.analysis_label)
        row = QHBoxLayout()
        self.suggest_btn = QPushButton("Vorschläge übernehmen")
        self.suggest_btn.setEnabled(False)
        self.suggest_btn.clicked.connect(self.apply_suggestions)
        self.reanalyse_btn = QPushButton("Neu analysieren")
        self.reanalyse_btn.clicked.connect(self.reanalyse)
        row.addWidget(self.suggest_btn)
        row.addWidget(self.reanalyse_btn)
        a_layout.addLayout(row)
        layout.addWidget(analysis)

        # --- Beispieltext --------------------------------------------------------
        sample = QGroupBox("Beispieltext (Vorschau und Testlauf)")
        sample.setToolTip("Beim Build kommen Name, Version, Build-Zeit und Commit aus der Build-Info.")
        s_layout = QVBoxLayout(sample)
        self.sample_text = SampleText()
        self.sample_text.changed.connect(self.content_changed)
        self.name_edit, self.version_edit = self.sample_text.name_edit, self.sample_text.version_edit
        self.line_edit, self.link_edit = self.sample_text.line_edit, self.sample_text.link_edit
        s_layout.addWidget(self.sample_text)
        layout.addWidget(sample)

        # --- Look -------------------------------------------------------------------
        look = QGroupBox("Technik und Licht")
        l_form = QFormLayout(look)
        self.technique = QComboBox()
        for key, name in TECHNIQUES.items():
            self.technique.addItem(name, key)
        self.color = ColorEdit()
        self.depth, self.bevel = _spin(0, 3, 0.1), _spin(0.005, 0.3, 0.005, 3)
        self.opacity, self.gloss = _spin(0, 1, 0.05), _spin(0, 2, 0.05)
        self.light_from = QSpinBox()
        self.light_from.setRange(0, 359)
        self.light_from.setWrapping(True)
        self.light_from.setSuffix("°")
        self.light_height = QSpinBox()
        self.light_height.setRange(1, 90)
        self.light_height.setSuffix("°")
        self.focus, self.motion_blur, self.grain = _spin(0, 5, 0.1, 1, " px"), _spin(0, 3, 0.1), _spin(0, 5, 0.1)
        self.occlusion = QCheckBox("Verdeckung (Finger && Co.)")
        self.occlusion.setToolTip("Schrift verschwindet hinter Dingen vor der Fläche. Auf glänzendem Metall "
                                  "können Spiegelungen fälschlich als Verdeckung gelten.")
        l_form.addRow("Technik:", self.technique)
        l_form.addRow("Farbe:", self.color)
        l_form.addRow("Tiefe:", self.depth)
        l_form.addRow("Fase (× Schrift):", self.bevel)
        l_form.addRow("Deckkraft:", self.opacity)
        l_form.addRow("Glanz:", self.gloss)
        l_form.addRow("Licht von:", self.light_from)
        l_form.addRow("Lichthöhe:", self.light_height)
        l_form.addRow("Extra-Unschärfe:", self.focus)
        l_form.addRow("Verwischung × gemessen:", self.motion_blur)
        l_form.addRow("Körnung × gemessen:", self.grain)
        l_form.addRow("", self.occlusion)
        self.light_from.setToolTip("0° = oben, 90° = rechts, 180° = unten, 270° = links")
        layout.addWidget(look)

        # --- Schrift ----------------------------------------------------------------
        font = QGroupBox("Schrift und Zone")
        f_form = QFormLayout(font)
        self.font_combo = QComboBox()
        for face in FONTS.values():
            self.font_combo.addItem(face.family, face.id)
            self.font_combo.setItemData(self.font_combo.count() - 1, face.description, Qt.ItemDataRole.ToolTipRole)
        self.font_combo.addItem("Eigene Schrift …", "__custom__")
        self.weight = QSpinBox()
        self.weight.setRange(100, 900)
        self.weight.setSingleStep(50)
        self.weight_auto = QCheckBox("Standard")
        weight_row = QHBoxLayout()
        weight_row.addWidget(self.weight, 1)
        weight_row.addWidget(self.weight_auto)
        self.uppercase = QCheckBox("Versalien (GROSSBUCHSTABEN)")
        self.max_size = _spin(0.03, 0.8, 0.01)
        self.body_scale = _spin(0.2, 1.5, 0.02)
        self.line_spacing = _spin(0.7, 2.5, 0.05)
        self.letter_spacing = _spin(-0.1, 0.5, 0.01)
        self.align, self.vertical = QComboBox(), QComboBox()
        for key in ALIGNS:
            self.align.addItem(ALIGN_NAMES[key], key)
        for key in VERTICALS:
            self.vertical.addItem(VERTICAL_NAMES[key], key)
        self.area = [_spin(0, 1, 0.01, 3) for _ in range(4)]
        area_row = QHBoxLayout()
        for label, spin in zip(("links", "oben", "rechts", "unten"), self.area):
            spin.setToolTip(f"Zone {label} (0..1 auf der Fläche)")
            area_row.addWidget(spin)
        f_form.addRow("Schrift:", self.font_combo)
        f_form.addRow("Stärke:", weight_row)
        f_form.addRow("", self.uppercase)
        f_form.addRow("Name max. × Höhe:", self.max_size)
        f_form.addRow("Übrige Zeilen × Name:", self.body_scale)
        f_form.addRow("Zeilenabstand:", self.line_spacing)
        f_form.addRow("Sperrung (em):", self.letter_spacing)
        f_form.addRow("Ausrichtung:", self.align)
        f_form.addRow("Vertikal:", self.vertical)
        f_form.addRow("Zone l/o/r/u:", area_row)
        zone_hint = QLabel("Zone auch im Bild an den Ecken ziehen.")
        zone_hint.setStyleSheet("color: #8b949e;")
        zone_hint.setWordWrap(True)
        f_form.addRow("", zone_hint)
        layout.addWidget(font)

        # --- Prüfen -----------------------------------------------------------------
        check = QGroupBox("Prüfen")
        c_layout = QVBoxLayout(check)
        self.check_label = QLabel("–")
        self.check_label.setWordWrap(True)
        c_layout.addWidget(self.check_label)
        self.critical_row = QVBoxLayout()
        c_layout.addLayout(self.critical_row)
        layout.addWidget(check)
        layout.addStretch(1)

        for widget in (self.depth, self.bevel, self.opacity, self.gloss, self.focus, self.motion_blur, self.grain,
                       self.max_size, self.body_scale, self.line_spacing, self.letter_spacing, *self.area):
            widget.valueChanged.connect(self._edited)
        for widget in (self.light_from, self.light_height, self.weight):
            widget.valueChanged.connect(self._edited)
        for widget in (self.technique, self.align, self.vertical):
            widget.currentIndexChanged.connect(self._edited)
        for widget in (self.occlusion, self.uppercase, self.weight_auto):
            widget.toggled.connect(self._edited)
        self.weight_auto.toggled.connect(lambda on: self.weight.setEnabled(not on))
        self.color.changed.connect(self._edited)
        self.font_combo.currentIndexChanged.connect(self._font_chosen)
        for combo in (self.technique, self.font_combo, self.align, self.vertical):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(8)
        for spin in self.area:
            spin.setMinimumWidth(52)
        self.set_settings(TextSpec(), Look())

    # -- Werte -----------------------------------------------------------------------

    def set_settings(self, spec: TextSpec, look: Look) -> None:
        self._loading = True
        try:
            self._select(self.technique, look.technique)
            self.color.set_text(look.color)
            for spin, value in ((self.depth, look.depth), (self.bevel, look.bevel), (self.opacity, look.opacity),
                                (self.gloss, look.gloss), (self.focus, look.focus),
                                (self.motion_blur, look.motion_blur), (self.grain, look.grain)):
                spin.setValue(value)
            self.light_from.setValue(int(round(look.light_from)) % 360)
            self.light_height.setValue(int(round(look.light_height)))
            self.occlusion.setChecked(look.occlusion)
            if self.font_combo.findData(spec.font) < 0:
                self.font_combo.insertItem(self.font_combo.count() - 1, f"Datei: {Path(spec.font).name}", spec.font)
            self._select(self.font_combo, spec.font)
            self.weight_auto.setChecked(spec.weight is None)
            self.weight.setValue(spec.weight or FONTS.get(spec.font, FONTS["cinzel"]).default_weight)
            self.weight.setEnabled(spec.weight is not None)
            self.uppercase.setChecked(spec.uppercase)
            for spin, value in ((self.max_size, spec.max_size), (self.body_scale, spec.body_scale),
                                (self.line_spacing, spec.line_spacing), (self.letter_spacing, spec.letter_spacing)):
                spin.setValue(value)
            self._select(self.align, spec.align)
            self._select(self.vertical, spec.vertical)
            for spin, value in zip(self.area, spec.area):
                spin.setValue(value)
        finally:
            self._loading = False

    def spec(self) -> TextSpec:
        """:raises ValueError: bei unmöglichen Werten (z. B. Zone links > rechts)."""
        return TextSpec(
            font=self.font_combo.currentData(),
            weight=None if self.weight_auto.isChecked() else self.weight.value(),
            area=tuple(spin.value() for spin in self.area),
            max_size=self.max_size.value(), body_scale=self.body_scale.value(),
            line_spacing=self.line_spacing.value(), letter_spacing=self.letter_spacing.value(),
            align=self.align.currentData(), vertical=self.vertical.currentData(),
            uppercase=self.uppercase.isChecked(),
        )

    def look(self) -> Look:
        """:raises ValueError: bei unmöglichen Werten (z. B. keine gültige Farbe)."""
        return Look(
            technique=self.technique.currentData(), color=self.color.text(),
            depth=self.depth.value(), bevel=self.bevel.value(), opacity=self.opacity.value(),
            gloss=self.gloss.value(), light_from=float(self.light_from.value()),
            light_height=float(self.light_height.value()), focus=self.focus.value(),
            motion_blur=self.motion_blur.value(), grain=self.grain.value(), occlusion=self.occlusion.isChecked(),
        )

    def set_area(self, area: tuple[float, float, float, float]) -> None:
        """Zone von außen (Ziehen im Bild) übernehmen, meldet einmal ``settings_changed``."""
        self._loading = True
        for spin, value in zip(self.area, area):
            spin.setValue(value)
        self._loading = False
        self._edited()

    def sample(self) -> dict[str, str]:
        return self.sample_text.sample()

    def set_sample(self, sample: dict[str, Any] | None) -> None:
        self.sample_text.set_sample(sample)

    def content(self, version_format: str = "Version {version}") -> TextContent:
        return self.sample_text.content(version_format)

    # -- Analyse und Prüfung ------------------------------------------------------------

    def set_analysis_text(self, text: str, *, suggestions: bool) -> None:
        self.analysis_label.setText(text)
        self.suggest_btn.setEnabled(suggestions)

    def set_critical_frames(self, frames: list[tuple[int, str]]) -> None:
        while self.critical_row.count():
            item = self.critical_row.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        for frame, reason in frames:
            button = QPushButton(f"Frame {frame}: {reason}")
            button.clicked.connect(lambda _=False, f=frame: self.frame_requested.emit(f))
            self.critical_row.addWidget(button)

    def set_check_text(self, text: str) -> None:
        self.check_label.setText(text)

    # -- intern ------------------------------------------------------------------------

    @staticmethod
    def _select(combo: QComboBox, data: Any) -> None:
        index = combo.findData(data)
        if index >= 0:
            combo.setCurrentIndex(index)

    def _font_chosen(self) -> None:
        if self.font_combo.currentData() == "__custom__":
            file, _ = QFileDialog.getOpenFileName(self, "Schrift wählen", "", "Schriften (*.ttf *.otf)")
            self._loading = True
            if file:
                self.font_combo.insertItem(self.font_combo.count() - 1, f"Datei: {Path(file).name}", file)
                self.font_combo.setCurrentIndex(self.font_combo.count() - 2)
            else:
                self.font_combo.setCurrentIndex(0)
            self._loading = False
        face = FONTS.get(self.font_combo.currentData())
        self.weight_auto.setEnabled(face is not None and face.weights is not None)
        self._edited()

    def _edited(self, *_: object) -> None:
        if not self._loading:
            self.settings_changed.emit()


def critical_frame_reasons(analysis) -> list[tuple[int, str]]:  # noqa: ANN001 – SurfaceAnalysis
    """Frames, an denen sich Fehler zuerst zeigen, mit Grund – wie in der Vorschau-Kommandozeile."""
    light = analysis.light.reshape(analysis.frame_count, -1).mean(axis=1)
    found: dict[int, list[str]] = {}
    for frame, reason in (
        (int(np.argmin(analysis.surface_px)), "kleinste Fläche"),
        (int(np.argmax(analysis.surface_px)), "größte Fläche"),
        (int(np.argmax(np.linalg.norm(analysis.motion, axis=1))), "schnellste Bewegung"),
        (int(np.argmax(analysis.blur_equivalent)), "unschärfster"),
        (int(np.argmax(light)), "hellster"),
        (int(np.argmin(light)), "dunkelster"),
    ):
        found.setdefault(frame, []).append(reason)
    return [(frame, ", ".join(reasons)) for frame, reasons in sorted(found.items())]

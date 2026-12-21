"""Demo-Host und Testfenster für qt_splash.

    python examples/demo.py                          # Testfenster, Dateien aus ../assets
    python examples/demo.py pfad/zur/animation.webp  # Testfenster, Datei vorausgewählt
    python examples/demo.py pfad.webp --show         # … und gleich zeigen
    python examples/demo.py --no-gui [pfad] [--auto-close 3000] [--message] [--no-host]

Im Testfenster wählt man ein Medium (WebP, GIF, PNG, PNG-Ordner) aus der Liste,
per „Datei …“ oder per Drag & Drop, stellt die SplashConfig ein und zeigt den
Splash mit F5 so oft wie nötig. „Config-Code kopieren“ legt die geänderten Werte
als ``SplashConfig(…)`` in die Zwischenablage, fertig für das Hauptprogramm.

--loop-count, --close-when-done, --auto-close, --message und --no-host gelten in
beiden Modi; im Testfenster stellen sie nur die Startwerte ein.

Mit --no-gui spielt das Skript wie früher das Hauptprogramm: Der Standardpfad ist
relativ zu diesem Skript angegeben, ein Pfad auf der Kommandozeile relativ zum
aktuellen Ordner.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, fields
from pathlib import Path

from PyQt6.QtCore import QObject, QSize, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QCloseEvent,
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QGuiApplication,
    QImageReader,
    QKeySequence,
    QShortcut,
)
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFontComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from qt_splash import SplashConfig, SplashLink, SplashScreen, TrackError, load_track, sidecar_path
from qt_splash.buildinfo import detect
from qt_splash.sources import fit_size, png_sequence_files

# Für --no-gui: relativ zum Hauptprogramm (= diesem Skript), wie in einem echten Host
DEFAULT_ANIMATION = "../assets/splashvid/splash_ChristinaRicci2.webp"

def _abs(path: str | os.PathLike[str]) -> Path:
    """Absoluter Pfad ohne resolve(): ein Netzlaufwerk bleibt Z:\\… statt \\\\server\\…"""
    return Path(os.path.abspath(path))


DEMO_DIR = _abs(__file__).parent
ASSETS_DIR = _abs(DEMO_DIR / "../assets")
MEDIA_SUFFIXES = frozenset({".webp", ".gif", ".png", ".jpg", ".jpeg", ".bmp"})

DEMO_PROGRAM_NAME = "Gallery Downloader"
DEMO_VERSION = "0.41"
DEMO_MESSAGES = "Lade Einstellungen …\nVerbinde …\nBereit"

_A = Qt.AlignmentFlag
ALIGNMENTS: list[tuple[str, Qt.AlignmentFlag]] = [
    ("oben links", _A.AlignLeft | _A.AlignTop),
    ("oben mittig", _A.AlignHCenter | _A.AlignTop),
    ("oben rechts", _A.AlignRight | _A.AlignTop),
    ("Mitte links", _A.AlignLeft | _A.AlignVCenter),
    ("Mitte", _A.AlignHCenter | _A.AlignVCenter),
    ("Mitte rechts", _A.AlignRight | _A.AlignVCenter),
    ("unten links", _A.AlignLeft | _A.AlignBottom),
    ("unten mittig", _A.AlignHCenter | _A.AlignBottom),
    ("unten rechts", _A.AlignRight | _A.AlignBottom),
]
_ALIGN_NAMES = [
    _A.AlignLeft, _A.AlignHCenter, _A.AlignRight, _A.AlignTop, _A.AlignVCenter, _A.AlignBottom,
]

DISPLAY_MODES = [
    ("Über diesem Fenster zentriert", "over"),
    ("Bildschirmmitte, ohne Host", "screen"),
    ("Als Kind dieses Fensters (parent=…)", "child"),
]


# ---------------------------------------------------------------------------
# Hilfen ohne GUI (getestet in tests/test_demo.py)
# ---------------------------------------------------------------------------

def _decimal(value: float, digits: int = 2) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def _python_literal(value: object) -> str:
    """Wert als Python-Quelltext für den Config-Code."""
    if isinstance(value, Qt.AlignmentFlag):
        parts = [f"Qt.AlignmentFlag.{flag.name}" for flag in _ALIGN_NAMES if value.value & flag.value]
        return " | ".join(parts) or "Qt.AlignmentFlag(0)"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, tuple):
        return "(" + ", ".join(_python_literal(v) for v in value) + ")"
    return repr(value)


def config_code(config: SplashConfig) -> str:
    """``SplashConfig(…)`` mit genau den Werten, die vom Standard abweichen."""
    defaults = SplashConfig()
    args = [
        f"    {field.name}={_python_literal(getattr(config, field.name))},"
        for field in fields(SplashConfig)
        if getattr(config, field.name) != getattr(defaults, field.name)
    ]
    if not args:
        return "SplashConfig()"
    return "SplashConfig(\n" + "\n".join(args) + "\n)"


def find_media(root: Path) -> list[Path]:
    """Alle Splash-Medien unter ``root``; Ordner mit mehreren PNGs gelten als PNG-Sequenz."""
    if not root.is_dir():
        return []
    sequences = {
        folder for folder in root.rglob("*")
        if folder.is_dir() and len(png_sequence_files(folder)) > 1
    }
    found: list[Path] = list(sequences)
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in MEDIA_SUFFIXES:
            continue
        if any(parent in sequences for parent in path.parents):
            continue  # Frame einer PNG-Sequenz
        found.append(path)
    return sorted(found, key=lambda p: str(p.relative_to(root)).lower())


@dataclass
class MediaInfo:
    path: Path
    kind: str
    width: int = 0
    height: int = 0
    frames: int = 0
    duration_ms: int | None = None  # ein Durchlauf; None = (noch) unbekannt bzw. Standbild
    file_loop: int | None = None    # Loop-Angabe der Datei laut Qt (-1 = endlos)
    file_bytes: int = 0
    error: str = ""

    @property
    def animated(self) -> bool:
        return self.frames > 1


def describe_media(
    path: Path, read_delays: bool = False, should_stop: Callable[[], bool] = lambda: False
) -> MediaInfo | None:
    """Eckdaten eines Mediums. Mit ``read_delays`` werden alle Frames gelesen, um die
    Dauer zu ermitteln (dauert bei großen WebPs ein paar Sekunden → im Hintergrund).
    Gibt None zurück, wenn ``should_stop()`` unterwegs True liefert.
    """
    if path.is_dir():
        files = png_sequence_files(path)
        if not files:
            return MediaInfo(path, "Ordner ohne PNGs", error="keine PNG-Dateien im Ordner")
        size = QImageReader(str(files[0])).size()
        return MediaInfo(
            path, "PNG-Sequenz (Ordner)", size.width(), size.height(), len(files),
            file_bytes=sum(f.stat().st_size for f in files),
        )
    if not path.is_file():
        return MediaInfo(path, "fehlt", error="Datei nicht gefunden")

    reader = QImageReader(str(path))
    if not reader.canRead():
        return MediaInfo(path, "unbekannt", error=reader.errorString())
    fmt = bytes(reader.format().data()).decode(errors="replace").upper()
    size = reader.size()
    info = MediaInfo(path, f"Standbild ({fmt})", size.width(), size.height(), 1,
                     file_bytes=path.stat().st_size)
    if not reader.supportsAnimation() or reader.imageCount() == 1:
        return info

    info.kind = f"Animation ({fmt})"
    info.frames = reader.imageCount()
    info.file_loop = reader.loopCount()
    if not read_delays:
        return info
    total = frames = 0
    while True:
        if should_stop():
            return None
        if reader.read().isNull():
            break
        total += max(0, reader.nextImageDelay())
        frames += 1
    info.frames = frames or info.frames
    info.duration_ms = total
    return info


def media_info_rows(info: MediaInfo, config: SplashConfig) -> dict[str, str]:
    """Texte für die Medien-Infos; berücksichtigt size, speed_percent, loop_count & Co."""
    rows = {"file": info.path.name or str(info.path), "kind": info.kind}
    if info.error:
        rows["kind"] = f"{info.kind}: {info.error}"
        return rows

    resolution = f"{info.width}×{info.height} px"
    shown = fit_size(QSize(info.width, info.height), config.size)
    if config.size and (shown.width(), shown.height()) != (info.width, info.height):
        resolution += f" → angezeigt {shown.width()}×{shown.height()} px"
    rows["resolution"] = resolution
    rows["frames"] = str(info.frames) if info.frames else "?"

    one_pass: float | None = None  # Sekunden pro Durchlauf bei aktuellem Tempo
    if info.kind.startswith("PNG-Sequenz"):
        one_pass = info.frames / config.png_fps * 100 / config.speed_percent
        rows["duration"] = f"{_decimal(one_pass)} s pro Durchlauf (png_fps {config.png_fps})"
    elif info.animated:
        if info.duration_ms is None:
            rows["duration"] = "wird ermittelt …"
        else:
            one_pass = info.duration_ms / 1000 * 100 / config.speed_percent
            per_frame = info.duration_ms / info.frames if info.frames else 0
            fps = f" ≈ {_decimal(1000 / per_frame, 1)} fps" if per_frame else ""
            rows["duration"] = (
                f"{_decimal(one_pass)} s pro Durchlauf · Ø {per_frame:.0f} ms/Frame{fps}"
            )
            if config.speed_percent != 100:
                rows["duration"] += f" (bei {config.speed_percent} %)"
    else:
        rows["duration"] = "– (Standbild)"

    if info.animated:
        if config.loop_count == 0:
            passes = "endlos (loop_count=0)"
        else:
            n = config.loop_count
            total = f" {_decimal(one_pass)} s = {_decimal(one_pass * n)} s" if one_pass is not None else ""
            after = "dann schließen" if config.close_when_done else "dann bleibt der letzte Frame"
            passes = f"{n} ×{total}, {after}"
        if info.file_loop is not None:
            passes += " · Datei: " + ("endlos" if info.file_loop < 0 else f"Loop {info.file_loop}")
        rows["passes"] = passes
    else:
        rows["passes"] = "–"

    rows["file_size"] = f"{_decimal(info.file_bytes / 1024 / 1024)} MB"
    frame_mb = shown.width() * shown.height() * 4 / 1024 / 1024
    if info.kind.startswith("PNG-Sequenz"):
        buffered = min(config.png_buffer_frames, info.frames)
        rows["ram"] = f"Puffer {buffered} Frames ≈ {frame_mb * buffered:.0f} MB"
    elif info.animated:
        cached = "an" if config.cache_all_frames else "aus"
        rows["ram"] = (
            f"{frame_mb * info.frames:.0f} MB mit cache_all_frames (jetzt {cached}), "
            f"sonst ≈ {frame_mb:.0f} MB"
        )
    else:
        rows["ram"] = f"≈ {frame_mb:.0f} MB"
    return rows


def tracking_text(media: Path | None, override: str, frames: int, follow: bool) -> str:
    """Ob und welche Tracking-Datei der Splash benutzen wird."""
    if not follow:
        return "aus (follow_tracking=False)"
    if override:
        path = Path(override)
    elif media is not None:
        path = sidecar_path(media)
    else:
        return "– (ohne Medium)"
    if not path.is_file():
        return f"nicht gefunden: {path}" if override else f"keine {path.name} → Text steht fest"
    try:
        track = load_track(path)
    except TrackError as exc:
        return f"{path.name} ungültig: {exc}"
    if frames and track.frame_count != frames:
        return f"{path.name}: {track.frame_count} Frames, das Medium hat {frames} → wird ignoriert"
    return f"{path.name}: {track.frame_count} Frames ✓ Text folgt dem Punkt"


# ---------------------------------------------------------------------------
# Hintergrund-Arbeit und kleine Widgets
# ---------------------------------------------------------------------------

class MediaInfoWorker(QThread):
    """Liest alle Frames, um die Dauer zu ermitteln, ohne das Fenster zu blockieren."""

    ready = pyqtSignal(object)

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path

    def run(self) -> None:
        info = describe_media(self.path, read_delays=True, should_stop=self.isInterruptionRequested)
        if info is not None and not self.isInterruptionRequested():
            self.ready.emit(info)


class _LogBridge(QObject):
    line = pyqtSignal(str)


class _QtLogHandler(logging.Handler):
    """Leitet Meldungen von qt_splash (z. B. „Tracking ignoriert“) ins Log des Fensters."""

    def __init__(self, bridge: _LogBridge) -> None:
        super().__init__(logging.INFO)
        self.bridge = bridge
        self.setFormatter(logging.Formatter("qt_splash %(levelname)s: %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.bridge.line.emit(self.format(record))
        except RuntimeError:
            pass  # Fenster schon zerstört


class ColorEdit(QWidget):
    """Farbe als Text (#rrggbb, Namen …) mit Farbfeld-Knopf für den Farbdialog."""

    changed = pyqtSignal()

    def __init__(self, color: str) -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.edit = QLineEdit(color)
        self.swatch = QPushButton()
        self.swatch.setFixedWidth(32)
        self.swatch.setToolTip("Farbe wählen …")
        layout.addWidget(self.edit, 1)
        layout.addWidget(self.swatch)
        self.edit.textChanged.connect(self._update_swatch)
        self.edit.textChanged.connect(self.changed)
        self.swatch.clicked.connect(self._pick)
        self._update_swatch()

    def text(self) -> str:
        return self.edit.text().strip()

    def setText(self, color: str) -> None:  # noqa: N802 – wie Qt
        self.edit.setText(color)

    def _update_swatch(self) -> None:
        color = QColor(self.text())
        style = f"background-color: {color.name()};" if color.isValid() else ""
        self.swatch.setStyleSheet(style)

    def _pick(self) -> None:
        color = QColorDialog.getColor(QColor(self.text()), self, "Farbe wählen")
        if color.isValid():
            self.setText(color.name())


def _spin(minimum: int, maximum: int, suffix: str = "") -> QSpinBox:
    spin = QSpinBox()
    spin.setRange(minimum, maximum)
    if suffix:
        spin.setSuffix(suffix)
    return spin


def _dspin(minimum: float, maximum: float, step: float, decimals: int = 2) -> QDoubleSpinBox:
    spin = QDoubleSpinBox()
    spin.setRange(minimum, maximum)
    spin.setSingleStep(step)
    spin.setDecimals(decimals)
    return spin


def _form_page() -> tuple[QWidget, QFormLayout]:
    """Seite mit Formular oben; freier Platz bleibt unten statt zwischen den Zeilen."""
    page = QWidget()
    outer = QVBoxLayout(page)
    form = QFormLayout()
    outer.addLayout(form)
    outer.addStretch(1)
    return page, form


def _scrollable(widget: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(widget)
    return area


# ---------------------------------------------------------------------------
# Testfenster
# ---------------------------------------------------------------------------

INFO_ROWS = [
    ("file", "Datei:"),
    ("kind", "Typ:"),
    ("resolution", "Auflösung:"),
    ("frames", "Frames:"),
    ("duration", "Dauer:"),
    ("passes", "Durchläufe:"),
    ("file_size", "Dateigröße:"),
    ("ram", "RAM:"),
    ("tracking", "Tracking:"),
]


class DemoWindow(QMainWindow):
    """Splash-Medien auswählen, SplashConfig einstellen, Splash zeigen."""

    def __init__(self, assets_dir: Path = ASSETS_DIR) -> None:
        super().__init__()
        self.setWindowTitle("qt_splash – Splash testen")
        self.resize(1180, 860)
        self.setAcceptDrops(True)

        self.assets_dir = assets_dir
        self._splash: SplashScreen | None = None
        self._shown_at = 0.0
        self._media_info: MediaInfo | None = None
        self._info_worker: MediaInfoWorker | None = None
        self._old_workers: list[MediaInfoWorker] = []

        self._bridge = _LogBridge(self)
        self._bridge.line.connect(self._log)
        self._log_handler = _QtLogHandler(self._bridge)
        logging.getLogger("qt_splash").addHandler(self._log_handler)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self._build_media_panel())
        splitter.addWidget(self._build_settings_tabs())
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)

        self.show_btn = QPushButton("▶ Splash zeigen (F5)")
        self.show_btn.clicked.connect(self.show_splash)
        self.finish_btn = QPushButton("Schließen")
        self.finish_btn.setToolTip("finish(): Pop-Down-Animation, danach Signal closed")
        self.finish_btn.clicked.connect(self.finish_splash)
        self.finish_btn.setEnabled(False)
        copy_btn = QPushButton("Config-Code kopieren")
        copy_btn.clicked.connect(self.copy_config_code)
        reset_btn = QPushButton("Standardwerte")
        reset_btn.clicked.connect(self.reset_settings)
        buttons = QHBoxLayout()
        buttons.addWidget(self.show_btn, 2)
        buttons.addWidget(self.finish_btn, 1)
        buttons.addWidget(copy_btn, 1)
        buttons.addWidget(reset_btn, 1)

        self.log_edit = QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setMaximumBlockCount(1000)
        self.log_edit.setMaximumHeight(170)

        central = QWidget()
        root = QVBoxLayout(central)
        root.addWidget(splitter, 1)
        root.addLayout(buttons)
        root.addWidget(QLabel("Log:"))
        root.addWidget(self.log_edit)
        self.setCentralWidget(central)

        QShortcut(QKeySequence("F5"), self, activated=self.show_splash)

        # Medien-Infos rechnen mit Tempo, Durchläufen, Größe usw. → bei Änderung neu
        for spin in (self.loop_count, self.speed, self.size_w, self.size_h, self.png_fps, self.png_buffer):
            spin.valueChanged.connect(self._refresh_info)
        for box in (self.close_when_done, self.size_check, self.cache_all, self.follow_tracking):
            box.toggled.connect(self._refresh_info)
        self.tracking_edit.textChanged.connect(self._refresh_info)

        self.reset_settings()
        self.rescan_media()

    # ---------------------------------------------------------------- Aufbau

    def _build_media_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)

        files_box = QGroupBox(f"Medien (aus {self.assets_dir}, Doppelklick zeigt)")
        files_layout = QVBoxLayout(files_box)
        self.media_list = QListWidget()
        self.media_list.currentItemChanged.connect(self._on_media_selected)
        self.media_list.itemDoubleClicked.connect(lambda _item: self.show_splash())
        files_layout.addWidget(self.media_list)
        row = QHBoxLayout()
        for text, slot in [
            ("Datei …", self._browse_file),
            ("PNG-Ordner …", self._browse_folder),
            ("Neu einlesen", self.rescan_media),
        ]:
            button = QPushButton(text)
            button.clicked.connect(slot)
            row.addWidget(button)
        files_layout.addLayout(row)
        hint = QLabel("Dateien und Ordner lassen sich auch ins Fenster ziehen.")
        hint.setStyleSheet("color: gray;")
        files_layout.addWidget(hint)
        layout.addWidget(files_box, 3)

        info_box = QGroupBox("Medien-Infos")
        info_layout = QFormLayout(info_box)
        self._info: dict[str, QLabel] = {}
        for key, caption in INFO_ROWS:
            value = QLabel("–")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            info_layout.addRow(caption, value)
            self._info[key] = value
        layout.addWidget(info_box, 2)
        return panel

    def _build_settings_tabs(self) -> QTabWidget:
        tabs = QTabWidget()
        tabs.addTab(_scrollable(self._build_text_tab()), "Text && Schrift")
        tabs.addTab(_scrollable(self._build_position_tab()), "Position && Tracking")
        tabs.addTab(_scrollable(self._build_animation_tab()), "Animation && Fenster")
        tabs.addTab(_scrollable(self._build_closing_tab()), "Schließen && Ablauf")
        return tabs

    def _build_text_tab(self) -> QWidget:
        tab, form = _form_page()
        self.program_edit = QLineEdit()
        self.version_edit = QLineEdit()
        self.version_edit.setPlaceholderText("leer = keine Versionszeile")
        self.lines_edit = QPlainTextEdit()
        self.lines_edit.setPlaceholderText("eine Zeile pro Zeile, z. B. Build-Zeit")
        self.lines_edit.setMaximumHeight(60)
        self.link_text_edit = QLineEdit()
        self.link_text_edit.setPlaceholderText("leer = kein Link")
        self.link_url_edit = QLineEdit()
        self.link_url_edit.setPlaceholderText("https://…")
        self.message_edit = QLineEdit()
        self.message_edit.setPlaceholderText("Statuszeile per set_message(), leer = keine")
        self.system_font = QCheckBox("Systemschrift (font_family=None)")
        self.font_combo = QFontComboBox()
        self.system_font.toggled.connect(lambda on: self.font_combo.setEnabled(not on))
        self.font_size = _dspin(4, 200, 1, 1)
        self.title_scale = _dspin(0.1, 5, 0.05)
        self.message_scale = _dspin(0.1, 5, 0.05)
        self.bold = QCheckBox("fett")
        self.text_color = ColorEdit("#000000")
        self.outline_color = ColorEdit("#ffffff")
        self.outline_px = _dspin(0, 20, 0.5, 1)
        self.link_color = ColorEdit("#0b57d0")
        self.version_format = QLineEdit()

        form.addRow("Programmname:", self.program_edit)
        form.addRow("Version:", self.version_edit)
        form.addRow("Zusatzzeilen:", self.lines_edit)
        form.addRow("Link-Text:", self.link_text_edit)
        form.addRow("Link-URL:", self.link_url_edit)
        form.addRow("Statuszeile:", self.message_edit)
        form.addRow("Schriftart:", self.system_font)
        form.addRow("", self.font_combo)
        form.addRow("Schriftgröße (pt):", self.font_size)
        form.addRow("Faktor Programmname:", self.title_scale)
        form.addRow("Faktor Statuszeile:", self.message_scale)
        form.addRow("", self.bold)
        form.addRow("Textfarbe:", self.text_color)
        form.addRow("Konturfarbe:", self.outline_color)
        form.addRow("Konturstärke (px):", self.outline_px)
        form.addRow("Linkfarbe:", self.link_color)
        form.addRow("Versions-Format:", self.version_format)
        return tab

    def _build_position_tab(self) -> QWidget:
        tab, form = _form_page()
        self.pos_x = _dspin(0, 1, 0.005, 3)
        self.pos_y = _dspin(0, 1, 0.005, 3)
        self.alignment = QComboBox()
        for name, _flag in ALIGNMENTS:
            self.alignment.addItem(name)
        self.follow_tracking = QCheckBox("Text folgt der Tracking-Datei (follow_tracking)")
        self.tracking_edit = QLineEdit()
        self.tracking_edit.setPlaceholderText("leer = automatisch: <medium>.track.json daneben")
        tracking_row = QHBoxLayout()
        tracking_row.addWidget(self.tracking_edit, 1)
        browse = QPushButton("…")
        browse.setFixedWidth(32)
        browse.clicked.connect(self._browse_tracking)
        tracking_row.addWidget(browse)

        note = QLabel(
            "text_position ist ein Punkt im Bild (0…1 relativ zu Breite/Höhe); die Ausrichtung sagt, "
            "welcher Punkt des Textblocks dort sitzt. Mit Tracking ersetzt der verfolgte Punkt "
            "samt gespeichertem Offset die text_position."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: gray;")

        form.addRow("Textposition X:", self.pos_x)
        form.addRow("Textposition Y:", self.pos_y)
        form.addRow("Ausrichtung:", self.alignment)
        form.addRow("", self.follow_tracking)
        form.addRow("Tracking-Datei:", tracking_row)
        form.addRow("", note)
        return tab

    def _build_animation_tab(self) -> QWidget:
        tab, form = _form_page()
        self.loop_count = _spin(0, 9999)
        self.loop_count.setSpecialValueText("endlos (0)")
        self.close_when_done = QCheckBox("nach dem letzten Durchlauf schließen (close_when_done)")
        self.loop_count.valueChanged.connect(lambda n: self.close_when_done.setEnabled(n > 0))
        self.speed = _spin(1, 1000, " %")
        self.intro_ms = _spin(0, 10_000, " ms")
        self.settle_ms = _spin(0, 10_000, " ms")
        self.fade_ms = _spin(0, 10_000, " ms")
        self.start_scale = _dspin(0.05, 3, 0.01)
        self.overshoot_scale = _dspin(0.05, 3, 0.01)
        self.size_check = QCheckBox("begrenzen auf")
        self.size_w = _spin(1, 10_000, " px")
        self.size_h = _spin(1, 10_000, " px")
        self.size_check.toggled.connect(self.size_w.setEnabled)
        self.size_check.toggled.connect(self.size_h.setEnabled)
        size_row = QHBoxLayout()
        size_row.addWidget(self.size_check)
        size_row.addWidget(self.size_w)
        size_row.addWidget(QLabel("×"))
        size_row.addWidget(self.size_h)
        size_row.addStretch(1)
        self.vertical_offset = _spin(-5000, 5000, " px")
        self.stay_on_top = QCheckBox("immer im Vordergrund (stay_on_top)")
        self.cache_all = QCheckBox("alle Frames im RAM halten (cache_all_frames)")
        self.png_fps = _spin(1, 240, " fps")
        self.png_buffer = _spin(1, 100_000, " Frames")

        form.addRow("Durchläufe:", self.loop_count)
        form.addRow("", self.close_when_done)
        form.addRow("Tempo:", self.speed)
        form.addRow("Intro:", self.intro_ms)
        form.addRow("Settle:", self.settle_ms)
        form.addRow("Fade:", self.fade_ms)
        form.addRow("Start-Scale:", self.start_scale)
        form.addRow("Overshoot-Scale:", self.overshoot_scale)
        form.addRow("Max. Größe:", size_row)
        form.addRow("Vertikaler Versatz:", self.vertical_offset)
        form.addRow("", self.stay_on_top)
        form.addRow("", self.cache_all)
        form.addRow("PNG-Sequenz FPS:", self.png_fps)
        form.addRow("PNG-Sequenz Puffer:", self.png_buffer)
        return tab

    def _build_closing_tab(self) -> QWidget:
        tab, form = _form_page()
        self.auto_close_check = QCheckBox("automatisch schließen nach")
        self.auto_close_ms = _spin(0, 600_000, " ms")
        self.auto_close_check.toggled.connect(self.auto_close_ms.setEnabled)
        auto_row = QHBoxLayout()
        auto_row.addWidget(self.auto_close_check)
        auto_row.addWidget(self.auto_close_ms)
        auto_row.addStretch(1)
        self.close_on_click = QCheckBox("Klick schließt den Splash (close_on_click)")
        self.open_links = QCheckBox("Link im Browser öffnen (open_links)")
        self.close_on_link = QCheckBox("nach Link-Klick schließen (close_on_link)")
        self.simulate_check = QCheckBox("Statuszeilen beim Start simulieren")
        self.simulate_lines = QPlainTextEdit()
        self.simulate_lines.setMaximumHeight(70)
        self.simulate_interval = _spin(50, 60_000, " ms")
        self.simulate_check.toggled.connect(self.simulate_lines.setEnabled)
        self.simulate_check.toggled.connect(self.simulate_interval.setEnabled)
        self.display_mode = QComboBox()
        for text, _key in DISPLAY_MODES:
            self.display_mode.addItem(text)

        form.addRow("Auto-Close:", auto_row)
        form.addRow("", self.close_on_click)
        form.addRow("", self.open_links)
        form.addRow("", self.close_on_link)
        form.addRow("", self.simulate_check)
        form.addRow("Zeilen:", self.simulate_lines)
        form.addRow("Abstand:", self.simulate_interval)
        form.addRow("Anzeigen:", self.display_mode)
        return tab

    # -------------------------------------------------------- Einstellungen

    def reset_settings(self) -> None:
        """Alle Felder auf SplashConfig() und die Demo-Texte zurücksetzen."""
        self.apply_config(SplashConfig())
        self.program_edit.setText(DEMO_PROGRAM_NAME)
        self.version_edit.setText(DEMO_VERSION)
        self.lines_edit.setPlainText("")
        info = detect(DEMO_DIR)
        link = info.to_link() if info else None
        self.link_text_edit.setText(link.text if link else "")
        self.link_url_edit.setText(link.url if link else "")
        self.message_edit.setText("")
        self.tracking_edit.setText("")
        self.simulate_check.setChecked(False)
        self.simulate_lines.setPlainText(DEMO_MESSAGES)
        self.simulate_lines.setEnabled(False)
        self.simulate_interval.setValue(800)
        self.simulate_interval.setEnabled(False)
        self.display_mode.setCurrentIndex(0)

    def apply_config(self, cfg: SplashConfig) -> None:
        """Setzt alle Felder auf die Werte von ``cfg``."""
        self.system_font.setChecked(cfg.font_family is None)
        self.font_combo.setEnabled(cfg.font_family is not None)
        if cfg.font_family:
            self.font_combo.setCurrentFont(QFont(cfg.font_family))
        self.font_size.setValue(cfg.font_size_pt)
        self.title_scale.setValue(cfg.title_scale)
        self.message_scale.setValue(cfg.message_scale)
        self.bold.setChecked(cfg.bold)
        self.text_color.setText(cfg.text_color)
        self.outline_color.setText(cfg.outline_color)
        self.outline_px.setValue(cfg.outline_px)
        self.link_color.setText(cfg.link_color)
        self.version_format.setText(cfg.version_format)

        self.pos_x.setValue(cfg.text_position[0])
        self.pos_y.setValue(cfg.text_position[1])
        flags = [flag for _name, flag in ALIGNMENTS]
        self.alignment.setCurrentIndex(flags.index(cfg.text_alignment) if cfg.text_alignment in flags else 1)
        self.follow_tracking.setChecked(cfg.follow_tracking)

        self.loop_count.setValue(cfg.loop_count)
        self.close_when_done.setChecked(cfg.close_when_done)
        self.close_when_done.setEnabled(cfg.loop_count > 0)
        self.speed.setValue(cfg.speed_percent)
        self.intro_ms.setValue(cfg.intro_ms)
        self.settle_ms.setValue(cfg.settle_ms)
        self.fade_ms.setValue(cfg.fade_ms)
        self.start_scale.setValue(cfg.start_scale)
        self.overshoot_scale.setValue(cfg.overshoot_scale)
        self.size_check.setChecked(cfg.size is not None)
        width, height = cfg.size or (960, 960)
        self.size_w.setValue(width)
        self.size_h.setValue(height)
        self.size_w.setEnabled(cfg.size is not None)
        self.size_h.setEnabled(cfg.size is not None)
        self.vertical_offset.setValue(cfg.vertical_offset)
        self.stay_on_top.setChecked(cfg.stay_on_top)
        self.cache_all.setChecked(cfg.cache_all_frames)
        self.png_fps.setValue(cfg.png_fps)
        self.png_buffer.setValue(cfg.png_buffer_frames)

        self.auto_close_check.setChecked(cfg.auto_close_ms is not None)
        self.auto_close_ms.setValue(cfg.auto_close_ms if cfg.auto_close_ms is not None else 4000)
        self.auto_close_ms.setEnabled(cfg.auto_close_ms is not None)
        self.close_on_click.setChecked(cfg.close_on_click)
        self.open_links.setChecked(cfg.open_links)
        self.close_on_link.setChecked(cfg.close_on_link)

    def current_config(self) -> SplashConfig:
        """SplashConfig aus den Feldern. :raises ValueError: bei ungültigen Werten."""
        return SplashConfig(
            intro_ms=self.intro_ms.value(),
            settle_ms=self.settle_ms.value(),
            fade_ms=self.fade_ms.value(),
            start_scale=self.start_scale.value(),
            overshoot_scale=self.overshoot_scale.value(),
            size=(self.size_w.value(), self.size_h.value()) if self.size_check.isChecked() else None,
            stay_on_top=self.stay_on_top.isChecked(),
            vertical_offset=self.vertical_offset.value(),
            close_on_click=self.close_on_click.isChecked(),
            auto_close_ms=self.auto_close_ms.value() if self.auto_close_check.isChecked() else None,
            speed_percent=self.speed.value(),
            loop_count=self.loop_count.value(),
            close_when_done=self.close_when_done.isChecked() and self.loop_count.value() > 0,
            cache_all_frames=self.cache_all.isChecked(),
            png_fps=self.png_fps.value(),
            png_buffer_frames=self.png_buffer.value(),
            text_position=(self.pos_x.value(), self.pos_y.value()),
            follow_tracking=self.follow_tracking.isChecked(),
            text_alignment=ALIGNMENTS[self.alignment.currentIndex()][1],
            font_family=None if self.system_font.isChecked() else self.font_combo.currentFont().family(),
            font_size_pt=self.font_size.value(),
            title_scale=self.title_scale.value(),
            message_scale=self.message_scale.value(),
            bold=self.bold.isChecked(),
            text_color=self.text_color.text(),
            outline_color=self.outline_color.text(),
            outline_px=self.outline_px.value(),
            version_format=self.version_format.text(),
            link_color=self.link_color.text(),
            open_links=self.open_links.isChecked(),
            close_on_link=self.close_on_link.isChecked(),
        )

    def current_link(self) -> SplashLink | None:
        """:raises ValueError: wenn Text oder URL fehlt bzw. keine http(s)-URL ist."""
        text, url = self.link_text_edit.text().strip(), self.link_url_edit.text().strip()
        if not text and not url:
            return None
        return SplashLink(text, url)

    def apply_args(self, args: argparse.Namespace) -> None:
        """Kommandozeilen-Optionen als Startwerte übernehmen."""
        if args.loop_count is not None:
            self.loop_count.setValue(args.loop_count)
        if args.close_when_done:
            self.close_when_done.setChecked(True)
        if args.auto_close is not None:
            self.auto_close_check.setChecked(True)
            self.auto_close_ms.setValue(args.auto_close)
        if args.message:
            self.simulate_check.setChecked(True)
        if args.no_host:
            self.display_mode.setCurrentIndex(1)
        if args.animation is not None:
            self.select_media(_abs(args.animation))

    # ---------------------------------------------------------------- Medien

    def rescan_media(self) -> None:
        current = self.selected_media()
        extra = [
            self.media_list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.media_list.count())
        ]
        self.media_list.blockSignals(True)
        self.media_list.clear()
        none_item = QListWidgetItem("— ohne Medium (nur Text) —")
        none_item.setData(Qt.ItemDataRole.UserRole, None)
        self.media_list.addItem(none_item)
        found = find_media(self.assets_dir)
        for path in found:
            self._add_media_item(path)
        # Von außerhalb hinzugefügte Dateien bleiben in der Liste
        for path in extra:
            if path is not None and path not in found and Path(path).exists():
                self._add_media_item(path)
        self.media_list.blockSignals(False)

        default = _abs(DEMO_DIR / DEFAULT_ANIMATION)
        target = current or (default if default in found else (found[0] if found else None))
        self.select_media(target)
        self._log(f"{len(found)} Medien in {self.assets_dir} gefunden")

    def _add_media_item(self, path: Path) -> QListWidgetItem:
        try:
            label = str(path.relative_to(self.assets_dir))
        except ValueError:
            label = str(path)
        if path.is_dir():
            label += "  (PNG-Sequenz)"
        item = QListWidgetItem(label)
        item.setData(Qt.ItemDataRole.UserRole, path)
        item.setToolTip(str(path))
        self.media_list.addItem(item)
        return item

    def select_media(self, path: Path | None) -> None:
        for i in range(self.media_list.count()):
            item = self.media_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == path:
                self.media_list.setCurrentItem(item)
                return
        if path is not None:
            self.media_list.setCurrentItem(self._add_media_item(path))

    def selected_media(self) -> Path | None:
        item = self.media_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _browse_file(self) -> None:
        file, _ = QFileDialog.getOpenFileName(
            self, "Splash-Medium wählen", str(self.assets_dir),
            "Bilder und Animationen (*.webp *.gif *.png *.jpg *.jpeg *.bmp);;Alle Dateien (*)",
        )
        if file:
            self.select_media(_abs(file))

    def _browse_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Ordner mit PNG-Frames wählen", str(self.assets_dir))
        if folder:
            self.select_media(_abs(folder))

    def _browse_tracking(self) -> None:
        start = self.tracking_edit.text() or str(self.selected_media() or self.assets_dir)
        file, _ = QFileDialog.getOpenFileName(self, "Tracking-Datei wählen", start, "Tracking (*.track.json)")
        if file:
            self.tracking_edit.setText(file)

    def _on_media_selected(self, *_args: object) -> None:
        path = self.selected_media()
        if self._info_worker is not None and self._info_worker.isRunning():
            self._info_worker.requestInterruption()
            self._old_workers.append(self._info_worker)
        self._info_worker = None
        if path is None:
            self._media_info = None
            self._refresh_info()
            return
        self._media_info = describe_media(path)  # schnell: Kopfdaten, ohne alle Frames
        self._refresh_info()
        if self._media_info is not None and self._media_info.animated and not path.is_dir():
            worker = MediaInfoWorker(path)
            worker.ready.connect(self._on_media_info_ready)
            worker.finished.connect(lambda w=worker: self._forget_worker(w))
            self._info_worker = worker
            worker.start()

    def _on_media_info_ready(self, info: MediaInfo) -> None:
        if info.path == self.selected_media():
            self._media_info = info
            self._refresh_info()

    def _forget_worker(self, worker: MediaInfoWorker) -> None:
        if worker in self._old_workers:
            self._old_workers.remove(worker)
        if worker is self._info_worker:
            self._info_worker = None

    def _refresh_info(self) -> None:
        try:
            cfg = self.current_config()
        except ValueError:
            cfg = SplashConfig()
        info = self._media_info
        rows = media_info_rows(info, cfg) if info is not None else {"file": "– (nur Text)"}
        frames = info.frames if info is not None else 0
        rows["tracking"] = tracking_text(
            self.selected_media(), self.tracking_edit.text().strip(), frames, cfg.follow_tracking
        )
        for key, label in self._info.items():
            label.setText(rows.get(key, "–"))

    # ---------------------------------------------------------------- Splash

    def show_splash(self) -> None:
        """Zeigt den Splash mit den aktuellen Einstellungen (ein offener wird sofort ersetzt)."""
        self._refresh_info()
        try:
            cfg = self.current_config()
            link = self.current_link()
        except ValueError as exc:
            self._log(f"Ungültige Einstellung: {exc}")
            self.statusBar().showMessage(f"Ungültige Einstellung: {exc}", 6000)
            return

        if self._splash is not None:
            self._splash.close()  # ohne Animation, damit der neue gleich erscheint
        mode = DISPLAY_MODES[self.display_mode.currentIndex()][1]
        media = self.selected_media()
        lines = [line for line in self.lines_edit.toPlainText().splitlines() if line.strip()]
        splash = SplashScreen(
            self.program_edit.text(),
            version=self.version_edit.text().strip() or None,
            lines=lines,
            link=link,
            animation=media,
            tracking=self.tracking_edit.text().strip() or None,
            config=cfg,
            parent=self if mode == "child" else None,
        )
        splash.link_activated.connect(lambda url: self._event(f"Link angeklickt: {url}"))
        splash.playback_finished.connect(
            lambda: self._event(f"Alle Durchläufe gespielt (loop_count={cfg.loop_count})")
        )
        splash.closed.connect(lambda s=splash: self._on_splash_closed(s))
        if self.message_edit.text().strip():
            splash.set_message(self.message_edit.text().strip())
        if self.simulate_check.isChecked():
            self._simulate_messages(splash)

        self._splash = splash
        self._shown_at = time.monotonic()
        self.finish_btn.setEnabled(True)
        name = media.name if media is not None else "ohne Medium"
        self._event(f"Splash gezeigt: {name}")
        splash.show_centered(self if mode in ("over", "child") else None)

    def finish_splash(self) -> None:
        if self._splash is not None:
            self._splash.finish()

    def _simulate_messages(self, splash: SplashScreen) -> None:
        steps = iter([line for line in self.simulate_lines.toPlainText().splitlines() if line.strip()])
        timer = QTimer(splash)  # stirbt mit dem Splash

        def next_step() -> None:
            text = next(steps, None)
            if text is None:
                timer.stop()
                return
            splash.set_message(text)
            self._event(f"Statuszeile: {text}")

        timer.timeout.connect(next_step)
        timer.start(self.simulate_interval.value())

    def _on_splash_closed(self, splash: SplashScreen) -> None:
        if splash is not self._splash:
            return  # ein ersetzter Splash
        self._event("Splash geschlossen")
        self._splash = None
        self.finish_btn.setEnabled(False)

    def copy_config_code(self) -> None:
        try:
            code = config_code(self.current_config())
        except ValueError as exc:
            self._log(f"Ungültige Einstellung: {exc}")
            return
        QGuiApplication.clipboard().setText(code)
        self._log("In die Zwischenablage kopiert:\n" + code)
        self.statusBar().showMessage("SplashConfig-Code in die Zwischenablage kopiert.", 4000)

    # ------------------------------------------------------------------ Log

    def _log(self, text: str) -> None:
        self.log_edit.appendPlainText(text)

    def _event(self, text: str) -> None:
        """Ereignis des laufenden Splash mit Zeit seit dem Anzeigen."""
        self._log(f"{_decimal(time.monotonic() - self._shown_at)} s  {text}")

    # ---------------------------------------------------------------- Events

    def dragEnterEvent(self, event: QDragEnterEvent | None) -> None:
        if event is not None and event.mimeData() is not None and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent | None) -> None:
        if event is None or event.mimeData() is None:
            return
        paths = [_abs(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        for path in paths[1:]:
            if path.is_dir() or path.suffix.lower() in MEDIA_SUFFIXES:
                self._add_media_item(path)
        if paths:
            self.select_media(paths[0])
            event.acceptProposedAction()

    def closeEvent(self, event: QCloseEvent | None) -> None:
        if self._splash is not None:
            self._splash.close()
        for worker in [self._info_worker, *self._old_workers]:
            if worker is not None:
                worker.requestInterruption()
                worker.wait()
        logging.getLogger("qt_splash").removeHandler(self._log_handler)
        super().closeEvent(event)


# ---------------------------------------------------------------------------
# Start
# ---------------------------------------------------------------------------

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("animation", nargs="?", type=Path, help="Bild, Animation oder PNG-Ordner")
    parser.add_argument("--no-gui", action="store_true", help="ohne Testfenster, Splash direkt zeigen (wie früher)")
    parser.add_argument("--show", action="store_true", help="im Testfenster den Splash sofort zeigen")
    parser.add_argument("--auto-close", type=int, metavar="MS", help="nach MS Millisekunden schließen")
    parser.add_argument("--message", action="store_true", help="Statuszeilen wie beim Programmstart zeigen")
    parser.add_argument("--no-host", action="store_true", help="ohne Hauptfenster, auf dem Bildschirm zentriert")
    parser.add_argument("--loop-count", type=int, metavar="N", help="Durchläufe: 0 = endlos (Standard), 1 = einmal")
    parser.add_argument("--close-when-done", action="store_true", help="nach dem letzten Durchlauf schließen")
    return parser.parse_args(argv)


def run_without_gui(args: argparse.Namespace, app: QApplication) -> int:
    """Der frühere Ablauf: Host-Fenster (optional) und ein Splash, beim Schließen ist Schluss."""
    host = None
    if not args.no_host:
        host = QMainWindow()
        host.setWindowTitle("qt_splash – Demo-Host")
        host.resize(900, 700)
        host.show()

    # In der Demo verlinkt der Splash auf den aktuellen Commit dieses Repos.
    info = detect(DEMO_DIR)
    splash = SplashScreen(
        DEMO_PROGRAM_NAME,
        version=DEMO_VERSION,
        link=info.to_link() if info else None,
        animation=_abs(args.animation) if args.animation else DEFAULT_ANIMATION,
        config=SplashConfig(
            auto_close_ms=args.auto_close,
            loop_count=args.loop_count or 0,
            close_when_done=args.close_when_done,
        ),
    )
    splash.link_activated.connect(lambda url: print(f"Link geöffnet: {url}"))
    splash.playback_finished.connect(lambda: print("Alle Durchläufe gespielt"))
    splash.closed.connect(lambda: print("Splash geschlossen"))
    splash.closed.connect(app.quit)

    if args.message:
        steps = iter(DEMO_MESSAGES.splitlines())
        timer = QTimer(splash)
        timer.timeout.connect(lambda: splash.set_message(next(steps, "Bereit")))
        timer.start(800)

    splash.show_centered(host)
    return app.exec()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    app = QApplication(sys.argv)
    if args.no_gui:
        return run_without_gui(args, app)

    window = DemoWindow()
    window.apply_args(args)
    window.show()
    if args.show:
        QTimer.singleShot(0, window.show_splash)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

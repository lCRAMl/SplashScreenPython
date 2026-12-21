"""Tab „Splash“: SplashConfig einstellen und den echten Splash zeigen.

Zwei Wege, den Splash zu zeigen:

- **Splash zeigen (F5)** – wie beim Start aus dem Quellcode: Der Text wird zur
  Laufzeit gezeichnet und folgt dem Anker auf der Fläche.
- **Testlauf wie AUTOBUILD (F6)** – das Studio rechnet das Overlay mit genau diesem
  Text über denselben Weg wie der Build (``qt_splash.bake``) und zeigt den Splash
  damit. Das Rechnen selbst steuert das Fenster (``MainWindow.test_run``).

Die Hilfen ohne GUI (``config_code``, ``describe_media``, ``media_info_rows``)
stammen aus der früheren ``examples/demo.py``.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, fields
from pathlib import Path

from PyQt6.QtCore import QObject, QSize, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QFont, QGuiApplication, QImageReader
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFontComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QToolBox,
    QVBoxLayout,
    QWidget,
)

from qt_splash import SplashConfig, SplashLink, SplashScreen
from qt_splash.bake import TextContent
from qt_splash.buildinfo import detect
from qt_splash.sources import fit_size, png_sequence_files

from .look_panel import ColorEdit, SampleText
from .media import absolute

STUDIO_DIR = absolute(__file__).parent
DEFAULT_MESSAGES = "Lade Einstellungen …\nVerbinde …\nBereit"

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
_ALIGN_FLAGS = [_A.AlignLeft, _A.AlignHCenter, _A.AlignRight, _A.AlignTop, _A.AlignVCenter, _A.AlignBottom]

DISPLAY_MODES = [
    ("über dem Studio zentriert", "over"),
    ("Bildschirmmitte, ohne Host", "screen"),
    ("als Kind des Studios (parent=…)", "child"),
]


# ---------------------------------------------------------------------------
# Hilfen ohne GUI
# ---------------------------------------------------------------------------

def _decimal(value: float, digits: int = 2) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def _python_literal(value: object) -> str:
    """Wert als Python-Quelltext für den Config-Code."""
    if isinstance(value, Qt.AlignmentFlag):
        parts = [f"Qt.AlignmentFlag.{flag.name}" for flag in _ALIGN_FLAGS if value.value & flag.value]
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
    info = MediaInfo(path, f"Standbild ({fmt})", size.width(), size.height(), 1, file_bytes=path.stat().st_size)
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
            rows["duration"] = f"{_decimal(one_pass)} s pro Durchlauf · Ø {per_frame:.0f} ms/Frame{fps}"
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
            f"{frame_mb * info.frames:.0f} MB mit cache_all_frames (jetzt {cached}), sonst ≈ {frame_mb:.0f} MB"
        )
    else:
        rows["ram"] = f"≈ {frame_mb:.0f} MB"
    return rows


# ---------------------------------------------------------------------------
# Hintergrund-Arbeit und Log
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
    """Leitet Meldungen von qt_splash (z. B. „Overlay ignoriert“) ins Log des Tabs."""

    def __init__(self, bridge: _LogBridge) -> None:
        super().__init__(logging.INFO)
        self.bridge = bridge
        self.setFormatter(logging.Formatter("qt_splash %(levelname)s: %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.bridge.line.emit(self.format(record))
        except RuntimeError:
            pass  # Tab schon zerstört


_LOGGER = logging.getLogger("qt_splash")
_log_state = {"handlers": 0, "level": logging.NOTSET}


def _attach_log(handler: logging.Handler) -> None:
    """Handler anmelden; solange einer da ist, kommen auch INFO-Meldungen („Text aus gerechnetem Overlay“)."""
    if _log_state["handlers"] == 0:
        _log_state["level"] = _LOGGER.level
        if _LOGGER.getEffectiveLevel() > logging.INFO:
            _LOGGER.setLevel(logging.INFO)
    _log_state["handlers"] += 1
    _LOGGER.addHandler(handler)


def _detach_log(handler: logging.Handler) -> None:
    if handler not in _LOGGER.handlers:
        return
    _LOGGER.removeHandler(handler)
    _log_state["handlers"] -= 1
    if _log_state["handlers"] == 0:
        _LOGGER.setLevel(_log_state["level"])


# ---------------------------------------------------------------------------
# Widgets
# ---------------------------------------------------------------------------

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


def _page() -> tuple[QScrollArea, QFormLayout]:
    """Seite der Werkzeugleiste: Formular oben, scrollt bei Bedarf, nie waagerecht."""
    body = QWidget()
    outer = QVBoxLayout(body)
    form = QFormLayout()
    outer.addLayout(form)
    outer.addStretch(1)
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setFrameShape(QScrollArea.Shape.NoFrame)
    area.setWidget(body)
    return area, form


def _note(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet("color: #8b949e;")
    return label


INFO_ROWS = [
    ("file", "Datei:"),
    ("kind", "Typ:"),
    ("resolution", "Auflösung:"),
    ("frames", "Frames:"),
    ("duration", "Dauer:"),
    ("passes", "Durchläufe:"),
    ("file_size", "Dateigröße:"),
    ("ram", "RAM:"),
    ("text", "Laufzeit-Text:"),
]


class SplashPanel(QWidget):
    """SplashConfig, Text und Medien-Infos; zeigt den Splash und protokolliert, was er tut."""

    show_requested = pyqtSignal()       # F5: Laufzeit-Text
    test_run_requested = pyqtSignal()   # F6: Overlay rechnen wie AUTOBUILD
    content_changed = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._splash: SplashScreen | None = None
        self._shown_at = 0.0
        self._media: Path | None = None
        self._media_info: MediaInfo | None = None
        self._text_info = "–"
        self._info_worker: MediaInfoWorker | None = None
        self._old_workers: list[MediaInfoWorker] = []

        self._bridge = _LogBridge(self)
        self._bridge.line.connect(self.log)
        self._log_handler = _QtLogHandler(self._bridge)
        _attach_log(self._log_handler)

        layout = QVBoxLayout(self)
        self.show_btn = QPushButton("▶ Splash zeigen (F5)")
        self.show_btn.setToolTip("Wie beim Start aus dem Quellcode: Text zur Laufzeit, folgt dem Anker auf der Fläche")
        self.show_btn.clicked.connect(self.show_requested)
        self.test_btn = QPushButton("▶ Testlauf wie AUTOBUILD (F6)")
        self.test_btn.setToolTip(
            "Rechnet das Overlay mit genau diesem Text wie der Build (qt_splash.bake) in einen Arbeitsordner "
            "und zeigt den Splash damit – mit dem aktuellen, auch ungespeicherten Stand"
        )
        self.test_btn.clicked.connect(self.test_run_requested)
        row = QHBoxLayout()
        row.addWidget(self.show_btn)
        row.addWidget(self.test_btn)
        layout.addLayout(row)

        self.finish_btn = QPushButton("Schließen")
        self.finish_btn.setToolTip("finish(): Pop-Down-Animation, danach Signal closed")
        self.finish_btn.setEnabled(False)
        self.finish_btn.clicked.connect(self.finish_splash)
        copy_btn = QPushButton("Config-Code kopieren")
        copy_btn.setToolTip("SplashConfig(…) mit allen geänderten Werten in die Zwischenablage")
        copy_btn.clicked.connect(self.copy_config_code)
        reset_btn = QPushButton("Standardwerte")
        reset_btn.setToolTip("Alle Werte auf SplashConfig() zurück (der Text bleibt)")
        reset_btn.clicked.connect(self.reset_settings)
        row = QHBoxLayout()
        row.addWidget(self.finish_btn)
        row.addWidget(copy_btn)
        row.addWidget(reset_btn)
        layout.addLayout(row)

        self.toolbox = QToolBox()
        self.toolbox.addItem(self._build_content_page(), "Text und Statuszeile")
        self.toolbox.addItem(self._build_runtime_page(), "Laufzeit-Text (Start ohne Build)")
        self.toolbox.addItem(self._build_playback_page(), "Ablauf und Schließen")
        self.toolbox.addItem(self._build_window_page(), "Fenster und Animation")
        self.toolbox.addItem(self._build_info_page(), "Medien-Infos")
        layout.addWidget(self.toolbox, 1)

        layout.addWidget(QLabel("Log:"))
        self.log_edit = QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setMaximumBlockCount(1000)
        self.log_edit.setMaximumHeight(150)
        layout.addWidget(self.log_edit)

        # Medien-Infos rechnen mit Tempo, Durchläufen, Größe usw. → bei Änderung neu
        for spin in (self.loop_count, self.speed, self.size_w, self.size_h, self.png_fps, self.png_buffer):
            spin.valueChanged.connect(self.refresh_info)
        for box in (self.close_when_done, self.size_check, self.cache_all, self.follow_tracking, self.use_overlay):
            box.toggled.connect(self.refresh_info)
        self.version_format.textChanged.connect(self.content_changed)
        self.reset_settings()

    # ---------------------------------------------------------------- Aufbau

    def _build_content_page(self) -> QWidget:
        page, form = _page()
        self.sample_text = SampleText()
        self.sample_text.changed.connect(self.content_changed)
        form.addRow(self.sample_text)
        form.addRow(_note("Derselbe Text wie im Tab „Text & Look“. Beim Build kommen die Werte aus der Build-Info."))
        self.link_url = QLineEdit()
        self.link_url.setPlaceholderText("https://… (leer: aus git)")
        self.link_url.setToolTip("Ziel des Links im Splash; wird nicht eingebrannt")
        git_btn = QPushButton("Aus Git")
        git_btn.setToolTip("Link-Text und URL vom aktuellen Commit im Repository des Mediums")
        git_btn.clicked.connect(self.fill_from_git)
        url_row = QHBoxLayout()
        url_row.addWidget(self.link_url, 1)
        url_row.addWidget(git_btn)
        form.addRow("Link-URL:", url_row)
        self.message_edit = QLineEdit()
        self.message_edit.setPlaceholderText("leer = keine")
        self.message_edit.setToolTip("Statuszeile per set_message() – bleibt auch mit Overlay Laufzeit-Text")
        form.addRow("Statuszeile:", self.message_edit)
        self.simulate_check = QCheckBox("Statuszeilen wie beim Start durchlaufen")
        self.simulate_lines = QPlainTextEdit()
        self.simulate_lines.setMaximumHeight(64)
        self.simulate_interval = _spin(50, 60_000, " ms")
        self.simulate_check.toggled.connect(self.simulate_lines.setEnabled)
        self.simulate_check.toggled.connect(self.simulate_interval.setEnabled)
        form.addRow(self.simulate_check)
        form.addRow("Zeilen:", self.simulate_lines)
        form.addRow("Abstand:", self.simulate_interval)
        return page

    def _build_runtime_page(self) -> QWidget:
        page, form = _page()
        form.addRow(_note("Gilt nur, wenn kein Overlay benutzt wird: beim Start aus dem Quellcode "
                          "und für „Splash zeigen“."))
        self.system_font = QCheckBox("Systemschrift (font_family=None)")
        self.font_combo = QFontComboBox()
        self.font_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.font_combo.setMinimumContentsLength(10)
        self.system_font.toggled.connect(lambda on: self.font_combo.setEnabled(not on))
        self.font_size = _dspin(4, 200, 1, 1)
        self.title_scale = _dspin(0.1, 5, 0.05)
        self.message_scale = _dspin(0.1, 5, 0.05)
        self.bold = QCheckBox("fett")
        self.text_color = ColorEdit()
        self.outline_color = ColorEdit()
        self.outline_px = _dspin(0, 20, 0.5, 1)
        self.link_color = ColorEdit()
        self.version_format = QLineEdit()
        self.version_format.setToolTip("Gilt auch für den eingebrannten Text – Platzhalter {version}")
        self.pos_x = _dspin(0, 1, 0.005, 3)
        self.pos_y = _dspin(0, 1, 0.005, 3)
        self.alignment = QComboBox()
        for name, _flag in ALIGNMENTS:
            self.alignment.addItem(name)
        self.follow_tracking = QCheckBox("Text folgt der Fläche (follow_tracking)")
        self.use_overlay = QCheckBox("Overlay vom Build benutzen (use_overlay)")

        form.addRow("Schrift:", self.system_font)
        form.addRow("", self.font_combo)
        form.addRow("Größe (pt):", self.font_size)
        form.addRow("× Programmname:", self.title_scale)
        form.addRow("× Statuszeile:", self.message_scale)
        form.addRow("", self.bold)
        form.addRow("Textfarbe:", self.text_color)
        form.addRow("Konturfarbe:", self.outline_color)
        form.addRow("Kontur (px):", self.outline_px)
        form.addRow("Linkfarbe:", self.link_color)
        form.addRow("Versions-Format:", self.version_format)
        form.addRow("Position X:", self.pos_x)
        form.addRow("Position Y:", self.pos_y)
        form.addRow("Ausrichtung:", self.alignment)
        form.addRow("", self.follow_tracking)
        form.addRow("", self.use_overlay)
        form.addRow(_note("text_position (0…1) gilt nur ohne Fläche; mit Fläche sitzt der gewählte Punkt "
                          "des Textblocks auf dem Anker (Tab „Fläche“, Umschalt + Ziehen)."))
        return page

    def _build_playback_page(self) -> QWidget:
        page, form = _page()
        self.loop_count = _spin(0, 9999)
        self.loop_count.setSpecialValueText("endlos (0)")
        self.close_when_done = QCheckBox("nach dem letzten Durchlauf schließen")
        self.loop_count.valueChanged.connect(lambda n: self.close_when_done.setEnabled(n > 0))
        self.speed = _spin(1, 1000, " %")
        self.auto_close_check = QCheckBox("automatisch schließen nach")
        self.auto_close_ms = _spin(0, 600_000, " ms")
        self.auto_close_check.toggled.connect(self.auto_close_ms.setEnabled)
        auto_row = QHBoxLayout()
        auto_row.addWidget(self.auto_close_check)
        auto_row.addWidget(self.auto_close_ms, 1)
        self.close_on_click = QCheckBox("Klick schließt (close_on_click)")
        self.open_links = QCheckBox("Link im Browser öffnen (open_links)")
        self.close_on_link = QCheckBox("nach Link-Klick schließen (close_on_link)")

        form.addRow("Durchläufe:", self.loop_count)
        form.addRow("", self.close_when_done)
        form.addRow("Tempo:", self.speed)
        form.addRow(auto_row)
        form.addRow("", self.close_on_click)
        form.addRow("", self.open_links)
        form.addRow("", self.close_on_link)
        return page

    def _build_window_page(self) -> QWidget:
        page, form = _page()
        self.intro_ms = _spin(0, 10_000, " ms")
        self.settle_ms = _spin(0, 10_000, " ms")
        self.fade_ms = _spin(0, 10_000, " ms")
        self.start_scale = _dspin(0.05, 3, 0.01)
        self.overshoot_scale = _dspin(0.05, 3, 0.01)
        self.size_check = QCheckBox("begrenzen")
        self.size_w = _spin(1, 10_000, " px")
        self.size_h = _spin(1, 10_000, " px")
        self.size_check.toggled.connect(self.size_w.setEnabled)
        self.size_check.toggled.connect(self.size_h.setEnabled)
        size_row = QHBoxLayout()
        size_row.addWidget(self.size_check)
        size_row.addWidget(self.size_w, 1)
        size_row.addWidget(QLabel("×"))
        size_row.addWidget(self.size_h, 1)
        self.vertical_offset = _spin(-5000, 5000, " px")
        self.stay_on_top = QCheckBox("immer im Vordergrund (stay_on_top)")
        self.cache_all = QCheckBox("alle Frames im RAM (cache_all_frames)")
        self.png_fps = _spin(1, 240, " fps")
        self.png_buffer = _spin(1, 100_000, " Frames")
        self.display_mode = QComboBox()
        for text, _key in DISPLAY_MODES:
            self.display_mode.addItem(text)
        self.no_media = QCheckBox("ohne Medium (nur Text)")

        form.addRow("Intro:", self.intro_ms)
        form.addRow("Settle:", self.settle_ms)
        form.addRow("Fade:", self.fade_ms)
        form.addRow("Start-Scale:", self.start_scale)
        form.addRow("Overshoot:", self.overshoot_scale)
        form.addRow("Max. Größe:", size_row)
        form.addRow("Versatz senkrecht:", self.vertical_offset)
        form.addRow("", self.stay_on_top)
        form.addRow("", self.cache_all)
        form.addRow("PNG-Ordner FPS:", self.png_fps)
        form.addRow("PNG-Ordner Puffer:", self.png_buffer)
        form.addRow("Anzeigen:", self.display_mode)
        form.addRow("", self.no_media)
        return page

    def _build_info_page(self) -> QWidget:
        page, form = _page()
        self._info: dict[str, QLabel] = {}
        for key, caption in INFO_ROWS:
            value = QLabel("–")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(caption, value)
            self._info[key] = value
        return page

    # -------------------------------------------------------- Einstellungen

    def reset_settings(self) -> None:
        """Alle Felder auf SplashConfig() zurück; der Text bleibt."""
        self.apply_config(SplashConfig())
        self.message_edit.setText("")
        self.simulate_check.setChecked(False)
        self.simulate_lines.setPlainText(DEFAULT_MESSAGES)
        self.simulate_lines.setEnabled(False)
        self.simulate_interval.setValue(800)
        self.simulate_interval.setEnabled(False)
        self.display_mode.setCurrentIndex(0)
        self.no_media.setChecked(False)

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
        self.text_color.set_text(cfg.text_color)
        self.outline_color.set_text(cfg.outline_color)
        self.outline_px.setValue(cfg.outline_px)
        self.link_color.set_text(cfg.link_color)
        self.version_format.setText(cfg.version_format)

        self.pos_x.setValue(cfg.text_position[0])
        self.pos_y.setValue(cfg.text_position[1])
        flags = [flag for _name, flag in ALIGNMENTS]
        self.alignment.setCurrentIndex(flags.index(cfg.text_alignment) if cfg.text_alignment in flags else 1)
        self.follow_tracking.setChecked(cfg.follow_tracking)
        self.use_overlay.setChecked(cfg.use_overlay)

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
            use_overlay=self.use_overlay.isChecked(),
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

    def content(self) -> TextContent:
        """Text auf dem Splash, wie ihn der Build einbrennen würde. :raises ValueError:"""
        return self.sample_text.content(self.version_format.text())

    def current_link(self, link_text: str | None) -> SplashLink | None:
        """Link mit der URL aus dem Feld; leer → aus git. :raises ValueError: keine URL zu finden."""
        if not link_text:
            return None
        if not self.link_url.text().strip():
            info = self._git_info()
            if info is not None and info.commit_url:
                self.link_url.setText(info.commit_url)
        url = self.link_url.text().strip()
        if not url:
            raise ValueError("Link-URL fehlt – eintragen oder Link-Text leeren")
        return SplashLink(link_text, url)

    def fill_from_git(self) -> None:
        info = self._git_info()
        if info is None:
            self.log("Kein Git-Repository gefunden – Link bleibt, wie er ist")
            return
        sample = self.sample_text.sample()
        sample["link"] = info.link_text()
        self.sample_text.set_sample(sample)
        self.link_url.setText(info.commit_url or "")
        self.content_changed.emit()
        self.log(f"Aus Git: {info.link_text()}" + ("" if info.commit_url else " (ohne Remote – keine URL)"))

    def _git_info(self):  # noqa: ANN202 – GitInfo | None
        """Commit im Repository des Mediums, sonst in dem des Studios."""
        folders = [self._media if self._media is not None and self._media.is_dir() else None,
                   self._media.parent if self._media is not None else None, STUDIO_DIR]
        for folder in folders:
            if folder is not None and folder.is_dir():
                info = detect(folder)
                if info is not None:
                    return info
        return None

    # ---------------------------------------------------------------- Medien

    def set_media(self, path: Path | None) -> None:
        """Medien-Infos für ``path``; die Dauer wird im Hintergrund ermittelt."""
        self._media = path
        if self._info_worker is not None and self._info_worker.isRunning():
            self._info_worker.requestInterruption()
            self._old_workers.append(self._info_worker)
            self._info_worker.finished.connect(
                lambda w=self._info_worker: self._old_workers.remove(w) if w in self._old_workers else None
            )
        self._info_worker = None
        self._media_info = describe_media(path) if path is not None else None
        self.refresh_info()
        if path is not None and self._media_info is not None and self._media_info.animated and not path.is_dir():
            worker = MediaInfoWorker(path)
            worker.ready.connect(self._on_media_info_ready)
            self._info_worker = worker
            worker.start()

    def set_text_info(self, text: str) -> None:
        """Wohin der Laufzeit-Text gehört (vom Fenster: Fläche, alte .track.json, fest)."""
        if text != self._text_info:
            self._text_info = text
            self.refresh_info()

    def _on_media_info_ready(self, info: MediaInfo) -> None:
        if info.path == self._media:
            self._media_info = info
            self.refresh_info()

    def refresh_info(self) -> None:
        try:
            cfg = self.current_config()
        except ValueError:
            cfg = SplashConfig()
        info = self._media_info
        rows = media_info_rows(info, cfg) if info is not None else {"file": "– (kein Medium)"}
        rows["text"] = self._text_info if cfg.follow_tracking else "fest an text_position (follow_tracking aus)"
        for key, label in self._info.items():
            label.setText(rows.get(key, "–"))

    # ---------------------------------------------------------------- Splash

    def show_splash(
        self,
        media: Path | None,
        *,
        tracking: Path | None = None,
        overlay: Path | None = None,
        content: TextContent | None = None,
        label: str = "Laufzeit-Text",
    ) -> SplashScreen | None:
        """Zeigt den Splash mit den aktuellen Einstellungen; ein offener wird sofort ersetzt.

        ``content``: fester Text (z. B. der, mit dem gerade das Overlay gerechnet wurde).
        """
        self.refresh_info()
        try:
            cfg = self.current_config()
            content = content or self.content()
            link = self.current_link(content.link_text)
        except ValueError as exc:
            self.log(f"Ungültige Einstellung: {exc}")
            return None

        if self._splash is not None:
            self._splash.close()  # ohne Animation, damit der neue gleich erscheint
        if self.no_media.isChecked():
            media = tracking = overlay = None
        mode = DISPLAY_MODES[self.display_mode.currentIndex()][1]
        host = self.window()
        splash = SplashScreen(
            content.program_name,
            version=content.version,
            lines=content.lines,
            link=link,
            animation=media,
            tracking=tracking,
            overlay=overlay,
            config=cfg,
            parent=host if mode == "child" else None,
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
        self._event(f"Splash gezeigt ({label}): {name}")
        splash.show_centered(host if mode in ("over", "child") else None)
        return splash

    @property
    def splash(self) -> SplashScreen | None:
        return self._splash

    def finish_splash(self) -> None:
        if self._splash is not None:
            self._splash.finish()

    def close_splash(self) -> None:
        if self._splash is not None:
            self._splash.close()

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
            self.log(f"Ungültige Einstellung: {exc}")
            return
        QGuiApplication.clipboard().setText(code)
        self.log("In die Zwischenablage kopiert:\n" + code)

    # ------------------------------------------------------------------ Log

    def log(self, text: str) -> None:
        self.log_edit.appendPlainText(text)

    def _event(self, text: str) -> None:
        """Ereignis des laufenden Splash mit Zeit seit dem Anzeigen."""
        self.log(f"{_decimal(time.monotonic() - self._shown_at)} s  {text}")

    def shutdown(self) -> None:
        """Beim Schließen des Studios: Splash zu, Hintergrund-Leser stoppen, Log abmelden."""
        self.close_splash()
        for worker in [self._info_worker, *self._old_workers]:
            if worker is not None:
                worker.requestInterruption()
                worker.wait()
        _detach_log(self._log_handler)

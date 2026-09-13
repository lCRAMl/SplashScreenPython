"""Tracking-Editor für qt_splash: legt fest, welchem Bildpunkt der Splash-Text folgt.

    pip install -e ".[tools]"
    python tools/track_editor.py [MEDIUM]

Ergebnis ist eine ``<medium>.track.json`` neben dem Medium; ``SplashScreen``
findet sie automatisch.

Bedienung
    Punkt-Modus (P)         Klick setzt im aktuellen Frame einen Keyframe, Ziehen verschiebt ihn
    Text-Modus (T)          Text ziehen legt den Offset zum Punkt fest (auch: Shift gedrückt halten)
    ← / →, Pos1 / Ende      Frame wechseln
    Bild↑ / Bild↓           vorheriger / nächster Keyframe
    Leertaste               Abspielen / Anhalten
    Entf                    Keyframe im aktuellen Frame löschen
    Strg+O / Strg+S         Öffnen / Speichern
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PyQt6.QtCore import QObject, QPointF, QRectF, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QActionGroup,
    QBrush,
    QCloseEvent,
    QColor,
    QGuiApplication,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
    QPolygonF,
    QTransform,
)
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSlider,
    QSpinBox,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

import tracking_core as core
from qt_splash import SplashConfig, TrackData, TrackError, __version__, load_track, save_track, sidecar_path
from qt_splash.outlined_text import OutlinedTextBlock, build_text_lines

_A = Qt.AlignmentFlag

# Schlüssel → (Anzeige, Flags, Python-Code für SplashConfig)
ALIGNMENTS: dict[str, tuple[str, Qt.AlignmentFlag, str]] = {
    "top-center": ("Oben mittig (Standard)", _A.AlignTop | _A.AlignHCenter,
                   "Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop"),
    "center": ("Mitte", _A.AlignCenter, "Qt.AlignmentFlag.AlignCenter"),
    "bottom-center": ("Unten mittig", _A.AlignBottom | _A.AlignHCenter,
                      "Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom"),
    "top-left": ("Oben links", _A.AlignTop | _A.AlignLeft, "Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop"),
    "center-left": ("Links mittig", _A.AlignVCenter | _A.AlignLeft,
                    "Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter"),
    "bottom-left": ("Unten links", _A.AlignBottom | _A.AlignLeft,
                    "Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom"),
    "top-right": ("Oben rechts", _A.AlignTop | _A.AlignRight, "Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop"),
    "center-right": ("Rechts mittig", _A.AlignVCenter | _A.AlignRight,
                     "Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter"),
    "bottom-right": ("Unten rechts", _A.AlignBottom | _A.AlignRight,
                     "Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom"),
}

COLOR_OK = QColor(63, 157, 90)
COLOR_LOW = QColor(192, 57, 43)
COLOR_KEY = QColor(241, 196, 15)
COLOR_POINT = QColor(255, 0, 200)


@dataclass
class PreviewSettings:
    """Text, mit dem der Editor die Vorschau zeichnet – sollte zur SplashConfig des Programms passen."""

    program_name: str = "Gallery Downloader"
    version: str = "0.41"
    link_text: str = "Commit 665907e"
    message: str = ""
    font_size_pt: float = 20.0
    alignment: str = "top-center"

    @classmethod
    def from_dict(cls, data: Any) -> PreviewSettings:
        defaults = cls()
        if not isinstance(data, dict):
            return defaults
        values = {k: type(getattr(defaults, k))(data[k]) for k in asdict(defaults) if k in data}
        settings = cls(**values)
        if settings.alignment not in ALIGNMENTS:
            settings.alignment = defaults.alignment
        return settings

    def config(self) -> SplashConfig:
        return SplashConfig(font_size_pt=self.font_size_pt, text_alignment=ALIGNMENTS[self.alignment][1])

    def code(self, track_name: str) -> str:
        return (
            f"SplashConfig(font_size_pt={self.font_size_pt:g}, "
            f"text_alignment={ALIGNMENTS[self.alignment][2]})  # Tracking: {track_name}"
        )


# ---------------------------------------------------------------------------
# Zustand
# ---------------------------------------------------------------------------

class EditorModel(QObject):
    """Zustand des Editors. Keyframes und Pfad in Pixeln des Mediums, Offset relativ (0..1)."""

    changed = pyqtSignal()
    frame_changed = pyqtSignal(int)
    tracking_inputs_changed = pyqtSignal()  # Keyframes oder Radius → neu tracken

    def __init__(self) -> None:
        super().__init__()
        self.frames: core.FrameStack | None = None
        self.media_path: Path | None = None
        self.keyframes: dict[int, core.Point] = {}
        self.result: core.TrackResult | None = None
        self.radius = 64
        self.smoothing = 3
        self.offset: core.Point = (0.0, 0.0)
        self.current = 0
        self.dirty = False
        self._smoothed: np.ndarray | None = None

    @property
    def frame_count(self) -> int:
        return len(self.frames) if self.frames is not None else 0

    def smoothed(self) -> np.ndarray | None:
        if self.result is None:
            return None
        if self._smoothed is None:
            self._smoothed = core.smooth(self.result.points, self.smoothing, self.keyframes)
        return self._smoothed

    def point(self, frame: int) -> core.Point | None:
        if frame in self.keyframes:
            return self.keyframes[frame]
        path = self.smoothed()
        if path is not None:
            return float(path[frame, 0]), float(path[frame, 1])
        if self.keyframes:
            return self.keyframes[min(self.keyframes, key=lambda k: abs(k - frame))]
        return None

    def confidence(self, frame: int) -> float | None:
        if frame in self.keyframes:
            return 1.0
        return float(self.result.confidence[frame]) if self.result is not None else None

    def low_confidence_frames(self) -> int:
        if self.result is None:
            return 0
        low = self.result.confidence < core.LOW_CONFIDENCE
        low[list(self.keyframes)] = False
        return int(low.sum())

    # --- Änderungen ---------------------------------------------------------

    def load(self, frames: core.FrameStack, media_path: Path) -> None:
        self.frames, self.media_path = frames, media_path
        self.keyframes, self.result, self._smoothed = {}, None, None
        self.offset, self.current, self.dirty = (0.0, 0.0), 0, False
        self.frame_changed.emit(0)
        self.changed.emit()

    def restore(self, keyframes: dict[int, core.Point], radius: int, smoothing: int, offset: core.Point) -> None:
        self.keyframes = {k: p for k, p in keyframes.items() if 0 <= k < self.frame_count}
        self.radius, self.smoothing, self.offset = radius, smoothing, offset
        self.result, self._smoothed, self.dirty = None, None, False
        self.changed.emit()
        self.tracking_inputs_changed.emit()

    def set_frame(self, frame: int) -> None:
        frame = max(0, min(frame, self.frame_count - 1))
        if frame != self.current and self.frame_count:
            self.current = frame
            self.frame_changed.emit(frame)
            self.changed.emit()

    def set_keyframe(self, frame: int, point: core.Point, *, final: bool = True) -> None:
        self.keyframes[frame] = point
        self._touch(tracking=final)

    def remove_keyframe(self, frame: int) -> bool:
        if self.keyframes.pop(frame, None) is None:
            return False
        if not self.keyframes:
            self.result = None
        self._touch(tracking=True)
        return True

    def clear_keyframes(self) -> None:
        self.keyframes, self.result = {}, None
        self._touch(tracking=True)

    def set_radius(self, radius: int) -> None:
        if radius != self.radius:
            self.radius = radius
            self._touch(tracking=True)

    def set_smoothing(self, strength: int) -> None:
        if strength != self.smoothing:
            self.smoothing = strength
            self._touch()

    def set_offset(self, offset: core.Point) -> None:
        self.offset = offset
        self._touch()

    def set_result(self, result: core.TrackResult | None) -> None:
        self.result, self._smoothed = result, None
        self.changed.emit()

    def mark_dirty(self) -> None:
        self._touch()

    def mark_saved(self) -> None:
        self.dirty = False
        self.changed.emit()

    def _touch(self, *, tracking: bool = False) -> None:
        self._smoothed = None
        self.dirty = True
        self.changed.emit()
        if tracking:
            self.tracking_inputs_changed.emit()


# ---------------------------------------------------------------------------
# Hintergrund-Threads
# ---------------------------------------------------------------------------

class LoadWorker(QThread):
    progress = pyqtSignal(int, int)
    loaded = pyqtSignal(object, object)  # Pfad, FrameStack
    failed = pyqtSignal(str)

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path

    def run(self) -> None:
        try:
            stack = core.load_frames(self.path, progress=self.progress.emit, cancelled=self.isInterruptionRequested)
        except core.Cancelled:
            return
        except Exception as exc:  # noqa: BLE001 – Meldung an die Oberfläche
            self.failed.emit(str(exc))
            return
        self.loaded.emit(self.path, stack)


class TrackWorker(QThread):
    progress = pyqtSignal(int, int)
    done = pyqtSignal(int, object)  # Generation, TrackResult
    failed = pyqtSignal(str)

    def __init__(self, generation: int, gray: list[np.ndarray], keyframes: dict[int, core.Point], radius: int) -> None:
        super().__init__()
        self.generation = generation
        self._gray, self._keyframes, self._radius = gray, keyframes, radius

    def run(self) -> None:
        try:
            result = core.track(
                self._gray, self._keyframes, self._radius,
                progress=self.progress.emit, cancelled=self.isInterruptionRequested,
            )
        except core.Cancelled:
            return
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))
            return
        self.done.emit(self.generation, result)


# ---------------------------------------------------------------------------
# Ansichten
# ---------------------------------------------------------------------------

def _diamond(center: QPointF, r: float) -> QPolygonF:
    x, y = center.x(), center.y()
    return QPolygonF([QPointF(x, y - r), QPointF(x + r, y), QPointF(x, y + r), QPointF(x - r, y)])


class FrameView(QWidget):
    """Zeigt den Frame mit Pfad, Keyframes, Punkt und Textvorschau; Maus setzt Punkt oder Offset."""

    MODE_POINT, MODE_TEXT = "point", "text"

    def __init__(self, model: EditorModel) -> None:
        super().__init__()
        self.model = model
        self.mode = self.MODE_POINT
        self.text_block: OutlinedTextBlock | None = None
        self._drag: str | None = None
        self._drag_start = QPointF()
        self._offset_start: core.Point = (0.0, 0.0)
        self.setMinimumSize(320, 240)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        tile = QPixmap(16, 16)
        tile.fill(QColor("#3a3a3a"))
        painter = QPainter(tile)
        painter.fillRect(0, 0, 8, 8, QColor("#2c2c2c"))
        painter.fillRect(8, 8, 8, 8, QColor("#2c2c2c"))
        painter.end()
        self._checker = QBrush(tile)
        model.changed.connect(self.update)

    def set_text_block(self, block: OutlinedTextBlock) -> None:
        self.text_block = block
        self.update()

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self._update_cursor(None)

    # --- Geometrie ----------------------------------------------------------

    def _source_size(self) -> tuple[int, int]:
        assert self.model.frames is not None
        return self.model.frames.source_size

    def image_rect(self) -> QRectF:
        w, h = self._source_size()
        area = QRectF(self.rect()).adjusted(12, 12, -12, -12)
        scale = max(1e-6, min(area.width() / w, area.height() / h))
        center = area.center()
        return QRectF(center.x() - w * scale / 2, center.y() - h * scale / 2, w * scale, h * scale)

    def to_view(self, point: core.Point) -> QPointF:
        rect, (w, _) = self.image_rect(), self._source_size()
        scale = rect.width() / w
        return QPointF(rect.x() + point[0] * scale, rect.y() + point[1] * scale)

    def to_source(self, pos: QPointF) -> core.Point:
        rect, (w, h) = self.image_rect(), self._source_size()
        scale = rect.width() / w
        x = (pos.x() - rect.x()) / scale
        y = (pos.y() - rect.y()) / scale
        return min(max(x, 0.0), w - 1.0), min(max(y, 0.0), h - 1.0)

    def text_transform(self, point: core.Point) -> QTransform:
        """Wie ``SplashScreen._text_transform``: Anker relativ zum Bild, Schrift mit der Anzeige skaliert."""
        rect, (w, h) = self.image_rect(), self._source_size()
        ax = point[0] / w + self.model.offset[0]
        ay = point[1] / h + self.model.offset[1]
        transform = QTransform()
        transform.translate(rect.x() + ax * rect.width(), rect.y() + ay * rect.height())
        scale = rect.width() / w
        transform.scale(scale, scale)
        return transform

    def text_rect(self) -> QRectF | None:
        point = self.model.point(self.model.current) if self.model.frames is not None else None
        if point is None or self.text_block is None:
            return None
        return self.text_transform(point).mapRect(self.text_block.bounding_rect())

    # --- Zeichnen -----------------------------------------------------------

    def paintEvent(self, event: QPaintEvent | None) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#1e1e1e"))
        model = self.model
        if model.frames is None:
            painter.setPen(QColor("#9a9a9a"))
            painter.drawText(
                self.rect(), Qt.AlignmentFlag.AlignCenter,
                "Medium öffnen: Strg+O (WebP, GIF, Bild) oder Strg+Umschalt+O (PNG-Ordner)",
            )
            return

        rect = self.image_rect()
        painter.fillRect(rect, self._checker)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(rect, model.frames.display[model.current])
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        self._paint_path(painter)
        point = model.point(model.current)
        if point is None:
            painter.setPen(QColor("#ffffff"))
            painter.drawText(
                rect.adjusted(0, 8, 0, 0), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter,
                "Klicke auf den Bildpunkt, dem der Text folgen soll",
            )
            return
        self._paint_text(painter, point)
        self._paint_marker(painter, point)

    def _paint_path(self, painter: QPainter) -> None:
        model = self.model
        path = model.smoothed()
        if path is not None and len(path) > 1:
            confidence = model.result.confidence if model.result is not None else None
            for i in range(len(path) - 1):
                low = confidence is not None and min(confidence[i], confidence[i + 1]) < core.LOW_CONFIDENCE
                color = QColor(COLOR_LOW if low else COLOR_OK)
                color.setAlpha(200)
                painter.setPen(QPen(color, 2))
                painter.drawLine(self.to_view(tuple(path[i])), self.to_view(tuple(path[i + 1])))
        painter.setPen(QPen(QColor(0, 0, 0, 160), 1))
        painter.setBrush(COLOR_KEY)
        for frame, point in model.keyframes.items():
            if frame != model.current:
                painter.drawPolygon(_diamond(self.to_view(point), 4))
        painter.setBrush(Qt.BrushStyle.NoBrush)

    def _paint_text(self, painter: QPainter, point: core.Point) -> None:
        if self.text_block is None:
            return
        painter.save()
        painter.setTransform(self.text_transform(point))
        self.text_block.paint(painter)
        painter.restore()
        if self._effective_mode(None) == self.MODE_TEXT:
            rect = self.text_rect()
            if rect is not None:
                painter.setPen(QPen(QColor(255, 255, 255, 180), 1, Qt.PenStyle.DashLine))
                painter.drawRect(rect)

    def _paint_marker(self, painter: QPainter, point: core.Point) -> None:
        model = self.model
        center = self.to_view(point)
        scale = self.image_rect().width() / self._source_size()[0]
        is_key = model.current in model.keyframes

        # Patch, der beim Tracking als Vorlage dient
        r = model.radius * scale
        painter.setPen(QPen(QColor(255, 255, 255, 170 if is_key else 70), 1, Qt.PenStyle.DashLine))
        painter.drawRect(QRectF(center.x() - r, center.y() - r, 2 * r, 2 * r))

        painter.setPen(QPen(QColor(0, 0, 0, 200), 3))
        painter.drawLine(QPointF(center.x() - 12, center.y()), QPointF(center.x() + 12, center.y()))
        painter.drawLine(QPointF(center.x(), center.y() - 12), QPointF(center.x(), center.y() + 12))
        painter.setPen(QPen(COLOR_POINT, 1.5))
        painter.drawLine(QPointF(center.x() - 12, center.y()), QPointF(center.x() + 12, center.y()))
        painter.drawLine(QPointF(center.x(), center.y() - 12), QPointF(center.x(), center.y() + 12))
        if is_key:
            painter.setPen(QPen(QColor(0, 0, 0, 200), 1))
            painter.setBrush(COLOR_KEY)
            painter.drawPolygon(_diamond(center, 5))
            painter.setBrush(Qt.BrushStyle.NoBrush)

    # --- Maus ---------------------------------------------------------------

    def _effective_mode(self, event: QMouseEvent | None) -> str:
        modifiers = event.modifiers() if event is not None else QGuiApplication.keyboardModifiers()
        return self.MODE_TEXT if modifiers & Qt.KeyboardModifier.ShiftModifier else self.mode

    def _update_cursor(self, event: QMouseEvent | None) -> None:
        if self.model.frames is None:
            self.unsetCursor()
        elif self._effective_mode(event) == self.MODE_POINT:
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            rect = self.text_rect()
            pos = event.position() if event is not None else QPointF(self.mapFromGlobal(self.cursor().pos()))
            over = self._drag == "text" or (rect is not None and rect.contains(pos))
            self.setCursor(Qt.CursorShape.SizeAllCursor if over else Qt.CursorShape.ArrowCursor)
        self.update()

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        model = self.model
        if event is None or model.frames is None or event.button() != Qt.MouseButton.LeftButton:
            return
        if self._effective_mode(event) == self.MODE_POINT:
            self._drag = "point"
            model.set_keyframe(model.current, self.to_source(event.position()), final=False)
        elif model.point(model.current) is not None:
            self._drag = "text"
            self._drag_start = event.position()
            self._offset_start = model.offset

    def mouseMoveEvent(self, event: QMouseEvent | None) -> None:
        model = self.model
        if event is None or model.frames is None:
            return
        if self._drag == "point":
            model.set_keyframe(model.current, self.to_source(event.position()), final=False)
        elif self._drag == "text":
            rect = self.image_rect()
            delta = event.position() - self._drag_start
            model.set_offset((
                self._offset_start[0] + delta.x() / rect.width(),
                self._offset_start[1] + delta.y() / rect.height(),
            ))
        self._update_cursor(event)

    def mouseReleaseEvent(self, event: QMouseEvent | None) -> None:
        if event is None or event.button() != Qt.MouseButton.LeftButton:
            return
        if self._drag == "point":
            self.model.set_keyframe(self.model.current, self.to_source(event.position()), final=True)
        self._drag = None
        self._update_cursor(event)

    def keyPressEvent(self, event) -> None:  # noqa: ANN001 – QKeyEvent
        super().keyPressEvent(event)
        self._update_cursor(None)

    def keyReleaseEvent(self, event) -> None:  # noqa: ANN001
        super().keyReleaseEvent(event)
        self._update_cursor(None)


class Timeline(QWidget):
    """Frames als Balken (Farbe = Tracking-Konfidenz), Keyframes als Rauten, Klick springt."""

    frame_selected = pyqtSignal(int)
    _MARGIN = 10

    def __init__(self, model: EditorModel) -> None:
        super().__init__()
        self.model = model
        self.setMinimumHeight(58)
        model.changed.connect(self.update)

    def _cell(self) -> float:
        return (self.width() - 2 * self._MARGIN) / max(1, self.model.frame_count)

    def _frame_at(self, x: float) -> int:
        return int(max(0, min(self.model.frame_count - 1, (x - self._MARGIN) // self._cell())))

    def paintEvent(self, event: QPaintEvent | None) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#252525"))
        model = self.model
        n = model.frame_count
        if n == 0:
            return
        cell = self._cell()
        top, bottom = 16.0, self.height() - 18.0

        for i in range(n):
            conf = model.confidence(i)
            if conf is None:
                color = QColor("#3a3a3a")
            elif conf >= core.LOW_CONFIDENCE:
                color = COLOR_OK
            else:
                color = COLOR_LOW
            painter.fillRect(QRectF(self._MARGIN + i * cell, top, max(1.0, cell - 1), bottom - top), color)

        painter.setPen(QColor("#9a9a9a"))
        step = 10 if cell * 10 >= 28 else 50
        for i in range(0, n, step):
            painter.drawText(QRectF(self._MARGIN + i * cell - 20, bottom + 1, 40, 16), Qt.AlignmentFlag.AlignCenter, str(i))

        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(0, 0, 0, 180), 1))
        painter.setBrush(COLOR_KEY)
        for frame in model.keyframes:
            painter.drawPolygon(_diamond(QPointF(self._MARGIN + (frame + 0.5) * cell, 8), 6))

        x = self._MARGIN + (model.current + 0.5) * cell
        painter.setPen(QPen(QColor("#ffffff"), 2))
        painter.drawLine(QPointF(x, 2), QPointF(x, bottom))

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        if event is not None and event.buttons() & Qt.MouseButton.LeftButton and self.model.frame_count:
            self.frame_selected.emit(self._frame_at(event.position().x()))

    mouseMoveEvent = mousePressEvent


# ---------------------------------------------------------------------------
# Hauptfenster
# ---------------------------------------------------------------------------

class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.model = EditorModel()
        self.preview = PreviewSettings()
        self._track_file: Path | None = None
        self._restoring = False
        self._load_worker: LoadWorker | None = None
        self._track_worker: TrackWorker | None = None
        self._track_generation = 0
        self._track_timer = QTimer(self, singleShot=True, interval=200)
        self._track_timer.timeout.connect(self._start_tracking)
        self._play_timer = QTimer(self, singleShot=True)
        self._play_timer.timeout.connect(self._play_tick)

        self.resize(1280, 860)
        self._build_ui()
        self.model.changed.connect(self._refresh)
        self.model.tracking_inputs_changed.connect(self._schedule_tracking)
        self._apply_preview(mark_dirty=False)
        self._refresh()

    # --- Aufbau -------------------------------------------------------------

    def _action(self, text: str, shortcut: QKeySequence | str | None, slot, *, checkable: bool = False) -> QAction:
        action = QAction(text, self, checkable=checkable)
        if shortcut is not None:
            action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(slot)
        self.addAction(action)
        return action

    def _build_ui(self) -> None:
        self.view = FrameView(self.model)
        self.timeline = Timeline(self.model)
        self.timeline.frame_selected.connect(self.model.set_frame)

        # Aktionen
        self.open_act = self._action("Öffnen …", QKeySequence.StandardKey.Open, self.open_media_dialog)
        self.open_dir_act = self._action("PNG-Ordner …", "Ctrl+Shift+O", self.open_folder_dialog)
        self.save_act = self._action("Speichern", QKeySequence.StandardKey.Save, lambda: self.save())
        self.save_as_act = self._action("Speichern unter …", "Ctrl+Shift+S", lambda: self.save(save_as=True))
        self.point_act = self._action("Punkt (P)", "P", lambda: self.view.set_mode(FrameView.MODE_POINT), checkable=True)
        self.text_act = self._action("Text (T)", "T", lambda: self.view.set_mode(FrameView.MODE_TEXT), checkable=True)
        group = QActionGroup(self)
        group.addAction(self.point_act)
        group.addAction(self.text_act)
        self.point_act.setChecked(True)
        self.play_act = self._action("Abspielen", "Space", self._toggle_play, checkable=True)
        self.delete_key_act = self._action("Keyframe löschen", QKeySequence.StandardKey.Delete, self.delete_keyframe)
        self._action("Vorheriger Frame", "Left", lambda: self._step(-1), checkable=False)
        self._action("Nächster Frame", "Right", lambda: self._step(1))
        self._action("Erster Frame", "Home", lambda: self.model.set_frame(0))
        self._action("Letzter Frame", "End", lambda: self.model.set_frame(self.model.frame_count - 1))
        self._action("Vorheriger Keyframe", "PgUp", lambda: self._jump_keyframe(-1))
        self._action("Nächster Keyframe", "PgDown", lambda: self._jump_keyframe(1))

        toolbar = QToolBar("Werkzeuge", self)
        toolbar.setMovable(False)
        for action in (self.open_act, self.open_dir_act, self.save_act, self.save_as_act):
            toolbar.addAction(action)
        toolbar.addSeparator()
        toolbar.addAction(self.point_act)
        toolbar.addAction(self.text_act)
        toolbar.addSeparator()
        toolbar.addAction(self.play_act)
        toolbar.addAction(self.delete_key_act)
        self.addToolBar(toolbar)

        # Seitenleiste: Tracking
        self.radius_spin = QSpinBox(minimum=8, maximum=400, singleStep=4, suffix=" px", value=self.model.radius)
        self.radius_spin.valueChanged.connect(self.model.set_radius)
        self.smooth_slider = QSlider(Qt.Orientation.Horizontal, minimum=0, maximum=15, value=self.model.smoothing)
        self.smooth_label = QLabel()
        self.smooth_slider.valueChanged.connect(self.model.set_smoothing)
        smooth_row = QHBoxLayout()
        smooth_row.addWidget(self.smooth_slider)
        smooth_row.addWidget(self.smooth_label)
        self.track_status = QLabel(wordWrap=True)
        self.texture_warning = QLabel(wordWrap=True)
        self.texture_warning.setStyleSheet("color: #c0392b;")
        self.track_progress = QProgressBar(textVisible=False, maximumHeight=8)
        self.track_progress.hide()
        clear_button = QPushButton("Alle Keyframes löschen")
        clear_button.clicked.connect(self._clear_keyframes)

        tracking_box = QGroupBox("Tracking")
        tracking_form = QFormLayout(tracking_box)
        tracking_form.addRow("Patch-Radius:", self.radius_spin)
        tracking_form.addRow("Glättung:", smooth_row)
        tracking_form.addRow(self.track_status)
        tracking_form.addRow(self.texture_warning)
        tracking_form.addRow(self.track_progress)
        tracking_form.addRow(clear_button)

        # Seitenleiste: Textvorschau
        self.name_edit = QLineEdit(self.preview.program_name)
        self.version_edit = QLineEdit(self.preview.version)
        self.link_edit = QLineEdit(self.preview.link_text)
        self.message_edit = QLineEdit(self.preview.message, placeholderText="z. B. Lade Einstellungen …")
        self.font_spin = QDoubleSpinBox(minimum=4, maximum=200, decimals=1, suffix=" pt", value=self.preview.font_size_pt)
        self.align_combo = QComboBox()
        for key, (label, _, _) in ALIGNMENTS.items():
            self.align_combo.addItem(label, key)
        for widget in (self.name_edit, self.version_edit, self.link_edit, self.message_edit):
            widget.textChanged.connect(lambda _text: self._apply_preview())
        self.font_spin.valueChanged.connect(lambda _value: self._apply_preview())
        self.align_combo.currentIndexChanged.connect(lambda _index: self._apply_preview())
        self.offset_label = QLabel()
        reset_offset = QPushButton("Offset zurücksetzen")
        reset_offset.clicked.connect(lambda: self.model.set_offset((0.0, 0.0)))
        copy_code = QPushButton("SplashConfig-Code kopieren")
        copy_code.clicked.connect(self._copy_code)

        preview_box = QGroupBox("Textvorschau")
        preview_form = QFormLayout(preview_box)
        preview_form.addRow("Programmname:", self.name_edit)
        preview_form.addRow("Version:", self.version_edit)
        preview_form.addRow("Link-Text:", self.link_edit)
        preview_form.addRow("Statuszeile:", self.message_edit)
        preview_form.addRow("Schriftgröße:", self.font_spin)
        preview_form.addRow("Anker am Punkt:", self.align_combo)
        preview_form.addRow("Offset:", self.offset_label)
        preview_form.addRow(reset_offset)
        preview_form.addRow(copy_code)
        hint = QLabel(
            "Schriftgröße und Anker müssen zur SplashConfig des Programms passen – "
            "„Code kopieren“ liefert die passende Zeile.",
            wordWrap=True,
        )
        hint.setStyleSheet("color: #888;")
        preview_form.addRow(hint)

        help_label = QLabel(
            "<b>P</b> Punkt setzen/ziehen · <b>T</b> oder <b>Shift</b> Text ziehen<br>"
            "<b>←/→</b> Frame · <b>Bild↑/↓</b> Keyframe · <b>Leertaste</b> Abspielen<br>"
            "<b>Entf</b> Keyframe löschen · <b>Strg+S</b> Speichern",
            wordWrap=True,
        )
        help_label.setStyleSheet("color: #888;")

        panel = QWidget()
        panel.setFixedWidth(330)
        panel_layout = QVBoxLayout(panel)
        panel_layout.addWidget(tracking_box)
        panel_layout.addWidget(preview_box)
        panel_layout.addWidget(help_label)
        panel_layout.addStretch()

        left = QVBoxLayout()
        left.addWidget(self.view, stretch=1)
        left.addWidget(self.timeline)
        central = QWidget()
        row = QHBoxLayout(central)
        row.addLayout(left, stretch=1)
        row.addWidget(panel)
        self.setCentralWidget(central)

        self.frame_label = QLabel()
        self.load_progress = QProgressBar(maximumWidth=220)
        self.load_progress.hide()
        self.statusBar().addPermanentWidget(self.load_progress)
        self.statusBar().addPermanentWidget(self.frame_label)

    # --- Anzeige aktualisieren ----------------------------------------------

    def _refresh(self) -> None:
        model = self.model
        loaded = model.frames is not None
        for action in (self.save_act, self.save_as_act, self.play_act, self.delete_key_act):
            action.setEnabled(loaded)

        name = model.media_path.name if model.media_path else "kein Medium"
        self.setWindowTitle(f"Tracking-Editor – {name}{' *' if model.dirty else ''}")
        self.smooth_label.setText(f"±{model.smoothing} Frames" if model.smoothing else "aus")
        self.offset_label.setText(f"x {model.offset[0]:+.3f} · y {model.offset[1]:+.3f}")

        if not loaded:
            self.frame_label.setText("")
            self.track_status.setText("")
            self.texture_warning.hide()
            return

        n = model.frame_count
        point = model.point(model.current)
        conf = model.confidence(model.current)
        parts = [f"Frame {model.current} / {n - 1}"]
        if point is not None:
            parts.append(f"Punkt {point[0]:.1f}, {point[1]:.1f} px")
        if conf is not None:
            parts.append(f"Konfidenz {conf:.2f}")
        if model.current in model.keyframes:
            parts.append("Keyframe")
        self.frame_label.setText("  ·  ".join(parts))

        if not model.keyframes:
            self.track_status.setText("Noch kein Punkt gesetzt.")
        else:
            low = model.low_confidence_frames()
            status = f"{len(model.keyframes)} Keyframe(s)"
            status += f" · {low} unsichere Frames (rot) – dort Punkt nachziehen" if low else " · alle Frames sicher"
            self.track_status.setText(status)

        weak = [
            k for k, p in model.keyframes.items()
            if core.patch_texture(model.frames.gray[k], p, model.radius) < core.LOW_TEXTURE_STD
        ]
        self.texture_warning.setVisible(bool(weak))
        if weak:
            self.texture_warning.setText(
                f"Wenig Struktur um Keyframe {', '.join(map(str, sorted(weak)))} – "
                "Radius vergrößern oder markanteren Punkt wählen."
            )

    def _apply_preview(self, *, mark_dirty: bool = True) -> None:
        if self._restoring:
            return
        self.preview = PreviewSettings(
            program_name=self.name_edit.text(),
            version=self.version_edit.text(),
            link_text=self.link_edit.text(),
            message=self.message_edit.text(),
            font_size_pt=self.font_spin.value(),
            alignment=self.align_combo.currentData(),
        )
        config = self.preview.config()
        block = OutlinedTextBlock.from_config(config)
        block.set_lines(build_text_lines(
            config, self.preview.program_name,
            version=self.preview.version or None,
            link_text=self.preview.link_text or None,
            message=self.preview.message,
        ))
        self.view.set_text_block(block)
        if mark_dirty and self.model.frames is not None:
            self.model.mark_dirty()

    def _set_preview_fields(self, settings: PreviewSettings) -> None:
        self._restoring = True
        try:
            self.name_edit.setText(settings.program_name)
            self.version_edit.setText(settings.version)
            self.link_edit.setText(settings.link_text)
            self.message_edit.setText(settings.message)
            self.font_spin.setValue(settings.font_size_pt)
            self.align_combo.setCurrentIndex(max(0, self.align_combo.findData(settings.alignment)))
        finally:
            self._restoring = False
        self._apply_preview(mark_dirty=False)

    # --- Öffnen -------------------------------------------------------------

    def open_media_dialog(self) -> None:
        if not self._confirm_discard():
            return
        start = str(self.model.media_path.parent) if self.model.media_path else ""
        path, _ = QFileDialog.getOpenFileName(
            self, "Medium öffnen", start,
            "Bilder und Animationen (*.webp *.gif *.png *.jpg *.jpeg);;Alle Dateien (*)",
        )
        if path:
            self.open_media(Path(path))

    def open_folder_dialog(self) -> None:
        if not self._confirm_discard():
            return
        start = str(self.model.media_path.parent) if self.model.media_path else ""
        folder = QFileDialog.getExistingDirectory(self, "PNG-Ordner öffnen", start)
        if folder:
            self.open_media(Path(folder))

    def open_media(self, path: Path) -> None:
        self.play_act.setChecked(False)
        self._toggle_play(False)
        self._stop_worker(self._load_worker)
        self._stop_worker(self._track_worker)
        self.load_progress.setValue(0)
        self.load_progress.show()
        self.statusBar().showMessage(f"Lade {path.name} …")
        worker = LoadWorker(path)
        worker.progress.connect(self._on_load_progress)
        worker.loaded.connect(self._on_loaded)
        worker.failed.connect(self._on_load_failed)
        self._load_worker = worker
        worker.start()

    def _on_load_progress(self, done: int, total: int) -> None:
        self.load_progress.setMaximum(total)
        self.load_progress.setValue(done)

    def _on_load_failed(self, message: str) -> None:
        self.load_progress.hide()
        self.statusBar().clearMessage()
        QMessageBox.critical(self, "Öffnen fehlgeschlagen", message)

    def _on_loaded(self, path: Path, stack: core.FrameStack) -> None:
        self.load_progress.hide()
        self._track_file = None
        self.model.load(stack, path)
        w, h = stack.source_size
        self.statusBar().showMessage(f"{path.name}: {len(stack)} Frames, {w}×{h} px", 5000)
        sidecar = sidecar_path(path)
        if sidecar.is_file():
            self._apply_track_file(sidecar)

    def _apply_track_file(self, file: Path) -> None:
        model = self.model
        try:
            track = load_track(file)
        except TrackError as exc:
            QMessageBox.warning(self, "Tracking-Datei ignoriert", str(exc))
            return
        if track.frame_count != model.frame_count:
            QMessageBox.warning(
                self, "Tracking-Datei ignoriert",
                f"{file.name} hat {track.frame_count} Frames, das Medium {model.frame_count}.",
            )
            return
        w, h = model.frames.source_size
        editor = track.editor
        keyframes: dict[int, core.Point] = {}
        for key, value in dict(editor.get("keyframes", {})).items():
            try:
                keyframes[int(key)] = (float(value[0]) * w, float(value[1]) * h)
            except (TypeError, ValueError, IndexError):
                continue
        if not keyframes:  # Datei ohne Editor-Daten: ersten Punkt als Startpunkt nehmen
            keyframes = {0: (track.points[0][0] * w, track.points[0][1] * h)}

        radius = int(editor.get("radius", model.radius))
        smoothing = int(editor.get("smoothing", model.smoothing))
        self.radius_spin.blockSignals(True)
        self.smooth_slider.blockSignals(True)
        self.radius_spin.setValue(radius)
        self.smooth_slider.setValue(smoothing)
        self.radius_spin.blockSignals(False)
        self.smooth_slider.blockSignals(False)
        self._set_preview_fields(PreviewSettings.from_dict(editor.get("preview")))
        model.restore(keyframes, radius, smoothing, track.offset)
        self._track_file = file
        self.statusBar().showMessage(f"Tracking geladen: {file.name}", 5000)

    # --- Tracking -----------------------------------------------------------

    def _schedule_tracking(self) -> None:
        self._track_generation += 1
        self._track_timer.start()

    def _tracking_pending(self) -> bool:
        running = self._track_worker is not None and self._track_worker.isRunning()
        return running or self._track_timer.isActive() or (bool(self.model.keyframes) and self.model.result is None)

    def _start_tracking(self) -> None:
        model = self.model
        if model.frames is None:
            return
        if not model.keyframes:
            model.set_result(None)
            return
        if self._track_worker is not None and self._track_worker.isRunning():
            self._track_worker.requestInterruption()  # _on_track_thread_finished startet neu
            return
        worker = TrackWorker(self._track_generation, model.frames.gray, dict(model.keyframes), model.radius)
        worker.progress.connect(self._on_track_progress)
        worker.done.connect(self._on_tracked)
        worker.failed.connect(lambda message: self.statusBar().showMessage(f"Tracking fehlgeschlagen: {message}"))
        worker.finished.connect(self._on_track_thread_finished)
        self._track_worker = worker
        self.track_progress.setValue(0)
        self.track_progress.show()
        worker.start()

    def _on_track_progress(self, done: int, total: int) -> None:
        self.track_progress.setMaximum(max(1, total))
        self.track_progress.setValue(done)

    def _on_tracked(self, generation: int, result: core.TrackResult) -> None:
        if generation == self._track_generation:
            self.model.set_result(result)

    def _on_track_thread_finished(self) -> None:
        self.track_progress.hide()
        worker = self._track_worker
        if worker is not None and worker.generation != self._track_generation and not self._track_timer.isActive():
            self._start_tracking()

    def wait_for_tracking(self, timeout_ms: int = 10_000) -> bool:
        """Blockiert, bis das Tracking zu den aktuellen Keyframes fertig ist (Speichern, Tests)."""
        deadline = time.monotonic() + timeout_ms / 1000
        while self._tracking_pending() and time.monotonic() < deadline:
            worker = self._track_worker
            if worker is not None and worker.isRunning():
                worker.wait(max(1, int((deadline - time.monotonic()) * 1000)))
            else:
                self._track_timer.stop()
                self._start_tracking()
                if self._track_worker is worker:  # nichts gestartet (z. B. keine Keyframes)
                    break
            QApplication.processEvents()  # done/finished-Signale zustellen
        return not self._tracking_pending()

    # --- Bearbeiten ---------------------------------------------------------

    def _step(self, delta: int) -> None:
        self.model.set_frame(self.model.current + delta)

    def _jump_keyframe(self, direction: int) -> None:
        current = self.model.current
        keys = sorted(self.model.keyframes)
        candidates = [k for k in keys if k > current] if direction > 0 else [k for k in keys if k < current]
        if candidates:
            self.model.set_frame(candidates[0] if direction > 0 else candidates[-1])

    def delete_keyframe(self) -> None:
        if not self.model.remove_keyframe(self.model.current):
            self.statusBar().showMessage("Im aktuellen Frame ist kein Keyframe.", 3000)

    def _clear_keyframes(self) -> None:
        if self.model.keyframes and QMessageBox.question(self, "Keyframes löschen", "Alle Keyframes löschen?") \
                == QMessageBox.StandardButton.Yes:
            self.model.clear_keyframes()

    def _toggle_play(self, playing: bool) -> None:
        if playing and self.model.frames is not None:
            self._play_tick()
        else:
            self._play_timer.stop()

    def _play_tick(self) -> None:
        model = self.model
        if not self.play_act.isChecked() or model.frames is None:
            return
        model.set_frame((model.current + 1) % model.frame_count)
        delay = model.frames.delays_ms[model.current]
        self._play_timer.start(delay if delay > 0 else 33)

    def _copy_code(self) -> None:
        name = sidecar_path(self.model.media_path).name if self.model.media_path else "<medium>.track.json"
        QGuiApplication.clipboard().setText(self.preview.code(name))
        self.statusBar().showMessage("SplashConfig-Code in die Zwischenablage kopiert.", 3000)

    # --- Speichern ----------------------------------------------------------

    def save(self, *, save_as: bool = False, path: Path | None = None) -> bool:
        model = self.model
        if model.frames is None or model.media_path is None:
            return False
        if not model.keyframes:
            QMessageBox.information(self, "Speichern", "Noch kein Punkt gesetzt.")
            return False
        if self._tracking_pending() and not self.wait_for_tracking():
            QMessageBox.information(self, "Speichern", "Das Tracking läuft noch – bitte kurz warten.")
            return False

        target = path or self._track_file or sidecar_path(model.media_path)
        if save_as and path is None:
            chosen, _ = QFileDialog.getSaveFileName(self, "Tracking speichern", str(target), "Tracking (*.track.json)")
            if not chosen:
                return False
            target = Path(chosen)

        w, h = model.frames.source_size
        smoothed = model.smoothed()
        assert smoothed is not None
        editor = {
            "tool": f"qt_splash track_editor {__version__}",
            "media": model.media_path.name,
            "source_size": [w, h],
            "radius": model.radius,
            "smoothing": model.smoothing,
            "keyframes": {str(k): [round(x / w, 6), round(y / h, 6)] for k, (x, y) in sorted(model.keyframes.items())},
            "preview": asdict(self.preview),
        }
        track = TrackData(
            frame_count=model.frame_count,
            points=tuple((float(x) / w, float(y) / h) for x, y in smoothed),
            offset=model.offset,
            editor=editor,
        )
        try:
            save_track(track, target)
        except (OSError, TrackError) as exc:
            QMessageBox.critical(self, "Speichern fehlgeschlagen", str(exc))
            return False

        self._track_file = target
        model.mark_saved()
        note = "" if target == sidecar_path(model.media_path) else " – nicht neben dem Medium: im Programm tracking= angeben"
        self.statusBar().showMessage(f"Gespeichert: {target}{note}", 8000)
        return True

    # --- Schließen ----------------------------------------------------------

    def _confirm_discard(self) -> bool:
        if not self.model.dirty:
            return True
        answer = QMessageBox.question(
            self, "Ungespeicherte Änderungen", "Änderungen am Tracking speichern?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self.save()
        return answer == QMessageBox.StandardButton.Discard

    @staticmethod
    def _stop_worker(worker: QThread | None) -> None:
        if worker is not None and worker.isRunning():
            worker.requestInterruption()
            worker.wait(3000)

    def closeEvent(self, event: QCloseEvent | None) -> None:
        if event is not None and not self._confirm_discard():
            event.ignore()
            return
        self._play_timer.stop()
        self._track_timer.stop()
        self._stop_worker(self._load_worker)
        self._stop_worker(self._track_worker)
        super().closeEvent(event)


def main() -> int:
    parser = argparse.ArgumentParser(description="Tracking-Editor für qt_splash")
    parser.add_argument("media", nargs="?", type=Path, help="WebP/GIF/Bild oder PNG-Ordner")
    args = parser.parse_args()

    app = QApplication(sys.argv)
    app.setApplicationName("qt_splash Tracking-Editor")
    window = MainWindow()
    window.show()
    if args.media is not None:
        window.open_media(args.media.resolve())
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

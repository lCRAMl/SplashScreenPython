"""Ansichten des Studios: Frame mit Fläche (Zoom, Ecken ziehen) und Zeitleiste."""

from __future__ import annotations

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QImage,
    QGuiApplication,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
    QPolygonF,
    QWheelEvent,
)
from PyQt6.QtWidgets import QWidget

import tracking_core as core
from qt_splash import quad_point
from qt_splash.project import is_convex

from .model import CORNER_NAMES, StudioModel

COLOR_OK = QColor("#3fb950")
COLOR_LOW = QColor("#f85149")
COLOR_KEY = QColor("#f2cc60")
COLOR_SURFACE = QColor("#58a6ff")
COLOR_ANCHOR = QColor("#ff7ad9")
HANDLE_PX = 9          # Fangradius der Ecken in Bildschirm-Pixeln


def _diamond(center: QPointF, r: float) -> QPolygonF:
    x, y = center.x(), center.y()
    return QPolygonF([QPointF(x, y - r), QPointF(x + r, y), QPointF(x, y + r), QPointF(x - r, y)])


class FrameView(QWidget):
    """Frame mit Fläche, Keyframes, Textanker, gerechnetem Text und Text-Zone.

    Maus: vier Klicks setzen eine Fläche (Reihenfolge oben links, oben rechts,
    unten rechts, unten links), Ecken ziehen verschiebt sie (wird Keyframe),
    Umschalt + Ziehen setzt den Anker des Laufzeit-Texts, Mausrad zoomt um den
    Mauszeiger, rechte Taste verschiebt den Ausschnitt.
    """

    message = pyqtSignal(str)
    zone_changed = pyqtSignal(object)      # (u0, v0, u1, v1) beim Ziehen der Zonen-Ecken

    def __init__(self, model: StudioModel) -> None:
        super().__init__()
        self.model = model
        self.zoom = 1.0                   # 1 = ganzes Bild passt hinein
        self.pan = QPointF(0, 0)          # Verschiebung in Bildschirm-Pixeln
        self._drag: tuple[str, int] | None = None
        self._before: np.ndarray | None = None          # Fläche vor dem Ziehen (zum Zurücknehmen)
        self._was_key = False
        self.look_mode = False                           # Tab „Text & Look“: Zone zeigen, Fläche dezent
        self.zone: tuple[float, float, float, float] | None = None
        self.show_preview = True
        self._preview: tuple[int, QImage, tuple[int, int]] | None = None   # Frame, Bild, Ursprung
        self._pan_start: tuple[QPointF, QPointF] | None = None
        self.setMinimumSize(360, 260)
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

    # --- Geometrie ----------------------------------------------------------

    def image_rect(self) -> QRectF:
        w, h = self.model.source_size
        area = QRectF(self.rect()).adjusted(12, 12, -12, -12)
        scale = max(1e-6, min(area.width() / w, area.height() / h)) * self.zoom
        center = area.center() + self.pan
        return QRectF(center.x() - w * scale / 2, center.y() - h * scale / 2, w * scale, h * scale)

    def scale(self) -> float:
        return self.image_rect().width() / self.model.source_size[0]

    def to_view(self, point) -> QPointF:
        rect, s = self.image_rect(), self.scale()
        return QPointF(rect.x() + float(point[0]) * s, rect.y() + float(point[1]) * s)

    def to_source(self, pos: QPointF, *, clamp: bool = True) -> tuple[float, float]:
        rect, s = self.image_rect(), self.scale()
        x = (pos.x() - rect.x()) / s
        y = (pos.y() - rect.y()) / s
        if not clamp:
            return x, y
        w, h = self.model.source_size
        return min(max(x, 0.0), w - 1.0), min(max(y, 0.0), h - 1.0)

    def fit(self) -> None:
        self.zoom, self.pan = 1.0, QPointF(0, 0)
        self.update()

    def zoom_at(self, factor: float, pos: QPointF) -> None:
        """Zoomt so, dass der Bildpunkt unter ``pos`` dort bleibt."""
        before = self.to_source(pos, clamp=False)
        self.zoom = float(np.clip(self.zoom * factor, 1.0, 24.0))
        after = self.to_view(before)
        self.pan += pos - after
        if self.zoom == 1.0:
            self.pan = QPointF(0, 0)
        self.update()

    def corner_at(self, pos: QPointF) -> int | None:
        quad = self.model.quad(self.model.current)
        if quad is None or self.model.collects_corners():
            return None
        distances = [np.hypot(*(np.array([p.x(), p.y()]) - [pos.x(), pos.y()]))
                     for p in (self.to_view(c) for c in quad)]
        best = int(np.argmin(distances))
        return best if distances[best] <= HANDLE_PX else None

    def set_preview(self, frame: int, rgba: np.ndarray | None, origin: tuple[int, int] = (0, 0)) -> None:
        """Gerechneten Ausschnitt für ``frame`` zeigen (None = keiner)."""
        if rgba is None:
            self._preview = None
        else:
            h, w = rgba.shape[:2]
            image = QImage(np.ascontiguousarray(rgba).data, w, h, 4 * w, QImage.Format.Format_RGBA8888).copy()
            self._preview = (frame, image, origin)
        self.update()

    def has_preview(self) -> bool:
        return self._preview is not None and self._preview[0] == self.model.current

    def zone_points(self) -> list[QPointF] | None:
        quad = self.model.quad(self.model.current)
        if quad is None or self.zone is None:
            return None
        u0, v0, u1, v1 = self.zone
        corners = [tuple(p) for p in quad]
        return [self.to_view(quad_point(corners, u, v)) for u, v in ((u0, v0), (u1, v0), (u1, v1), (u0, v1))]

    def zone_handle_at(self, pos: QPointF) -> int | None:
        if not self.look_mode:
            return None
        points = self.zone_points()
        if points is None:
            return None
        distances = [np.hypot(p.x() - pos.x(), p.y() - pos.y()) for p in points]
        best = int(np.argmin(distances))
        return best if distances[best] <= HANDLE_PX else None

    def anchor_view(self) -> QPointF | None:
        quad = self.model.quad(self.model.current)
        if quad is None:
            return None
        u, v = self.model.anchor or (0.5, 0.5)
        return self.to_view(quad_point([tuple(p) for p in quad], u, v))

    # --- Zeichnen -----------------------------------------------------------

    def paintEvent(self, event: QPaintEvent | None) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#1e1e1e"))
        model = self.model
        if model.frames is None:
            painter.setPen(QColor("#9a9a9a"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                             "Medium links auswählen, öffnen (Strg+O) oder hierher ziehen")
            return
        rect = self.image_rect()
        painter.fillRect(rect.intersected(QRectF(self.rect())), self._checker)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self.zoom < 3)
        painter.drawImage(rect, model.frames.display[model.current])
        if self.show_preview and self.has_preview():
            _, image, (ox, oy) = self._preview
            s = self.scale()
            painter.drawImage(QRectF(rect.x() + ox * s, rect.y() + oy * s, image.width() * s, image.height() * s), image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        quad = model.quad(model.current)
        if quad is not None and not model.collecting:
            if self.look_mode:
                self._paint_look(painter, quad)
            else:
                self._paint_surface(painter, quad)
        self._paint_pending(painter)
        if model.collects_corners() and not model.pending:
            painter.setPen(QColor("#ffffff"))
            painter.drawText(QRectF(self.rect()).adjusted(0, 16, 0, 0),
                             Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter,
                             "Klicke die vier Ecken der Fläche: " + ", ".join(CORNER_NAMES))

    def _paint_surface(self, painter: QPainter, quad: np.ndarray) -> None:
        model = self.model
        is_key = model.current in model.keyframes
        conf = model.confidence(model.current)
        color = COLOR_SURFACE if conf is None or conf >= core.LOW_CONFIDENCE else COLOR_LOW
        points = [self.to_view(p) for p in quad]
        fill = QColor(color)
        fill.setAlpha(28)
        painter.setPen(QPen(color, 1.6))
        painter.setBrush(fill)
        painter.drawPolygon(QPolygonF(points))
        painter.setBrush(Qt.BrushStyle.NoBrush)

        # Fangbereich der Vorlage um jede Ecke (wie groß der Ausschnitt fürs Tracking ist)
        r = model.radius * self.scale()
        painter.setPen(QPen(QColor(255, 255, 255, 120 if is_key else 50), 1, Qt.PenStyle.DashLine))
        for p in points:
            painter.drawRect(QRectF(p.x() - r, p.y() - r, 2 * r, 2 * r))

        for i, p in enumerate(points):
            painter.setPen(QPen(QColor(0, 0, 0, 200), 1))
            painter.setBrush(COLOR_KEY if is_key else color)
            painter.drawEllipse(p, 5, 5)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(QRectF(p.x() + 6, p.y() - 18, 20, 16), Qt.AlignmentFlag.AlignLeft, str(i + 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)

        anchor = self.anchor_view()
        if anchor is not None:
            painter.setPen(QPen(COLOR_ANCHOR, 1.5))
            painter.drawLine(QPointF(anchor.x() - 9, anchor.y()), QPointF(anchor.x() + 9, anchor.y()))
            painter.drawLine(QPointF(anchor.x(), anchor.y() - 9), QPointF(anchor.x(), anchor.y() + 9))

    def _paint_look(self, painter: QPainter, quad: np.ndarray) -> None:
        """Im Tab „Text & Look“: Fläche dezent, Zone mit Ecken zum Ziehen."""
        painter.setPen(QPen(QColor(88, 166, 255, 110), 1))
        painter.drawPolygon(QPolygonF([self.to_view(p) for p in quad]))
        points = self.zone_points()
        if points is None:
            return
        painter.setPen(QPen(COLOR_ANCHOR, 1.2, Qt.PenStyle.DashLine))
        painter.drawPolygon(QPolygonF(points))
        painter.setPen(QPen(QColor(0, 0, 0, 200), 1))
        painter.setBrush(COLOR_ANCHOR)
        for p in points:
            painter.drawRect(QRectF(p.x() - 4, p.y() - 4, 8, 8))
        painter.setBrush(Qt.BrushStyle.NoBrush)

    def _paint_pending(self, painter: QPainter) -> None:
        pending = [self.to_view(p) for p in self.model.pending]
        if not pending:
            return
        painter.setPen(QPen(COLOR_KEY, 1.4, Qt.PenStyle.DashLine))
        for a, b in zip(pending, pending[1:]):
            painter.drawLine(a, b)
        for i, p in enumerate(pending):
            painter.setPen(QPen(QColor(0, 0, 0, 200), 1))
            painter.setBrush(COLOR_KEY)
            painter.drawEllipse(p, 5, 5)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(QRectF(p.x() + 6, p.y() - 18, 20, 16), Qt.AlignmentFlag.AlignLeft, str(i + 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        nxt = CORNER_NAMES[len(pending)]
        painter.setPen(QColor("#ffffff"))
        painter.drawText(QRectF(self.rect()).adjusted(0, 16, 0, 0),
                         Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter, f"Nächste Ecke: {nxt}")

    # --- Maus ---------------------------------------------------------------

    def wheelEvent(self, event: QWheelEvent | None) -> None:
        if event is None or self.model.frames is None:
            return
        self.zoom_at(1.25 if event.angleDelta().y() > 0 else 0.8, event.position())

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        model = self.model
        if event is None or model.frames is None:
            return
        pos = event.position()
        if event.button() == Qt.MouseButton.RightButton:
            self._pan_start = (pos, QPointF(self.pan))
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier and model.quad(model.current) is not None:
            self._drag = ("anchor", -1)
            self._move_anchor(pos)
            return
        zone_handle = self.zone_handle_at(pos)
        if zone_handle is not None:
            self._drag = ("zone", zone_handle)
            return
        corner = self.corner_at(pos)
        if corner is not None:
            self._drag = ("corner", corner)
            self._before = model.quad(model.current).copy()
            self._was_key = model.current in model.keyframes
            return
        if model.collects_corners():
            try:
                model.add_pending_corner(self.to_source(pos))
            except ValueError as exc:
                self.message.emit(str(exc))

    def mouseMoveEvent(self, event: QMouseEvent | None) -> None:
        if event is None or self.model.frames is None:
            return
        pos = event.position()
        if self._pan_start is not None:
            start, pan = self._pan_start
            self.pan = pan + (pos - start)
            self.update()
            return
        if self._drag is not None:
            kind, corner = self._drag
            if kind == "corner":
                self.model.move_corner(self.model.current, corner, self.to_source(pos), final=False)
            elif kind == "zone":
                self._move_zone(corner, pos)
            else:
                self._move_anchor(pos)
            return
        over = self.corner_at(pos) is not None or self.zone_handle_at(pos) is not None
        self.setCursor(Qt.CursorShape.SizeAllCursor if over else Qt.CursorShape.CrossCursor)

    def mouseReleaseEvent(self, event: QMouseEvent | None) -> None:
        if event is None:
            return
        if event.button() == Qt.MouseButton.RightButton:
            self._pan_start = None
            self.setCursor(Qt.CursorShape.CrossCursor)
            return
        if self._drag is not None and self._drag[0] == "corner":
            model = self.model
            quad = model.quad(model.current).copy()
            quad[self._drag[1]] = self.to_source(event.position())
            if is_convex([tuple(p) for p in quad]):
                model.move_corner(model.current, self._drag[1], tuple(quad[self._drag[1]]), final=True)
            else:
                # Über Kreuz gezogen: zurücknehmen statt einen ungültigen Keyframe zu speichern
                if self._was_key:
                    model.set_keyframe(model.current, self._before, final=False)
                else:
                    model.remove_keyframe(model.current)
                self.message.emit("Ecke zurückgesetzt: so wäre die Fläche kein gültiges Viereck")
        self._drag = None
        self._before = None

    def _move_zone(self, handle: int, pos: QPointF) -> None:
        """Zonen-Ecke ziehen: (0) oben links, (1) oben rechts, (2) unten rechts, (3) unten links."""
        quad = self.model.quad(self.model.current)
        if quad is None or self.zone is None:
            return
        u, v = core.to_surface(quad, self.to_source(pos, clamp=False))
        u, v = float(np.clip(u, 0, 1)), float(np.clip(v, 0, 1))
        u0, v0, u1, v1 = self.zone
        gap = 0.05
        if handle in (0, 3):
            u0 = min(u, u1 - gap)
        else:
            u1 = max(u, u0 + gap)
        if handle in (0, 1):
            v0 = min(v, v1 - gap)
        else:
            v1 = max(v, v0 + gap)
        self.zone = (round(u0, 3), round(v0, 3), round(u1, 3), round(v1, 3))
        self.zone_changed.emit(self.zone)
        self.update()

    def _move_anchor(self, pos: QPointF) -> None:
        quad = self.model.quad(self.model.current)
        if quad is not None:
            self.model.set_anchor(core.to_surface(quad, self.to_source(pos)))


class Timeline(QWidget):
    """Frames als Balken (Farbe = schlechteste Ecke), Keyframes als Rauten, Klick springt."""

    frame_selected = pyqtSignal(int)
    _MARGIN = 10

    def __init__(self, model: StudioModel) -> None:
        super().__init__()
        self.model = model
        self.setMinimumHeight(58)
        model.changed.connect(self.update)

    def _cell(self) -> float:
        return (self.width() - 2 * self._MARGIN) / max(1, self.model.frame_count)

    def frame_at(self, x: float) -> int:
        return int(max(0, min(self.model.frame_count - 1, (x - self._MARGIN) // self._cell())))

    def x_of(self, frame: int) -> float:
        return self._MARGIN + (frame + 0.5) * self._cell()

    def paintEvent(self, event: QPaintEvent | None) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#252525"))
        model = self.model
        n = model.frame_count
        if n == 0:
            return
        cell = self._cell()
        top, bottom = 16.0, self.height() - 18.0
        has_surface = model.quads() is not None
        for i in range(n):
            conf = model.confidence(i)
            if conf is None:
                color = QColor("#4a5a70") if has_surface else QColor("#3a3a3a")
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
            painter.drawPolygon(_diamond(QPointF(self.x_of(frame), 8), 6))
        painter.setPen(QPen(QColor("#ffffff"), 2))
        x = self.x_of(model.current)
        painter.drawLine(QPointF(x, 2), QPointF(x, bottom))

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        if event is not None and event.buttons() & Qt.MouseButton.LeftButton and self.model.frame_count:
            self.frame_selected.emit(self.frame_at(event.position().x()))

    mouseMoveEvent = mousePressEvent

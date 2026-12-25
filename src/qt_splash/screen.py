"""Der Splash-Screen: rahmenloses, transparentes Fenster mit Pop-Animation, Text und Link."""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence

from PyQt6.QtCore import (
    QEasingCurve,
    QEvent,
    QParallelAnimationGroup,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSequentialAnimationGroup,
    QSize,
    Qt,
    QTimer,
    QUrl,
    pyqtProperty,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QCloseEvent,
    QCursor,
    QDesktopServices,
    QGuiApplication,
    QImage,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPaintEvent,
    QPolygonF,
    QShowEvent,
    QTransform,
)
from PyQt6.QtWidgets import QWidget

from .config import SplashConfig, SplashLink
from .outlined_text import OutlinedTextBlock, build_text_lines
from .overlay import BakedText, OverlayData, OverlayError, OverlayFrames, load_overlay, overlay_path
from .paths import resource_path
from .project import load_text_track, project_path
from .sources import FrameSource, SourceError, open_source
from .tracking import TrackData, TrackError, sidecar_path

log = logging.getLogger(__name__)

_TEXT_ONLY_SIZE = QSize(640, 360)


class SplashScreen(QWidget):
    """Animierter Splash-Screen mit transparentem Hintergrund.

    Beispiel::

        splash = SplashScreen(
            "Gallery Downloader",
            version="0.41",
            link=SplashLink("Commit 665907e", "https://github.com/…/commit/665907e…"),
            animation="assets/splash.webp",   # relativ zum Hauptprogramm
        )
        splash.closed.connect(on_splash_closed)
        splash.show_centered(main_window)

    Fehlt das Medium oder ist es nicht lesbar, erscheint nur der Text und es wird
    eine Warnung über ``logging`` ausgegeben – das Programm startet trotzdem.

    Liegt neben dem Medium ein Splash-Projekt ``*.splash.json`` (Fläche pro Frame)
    oder eine ``*.track.json`` (Bildpunkt pro Frame), folgt der Text der Fläche
    bzw. dem Punkt; das Projekt hat Vorrang. ``tracking=`` gibt eine der beiden
    Dateien direkt an, ``SplashConfig(follow_tracking=False)`` schaltet es ab.

    Liegt neben dem Medium ein beim Build gerechnetes Overlay ``*.overlay.json``
    (gerechnet mit SplashScreenStudio) und passt sein eingebrannter Text zu Name, Version,
    Zeilen und Link, steht der Text *auf* der Fläche: Das Overlay wird im selben
    Frame über das Video gelegt, eigener Text wird nicht gezeichnet (außer der
    Statuszeile), der Link bleibt über seine Fläche pro Frame klickbar.
    ``overlay=`` gibt eine andere Datei an, ``SplashConfig(use_overlay=False)``
    schaltet es ab.
    """

    closed = pyqtSignal()
    """Wird genau einmal gesendet, wenn der Splash geschlossen wurde."""

    link_activated = pyqtSignal(str)
    """Wird mit der URL gesendet, wenn der Link angeklickt wurde."""

    playback_finished = pyqtSignal()
    """Die Animation hat alle Durchläufe gespielt (nur bei ``loop_count > 0``).

    Mit ``close_when_done=True`` schließt sich der Splash danach selbst,
    sonst bleibt der letzte Frame stehen.
    """

    def __init__(
        self,
        program_name: str,
        *,
        version: str | None = None,
        lines: Sequence[str] = (),
        link: SplashLink | None = None,
        animation: str | os.PathLike[str] | None = None,
        tracking: str | os.PathLike[str] | None = None,
        overlay: str | os.PathLike[str] | None = None,
        config: SplashConfig | None = None,
        parent: QWidget | None = None,
    ) -> None:
        cfg = config or SplashConfig()
        flags = Qt.WindowType.SplashScreen | Qt.WindowType.FramelessWindowHint
        if cfg.stay_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        super().__init__(parent, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self.setWindowTitle(program_name)
        self.setWindowOpacity(0.0)  # Fade-in startet bei 0 → kein Aufblitzen vor der Animation

        self._config = cfg
        self._program_name = program_name
        self._version = version
        self._lines = tuple(lines)
        self._link = link
        self._message = ""

        self._pop_scale = 1.0
        self._started = False
        self._closing = False
        self._closed_emitted = False
        self._link_hovered = False
        self._pressed_on_link = False
        self._open_anim: QSequentialAnimationGroup | None = None
        self._close_anim: QSequentialAnimationGroup | None = None
        self._auto_close_timer: QTimer | None = None

        self._frame_index = 0
        self._source = self._load_source(animation)
        if self._source is not None:
            self.resize(self._source.size())
            self._source.frame_changed.connect(self._on_frame_changed)
            self._source.playback_finished.connect(self._on_playback_finished)
        else:
            self.resize(QSize(*cfg.size) if cfg.size else _TEXT_ONLY_SIZE)
        self._track = self._load_track(animation, tracking)
        self._overlay: OverlayData | None = None
        self._overlay_frames: OverlayFrames | None = None
        self._overlay_image = QImage()
        self._load_overlay(animation, overlay)

        self._text = OutlinedTextBlock.from_config(cfg)
        self._rebuild_text()

    # ------------------------------------------------------------------
    # Öffentliche API
    # ------------------------------------------------------------------

    @property
    def config(self) -> SplashConfig:
        return self._config

    def show_centered(self, parent: QWidget | None = None) -> None:
        """Zentriert über ``parent`` bzw. auf dem Bildschirm unter dem Mauszeiger und zeigt an."""
        if parent is not None:
            area = parent.frameGeometry()
            screen = parent.screen()
        else:
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            area = screen.availableGeometry() if screen else self.geometry()

        x = area.x() + (area.width() - self.width()) // 2
        y = area.y() + (area.height() - self.height()) // 2 + self._config.vertical_offset
        if screen is not None:
            bounds = screen.availableGeometry()
            if self.width() <= bounds.width():
                x = max(bounds.left(), min(x, bounds.right() + 1 - self.width()))
            if self.height() <= bounds.height():
                y = max(bounds.top(), min(y, bounds.bottom() + 1 - self.height()))
        self.move(x, y)
        self.show()

    def finish(self) -> None:
        """Schließt den Splash mit Pop-Down-Animation. Mehrfache Aufrufe sind harmlos."""
        if self._closing:
            return
        self._closing = True
        if self._auto_close_timer is not None:
            self._auto_close_timer.stop()
        if self._open_anim is not None:
            self._open_anim.stop()
        if not self.isVisible():
            self.close()
            return

        cfg = self._config
        bounce = self._animation(
            b"popScale", cfg.settle_ms, self._pop_scale, cfg.overshoot_scale, QEasingCurve.Type.InQuad
        )
        shrink = self._animation(
            b"popScale", cfg.intro_ms, cfg.overshoot_scale, cfg.start_scale, QEasingCurve.Type.InCubic
        )
        fade = self._animation(
            b"windowOpacity", cfg.fade_ms, self.windowOpacity(), 0.0, QEasingCurve.Type.OutQuad
        )
        outro = QParallelAnimationGroup(self)
        outro.addAnimation(shrink)
        outro.addAnimation(fade)

        self._close_anim = QSequentialAnimationGroup(self)
        self._close_anim.addAnimation(bounce)
        self._close_anim.addAnimation(outro)
        self._close_anim.finished.connect(self.close)
        self._close_anim.start()

    def set_message(self, text: str) -> None:
        """Zeigt eine Statuszeile unter dem Text an, z. B. „Lade Einstellungen …“.

        Läuft das Laden blockierend im GUI-Thread, danach
        ``QApplication.processEvents()`` aufrufen, damit die Zeile gezeichnet wird.
        """
        self._message = text
        self._rebuild_text()
        self.update()

    # ------------------------------------------------------------------
    # Aufbau
    # ------------------------------------------------------------------

    def _load_source(self, animation: str | os.PathLike[str] | None) -> FrameSource | None:
        if animation is None:
            return None
        path = resource_path(animation)
        try:
            source = open_source(path, self._config, parent=self)
        except SourceError as exc:
            log.warning("Splash zeigt nur Text – Medium nicht verfügbar: %s", exc)
            return None
        size = source.size()
        log.info(
            "Splash-Medium geladen: %s (%s, %d Frames, %dx%d px)",
            path, type(source).__name__, source.frame_count(), size.width(), size.height(),
        )
        return source

    def _load_track(
        self, animation: str | os.PathLike[str] | None, tracking: str | os.PathLike[str] | None
    ) -> TrackData | None:
        if not self._config.follow_tracking or (tracking is None and animation is None):
            return None
        if tracking is not None:
            path = resource_path(tracking)
        else:
            # Neben dem Medium: Splash-Projekt vor der älteren Tracking-Datei
            media = resource_path(animation)
            candidates = [p for p in (project_path(media), sidecar_path(media)) if p.is_file()]
            if not candidates:
                return None  # keine Tracking-Datei neben dem Medium – statischer Text
            path = candidates[0]
        try:
            track = load_text_track(path)
        except TrackError as exc:
            log.warning("Tracking ignoriert: %s", exc)
            return None
        frames = self._source.frame_count() if self._source is not None else 0
        if track.frame_count != frames:
            log.warning(
                "Tracking ignoriert: %s hat %d Frames, das Medium %d", path, track.frame_count, frames
            )
            return None
        log.info("Text folgt Tracking: %s", path)
        return track

    def _load_overlay(
        self, animation: str | os.PathLike[str] | None, overlay: str | os.PathLike[str] | None
    ) -> None:
        if not self._config.use_overlay or self._source is None:
            return
        if overlay is not None:
            path = resource_path(overlay)
        else:
            path = overlay_path(resource_path(animation))
            if not path.is_file():
                return  # kein Build-Overlay – Text wie gewohnt zur Laufzeit
        try:
            data = load_overlay(path)
            if data.frame_count != self._source.frame_count():
                raise OverlayError(f"{data.frame_count} Frames, das Medium {self._source.frame_count()}")
            native = self._source.native_size()
            if data.media_size != (native.width(), native.height()):
                raise OverlayError(
                    f"gerechnet für {data.media_size[0]}×{data.media_size[1]} px, das Medium hat "
                    f"{native.width()}×{native.height()} px"
                )
            expected = BakedText(
                program_name=self._program_name,
                version=self._version,
                lines=self._lines,
                link_text=self._link.text if self._link is not None else None,
                version_format=self._config.version_format,
            )
            difference = data.text.difference(expected)
            if difference:
                raise OverlayError(f"eingebrannter Text passt nicht ({difference})")
            frames = OverlayFrames(data, cache_all=self._config.cache_all_frames)
        except OverlayError as exc:
            log.warning("Overlay ignoriert, Text wird zur Laufzeit gezeichnet: %s: %s", path.name, exc)
            return
        self._overlay, self._overlay_frames = data, frames
        self._overlay_image = frames.frame(0)
        log.info("Text aus gerechnetem Overlay: %s", path)

    def _rebuild_text(self) -> None:
        lines = build_text_lines(
            self._config,
            self._program_name,
            version=self._version,
            lines=self._lines,
            link_text=self._link.text if self._link is not None else None,
            message=self._message,
        )
        if self._overlay is not None:
            # Name, Version, Zeilen und Link stehen im Overlay; nur die Statuszeile bleibt
            lines = lines[-1:] if self._message else []
        self._text.set_lines(lines)

    # ------------------------------------------------------------------
    # Geometrie
    # ------------------------------------------------------------------

    def _get_pop_scale(self) -> float:
        return self._pop_scale

    def _set_pop_scale(self, value: float) -> None:
        self._pop_scale = value
        self.update()

    popScale = pyqtProperty(float, fget=_get_pop_scale, fset=_set_pop_scale)

    def _media_rect(self) -> QRectF:
        """Zeichenfläche des Bildes, um den Mittelpunkt mit ``popScale`` skaliert."""
        w = self.width() * self._pop_scale
        h = self.height() * self._pop_scale
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def _text_transform(self) -> QTransform:
        """Block-Koordinaten des Textes → Widget-Koordinaten (skaliert mit der Pop-Animation)."""
        rect = self._media_rect()
        if self._track is not None:
            nx, ny = self._track.anchor(self._frame_index)
        else:
            nx, ny = self._config.text_position
        transform = QTransform()
        transform.translate(rect.x() + nx * rect.width(), rect.y() + ny * rect.height())
        transform.scale(self._pop_scale, self._pop_scale)
        return transform

    def _media_scale(self) -> tuple[QRectF, float, float]:
        """Zeichenfläche und Faktoren Medium-Pixel → Widget (Overlay-Koordinaten)."""
        rect = self._media_rect()
        native = self._source.native_size() if self._source is not None else QSize(1, 1)
        return rect, rect.width() / max(native.width(), 1), rect.height() / max(native.height(), 1)

    def _link_hit_area(self) -> QPainterPath | None:
        """Klickfläche des Links in Widget-Koordinaten (mit etwas Rand), oder None."""
        if self._overlay is not None:
            quad = self._overlay.links[self._frame_index % self._overlay.frame_count]
            if quad is None:
                return None
            rect, sx, sy = self._media_scale()
            path = QPainterPath()
            path.addPolygon(QPolygonF([QPointF(rect.x() + x * sx, rect.y() + y * sy) for x, y in quad]))
            path.closeSubpath()
            stroker = QPainterPathStroker()
            stroker.setWidth(2 * OutlinedTextBlock._LINK_PADDING * self._pop_scale)
            return stroker.createStroke(path).united(path)
        rect = self._text.link_rect()
        if rect is None:
            return None
        path = QPainterPath()
        path.addRect(self._text_transform().mapRect(rect))
        return path

    def _link_hit_rect(self) -> QRectF | None:
        area = self._link_hit_area()
        return None if area is None else area.boundingRect()

    def _is_over_link(self, pos: QPointF) -> bool:
        area = self._link_hit_area()
        return area is not None and area.contains(pos)

    # ------------------------------------------------------------------
    # Animation
    # ------------------------------------------------------------------

    def _animation(
        self, prop: bytes, duration_ms: int, start: float, end: float, curve: QEasingCurve.Type
    ) -> QPropertyAnimation:
        anim = QPropertyAnimation(self, prop, self)
        anim.setDuration(duration_ms)
        anim.setStartValue(start)
        anim.setEndValue(end)
        anim.setEasingCurve(curve)
        return anim

    def _start_open_animation(self) -> None:
        """Fade-in + Pop von Start-Scale über Overshoot auf 100 %."""
        cfg = self._config
        self.setWindowOpacity(0.0)
        self._set_pop_scale(cfg.start_scale)

        intro = QParallelAnimationGroup(self)
        intro.addAnimation(self._animation(b"windowOpacity", cfg.fade_ms, 0.0, 1.0, QEasingCurve.Type.InQuad))
        intro.addAnimation(
            self._animation(b"popScale", cfg.intro_ms, cfg.start_scale, cfg.overshoot_scale, QEasingCurve.Type.OutCubic)
        )
        settle = self._animation(b"popScale", cfg.settle_ms, cfg.overshoot_scale, 1.0, QEasingCurve.Type.OutQuad)

        self._open_anim = QSequentialAnimationGroup(self)
        self._open_anim.addAnimation(intro)
        self._open_anim.addAnimation(settle)
        self._open_anim.start()

    # ------------------------------------------------------------------
    # Qt-Events
    # ------------------------------------------------------------------

    def showEvent(self, event: QShowEvent | None) -> None:
        super().showEvent(event)
        if self._started:
            return
        self._started = True
        if self._source is not None:
            self._source.start()
        self._start_open_animation()
        if self._config.auto_close_ms is not None:
            self._auto_close_timer = QTimer(self)
            self._auto_close_timer.setSingleShot(True)
            self._auto_close_timer.timeout.connect(self.finish)
            self._auto_close_timer.start(self._config.auto_close_ms)

    def closeEvent(self, event: QCloseEvent | None) -> None:
        if self._source is not None:
            self._source.stop()
        if self._auto_close_timer is not None:
            self._auto_close_timer.stop()
        super().closeEvent(event)
        if (event is None or event.isAccepted()) and not self._closed_emitted:
            self._closed_emitted = True
            self.closed.emit()

    def paintEvent(self, event: QPaintEvent | None) -> None:
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

        if self._source is not None:
            image = self._source.current_image()
            if not image.isNull():
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                painter.drawImage(self._media_rect(), image)
            if self._overlay is not None and not self._overlay_image.isNull():
                rect, sx, sy = self._media_scale()
                x, y = self._overlay.positions[self._frame_index % self._overlay.frame_count]
                w, h = self._overlay.box
                painter.drawImage(QRectF(rect.x() + x * sx, rect.y() + y * sy, w * sx, h * sy), self._overlay_image)

        painter.setTransform(self._text_transform())
        self._text.paint(painter, link_hovered=self._link_hovered)
        painter.end()

    def mouseMoveEvent(self, event: QMouseEvent | None) -> None:
        if event is not None:
            self._set_link_hovered(self._is_over_link(event.position()))
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent | None) -> None:
        self._set_link_hovered(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        if event is None:
            return
        event.accept()
        self._pressed_on_link = (
            event.button() == Qt.MouseButton.LeftButton and self._is_over_link(event.position())
        )
        # Ein Klick auf den Link darf den Splash nicht schon beim Drücken schließen.
        if not self._pressed_on_link and self._config.close_on_click:
            self.finish()

    def mouseReleaseEvent(self, event: QMouseEvent | None) -> None:
        if event is None:
            return
        event.accept()
        if (
            self._pressed_on_link
            and event.button() == Qt.MouseButton.LeftButton
            and self._is_over_link(event.position())
        ):
            self._activate_link()
        self._pressed_on_link = False

    # ------------------------------------------------------------------
    # Intern
    # ------------------------------------------------------------------

    def _on_frame_changed(self, index: int) -> None:
        self._frame_index = index
        if self._overlay_frames is not None:
            self._overlay_image = self._overlay_frames.frame(index)
        if (self._track is not None or self._overlay is not None) and self.underMouse():
            # Der Link wandert unter dem stehenden Mauszeiger hindurch
            self._set_link_hovered(self._is_over_link(QPointF(self.mapFromGlobal(QCursor.pos()))))
        self.update()

    def _on_playback_finished(self) -> None:
        log.debug("Splash-Animation: alle %d Durchläufe gespielt", self._config.loop_count)
        self.playback_finished.emit()
        if self._config.close_when_done:
            self.finish()

    def _set_link_hovered(self, hovered: bool) -> None:
        if hovered == self._link_hovered:
            return
        self._link_hovered = hovered
        if hovered:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.unsetCursor()
        self.update()

    def _activate_link(self) -> None:
        if self._link is None:
            return
        url = self._link.url
        self.link_activated.emit(url)
        if self._config.open_links and not QDesktopServices.openUrl(QUrl(url)):
            log.warning("Link konnte nicht geöffnet werden: %s", url)
        if self._config.close_on_link:
            self.finish()

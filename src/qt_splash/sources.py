"""Bildquellen für den Splash: Standbild, animiertes WebP/GIF oder PNG-Sequenz.

Alle Quellen haben dieselbe Schnittstelle (:class:`FrameSource`). Der Splash
fragt nur ``current_image()`` ab und zeichnet neu, wenn ``frame_changed`` kommt.
"""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path

from PyQt6.QtCore import QObject, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QImage, QImageReader, QMovie

from .config import SplashConfig

log = logging.getLogger(__name__)


class SourceError(RuntimeError):
    """Das Medium fehlt oder kann nicht gelesen werden."""


def fit_size(native: QSize, box: tuple[int, int] | None) -> QSize:
    """Skaliert ``native`` so, dass es in ``box`` passt; das Seitenverhältnis bleibt erhalten."""
    if box is None or native.isEmpty():
        return QSize(native)
    fitted = native.scaled(QSize(*box), Qt.AspectRatioMode.KeepAspectRatio)
    return QSize(max(1, fitted.width()), max(1, fitted.height()))


def _to_size(image: QImage, size: QSize) -> QImage:
    if image.size() != size:
        image = image.scaled(
            size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
    return image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


class FrameSource(QObject):
    """Basisklasse aller Bildquellen.

    ``frame_changed(index)`` meldet den Index des jetzt sichtbaren Frames
    (0 … ``frame_count() - 1``, auch beim Loopen).
    ``playback_finished()`` kommt einmal, wenn bei ``loop_count > 0`` der letzte
    Durchlauf samt Anzeigedauer des letzten Frames vorbei ist; der letzte Frame
    bleibt danach stehen. Standbilder senden es nie.
    """

    frame_changed = pyqtSignal(int)
    playback_finished = pyqtSignal()

    def __init__(self, size: QSize, parent: QObject | None = None, native: QSize | None = None) -> None:
        super().__init__(parent)
        self._size = QSize(size)
        self._native = QSize(native) if native is not None and not native.isEmpty() else QSize(size)

    def size(self) -> QSize:
        """Ausgabegröße in px (bereits auf ``SplashConfig.size`` eingepasst)."""
        return QSize(self._size)

    def native_size(self) -> QSize:
        """Größe des Mediums in der Datei – darauf beziehen sich Overlay-Koordinaten."""
        return QSize(self._native)

    def frame_count(self) -> int:
        return 1

    def current_image(self) -> QImage:
        raise NotImplementedError

    def start(self) -> None:
        """Startet bzw. setzt die Wiedergabe fort."""

    def stop(self) -> None:
        """Hält die Wiedergabe an und gibt Hintergrund-Ressourcen frei."""


class StaticImageSource(FrameSource):
    """Ein einzelnes Bild (PNG, JPG, nicht animiertes WebP …)."""

    def __init__(self, path: Path, config: SplashConfig, parent: QObject | None = None) -> None:
        reader = QImageReader(str(path))
        image = reader.read()
        if image.isNull():
            raise SourceError(f"Bild nicht lesbar ({reader.errorString()}): {path}")
        size = fit_size(image.size(), config.size)
        super().__init__(size, parent, native=image.size())
        self._image = _to_size(image, size)

    def current_image(self) -> QImage:
        return self._image


class MovieSource(FrameSource):
    """Animiertes WebP oder GIF über ``QMovie`` (Timing und Alpha kommen aus der Datei)."""

    def __init__(self, path: Path, config: SplashConfig, parent: QObject | None = None) -> None:
        movie = QMovie(str(path))
        if not movie.isValid():
            raise SourceError(f"Animation nicht lesbar ({movie.lastErrorString()}): {path}")
        native = QImageReader(str(path)).size()
        size = fit_size(native, config.size)
        super().__init__(size, parent, native=native)

        movie.setParent(self)
        movie.setCacheMode(
            QMovie.CacheMode.CacheAll if config.cache_all_frames else QMovie.CacheMode.CacheNone
        )
        movie.setSpeed(config.speed_percent)
        if not native.isEmpty() and size != native:
            movie.setScaledSize(size)  # skaliert beim Dekodieren, nicht bei jedem Paint
        movie.jumpToFrame(0)  # erster Frame sofort da → kein leeres Fenster beim Einblenden

        self._movie = movie
        self._loop_count = config.loop_count
        self._passes = 0        # vollständig gespielte Durchläufe
        self._prev_index = 0
        self._image = movie.currentImage()
        if native.isEmpty():
            self._size = self._native = self._image.size()

        # Meldet das Ende erst, wenn der letzte Frame seine Anzeigedauer hatte.
        # Kind-Objekt: stirbt mit der Quelle, feuert also nie ins Leere.
        self._done_timer = QTimer(self)
        self._done_timer.setSingleShot(True)
        self._done_timer.timeout.connect(self.playback_finished)

        movie.frameChanged.connect(self._on_frame_changed)
        movie.finished.connect(self._on_finished)

    def frame_count(self) -> int:
        return self._movie.frameCount()

    def current_image(self) -> QImage:
        return self._image

    def start(self) -> None:
        if self._movie.state() == QMovie.MovieState.Paused:
            self._movie.setPaused(False)
        elif self._movie.state() == QMovie.MovieState.NotRunning:
            self._movie.start()

    def stop(self) -> None:
        self._movie.stop()
        self._done_timer.stop()

    def _all_passes_done(self) -> bool:
        return self._loop_count > 0 and self._passes >= self._loop_count

    def _on_frame_changed(self, index: int) -> None:
        self._image = self._movie.currentImage()
        self.frame_changed.emit(index)
        count = self._movie.frameCount()
        # Ohne bekannte Frame-Anzahl zählt der Sprung zurück auf einen kleineren Index
        pass_complete = index == count - 1 if count > 0 else index < self._prev_index
        self._prev_index = index
        if not pass_complete:
            return
        self._passes += 1
        if self._all_passes_done():
            # Die Datei würde evtl. weiterloopen: hier anhalten, der letzte Frame bleibt stehen
            delay = max(0, self._movie.nextFrameDelay())
            self._movie.stop()
            self._done_timer.start(delay)

    def _on_finished(self) -> None:
        # Die Datei hat eine feste Loop-Anzahl, gewünscht sind aber mehr Durchläufe
        if not self._all_passes_done():
            self._movie.start()


def natural_sort_key(path: Path) -> list[int | str]:
    """Sortiert 'frame_2.png' vor 'frame_10.png'."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", path.name)]


def png_sequence_files(folder: Path) -> list[Path]:
    """PNG-Frames eines Ordners in Abspielreihenfolge."""
    return sorted(folder.glob("*.png"), key=natural_sort_key)


class PngSequenceSource(FrameSource):
    """Ordner mit PNG-Frames. Dekodiert im Hintergrund, hält nur einen Puffer im RAM."""

    _KEEP_BEHIND = 5  # Frames hinter dem Abspielkopf, die im Puffer bleiben

    def __init__(self, folder: Path, config: SplashConfig, parent: QObject | None = None) -> None:
        files = png_sequence_files(folder)
        if not files:
            raise SourceError(f"Keine PNG-Dateien im Ordner: {folder}")
        reader = QImageReader(str(files[0]))
        native = reader.size()
        if native.isEmpty():
            raise SourceError(f"PNG nicht lesbar ({reader.errorString()}): {files[0]}")
        size = fit_size(native, config.size)
        super().__init__(size, parent, native=native)

        self._files = files
        # Globale Position, an der die Wiedergabe endet; None = endlos
        self._end_pos = len(files) * config.loop_count if config.loop_count > 0 else None
        self._buffer_limit = config.png_buffer_frames

        self._lock = threading.Lock()
        first = self._decode(0)
        self._buf: dict[int, QImage] = {0: first}  # globale Position → Frame
        self._play_pos = 0                         # globale Position = zählt beim Loopen weiter
        self._load_pos = 1
        self._image = first

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(max(1, round(100_000 / (config.png_fps * config.speed_percent))))
        self._timer.timeout.connect(self._advance)

    def frame_count(self) -> int:
        return len(self._files)

    def current_image(self) -> QImage:
        return self._image

    def start(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._load_loop, name="qt_splash-png-loader", daemon=True
            )
            self._thread.start()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None

    def _decode(self, file_index: int) -> QImage:
        # QImage ist außerhalb des GUI-Threads erlaubt (QPixmap nicht).
        image = QImage(str(self._files[file_index]))
        if image.isNull():
            log.warning("PNG-Frame nicht lesbar: %s", self._files[file_index])
            return QImage()
        return _to_size(image, self._size)

    def _load_loop(self) -> None:
        total = len(self._files)
        while not self._stop_event.is_set():
            with self._lock:
                lookahead = self._load_pos - self._play_pos
                load_pos = self._load_pos
            if self._end_pos is not None and load_pos >= self._end_pos:
                return
            if lookahead >= self._buffer_limit:
                self._stop_event.wait(0.02)
                continue
            image = self._decode(load_pos % total)
            with self._lock:
                self._buf[load_pos] = image
                self._load_pos = load_pos + 1

    def _advance(self) -> None:
        total = len(self._files)
        next_pos = self._play_pos + 1
        if self._end_pos is not None and next_pos >= self._end_pos:
            # Der letzte Frame hatte gerade seine Anzeigedauer → fertig, er bleibt stehen
            self._timer.stop()
            self.playback_finished.emit()
            return
        with self._lock:
            image = self._buf.get(next_pos)
            if image is None:
                return  # noch nicht dekodiert → aktuellen Frame stehen lassen
            self._play_pos = next_pos
            for pos in [p for p in self._buf if p < next_pos - self._KEEP_BEHIND]:
                del self._buf[pos]
        if not image.isNull():
            self._image = image
        self.frame_changed.emit(next_pos % total)


def open_source(path: Path, config: SplashConfig, parent: QObject | None = None) -> FrameSource:
    """Wählt die passende Quelle: Ordner → PNG-Sequenz, animierte Datei → QMovie, sonst Standbild.

    :raises SourceError: wenn das Medium fehlt oder nicht lesbar ist.
    """
    if path.is_dir():
        return PngSequenceSource(path, config, parent)
    if not path.is_file():
        raise SourceError(f"Datei nicht gefunden: {path}")
    reader = QImageReader(str(path))
    if not reader.canRead():
        raise SourceError(f"Format nicht unterstützt ({reader.errorString()}): {path}")
    if reader.supportsAnimation() and reader.imageCount() != 1:
        return MovieSource(path, config, parent)
    return StaticImageSource(path, config, parent)

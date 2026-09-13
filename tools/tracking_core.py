"""Tracking-Kern des Editors: Frames laden, Bildpunkt verfolgen, Pfad glätten.

Ohne GUI-Widgets, damit er testbar bleibt. Benötigt ``pip install -e ".[tools]"``
(opencv-python, numpy, scipy).

Verfahren: Um jeden Keyframe wird ein quadratischer Bildausschnitt (Patch) als
Vorlage genommen und per ECC (``cv2.findTransformECC``, affin) in den folgenden
bzw. vorherigen Frames wiedergefunden. Affin statt reiner Verschiebung, weil
glatte Flächen (z. B. eine Karte) sich leicht drehen – ausgegeben wird trotzdem
nur die Position des Punktes. Jeder Frame wird direkt mit der Vorlage des
Keyframes verglichen, nicht mit dem Vorgänger, dadurch summieren sich Fehler
nicht auf. Zwischen zwei Keyframes wird von beiden Seiten getrackt und nach
Abstand und Konfidenz überblendet.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QImage, QImageReader, QPainter
from scipy.signal import savgol_filter

from qt_splash.sources import png_sequence_files

Point = tuple[float, float]
Progress = Callable[[int, int], None]
IsCancelled = Callable[[], bool]

NEUTRAL_GRAY = 128             # Hintergrund für transparente Pixel beim Tracking
LOW_CONFIDENCE = 0.75          # darunter gilt ein Frame im Editor als unsicher
LOW_TEXTURE_STD = 6.0          # Patch mit weniger Kontrast lässt sich kaum verfolgen
_ECC_CRITERIA = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 60, 1e-4)
_ECC_GAUSS = 5


class Cancelled(Exception):
    """Der Vorgang wurde abgebrochen."""


@dataclass
class FrameStack:
    source_size: tuple[int, int]   # (Breite, Höhe) des Mediums
    display: list[QImage]          # Anzeige-Frames, ggf. verkleinert
    gray: list[np.ndarray]         # Graustufen in Originalgröße, Alpha auf Grau gelegt
    delays_ms: list[int]           # Anzeigedauer je Frame (0 = unbekannt)

    def __len__(self) -> int:
        return len(self.gray)


@dataclass
class TrackResult:
    points: np.ndarray             # (n, 2) Pixel in Originalgröße
    confidence: np.ndarray         # (n,) 0..1, Keyframes = 1


# ---------------------------------------------------------------------------
# Frames laden
# ---------------------------------------------------------------------------

def gray_array(image: QImage) -> np.ndarray:
    """QImage (beliebiges Format, mit Alpha) → Graustufen-Array, Transparenz auf neutralem Grau."""
    canvas = QImage(image.size(), QImage.Format.Format_RGB32)
    canvas.fill(QColor(NEUTRAL_GRAY, NEUTRAL_GRAY, NEUTRAL_GRAY))
    painter = QPainter(canvas)
    painter.drawImage(0, 0, image)
    painter.end()
    gray = canvas.convertToFormat(QImage.Format.Format_Grayscale8)
    bits = gray.constBits()
    bits.setsize(gray.sizeInBytes())
    rows = np.frombuffer(bits, np.uint8).reshape(gray.height(), gray.bytesPerLine())
    return rows[:, : gray.width()].copy()


def _read_images(path: Path) -> Iterator[tuple[QImage, int, int]]:
    """Liefert (Bild, Verzögerung in ms, Gesamtzahl) für Datei oder PNG-Ordner."""
    if path.is_dir():
        files = png_sequence_files(path)
        if not files:
            raise ValueError(f"Keine PNG-Dateien im Ordner: {path}")
        for file in files:
            image = QImage(str(file))
            if image.isNull():
                raise ValueError(f"PNG nicht lesbar: {file}")
            yield image, 0, len(files)
        return

    reader = QImageReader(str(path))
    animated = reader.supportsAnimation()
    total = max(reader.imageCount(), 1) if animated else 1
    index = 0
    while index < total or (animated and reader.imageCount() == 0):
        image = reader.read()
        if image.isNull():
            if index == 0:
                raise ValueError(f"Nicht lesbar ({reader.errorString()}): {path}")
            break
        yield image, reader.nextImageDelay(), max(total, index + 1)
        index += 1


def load_frames(
    path: Path,
    *,
    display_max: int = 960,
    progress: Progress | None = None,
    cancelled: IsCancelled | None = None,
) -> FrameStack:
    display: list[QImage] = []
    gray: list[np.ndarray] = []
    delays: list[int] = []
    size: tuple[int, int] | None = None

    for image, delay, total in _read_images(path):
        if cancelled is not None and cancelled():
            raise Cancelled
        if size is None:
            size = (image.width(), image.height())
        elif (image.width(), image.height()) != size:
            image = image.scaled(*size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)

        gray.append(gray_array(image))
        shown = image
        if max(size) > display_max:
            shown = image.scaled(
                display_max, display_max,
                Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
            )
        display.append(shown.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied))
        delays.append(delay)
        if progress is not None:
            progress(len(gray), total)

    assert size is not None
    return FrameStack(size, display, gray, delays)


# ---------------------------------------------------------------------------
# Tracking
# ---------------------------------------------------------------------------

def _patch_bounds(shape: tuple[int, int], point: Point, radius: int) -> tuple[int, int, int, int]:
    h, w = shape
    x0 = int(np.clip(round(point[0] - radius), 0, w - 1))
    y0 = int(np.clip(round(point[1] - radius), 0, h - 1))
    x1 = int(np.clip(round(point[0] + radius) + 1, x0 + 1, w))
    y1 = int(np.clip(round(point[1] + radius) + 1, y0 + 1, h))
    return x0, y0, x1, y1


def patch_texture(gray: np.ndarray, point: Point, radius: int) -> float:
    """Kontrast (Standardabweichung) des Patches – niedrig heißt: schwer zu verfolgen."""
    x0, y0, x1, y1 = _patch_bounds(gray.shape, point, radius)
    return float(gray[y0:y1, x0:x1].std())


def _track_run(
    gray: Sequence[np.ndarray],
    key: int,
    point: Point,
    frames: Sequence[int],
    radius: int,
    tick: Callable[[], None],
) -> tuple[np.ndarray, np.ndarray]:
    """Verfolgt ``point`` aus Frame ``key`` durch ``frames`` (in dieser Reihenfolge)."""
    points = np.empty((len(frames), 2))
    confidence = np.zeros(len(frames))
    last = np.array(point, dtype=float)

    ref = gray[key]
    h, w = ref.shape
    x0, y0, x1, y1 = _patch_bounds(ref.shape, point, radius)
    template = ref[y0:y1, x0:x1].astype(np.float32)
    trackable = min(template.shape) >= 8 and template.std() >= 1.0
    local = np.array([point[0] - x0, point[1] - y0, 1.0])
    warp = np.array([[1, 0, x0], [0, 1, y0]], dtype=np.float32)  # Patch-Koordinaten → Frame
    margin = max(24, radius)
    lost = 0

    for i, frame_index in enumerate(frames):
        tick()
        if trackable:
            # Suchfenster um die letzte Patch-Position – schneller als der ganze Frame
            cx0 = max(0, int(warp[0, 2]) - margin)
            cy0 = max(0, int(warp[1, 2]) - margin)
            cx1 = min(w, int(warp[0, 2]) + template.shape[1] + margin)
            cy1 = min(h, int(warp[1, 2]) + template.shape[0] + margin)
            crop = gray[frame_index][cy0:cy1, cx0:cx1].astype(np.float32)
            guess = warp.copy()
            guess[0, 2] -= cx0
            guess[1, 2] -= cy0
            try:
                cc, found = cv2.findTransformECC(template, crop, guess, cv2.MOTION_AFFINE, _ECC_CRITERIA, None, _ECC_GAUSS)
            except cv2.error:
                found = None
            if found is not None:
                found[0, 2] += cx0
                found[1, 2] += cy0
                candidate = found @ local
                scale = abs(np.linalg.det(found[:, :2]))
                # Unplausible Sprünge oder Verzerrungen verwerfen
                if 0.5 < scale < 2.0 and np.linalg.norm(candidate - last) < radius * (1 + lost):
                    warp, last, lost = found, candidate, 0
                    confidence[i] = max(0.0, float(cc))
                else:
                    lost += 1
            else:
                lost += 1
        points[i] = last
    return points, confidence


def track(
    gray: Sequence[np.ndarray],
    keyframes: Mapping[int, Point],
    radius: int,
    *,
    progress: Progress | None = None,
    cancelled: IsCancelled | None = None,
) -> TrackResult:
    """Pfad über alle Frames aus den Keyframes (Pixelkoordinaten)."""
    n = len(gray)
    keys = sorted(k for k in keyframes if 0 <= k < n)
    if not keys:
        raise ValueError("Mindestens ein Keyframe nötig")

    points = np.zeros((n, 2))
    confidence = np.zeros(n)
    total = (keys[0]) + (n - 1 - keys[-1]) + 2 * sum(b - a - 1 for a, b in zip(keys, keys[1:]))
    done = 0

    def tick() -> None:
        nonlocal done
        if cancelled is not None and cancelled():
            raise Cancelled
        done += 1
        if progress is not None:
            progress(done, total)

    for k in keys:
        points[k] = keyframes[k]
        confidence[k] = 1.0

    first, last = keys[0], keys[-1]
    if first > 0:
        frames = list(range(first - 1, -1, -1))
        points[frames], confidence[frames] = _track_run(gray, first, keyframes[first], frames, radius, tick)
    if last < n - 1:
        frames = list(range(last + 1, n))
        points[frames], confidence[frames] = _track_run(gray, last, keyframes[last], frames, radius, tick)

    for a, b in zip(keys, keys[1:]):
        if b - a < 2:
            continue
        frames = list(range(a + 1, b))
        fwd_p, fwd_c = _track_run(gray, a, keyframes[a], frames, radius, tick)
        bwd_p, bwd_c = _track_run(gray, b, keyframes[b], frames[::-1], radius, tick)
        bwd_p, bwd_c = bwd_p[::-1], bwd_c[::-1]
        # Nähe zum Keyframe × Konfidenz; ohne Konfidenz bleibt die lineare Überblendung
        t = (np.array(frames) - a) / (b - a)
        wa = (1 - t) * np.maximum(fwd_c, 1e-3)
        wb = t * np.maximum(bwd_c, 1e-3)
        norm = wa + wb
        points[frames] = (wa[:, None] * fwd_p + wb[:, None] * bwd_p) / norm[:, None]
        confidence[frames] = (wa * fwd_c + wb * bwd_c) / norm

    return TrackResult(points, confidence)


def smooth(points: np.ndarray, strength: int, keyframes: Mapping[int, Point] | None = None) -> np.ndarray:
    """Glättet den Pfad (Savitzky-Golay über ±``strength`` Frames).

    Keyframes bleiben exakt: Die Abweichung, die das Glätten an ihnen erzeugt,
    wird zwischen den Keyframes linear ausgeglichen.
    """
    n = len(points)
    result = np.asarray(points, dtype=float).copy()
    window = min(2 * strength + 1, n if n % 2 else n - 1)
    if strength > 0 and window >= 3:
        result = savgol_filter(result, window, polyorder=min(2, window - 1), axis=0, mode="interp")
    keys = sorted(k for k in (keyframes or {}) if 0 <= k < n)
    if keys:
        frames = np.arange(n)
        for axis in (0, 1):
            residual = [keyframes[k][axis] - result[k, axis] for k in keys]
            result[:, axis] += np.interp(frames, keys, residual)
    return result

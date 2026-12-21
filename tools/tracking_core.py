"""Tracking-Kern: Frames laden, Bildpunkt oder Fläche verfolgen, Pfad glätten.

Ohne GUI-Widgets, damit er testbar bleibt. Benötigt ``pip install -e ".[tools]"``
(opencv-python, numpy, scipy).

Zwei Verfahren:

- ``track()`` – ein Bildpunkt für den Tracking-Editor (siehe unten).
- ``track_corners()`` – die vier Ecken einer Fläche (z. B. die Schrauben eines
  Schilds) für ein Splash-Projekt: Frame für Frame gesucht, gegen den Keyframe
  nachkorrigiert, verdeckte Ecken aus den drei sichtbaren geschätzt. Details am
  Abschnitt „Fläche“ weiter unten.

Punkt-Verfahren: Um jeden Keyframe wird ein quadratischer Bildausschnitt (Patch) als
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

from qt_splash.project import Quad, SplashProject, SurfaceTrack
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
    with_display: bool = True,
    progress: Progress | None = None,
    cancelled: IsCancelled | None = None,
) -> FrameStack:
    """Alle Frames als Graustufen; ``with_display=False`` spart die Anzeige-Bilder (ohne GUI)."""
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
        if with_display:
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
    keys = _valid_keys(keyframes, n)
    tick = _ticker(_step_count(n, keys), progress, cancelled)
    points, confidence = _track_between_keyframes(
        n, {k: keyframes[k] for k in keys},
        lambda key, point, frames: _track_run(gray, key, point, frames, radius, tick),
    )
    return TrackResult(points, confidence)


Runner = Callable[[int, Point, Sequence[int]], tuple[np.ndarray, np.ndarray]]


def _valid_keys(keyframes: Mapping[int, object], n: int) -> list[int]:
    keys = sorted(k for k in keyframes if 0 <= k < n)
    if not keys:
        raise ValueError("Mindestens ein Keyframe nötig")
    return keys


def _step_count(n: int, keys: Sequence[int]) -> int:
    """Frames, die ein Durchlauf verfolgt (zwischen zwei Keyframes doppelt)."""
    return keys[0] + (n - 1 - keys[-1]) + 2 * sum(b - a - 1 for a, b in zip(keys, keys[1:]))


def _ticker(total: int, progress: Progress | None, cancelled: IsCancelled | None) -> Callable[[], None]:
    done = 0

    def tick() -> None:
        nonlocal done
        if cancelled is not None and cancelled():
            raise Cancelled
        done += 1
        if progress is not None:
            progress(done, total)

    return tick


def _track_between_keyframes(n: int, keyframes: Mapping[int, object], run: Runner) -> tuple[np.ndarray, np.ndarray]:
    """Gemeinsamer Ablauf aller Tracker.

    Vor dem ersten und nach dem letzten Keyframe wird in eine Richtung verfolgt,
    zwischen zwei Keyframes von beiden Seiten und nach Nähe × Konfidenz überblendet.
    ``run(key, value, frames)`` verfolgt ``value`` aus Frame ``key`` durch ``frames``.
    ``value`` ist ein Punkt (2,) oder ein Viereck (4, 2); die Konfidenz hat die Form
    ohne die letzte Achse, also () bzw. (4,).
    """
    keys = sorted(keyframes)
    shape = np.shape(keyframes[keys[0]])
    points = np.zeros((n, *shape))
    confidence = np.zeros((n, *shape[:-1]))
    for k in keys:
        points[k] = keyframes[k]
        confidence[k] = 1.0

    first, last = keys[0], keys[-1]
    if first > 0:
        frames = list(range(first - 1, -1, -1))
        points[frames], confidence[frames] = run(first, keyframes[first], frames)
    if last < n - 1:
        frames = list(range(last + 1, n))
        points[frames], confidence[frames] = run(last, keyframes[last], frames)

    for a, b in zip(keys, keys[1:]):
        if b - a < 2:
            continue
        frames = list(range(a + 1, b))
        fwd_p, fwd_c = run(a, keyframes[a], frames)
        bwd_p, bwd_c = run(b, keyframes[b], frames[::-1])
        bwd_p, bwd_c = bwd_p[::-1], bwd_c[::-1]
        # Nähe zum Keyframe × Konfidenz; ohne Konfidenz bleibt die lineare Überblendung
        t = ((np.array(frames) - a) / (b - a)).reshape((-1,) + (1,) * (fwd_c.ndim - 1))
        wa = (1 - t) * np.maximum(fwd_c, 1e-3)
        wb = t * np.maximum(bwd_c, 1e-3)
        norm = wa + wb
        points[frames] = (wa[..., None] * fwd_p + wb[..., None] * bwd_p) / norm[..., None]
        confidence[frames] = (wa * fwd_c + wb * bwd_c) / norm
    return points, confidence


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


# ---------------------------------------------------------------------------
# Fläche: vier Ecken, Frame für Frame
# ---------------------------------------------------------------------------
#
# Anders als track() wird jeder Frame mit seinem Vorgänger verglichen, nicht mit
# der Vorlage des Keyframes. So bleibt eine Ecke auch dann gefunden, wenn die
# Fläche im Lauf des Videos deutlich größer wird, kippt oder sich dreht (beim
# Pokal-Video verlor track() die Schrauben nach ~5 Frames, dieser Weg hielt alle
# 145). Die Vorlage stammt immer aus dem letzten Frame, in dem die Ecke sicher
# gefunden wurde; ist sie kurz verdeckt, läuft die Vorhersage mit der Bewegung weiter.

CORNER_RADIUS = 11   # Vorlage: (2·r+1)² Pixel um die Ecke
CORNER_SEARCH = 28   # Suchbereich um die vorhergesagte Position, in px
LOST_SCORE = 0.5     # darunter gilt die Ecke im Frame als nicht gefunden
REFINE_SEARCH = 3    # Feinsuche gegen den Keyframe: ±px um die grobe Position
REFINE_SCORE = 0.6   # darunter bleibt die grobe Position (z. B. Ecke stark verändert)

QuadPoints = Sequence[Point]   # vier Ecken: oben links, oben rechts, unten rechts, unten links


@dataclass
class QuadTrackResult:
    quads: np.ndarray        # (n, 4, 2) Pixel in Originalgröße
    confidence: np.ndarray   # (n, 4) 0..1 je Ecke, Keyframes = 1


def _subpixel_peak(res: np.ndarray, x: int, y: int) -> tuple[float, float]:
    """Maximum der Korrelation auf Bruchteile eines Pixels (Parabel durch die Nachbarn)."""
    def offset(a: float, b: float, c: float) -> float:
        d = a - 2 * b + c
        return 0.0 if abs(d) < 1e-9 else float(np.clip(0.5 * (a - c) / d, -0.5, 0.5))

    h, w = res.shape
    dx = offset(res[y, x - 1], res[y, x], res[y, x + 1]) if 0 < x < w - 1 else 0.0
    dy = offset(res[y - 1, x], res[y, x], res[y + 1, x]) if 0 < y < h - 1 else 0.0
    return x + dx, y + dy


def _match_corner(
    prev: np.ndarray, cur: np.ndarray, point: np.ndarray, predicted: np.ndarray, radius: int, search: int
) -> tuple[np.ndarray | None, float]:
    """Sucht den Ausschnitt um ``point`` aus ``prev`` in ``cur`` in der Nähe von ``predicted``."""
    h, w = prev.shape
    tx, ty = int(round(point[0])), int(round(point[1]))
    if not (radius <= tx < w - radius and radius <= ty < h - radius):
        return None, 0.0
    template = prev[ty - radius:ty + radius + 1, tx - radius:tx + radius + 1]
    if template.std() < 1.0:
        return None, 0.0  # einfarbig – nichts, woran man die Ecke erkennt
    px, py = int(round(predicted[0])), int(round(predicted[1]))
    x0, y0 = max(0, px - radius - search), max(0, py - radius - search)
    x1, y1 = min(w, px + radius + search + 1), min(h, py + radius + search + 1)
    window = cur[y0:y1, x0:x1]
    if window.shape[0] <= template.shape[0] or window.shape[1] <= template.shape[1]:
        return None, 0.0
    res = cv2.matchTemplate(window, template, cv2.TM_CCOEFF_NORMED)
    _, score, _, (mx, my) = cv2.minMaxLoc(res)
    sx, sy = _subpixel_peak(res, mx, my)
    found = np.array([x0 + sx + radius, y0 + sy + radius]) + (point - (tx, ty))
    return found, float(score)


def _refine_against_key(
    key_image: np.ndarray,
    key_quad: np.ndarray,
    image: np.ndarray,
    quad: np.ndarray,
    visible: np.ndarray,
    radius: int,
    *,
    search: int = REFINE_SEARCH,
    iterations: int = 2,
) -> np.ndarray:
    """Feinsuche jeder sichtbaren Ecke mit dem Ausschnitt aus dem Keyframe.

    Aus den vier (groben) Ecken ergibt sich die Verzerrung Keyframe → Frame. Mit
    ihr wird der Ausschnitt um jede Ecke aus dem Keyframe so verformt, wie er im
    Frame aussehen sollte, und dort fein gesucht. Die Referenz ist damit immer der
    Keyframe – Fehler addieren sich nicht von Frame zu Frame.
    """
    h, w = image.shape
    size = 2 * radius + 1
    quad = quad.copy()
    for _ in range(iterations):
        warp = cv2.getPerspectiveTransform(np.float32(key_quad), np.float32(quad))
        for c in np.nonzero(visible)[0]:
            tx, ty = int(round(quad[c, 0])), int(round(quad[c, 1]))
            x0, y0 = tx - radius - search, ty - radius - search
            if x0 < 0 or y0 < 0 or tx + radius + search + 1 > w or ty + radius + search + 1 > h:
                continue
            # Keyframe → Ausschnitt-Koordinaten: Pixel (radius, radius) liegt auf (tx, ty)
            shift = np.array([[1, 0, radius - tx], [0, 1, radius - ty], [0, 0, 1]], dtype=np.float64)
            template = cv2.warpPerspective(key_image, shift @ warp, (size, size), flags=cv2.INTER_LINEAR)
            if template.std() < 1.0:
                continue
            window = image[y0:ty + radius + search + 1, x0:tx + radius + search + 1]
            res = cv2.matchTemplate(window, template, cv2.TM_CCOEFF_NORMED)
            _, score, _, (mx, my) = cv2.minMaxLoc(res)
            if score < REFINE_SCORE:
                continue
            sx, sy = _subpixel_peak(res, mx, my)
            quad[c] += (sx - search, sy - search)
    return quad


def _follow_quad(
    gray: Sequence[np.ndarray],
    key: int,
    key_quad: QuadPoints,
    frames: Sequence[int],
    radius: int,
    search: int,
    tick: Callable[[], None],
) -> tuple[np.ndarray, np.ndarray]:
    """Verfolgt ein Viereck aus Frame ``key`` Frame für Frame durch ``frames`` (eine Richtung)."""
    quads = np.empty((len(frames), 4, 2))
    confidence = np.zeros((len(frames), 4))
    key_quad = np.asarray(key_quad, dtype=float)
    ref_frame = [key] * 4                 # je Ecke: letzter Frame, in dem sie sicher gefunden wurde
    ref_point = key_quad.copy()
    last = key_quad.copy()
    velocity = np.zeros((4, 2))
    for i, frame in enumerate(frames):
        tick()
        predicted = last + velocity
        current = predicted.copy()
        score = np.zeros(4)
        for c in range(4):
            found, score[c] = _match_corner(
                gray[ref_frame[c]], gray[frame], ref_point[c], predicted[c], radius, search
            )
            if found is not None and score[c] >= LOST_SCORE:
                current[c] = found
        visible = score >= LOST_SCORE
        if visible.sum() == 3:
            # Die Fläche ist starr: verdeckte Ecke aus der Bewegung der drei sichtbaren
            moved = cv2.getAffineTransform(np.float32(last[visible]), np.float32(current[visible]))
            hidden = int(np.nonzero(~visible)[0][0])
            current[hidden] = moved @ (*last[hidden], 1.0)
        if visible.sum() >= 3:
            current = _refine_against_key(gray[key], key_quad, gray[frame], current, visible, radius)
        for c in np.nonzero(visible)[0]:
            ref_frame[c], ref_point[c] = frame, current[c]
        velocity = np.where(visible[:, None], 0.6 * velocity + 0.4 * (current - last), 0.8 * velocity)
        last = current
        quads[i] = current
        confidence[i] = np.maximum(score, 0.0)
    return quads, confidence


def track_corners(
    gray: Sequence[np.ndarray],
    keyframes: Mapping[int, QuadPoints],
    *,
    radius: int = CORNER_RADIUS,
    search: int = CORNER_SEARCH,
    progress: Progress | None = None,
    cancelled: IsCancelled | None = None,
) -> QuadTrackResult:
    """Die vier Ecken einer Fläche über alle Frames, aus Keyframe-Vierecken (Pixel)."""
    n = len(gray)
    keys = _valid_keys(keyframes, n)
    for k in keys:
        if len(keyframes[k]) != 4:
            raise ValueError(f"Keyframe {k} braucht vier Ecken")
    tick = _ticker(_step_count(n, keys), progress, cancelled)
    quads, confidence = _track_between_keyframes(
        n, {k: np.asarray(keyframes[k], dtype=float) for k in keys},
        lambda key, quad, frames: _follow_quad(gray, key, quad, frames, radius, search, tick),
    )
    return QuadTrackResult(quads, confidence)


def smooth_quads(
    quads: np.ndarray, strength: int, keyframes: Mapping[int, QuadPoints] | None = None
) -> np.ndarray:
    """Glättet jede Ecke wie smooth(); Keyframe-Vierecke bleiben exakt."""
    result = np.asarray(quads, dtype=float).copy()
    for corner in range(4):
        corner_keys = {k: q[corner] for k, q in (keyframes or {}).items()}
        result[:, corner] = smooth(result[:, corner], strength, corner_keys)
    return result


def to_surface(quad: QuadPoints, point: Point) -> Point:
    """Bildpunkt → Flächen-Koordinaten (u, v) im Viereck ``quad`` (Umkehrung von quad_point)."""
    unit = np.float32([(0, 0), (1, 0), (1, 1), (0, 1)])
    h = cv2.getPerspectiveTransform(np.float32(quad), unit)
    u, v = cv2.perspectiveTransform(np.float32([[point]]), h)[0, 0]
    return float(u), float(v)


def build_project(
    media: Path,
    source_size: tuple[int, int],
    quads: np.ndarray,
    keyframes: Mapping[int, QuadPoints],
    *,
    smoothing: int = 0,
    anchor: Point = (0.5, 0.5),
    sections: Mapping[str, object] | None = None,
) -> SplashProject:
    """Pixel-Vierecke → Splash-Projekt (relativ zur Bildgröße)."""
    w, h = source_size

    def relative(quad: QuadPoints) -> Quad:
        return tuple((float(x) / w, float(y) / h) for x, y in quad)  # type: ignore[return-value]

    return SplashProject(
        media=media.name,
        source_size=(w, h),
        surface=SurfaceTrack(
            frame_count=len(quads),
            quads=tuple(relative(q) for q in quads),
            keyframes={k: relative(q) for k, q in keyframes.items()},
            smoothing=smoothing,
        ),
        anchor=anchor,
        sections=dict(sections or {}),
    )

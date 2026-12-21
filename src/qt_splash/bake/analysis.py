"""Was das Video mit der Schrift machen wird – gemessen über alle Frames.

Kern ist die *saubere Fläche*: Jeder Frame wird auf die Fläche entzerrt
(Rechteck in Flächen-Koordinaten), pro Pixel wird der Median über alle Frames
genommen. Übrig bleibt die Fläche ohne Lichtwechsel, Finger und Rauschen.
Daraus folgen:

- Licht pro Frame: entzerrter Frame / saubere Fläche, geglättet.
- Schärfe pro Frame: Verhältnis von feinen zu mittleren Details in der Fläche.
  Es hängt kaum davon ab, wo gerade Licht und Spiegelungen liegen, wohl aber von
  der Unschärfe. Der detailreichste Frame wird auf die Größe jedes anderen
  verkleinert und so lange weichgezeichnet, bis das Verhältnis passt. Ergebnis:
  Gesamt-Unschärfe (σ in px), daraus mit der Bewegung aus dem Track der Anteil
  der Bewegung, der als Verwischung sichtbar ist („Verschluss“), und der Rest
  als Fokus-Unschärfe.
- Rauschen pro Frame (Schätzer nach Immerkær).
- Vorschläge: Technik, Farbe, Lichtrichtung, freie Zone für den Text, Schrift.
"""

from __future__ import annotations

import colorsys
import math
import warnings
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from .fonts import suggest_font
from .frames import FrameCrop
from .text import canvas_size

ANALYSIS_HEIGHT = 128                         # Flächenhöhe der Analyse-Leinwand in px
MAX_BLUR = 4.0                                # größte gemessene Unschärfe (σ, px)
MIN_MOTION_PX = 1.5                           # darunter lässt sich die Verwischung nicht messen
MAX_SHUTTER = 0.75                            # mehr Verwischung als ¾ des Weges ist unplausibel
DEFAULT_SHUTTER = 0.5                         # 180°-Verschluss, wenn nichts messbar ist
GLOSSY = 0.1                                  # Licht wandert über die Zeit: glänzend (Schild 0,14, Karte 0,08)
LUMA = np.float32([0.299, 0.587, 0.114])
Progress = Callable[[str, int, int], None]


def canvas_corners(size: tuple[int, int]) -> np.ndarray:
    w, h = size
    return np.float32([(0, 0), (w, 0), (w, h), (0, h)])


def surface_homography(quad: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """Leinwand der Größe ``size`` → Bildpixel des Vierecks ``quad``."""
    return cv2.getPerspectiveTransform(canvas_corners(size), np.float32(quad))


def _edge_lengths(quad: np.ndarray) -> tuple[float, float, float, float]:
    top, right = np.linalg.norm(quad[1] - quad[0]), np.linalg.norm(quad[2] - quad[1])
    bottom, left = np.linalg.norm(quad[2] - quad[3]), np.linalg.norm(quad[3] - quad[0])
    return top, right, bottom, left


def surface_aspect(quads: np.ndarray) -> float:
    """Seitenverhältnis der Fläche (Breite/Höhe), gemessen in den größten (frontalsten) Frames."""
    ratios, areas = [], []
    for quad in quads:
        top, right, bottom, left = _edge_lengths(quad)
        ratios.append((top + bottom) / max(left + right, 1e-6))
        x, y = quad[:, 0], quad[:, 1]
        areas.append(0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))
    ratios, areas = np.array(ratios), np.array(areas)
    return float(np.median(ratios[areas >= np.percentile(areas, 80)]))


def _gray(rgba: np.ndarray) -> np.ndarray:
    return (rgba[..., :3].astype(np.float32) / 255) @ LUMA


def _quad_mask(shape: tuple[int, int], quad: np.ndarray, shrink: float = 0.0) -> np.ndarray:
    """Pixel innerhalb des Vierecks, optional zur Mitte hin um ``shrink`` verkleinert."""
    center = quad.mean(axis=0)
    points = center + (quad - center) * (1 - shrink)
    mask = np.zeros(shape, np.uint8)
    cv2.fillConvexPoly(mask, np.round(points).astype(np.int32), 1)
    return mask.astype(bool)


def _rectify(crop: FrameCrop, size: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    """Ausschnitt → Leinwand der Fläche (RGB 0..1, gültig-Maske)."""
    rgba = crop.rgba
    scale = np.mean(_edge_lengths(crop.local_quad)[1::2]) / size[1]
    if scale > 1.5:  # stark verkleinern: vorher glätten, sonst Treppen
        rgba = cv2.GaussianBlur(rgba, (0, 0), 0.4 * scale)
    inv = np.linalg.inv(surface_homography(crop.local_quad, size))
    out = cv2.warpPerspective(rgba, inv, size, flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0, 0))
    return out[..., :3].astype(np.float32) / 255, out[..., 3] > 250


def _smooth_masked(values: np.ndarray, valid: np.ndarray, sigma: float) -> np.ndarray:
    """Gauß-Glättung, die ungültige Pixel ignoriert (normierte Faltung)."""
    weight = cv2.GaussianBlur(valid.astype(np.float32), (0, 0), sigma)
    total = cv2.GaussianBlur(np.where(valid, values, 0).astype(np.float32), (0, 0), sigma)
    return total / np.maximum(weight, 1e-4)


def noise_level(gray: np.ndarray, mask: np.ndarray) -> float:
    """Rauschen (σ, 0..1) in ``mask``, Kanten ausgenommen (Schätzer nach Immerkær 1996)."""
    if mask.sum() < 50:
        return 0.0
    grad = np.hypot(cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1))
    flat = mask & (grad < np.percentile(grad[mask], 60))
    kernel = np.float32([[1, -2, 1], [-2, 4, -2], [1, -2, 1]])
    response = np.abs(cv2.filter2D(gray, cv2.CV_32F, kernel))
    return float(math.sqrt(math.pi / 2) * response[flat].mean() / 6) if flat.any() else 0.0


def _noise_sigma(crop: FrameCrop) -> float:
    gray = _gray(crop.rgba)
    return noise_level(gray, _quad_mask(gray.shape, crop.local_quad, 0.12))


def motion_kernel(vector: np.ndarray, shutter: float) -> np.ndarray | None:
    """Verwischung entlang ``vector`` (px pro Frame) über ``shutter`` × Weg; None = keine."""
    length = float(np.linalg.norm(vector)) * shutter
    if length < 0.5:
        return None
    size = int(math.ceil(length)) * 2 + 3
    kernel = np.zeros((size, size), np.float32)
    c = size // 2
    d = np.asarray(vector, dtype=float) / np.linalg.norm(vector) * length / 2
    # Linie mit Unterabtastung, damit auch Bruchteile eines Pixels zählen
    for t in np.linspace(-1, 1, max(8, int(length * 4))):
        x, y = c + d[0] * t, c + d[1] * t
        x0, y0 = int(math.floor(x)), int(math.floor(y))
        fx, fy = x - x0, y - y0
        kernel[y0, x0] += (1 - fx) * (1 - fy)
        kernel[y0, x0 + 1] += fx * (1 - fy)
        kernel[y0 + 1, x0] += (1 - fx) * fy
        kernel[y0 + 1, x0 + 1] += fx * fy
    return kernel / kernel.sum()


# Anteil weißen Rauschens (Varianz σ²), der im feinen bzw. mittleren Band ankommt
# (Bänder: Bild − Gauß(1), Gauß(1) − Gauß(3)); nachgerechnet aus den Gauß-Kernen.
NOISE_FINE, NOISE_MID = 0.76, 0.057


def band_ratio(gray: np.ndarray, roi: np.ndarray, noise: float = 0.0) -> float:
    """Feine zu mittleren Details (Energie-Verhältnis) – sinkt mit zunehmender Unschärfe.

    Kontrast und Licht kürzen sich heraus, deshalb taugt es auch auf glänzenden
    Flächen, deren Spiegelungen von Frame zu Frame wandern. Rauschen (σ, 0..1)
    landet vor allem im feinen Band und wird vorher abgezogen – sonst sähe ein
    verrauschter, unscharfer Frame scharf aus.
    """
    soft = cv2.GaussianBlur(gray, (0, 0), 1.0)
    fine, mid = (gray - soft)[roi], (soft - cv2.GaussianBlur(gray, (0, 0), 3.0))[roi]
    if not mid.size:
        return 0.0
    variance = noise * noise
    fine_energy = max(float((fine * fine).mean()) - NOISE_FINE * variance, 0.0)
    mid_energy = float((mid * mid).mean()) - NOISE_MID * variance
    return math.sqrt(fine_energy / mid_energy) if mid_energy > 1e-12 else 0.0


def _equivalent_blur(reference: np.ndarray, roi: np.ndarray, target: float) -> float:
    """σ, mit dem die Referenz dasselbe Band-Verhältnis bekommt wie der Frame (Bisektion).

    Das Rauschen jeder weichgezeichneten Fassung wird neu gemessen – Weichzeichnen
    und Verkleinern ändern es, ein fester Wert würde zu viel oder zu wenig abziehen.
    """
    def ratio(sigma: float) -> float:
        candidate = cv2.GaussianBlur(reference, (0, 0), sigma) if sigma > 0 else reference
        return band_ratio(candidate, roi, noise_level(candidate, roi))

    if ratio(0.0) <= target:
        return 0.0                       # mindestens so scharf wie die Referenz
    low, high = 0.0, MAX_BLUR
    if ratio(high) >= target:
        return high
    for _ in range(10):
        mid = (low + high) / 2
        low, high = (mid, high) if ratio(mid) > target else (low, mid)
    return (low + high) / 2


def _median_filter(values: np.ndarray, radius: int = 2) -> np.ndarray:
    padded = np.pad(values, radius, mode="edge")
    return np.array([np.median(padded[i:i + 2 * radius + 1]) for i in range(len(values))])


@dataclass
class SurfaceAnalysis:
    size: tuple[int, int]          # Analyse-Leinwand (Breite, Höhe)
    aspect: float                  # Seitenverhältnis der Fläche
    clean: np.ndarray              # (h, w, 3) saubere Fläche, RGB 0..1
    light: np.ndarray              # (n, h, w) Licht je Frame relativ zur sauberen Fläche (1 = Mittel)
    gloss: float                   # wie stark das Licht über die Zeit wandert (0 = matt)
    surface_px: np.ndarray         # (n,) Höhe der Fläche im Bild (px)
    motion: np.ndarray             # (n, 2) Bewegung der Flächenmitte (px pro Frame)
    sharpest: int                  # Referenz für die Unschärfe
    blur_sigma: np.ndarray         # (n,) Fokus-Unschärfe relativ zum schärfsten Frame (σ, px)
    blur_equivalent: np.ndarray    # (n,) gemessene Gesamt-Unschärfe inkl. Bewegung (σ, px)
    shutter: float                 # sichtbarer Anteil der Bewegung als Verwischung (0..0,75)
    noise: np.ndarray              # (n,) Rauschen σ (0..1)

    @property
    def frame_count(self) -> int:
        return len(self.surface_px)


def analyse(crops: Sequence[FrameCrop], *, height: int = ANALYSIS_HEIGHT, progress: Progress | None = None) -> SurfaceAnalysis:
    n = len(crops)
    quads = np.array([c.quad for c in crops])
    aspect = surface_aspect(quads)
    size = canvas_size(aspect, height)
    w, h = size

    def report(stage: str, i: int) -> None:
        if progress is not None:
            progress(stage, i, n)

    rect = np.empty((n, h, w, 3), np.float32)
    valid = np.empty((n, h, w), bool)
    for i, crop in enumerate(crops):
        rect[i], valid[i] = _rectify(crop, size)
        report("Fläche entzerren", i + 1)

    stack = np.where(valid[..., None], rect, np.nan)
    with warnings.catch_warnings():  # nie sichtbare Pixel werden unten aufgefüllt
        warnings.simplefilter("ignore", RuntimeWarning)
        clean = np.nanmedian(stack, axis=0)
    never = np.isnan(clean[..., 0])
    if never.any():
        clean[never] = np.nanmedian(clean[~never], axis=0) if (~never).any() else 0.5
    clean = clean.astype(np.float32)

    sigma_light = max(1.5, 0.025 * w)
    clean_lum = clean @ LUMA
    base = _smooth_masked(clean_lum, np.ones_like(never), sigma_light)
    light = np.empty((n, h, w), np.float32)
    for i in range(n):
        lum = rect[i] @ LUMA
        light[i] = np.clip(_smooth_masked(lum, valid[i], sigma_light) / np.maximum(base, 1e-3), 0.2, 5.0)
    gloss = float(np.median(light.std(axis=0) / np.maximum(light.mean(axis=0), 1e-3)))

    surface_px = np.array([np.mean(_edge_lengths(q)[1::2]) for q in quads])
    centers = np.array([cv2.perspectiveTransform(np.float32([[(w / 2, h / 2)]]), surface_homography(q, size))[0, 0] for q in quads])
    motion = np.gradient(centers, axis=0) if n > 1 else np.zeros((n, 2))

    raw_noise = np.array([_noise_sigma(c) for c in crops]) if n else np.zeros(0)
    noise = _median_filter(raw_noise) if n else raw_noise

    # Gesamt-Unschärfe je Frame relativ zum detailreichsten ruhigen Frame
    gray = [_gray(c.rgba) for c in crops]
    inner = [_quad_mask(g.shape, c.local_quad, 0.15) for g, c in zip(gray, crops)]
    ratios = np.array([band_ratio(g, m, z) if m.sum() >= 200 else 0.0 for g, m, z in zip(gray, inner, raw_noise)])
    speed = np.linalg.norm(motion, axis=1)
    calm = speed <= np.median(speed) if n > 2 else np.ones(n, bool)
    sharpest = int(np.argmax(np.where(calm, ratios, -1)))
    reference = gray[sharpest]
    equivalent = np.zeros(n)
    for i in range(n):
        scale = surface_px[i] / max(surface_px[sharpest], 1e-6)
        if i != sharpest and inner[i].sum() >= 200 and 0.2 < scale < 5:
            interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC
            ref = cv2.resize(reference, None, fx=scale, fy=scale, interpolation=interp)
            roi = _quad_mask(ref.shape, crops[sharpest].local_quad * scale, 0.15)
            equivalent[i] = _equivalent_blur(ref, roi, ratios[i])
        report("Schärfe messen", i + 1)
    # bewusst nicht geglättet: ein einzelner verwackelter Frame ist echt

    # Bewegung als Verwischung: Kasten der Länge Verschluss × Weg hat σ = Länge / √12
    moving = speed >= MIN_MOTION_PX
    if moving.any():
        shutter = float(np.clip(np.median(equivalent[moving] * math.sqrt(12) / speed[moving]), 0.0, MAX_SHUTTER))
    else:
        shutter = DEFAULT_SHUTTER
    motion_sigma = shutter * speed / math.sqrt(12)
    blur_sigma = np.sqrt(np.maximum(equivalent ** 2 - motion_sigma ** 2, 0.0))

    return SurfaceAnalysis(
        size=size, aspect=aspect, clean=clean, light=light, gloss=gloss, surface_px=surface_px,
        motion=motion, sharpest=sharpest, blur_sigma=blur_sigma, blur_equivalent=equivalent,
        shutter=shutter, noise=noise,
    )


# ---------------------------------------------------------------------------
# Vorschläge
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Suggestions:
    technique: str
    color: str                                      # Füllung, Druckfarbe bzw. Folie
    light_from: float                               # Grad: 0 = von oben, 90 = rechts, 180 = unten, 270 = links
    area: tuple[float, float, float, float]         # freie Zone für den Text (u0, v0, u1, v1)
    font: str
    material: str                                   # Beschreibung für die Oberfläche
    occlusion: bool = True                          # Verdeckung erkennen (auf Metall unzuverlässig)
    notes: tuple[str, ...] = ()


def _hex(rgb: np.ndarray) -> str:
    r, g, b = (int(round(float(np.clip(c, 0, 1)) * 255)) for c in rgb)
    return f"#{r:02x}{g:02x}{b:02x}"


def _largest_calm_rectangle(busy: np.ndarray) -> tuple[int, int, int, int] | None:
    """Größtes Rechteck aus freien Zellen (Histogramm-Verfahren), (x0, y0, x1, y1) exklusiv."""
    rows, cols = busy.shape
    heights = np.zeros(cols, int)
    best, best_area = None, 0
    for y in range(rows):
        heights = np.where(busy[y], 0, heights + 1)
        stack: list[int] = []
        for x in range(cols + 1):
            current = heights[x] if x < cols else 0
            while stack and heights[stack[-1]] >= current:
                top = stack.pop()
                left = stack[-1] + 1 if stack else 0
                area = heights[top] * (x - left)
                if area > best_area:
                    best_area, best = area, (left, y - heights[top] + 1, x, y + 1)
            stack.append(x)
    return best


def free_area(analysis: SurfaceAnalysis, margin: float = 0.06) -> tuple[float, float, float, float] | None:
    """Größte ruhige Zone der sauberen Fläche (ohne Logo, Schrauben, Kanten), mit Rand."""
    lum = analysis.clean @ LUMA
    detail = np.abs(lum - cv2.GaussianBlur(lum, (0, 0), 2.0))
    w, h = analysis.size
    cols, rows = 48, max(8, int(round(48 / max(analysis.aspect, 0.2))))
    cells = cv2.resize((detail > 0.035).astype(np.float32), (cols, rows), interpolation=cv2.INTER_AREA) > 0.02
    mx, my = max(1, int(round(margin * cols))), max(1, int(round(margin * rows)))
    cells[:my, :], cells[-my:, :], cells[:, :mx], cells[:, -mx:] = True, True, True, True
    rect = _largest_calm_rectangle(cells)
    if rect is None:
        return None
    x0, y0, x1, y1 = rect
    pad_x, pad_y = 0.5 / cols, 0.5 / rows
    return (x0 / cols + pad_x, y0 / rows + pad_y, x1 / cols - pad_x, y1 / rows - pad_y)


def suggest(analysis: SurfaceAnalysis) -> Suggestions:
    clean = analysis.clean.reshape(-1, 3)
    lum = clean @ LUMA
    median = np.median(clean, axis=0)
    hue, sat, val = colorsys.rgb_to_hsv(*median)
    dark = clean[lum <= np.percentile(lum, 10)].mean(axis=0)
    warm = 0.05 <= hue <= 0.17 and sat >= 0.3          # Gelb/Orange: Messing, Gold, Goldkarton
    glossy = analysis.gloss >= GLOSSY
    notes: list[str] = []

    if glossy and warm:
        material, technique = "glänzendes Metall, warm (Messing/Gold)", "engrave_filled"
        color = _hex(dark * 0.25)
    elif glossy:
        material, technique = "glänzendes Metall (Silber/Chrom/Glas)", "engrave"
        color = _hex(dark * 0.3)
    elif val >= 0.4:
        material = "matte helle Fläche (Karton, Papier)" + (", goldfarben" if warm else "")
        technique, color = "print", _hex(dark * 0.3)
        notes.append("Alternative: Heißfolie (foil) für einen edleren Look")
    else:
        material, technique = "dunkle matte Fläche", "foil"
        color = "#d4af37"
    if technique == "foil" and warm:
        color = "#c8ccd2"  # Gold auf Gold geht unter – Silber
    occlusion = not glossy
    if glossy:
        notes.append("Verdeckung aus: auf glänzendem Metall sehen Spiegelungen (z. B. Haut) wie Finger aus")

    lum_img = analysis.clean @ LUMA
    smooth = cv2.GaussianBlur(lum_img, (0, 0), max(2.0, 0.1 * analysis.size[1]))
    gy, gx = np.gradient(smooth)
    gx, gy = float(gx.mean()), float(gy.mean())
    light_from = 315.0 if math.hypot(gx, gy) < 1e-4 else math.degrees(math.atan2(gx, -gy)) % 360

    area = free_area(analysis)
    if area is None or (area[2] - area[0]) * (area[3] - area[1]) < 0.2:
        notes.append("wenig freier Platz auf der Fläche – Zone bitte von Hand prüfen")
        area = area if area is not None else (0.08, 0.12, 0.92, 0.88)
    return Suggestions(
        technique=technique, color=color, light_from=round(light_from, 1), area=tuple(round(float(v), 3) for v in area),
        font=suggest_font(technique), material=material, occlusion=occlusion, notes=tuple(notes),
    )

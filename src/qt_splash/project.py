"""Splash-Projekt: Fläche im Video, auf die der Text gehört.

Eine ``*.splash.json`` neben dem Medium (``splash.webp`` → ``splash.splash.json``)
beschreibt pro Frame ein Viereck im Bild – z. B. die vier Schrauben eines
Namensschilds – und weitere Abschnitte (Text, Look …), die SplashScreenStudio
und der Build lesen. Zur Laufzeit braucht der Splash davon nur den Ankerpunkt
für den Text; er wird hier ohne OpenCV oder numpy berechnet.

Koordinaten: Punkte im Bild relativ zur Bildgröße (0..1). Punkte auf der Fläche
in Flächen-Koordinaten (u, v), (0, 0) = erste Ecke, (1, 1) = dritte Ecke.
Ecken-Reihenfolge: oben links, oben rechts, unten rechts, unten links.
"""

from __future__ import annotations

import json
import math
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .tracking import FORMAT as TRACK_FORMAT
from .tracking import Point, TrackData, TrackError, load_track, sidecar_path

FORMAT = "qt_splash-project"
VERSION = 1
SUFFIX = ".splash.json"

Quad = tuple[Point, Point, Point, Point]


class ProjectError(TrackError):
    """Die Projektdatei fehlt, ist beschädigt oder passt nicht zum Medium."""


def project_path(media: str | os.PathLike[str]) -> Path:
    """``splash.webp`` → ``splash.splash.json``; PNG-Ordner ``frames/`` → ``frames.splash.json``."""
    return sidecar_path(media, suffix=SUFFIX)


def quad_point(quad: Sequence[Point], u: float, v: float) -> Point:
    """Punkt (u, v) der Fläche → Bild, perspektivisch (Viereck als projizierte Ebene).

    Geschlossene Form der Abbildung Einheitsquadrat → Viereck (Heckbert 1989).
    """
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = quad
    dx1, dx2, dx3 = x1 - x2, x3 - x2, x0 - x1 + x2 - x3
    dy1, dy2, dy3 = y1 - y2, y3 - y2, y0 - y1 + y2 - y3
    if abs(dx3) < 1e-12 and abs(dy3) < 1e-12:  # Parallelogramm: affin
        g = h = 0.0
        a, b, c = x1 - x0, x2 - x1, x0
        d, e, f = y1 - y0, y2 - y1, y0
    else:
        den = dx1 * dy2 - dx2 * dy1
        if abs(den) < 1e-12:
            raise ProjectError("Viereck ist entartet")
        g = (dx3 * dy2 - dx2 * dy3) / den
        h = (dx1 * dy3 - dx3 * dy1) / den
        a, b, c = x1 - x0 + g * x1, x3 - x0 + h * x3, x0
        d, e, f = y1 - y0 + g * y1, y3 - y0 + h * y3, y0
    w = g * u + h * v + 1.0
    return (a * u + b * v + c) / w, (d * u + e * v + f) / w


def is_convex(quad: Sequence[Point]) -> bool:
    """Konvex und nicht überschlagen – jede Ansicht eines Rechtecks ist das."""
    signs = []
    for i in range(4):
        (ax, ay), (bx, by), (cx, cy) = quad[i], quad[(i + 1) % 4], quad[(i + 2) % 4]
        cross = (bx - ax) * (cy - by) - (by - ay) * (cx - bx)
        if abs(cross) < 1e-12:
            return False
        signs.append(cross > 0)
    return all(signs) or not any(signs)


def _check_quad(quad: Sequence[Point], name: str) -> Quad:
    try:
        points = tuple((float(x), float(y)) for x, y in quad)
    except (TypeError, ValueError):
        raise ProjectError(f"{name} muss aus vier Paaren [x, y] bestehen") from None
    if len(points) != 4:
        raise ProjectError(f"{name} braucht genau vier Ecken, nicht {len(points)}")
    if not all(math.isfinite(c) for p in points for c in p):
        raise ProjectError(f"{name} enthält ungültige Zahlen")
    if not is_convex(points):
        raise ProjectError(f"{name} ist kein gültiges Viereck (überschlagen oder entartet)")
    return points  # type: ignore[return-value]


@dataclass(frozen=True)
class SurfaceTrack:
    """Die Fläche pro Frame, bereits geglättet, relativ zur Bildgröße."""

    frame_count: int
    quads: tuple[Quad, ...]
    keyframes: Mapping[int, Quad] = field(default_factory=dict)  # vom Nutzer gesetzt
    smoothing: int = 0

    def __post_init__(self) -> None:
        if self.frame_count < 1:
            raise ProjectError("frame_count muss >= 1 sein")
        if len(self.quads) != self.frame_count:
            raise ProjectError(f"{len(self.quads)} Vierecke für {self.frame_count} Frames")
        for i, quad in enumerate(self.quads):
            _check_quad(quad, f"quads[{i}]")
        for frame, quad in self.keyframes.items():
            if not 0 <= frame < self.frame_count:
                raise ProjectError(f"Keyframe {frame} liegt außerhalb von 0…{self.frame_count - 1}")
            _check_quad(quad, f"keyframes[{frame}]")

    def point(self, frame: int, u: float, v: float) -> Point:
        """Punkt (u, v) der Fläche in ``frame`` → Bild (relativ zur Bildgröße)."""
        return quad_point(self.quads[frame % self.frame_count], u, v)


@dataclass(frozen=True)
class SplashProject:
    media: str                          # Dateiname des Mediums, nur zur Kontrolle
    source_size: tuple[int, int]        # (Breite, Höhe) des Mediums in px
    surface: SurfaceTrack
    anchor: Point = (0.5, 0.5)          # Anker des Laufzeit-Texts auf der Fläche (u, v)
    sections: Mapping[str, Any] = field(default_factory=dict)  # Text, Look, Editor … unverändert

    def __post_init__(self) -> None:
        if len(self.source_size) != 2 or min(self.source_size) < 1:
            raise ProjectError("source_size muss (Breite, Höhe) > 0 sein")
        if not all(math.isfinite(c) for c in self.anchor):
            raise ProjectError("anchor enthält ungültige Zahlen")

    @property
    def frame_count(self) -> int:
        return self.surface.frame_count

    def text_track(self) -> TrackData:
        """Anker des Laufzeit-Texts pro Frame – für den Start ohne gerechnetes Overlay."""
        u, v = self.anchor
        points = tuple(self.surface.point(i, u, v) for i in range(self.frame_count))
        return TrackData(frame_count=self.frame_count, points=points)


def _read_json(path: str | os.PathLike[str], kind: str) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ProjectError(f"{kind} nicht lesbar: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ProjectError(f"{kind} ist kein gültiges JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ProjectError(f"{kind} hat kein JSON-Objekt: {path}")
    return data


def load_project(path: str | os.PathLike[str]) -> SplashProject:
    """:raises ProjectError: bei fehlender, beschädigter oder fremder Datei."""
    data = _read_json(path, "Projektdatei")
    if data.get("format") != FORMAT:
        raise ProjectError(f"Keine qt_splash-Projektdatei: {path}")
    if data.get("version") != VERSION:
        raise ProjectError(f"Nicht unterstützte Version {data.get('version')!r} (erwartet {VERSION})")
    surface = data.get("surface")
    if not isinstance(surface, dict) or not isinstance(surface.get("quads"), list):
        raise ProjectError("surface.quads fehlt")
    try:
        size = tuple(int(v) for v in data.get("source_size", ()))
        keyframes = {int(k): _check_quad(q, f"keyframes[{k}]") for k, q in surface.get("keyframes", {}).items()}
        anchor = tuple(float(v) for v in data.get("anchor", (0.5, 0.5)))
    except (TypeError, ValueError, AttributeError):
        raise ProjectError("source_size, keyframes oder anchor haben ein ungültiges Format") from None
    if len(anchor) != 2:
        raise ProjectError("anchor muss ein Paar [u, v] sein")
    known = {"format", "version", "media", "source_size", "anchor", "surface"}
    return SplashProject(
        media=str(data.get("media", "")),
        source_size=size,  # type: ignore[arg-type]
        surface=SurfaceTrack(
            frame_count=len(surface["quads"]),
            quads=tuple(_check_quad(q, f"quads[{i}]") for i, q in enumerate(surface["quads"])),
            keyframes=keyframes,
            smoothing=int(surface.get("smoothing", 0)),
        ),
        anchor=anchor,  # type: ignore[arg-type]
        sections={k: v for k, v in data.items() if k not in known},
    )


def _round_quad(quad: Quad) -> list[list[float]]:
    return [[round(x, 6), round(y, 6)] for x, y in quad]


def save_project(project: SplashProject, path: str | os.PathLike[str]) -> Path:
    surface = project.surface
    data = {
        "format": FORMAT,
        "version": VERSION,
        "media": project.media,
        "source_size": list(project.source_size),
        "anchor": [round(project.anchor[0], 6), round(project.anchor[1], 6)],
        "surface": {
            "smoothing": surface.smoothing,
            "keyframes": {str(k): _round_quad(q) for k, q in sorted(surface.keyframes.items())},
            "quads": [_round_quad(q) for q in surface.quads],
        },
        **dict(project.sections),
    }
    text = json.dumps(data, indent=2, ensure_ascii=False)
    # Ein Viereck pro Zeile – sonst belegt jeder Frame 16 Zeilen
    pair = r"\[\s+(-?[\d.eE+-]+),\s+(-?[\d.eE+-]+)\s+\]"
    text = re.sub(pair, r"[\1, \2]", text)
    text = re.sub(r"\[\s+(\[[^\[\]]+\]),\s+(\[[^\[\]]+\]),\s+(\[[^\[\]]+\]),\s+(\[[^\[\]]+\])\s+\]", r"[\1, \2, \3, \4]", text)
    target = Path(path)
    target.write_text(text + "\n", encoding="utf-8")
    return target


def load_text_track(path: str | os.PathLike[str]) -> TrackData:
    """Anker des Laufzeit-Texts aus einer ``*.splash.json`` oder einer ``*.track.json``.

    :raises TrackError: bei fehlender, beschädigter oder fremder Datei.
    """
    data = _read_json(path, "Tracking-Datei")
    if data.get("format") == FORMAT:
        return load_project(path).text_track()
    if data.get("format") == TRACK_FORMAT:
        return load_track(path)
    raise TrackError(f"Weder qt_splash-Projekt noch Tracking-Datei: {path}")

"""Frames des Mediums lesen – nur den Ausschnitt um die Fläche behalten.

Ein 960×1280-Video mit 145 Frames bräuchte als RGBA über 700 MB; der Ausschnitt
um ein Schild sind nur wenige MB. Gelesen wird mit Pillow, ohne Qt-Anwendung,
damit der Build auch ohne Fenster rechnen kann.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from ..project import SplashProject
from ..sources import png_sequence_files


class BakeError(RuntimeError):
    """Text kann nicht auf die Fläche gerechnet werden (Medium, Projekt oder Einstellungen)."""


@dataclass
class FrameCrop:
    index: int
    origin: tuple[int, int]      # obere linke Ecke des Ausschnitts im Frame (px)
    rgba: np.ndarray             # (h, w, 4) uint8
    quad: np.ndarray             # (4, 2) Ecken der Fläche im Frame (px, absolut)

    @property
    def local_quad(self) -> np.ndarray:
        """Ecken relativ zum Ausschnitt."""
        return self.quad - np.asarray(self.origin, dtype=float)


def read_frames(media: Path) -> Iterator[np.ndarray]:
    """Alle Frames als RGBA (h, w, 4) uint8 – WebP/GIF-Animation, Einzelbild oder PNG-Ordner."""
    if media.is_dir():
        files = png_sequence_files(media)
        if not files:
            raise BakeError(f"Keine PNG-Dateien im Ordner: {media}")
        for file in files:
            with Image.open(file) as image:
                yield np.asarray(image.convert("RGBA"))
        return
    try:
        image = Image.open(media)
    except (OSError, ValueError) as exc:
        raise BakeError(f"Medium nicht lesbar: {media}: {exc}") from exc
    with image:
        for index in range(getattr(image, "n_frames", 1)):
            image.seek(index)
            yield np.asarray(image.convert("RGBA"))


def surface_crops(media: Path, project: SplashProject, margin: float = 0.2) -> list[FrameCrop]:
    """Ausschnitte um die Fläche, ``margin`` × Flächengröße Rand (für Unschärfe und Verdeckung).

    :raises BakeError: wenn Größe oder Frame-Anzahl nicht zum Projekt passen.
    """
    width, height = project.source_size
    crops: list[FrameCrop] = []
    for index, frame in enumerate(read_frames(media)):
        if index >= project.frame_count:
            raise BakeError(f"{media.name} hat mehr Frames als das Projekt ({project.frame_count})")
        if frame.shape[1] != width or frame.shape[0] != height:
            raise BakeError(
                f"{media.name} ist {frame.shape[1]}×{frame.shape[0]} px, das Projekt erwartet {width}×{height}"
            )
        quad = np.asarray(project.surface.quads[index], dtype=float) * (width, height)
        span = quad.max(axis=0) - quad.min(axis=0)
        x0, y0 = np.floor(quad.min(axis=0) - margin * span).astype(int)
        x1, y1 = np.ceil(quad.max(axis=0) + margin * span).astype(int)
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(width, x1), min(height, y1)
        crops.append(FrameCrop(index, (int(x0), int(y0)), frame[y0:y1, x0:x1].copy(), quad))
    if len(crops) != project.frame_count:
        raise BakeError(f"{media.name} hat {len(crops)} Frames, das Projekt {project.frame_count}")
    return crops

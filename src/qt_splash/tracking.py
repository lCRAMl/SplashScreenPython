"""Tracking-Daten: Der Text folgt einem Bildpunkt im Video.

Eine ``*.track.json`` (vom früheren Tracking-Editor; neu ist das Splash-Projekt
``*.splash.json``, siehe ``qt_splash.project``) enthält pro Frame einen Punkt,
relativ zur Bildgröße (0..1), und einen Offset für den Text. Zur Laufzeit wird
nur nachgeschlagen – ohne OpenCV oder numpy.

Liegt die Datei neben dem Medium (``splash.webp`` → ``splash.track.json``),
findet der Splash sie automatisch.
"""

from __future__ import annotations

import json
import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FORMAT = "qt_splash-track"
VERSION = 1
SUFFIX = ".track.json"


class TrackError(ValueError):
    """Die Tracking-Datei fehlt, ist beschädigt oder passt nicht zum Medium."""


Point = tuple[float, float]


@dataclass(frozen=True)
class TrackData:
    frame_count: int
    points: tuple[Point, ...]   # bereits geglättet, relativ zur Bildgröße
    offset: Point = (0.0, 0.0)  # Textanker relativ zum Punkt, ebenfalls relativ zur Bildgröße
    editor: Mapping[str, Any] = field(default_factory=dict)  # nur für den Editor

    def __post_init__(self) -> None:
        if self.frame_count < 1:
            raise TrackError("frame_count muss >= 1 sein")
        if len(self.points) != self.frame_count:
            raise TrackError(f"{len(self.points)} Punkte für {self.frame_count} Frames")
        for value in (*self.offset, *(c for p in self.points for c in p)):
            if not math.isfinite(value):
                raise TrackError("Tracking-Daten enthalten ungültige Zahlen")

    def anchor(self, frame: int) -> Point:
        """Textanker für ``frame`` (relativ zur Bildgröße)."""
        x, y = self.points[frame % self.frame_count]
        return x + self.offset[0], y + self.offset[1]


def sidecar_path(media: str | os.PathLike[str], suffix: str = SUFFIX) -> Path:
    """``splash.webp`` → ``splash.track.json``; PNG-Ordner ``frames/`` → ``frames.track.json`` daneben.

    ``suffix`` wählt eine andere Begleitdatei, z. B. ``.splash.json`` für ein Splash-Projekt.
    """
    path = Path(media)
    if path.is_dir() or not path.suffix:
        return path.parent / f"{path.name}{suffix}"
    return path.with_suffix(suffix)


def _pair(value: Any, name: str) -> Point:
    try:
        x, y = value
        return float(x), float(y)
    except (TypeError, ValueError):
        raise TrackError(f"{name} muss ein Paar [x, y] sein") from None


def load_track(path: str | os.PathLike[str]) -> TrackData:
    """:raises TrackError: bei fehlender, beschädigter oder fremder Datei."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise TrackError(f"Tracking-Datei nicht lesbar: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise TrackError(f"Tracking-Datei ist kein gültiges JSON: {exc}") from exc

    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise TrackError(f"Keine qt_splash-Tracking-Datei: {path}")
    if data.get("version") != VERSION:
        raise TrackError(f"Nicht unterstützte Version {data.get('version')!r} (erwartet {VERSION})")
    points = data.get("points")
    if not isinstance(points, list):
        raise TrackError("points fehlt")
    frame_count = data.get("frame_count")
    if not isinstance(frame_count, int):
        raise TrackError("frame_count fehlt")
    editor = data.get("editor", {})
    return TrackData(
        frame_count=frame_count,
        points=tuple(_pair(p, "points[]") for p in points),
        offset=_pair(data.get("offset", (0.0, 0.0)), "offset"),
        editor=editor if isinstance(editor, dict) else {},
    )


def save_track(track: TrackData, path: str | os.PathLike[str]) -> Path:
    data = {
        "format": FORMAT,
        "version": VERSION,
        "frame_count": track.frame_count,
        "offset": [round(track.offset[0], 6), round(track.offset[1], 6)],
        "points": [[round(x, 6), round(y, 6)] for x, y in track.points],
        "editor": dict(track.editor),
    }
    text = json.dumps(data, indent=2, ensure_ascii=False)
    # Zahlenpaare auf eine Zeile ziehen – sonst belegt jeder Punkt vier Zeilen
    text = re.sub(r"\[\s+(-?[\d.eE+-]+),\s+(-?[\d.eE+-]+)\s+\]", r"[\1, \2]", text)
    target = Path(path)
    target.write_text(text + "\n", encoding="utf-8")
    return target

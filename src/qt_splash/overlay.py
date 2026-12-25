"""Gerechnetes Overlay zur Laufzeit: Text, der beim Build auf die Fläche gerechnet wurde.

Der Build (mit SplashScreenStudio, ``splash_studio.bake``) schreibt neben das Video::

    splash.overlay.webp   pro Frame die veränderten Pixel, sonst durchsichtig
    splash.overlay.json   Position und Link-Fläche pro Frame, eingebrannter Text

Der Splash legt das Overlay im selben Frame wie das Video darüber und zeichnet
dann keinen eigenen Text. Hier wird nur gelesen – mit Qt, ohne numpy.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PyQt6.QtGui import QImage, QImageReader

from .tracking import Point, sidecar_path

FORMAT = "qt_splash-overlay"
VERSION = 1
SUFFIX = ".overlay.json"


class OverlayError(ValueError):
    """Overlay fehlt, ist beschädigt oder passt nicht zum Splash."""


@dataclass(frozen=True)
class BakedText:
    """Was ins Overlay gerechnet wurde – muss zu dem passen, was der Splash zeigen soll."""

    program_name: str
    version: str | None
    lines: tuple[str, ...]
    link_text: str | None
    version_format: str

    def difference(self, other: BakedText) -> str | None:
        """Erster Unterschied als lesbarer Text, None wenn gleich."""
        names = {"program_name": "Name", "version": "Version", "lines": "Zusatzzeilen",
                 "link_text": "Link", "version_format": "Versions-Format"}
        for field, label in names.items():
            mine, theirs = getattr(self, field), getattr(other, field)
            if mine != theirs:
                return f"{label} im Overlay {mine!r}, im Splash {theirs!r}"
        return None


@dataclass(frozen=True)
class OverlayData:
    path: Path                                   # .overlay.json
    image_path: Path                             # .overlay.webp
    media_size: tuple[int, int]
    frame_count: int
    box: tuple[int, int]
    positions: tuple[tuple[int, int], ...]       # obere linke Ecke je Frame (px im Medium)
    links: tuple[tuple[Point, ...] | None, ...]  # Link-Zeile je Frame (4 Ecken, px) oder None
    text: BakedText


def overlay_path(media: str | os.PathLike[str]) -> Path:
    """``splash.webp`` → ``splash.overlay.json`` daneben."""
    return sidecar_path(media, suffix=SUFFIX)


def _pair(value: Any, name: str, kind: type = float) -> tuple:
    try:
        a, b = value
        return kind(a), kind(b)
    except (TypeError, ValueError):
        raise OverlayError(f"{name} muss ein Paar sein") from None


def load_overlay(path: str | os.PathLike[str]) -> OverlayData:
    """:raises OverlayError: bei fehlender, beschädigter oder fremder Datei."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise OverlayError(f"Overlay nicht lesbar: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise OverlayError(f"Overlay ist kein gültiges JSON: {exc}") from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise OverlayError(f"Keine qt_splash-Overlay-Datei: {path}")
    if data.get("version") != VERSION:
        raise OverlayError(f"Nicht unterstützte Overlay-Version {data.get('version')!r} (erwartet {VERSION})")
    count = data.get("frame_count")
    if not isinstance(count, int) or count < 1:
        raise OverlayError("frame_count fehlt")
    positions, links = data.get("positions"), data.get("link")
    if not isinstance(positions, list) or len(positions) != count:
        raise OverlayError(f"positions passt nicht zu {count} Frames")
    if not isinstance(links, list) or len(links) != count:
        raise OverlayError(f"link passt nicht zu {count} Frames")
    parsed_links = []
    for quad in links:
        if quad is None:
            parsed_links.append(None)
        elif isinstance(quad, list) and len(quad) == 4:
            parsed_links.append(tuple(_pair(p, "link[]") for p in quad))
        else:
            raise OverlayError("link[] muss vier Ecken oder null sein")
    text = data.get("text")
    if not isinstance(text, dict) or not isinstance(text.get("program_name"), str):
        raise OverlayError("text fehlt")
    image_path = path.with_name(str(data.get("overlay", "")))
    if not image_path.is_file():
        raise OverlayError(f"Overlay-Bild fehlt: {image_path.name}")
    return OverlayData(
        path=path,
        image_path=image_path,
        media_size=_pair(data.get("media_size"), "media_size", int),
        frame_count=count,
        box=_pair(data.get("box"), "box", int),
        positions=tuple(_pair(p, "positions[]", int) for p in positions),
        links=tuple(parsed_links),
        text=BakedText(
            program_name=text["program_name"],
            version=text.get("version"),
            lines=tuple(text.get("lines") or ()),
            link_text=text.get("link_text"),
            version_format=text.get("version_format", "Version {version}"),
        ),
    )


class OverlayFrames:
    """Liefert das Overlay-Bild zum Frame-Index des Videos.

    Gelesen wird der Reihe nach, wie das Video läuft; springt der Index zurück
    (nächster Durchlauf), beginnt das Lesen von vorn. ``cache_all`` hält jeden
    gelesenen Frame im RAM, wie ``SplashConfig.cache_all_frames`` beim Video.
    """

    def __init__(self, data: OverlayData, *, cache_all: bool = False) -> None:
        self._data = data
        self._cache: dict[int, QImage] | None = {} if cache_all else None
        self._reader: QImageReader | None = None
        self._next = 0
        if self.frame(0).isNull():
            raise OverlayError(f"Overlay-Bild nicht lesbar: {data.image_path.name}")

    def frame(self, index: int) -> QImage:
        index %= self._data.frame_count
        if self._cache is not None and index in self._cache:
            return self._cache[index]
        if self._reader is None or index < self._next:
            self._reader = QImageReader(str(self._data.image_path))
            self._next = 0
        image = QImage()
        while self._next <= index:
            image = self._reader.read()
            self._next += 1
            if image.isNull():
                break
        if not image.isNull():
            image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
            if self._cache is not None:
                self._cache[index] = image
        return image

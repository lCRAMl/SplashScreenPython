"""Text für die Fläche: Inhalt wie im Splash, Einstellungen und automatisches Einpassen.

Gerechnet wird auf einer „Leinwand“ in Flächen-Koordinaten: (0, 0) = erste Ecke
der Fläche, (Breite, Höhe) = dritte Ecke. Die Leinwand ist höher aufgelöst als
die Fläche im Video, damit die Schrift beim Verzerren in jeden Frame sauber bleibt.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from .fonts import FONTS, load_font

ROLES = ("title", "body", "link")
ALIGNS = ("left", "center", "right")
VERTICALS = ("top", "center", "bottom")


@dataclass(frozen=True)
class TextContent:
    """Was auf die Fläche kommt – dieselben Zeilen wie im Splash, ohne Statuszeile."""

    program_name: str
    version: str | None = None
    lines: tuple[str, ...] = ()
    link_text: str | None = None
    version_format: str = "Version {version}"

    def entries(self) -> list[tuple[str, str]]:
        """(Text, Rolle) in Splash-Reihenfolge: Name, Version, Zusatzzeilen, Link."""
        result = [(self.program_name, "title")]
        if self.version:
            result.append((self.version_format.format(version=self.version), "body"))
        result += [(line, "body") for line in self.lines if line.strip()]
        if self.link_text:
            result.append((self.link_text, "link"))
        return [(text, role) for text, role in result if text.strip()]


@dataclass(frozen=True)
class TextSpec:
    """Schrift und Platz auf der Fläche – Abschnitt ``text`` im Splash-Projekt."""

    font: str = "cinzel"                    # ID aus fonts.FONTS oder Pfad zu einer .ttf
    weight: int | None = None               # bei variablen Schriften, None = Standard der Schrift
    area: tuple[float, float, float, float] = (0.08, 0.12, 0.92, 0.88)  # u0, v0, u1, v1 auf der Fläche
    max_size: float = 0.28                  # Schriftgröße des Namens höchstens × Flächenhöhe
    title_scale: float = 1.0
    body_scale: float = 0.62                # Version, Zusatzzeilen, Link relativ zum Namen
    line_spacing: float = 1.15              # × Zeilenhöhe
    letter_spacing: float = 0.0             # Sperrung in em (0,05 = 5 % der Schriftgröße)
    align: str = "center"
    vertical: str = "center"
    uppercase: bool = False

    def __post_init__(self) -> None:
        u0, v0, u1, v1 = self.area
        if not (0 <= u0 < u1 <= 1 and 0 <= v0 < v1 <= 1):
            raise ValueError(f"area muss 0 ≤ u0 < u1 ≤ 1 und 0 ≤ v0 < v1 ≤ 1 sein, nicht {self.area}")
        if min(self.max_size, self.title_scale, self.body_scale, self.line_spacing) <= 0:
            raise ValueError("max_size, Skalierungen und line_spacing müssen > 0 sein")
        if self.align not in ALIGNS:
            raise ValueError(f"align muss eines von {ALIGNS} sein")
        if self.vertical not in VERTICALS:
            raise ValueError(f"vertical muss eines von {VERTICALS} sein")
        if not self.font:
            raise ValueError("font fehlt")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["area"] = [round(v, 4) for v in self.area]
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> TextSpec:
        """Unbekannte Schlüssel werden ignoriert, fehlende bekommen den Standard."""
        if not data:
            return cls()
        known = {f.name for f in fields(cls)}
        values = {k: v for k, v in data.items() if k in known}
        if "area" in values:
            values["area"] = tuple(float(v) for v in values["area"])
        return cls(**values)


@dataclass(frozen=True)
class LineBox:
    text: str
    role: str
    size_px: float
    box: tuple[float, float, float, float]   # x0, y0, x1, y1 auf der Leinwand (Zeilenbox)


@dataclass
class TextLayout:
    size: tuple[int, int]                    # Leinwand (Breite, Höhe)
    mask: np.ndarray                         # (Höhe, Breite) float32 0..1
    title_px: float
    lines: list[LineBox] = field(default_factory=list)
    fits: bool = True                        # False: selbst in kleinster Größe zu lang

    def link_box(self) -> tuple[float, float, float, float] | None:
        return next((line.box for line in self.lines if line.role == "link"), None)

    def body_px(self) -> float:
        sizes = [line.size_px for line in self.lines if line.role != "title"]
        return min(sizes) if sizes else self.title_px


def _role_scale(spec: TextSpec, role: str) -> float:
    return spec.title_scale if role == "title" else spec.body_scale


def _advances(font, text: str, tracking: float) -> list[float]:
    """x-Position jedes Zeichens mit Sperrung; Unterschneidung bleibt über die Präfixlänge erhalten."""
    return [font.getlength(text[:i]) + i * tracking for i in range(len(text))]


def _line_width(font, text: str, tracking: float) -> float:
    return font.getlength(text) + tracking * max(0, len(text) - 1)


def _measure(entries: Sequence[tuple[str, str]], spec: TextSpec, title_px: float):
    rows = []
    for text, role in entries:
        size = title_px * _role_scale(spec, role)
        font = load_font(spec.font, size, spec.weight)
        tracking = spec.letter_spacing * size
        ascent, descent = font.getmetrics()
        rows.append((text, role, size, font, tracking, _line_width(font, text, tracking), ascent + descent))
    height = sum(r[6] for r in rows) + sum(r[6] * (spec.line_spacing - 1) for r in rows[:-1])
    return rows, max(r[5] for r in rows), height


def canvas_size(aspect: float, height: int) -> tuple[int, int]:
    """Leinwand für eine Fläche mit Seitenverhältnis ``aspect`` (Breite/Höhe)."""
    return max(8, int(round(height * aspect))), max(8, int(height))


def layout_text(content: TextContent, spec: TextSpec, size: tuple[int, int]) -> TextLayout:
    """Größte Schrift, mit der alle Zeilen in ``spec.area`` passen (höchstens ``max_size``)."""
    width, height = size
    entries = [((t.upper() if spec.uppercase else t), r) for t, r in content.entries()]
    if not entries:
        return TextLayout(size, np.zeros((height, width), np.float32), 0.0)
    u0, v0, u1, v1 = spec.area
    area_w, area_h = (u1 - u0) * width, (v1 - v0) * height

    def fits(px: float) -> bool:
        _, w, h = _measure(entries, spec, px)
        return w <= area_w and h <= area_h

    low, high = 4.0, spec.max_size * height / max(spec.title_scale, 1e-6)
    ok = fits(low)
    if fits(high):
        low = high
    elif ok:
        for _ in range(18):                  # Bisektion auf ~0,01 % genau
            mid = (low + high) / 2
            low, high = (mid, high) if fits(mid) else (low, mid)
    rows, _, block_h = _measure(entries, spec, low)

    image = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(image)
    top = v0 * height
    if spec.vertical == "center":
        top += (area_h - block_h) / 2
    elif spec.vertical == "bottom":
        top += area_h - block_h
    lines = []
    for text, role, px, font, tracking, line_w, line_h in rows:
        if spec.align == "left":
            x = u0 * width
        elif spec.align == "right":
            x = u1 * width - line_w
        else:
            x = u0 * width + (area_w - line_w) / 2
        if tracking:
            for ch, dx in zip(text, _advances(font, text, tracking)):
                draw.text((x + dx, top), ch, font=font, fill=255)
        else:
            draw.text((x, top), text, font=font, fill=255)
        lines.append(LineBox(text, role, px, (x, top, x + line_w, top + line_h)))
        top += line_h * spec.line_spacing
    mask = np.asarray(image, np.float32) / 255
    return TextLayout(size, mask, low, lines, fits=ok)


def known_fonts() -> list[str]:
    return list(FONTS)

"""Mitgelieferte Schriften (SIL Open Font License 1.1, Lizenz je Ordner als OFL.txt).

Damit sieht ein Build auf jedem Rechner gleich aus. Eine eigene Schrift geht
trotzdem: statt einer ID einen Pfad zu einer .ttf/.otf angeben.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

FONT_DIR = Path(__file__).with_name("fonts")


@dataclass(frozen=True)
class FontFace:
    id: str
    family: str
    file: str                              # relativ zu FONT_DIR
    weights: tuple[int, int] | None        # Bereich der variablen Stärke, None = fester Schnitt
    default_weight: int
    description: str
    suits: tuple[str, ...]                 # Techniken, zu denen die Schrift gut passt

    @property
    def path(self) -> Path:
        return FONT_DIR / self.file


FONTS: dict[str, FontFace] = {
    face.id: face
    for face in (
        FontFace("cinzel", "Cinzel", "cinzel/Cinzel[wght].ttf", (400, 900), 600,
                 "Versalien nach römischen Inschriften – klassisches Pokal- und Messingschild",
                 ("engrave", "engrave_filled", "deboss", "emboss")),
        FontFace("marcellus", "Marcellus", "marcellus/Marcellus-Regular.ttf", None, 400,
                 "flared Serife, ruhig und edel – Gravur und Prägung",
                 ("engrave", "engrave_filled", "deboss", "foil")),
        FontFace("ebgaramond", "EB Garamond", "ebgaramond/EBGaramond[wght].ttf", (400, 800), 500,
                 "klassische Buchschrift – Druck, Visitenkarte, Heißfolie",
                 ("print", "foil", "deboss")),
        FontFace("montserrat", "Montserrat", "montserrat/Montserrat[wght].ttf", (100, 900), 500,
                 "moderne Grotesk – Druck und Folie auf modernen Flächen",
                 ("print", "foil", "emboss")),
    )
}


def font_face(font: str) -> FontFace | None:
    """Katalogeintrag zu einer ID, None bei einem Dateipfad."""
    return FONTS.get(font)


def load_font(font: str, size_px: float, weight: int | None = None) -> ImageFont.FreeTypeFont:
    """Schrift aus dem Katalog (ID) oder von einem Pfad, in ``size_px`` Pixeln.

    Zwischengespeichert: Das Einpassen probiert viele Größen durch.

    :raises ValueError: unbekannte ID oder nicht lesbare Datei.
    """
    return _load_font(font, round(float(size_px), 2), weight)


@lru_cache(maxsize=512)
def _load_font(font: str, size_px: float, weight: int | None) -> ImageFont.FreeTypeFont:
    face = font_face(font)
    path = face.path if face is not None else Path(font)
    try:
        loaded = ImageFont.truetype(str(path), max(1.0, float(size_px)))  # Pillow ≥ 10.1: Bruchteile erlaubt
    except OSError as exc:
        known = ", ".join(FONTS)
        raise ValueError(f"Schrift {font!r} nicht lesbar (mitgeliefert: {known}): {exc}") from None
    if face is not None and face.weights is not None:
        low, high = face.weights
        loaded.set_variation_by_axes([float(min(max(weight or face.default_weight, low), high))])
    return loaded


def suggest_font(technique: str) -> str:
    """Erste mitgelieferte Schrift, die zur Technik passt."""
    for face in FONTS.values():
        if technique in face.suits:
            return face.id
    return "cinzel"

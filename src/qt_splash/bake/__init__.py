"""Text auf eine Fläche im Video rechnen (Gravur, Druck, Prägung, Folie).

Braucht das Extra ``bake``: ``pip install -e ".[bake]"`` (numpy, OpenCV, Pillow).
Die Laufzeit von ``qt_splash`` braucht davon nichts.

Ablauf::

    crops = surface_crops(video, project)            # nur der Ausschnitt um die Fläche
    analysis = analyse(crops)                         # Licht, Schärfe, Rauschen …
    spec, look = suggested_settings(suggest(analysis))   # oder aus dem Projekt
    renderer = SurfaceRenderer(analysis, TextContent("App", "v1.0"), spec, look)
    for crop in crops:
        frame = renderer.render(crop)                 # fertige Pixel + Link-Fläche

Vorschau ohne GUI: ``python -m qt_splash.bake.preview <projekt>.splash.json``.
"""

from __future__ import annotations

try:
    import cv2  # noqa: F401
    import numpy  # noqa: F401
    import PIL  # noqa: F401
except ImportError as exc:  # pragma: no cover – nur ohne Extra
    raise ImportError(
        f"qt_splash.bake braucht numpy, OpenCV und Pillow: pip install -e \".[bake]\" ({exc.name} fehlt)"
    ) from exc

from .analysis import SurfaceAnalysis, Suggestions, analyse, free_area, suggest
from .fonts import FONTS, FontFace, load_font
from .frames import BakeError, FrameCrop, read_frames, surface_crops
from .render import TECHNIQUES, Look, RenderedFrame, SurfaceRenderer
from .settings import look, suggested_settings, text_spec, with_settings
from .text import TextContent, TextLayout, TextSpec, layout_text

__all__ = [
    "FONTS",
    "BakeError",
    "FontFace",
    "FrameCrop",
    "Look",
    "RenderedFrame",
    "Suggestions",
    "SurfaceAnalysis",
    "SurfaceRenderer",
    "TECHNIQUES",
    "TextContent",
    "TextLayout",
    "TextSpec",
    "analyse",
    "free_area",
    "layout_text",
    "load_font",
    "look",
    "read_frames",
    "suggest",
    "suggested_settings",
    "surface_crops",
    "text_spec",
    "with_settings",
]

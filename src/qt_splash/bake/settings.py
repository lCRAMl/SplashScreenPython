"""Einstellungen im Splash-Projekt: Abschnitte ``text`` (Schrift, Platz) und ``look`` (Technik).

Der Inhalt (Name, Version, Commit …) steht bewusst nicht im Projekt – er kommt
beim Build aus der Build-Info, in der Vorschau aus Beispielwerten.
"""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np

from ..project import SplashProject
from .analysis import Suggestions, SurfaceAnalysis
from .render import Look
from .text import TextLayout, TextSpec

MIN_LEGIBLE_PX = 8.0     # Versalhöhe der kleinsten Zeile im kleinsten Frame


def text_spec(project: SplashProject) -> TextSpec | None:
    """Gespeicherte Schrift-Einstellungen oder None."""
    data = project.sections.get("text")
    return TextSpec.from_dict(data) if data else None


def look(project: SplashProject) -> Look | None:
    data = project.sections.get("look")
    return Look.from_dict(data) if data else None


def with_settings(project: SplashProject, spec: TextSpec, look_: Look) -> SplashProject:
    sections = {**project.sections, "text": spec.to_dict(), "look": look_.to_dict()}
    return replace(project, sections=sections)


def suggested_settings(suggestions: Suggestions) -> tuple[TextSpec, Look]:
    """Startwerte aus der Analyse."""
    spec = TextSpec(font=suggestions.font, area=suggestions.area)
    look_ = Look(
        technique=suggestions.technique, color=suggestions.color,
        light_from=suggestions.light_from, occlusion=suggestions.occlusion,
    )
    return spec, look_


def legibility(layout: TextLayout, analysis: SurfaceAnalysis, canvas_height: int) -> tuple[float, int]:
    """(kleinste Versalhöhe in px, Frame) – Versalien ≈ 0,7 × Schriftgröße."""
    px = layout.body_px() * 0.7 * analysis.surface_px / max(canvas_height, 1)
    frame = int(np.argmin(px)) if len(px) else 0
    return (float(px[frame]) if len(px) else math.inf), frame

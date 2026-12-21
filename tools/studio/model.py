"""Zustand des Splash Studios: Medium, Frames, Fläche (Keyframes + Tracking), Projekt-Abschnitte.

Ecken in Pixeln des Mediums, Reihenfolge oben links, oben rechts, unten rechts,
unten links. Ins Projekt (``*.splash.json``) gehen sie relativ zur Bildgröße.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
from PyQt6.QtCore import QObject, pyqtSignal

import tracking_core as core
from qt_splash import (
    ProjectError,
    SplashProject,
    TrackData,
    TrackError,
    load_project,
    load_track,
    project_path,
    sidecar_path,
)
from qt_splash.project import is_convex

CORNER_NAMES = ("oben links", "oben rechts", "unten rechts", "unten links")


class InvalidSurface(ValueError):
    """Die Fläche ist in einigen Frames kein gültiges Viereck."""

    def __init__(self, frames: list[int], message: str) -> None:
        super().__init__(message)
        self.frames = frames
EDITOR_SECTION = "editor"


class StudioModel(QObject):
    """Alles, was gespeichert wird oder die Ansichten zeigen."""

    changed = pyqtSignal()           # Frame, Fläche, Tracking
    tracking_needed = pyqtSignal()   # Keyframes geändert → neu verfolgen
    dirty_changed = pyqtSignal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.media_path: Path | None = None
        self.frames: core.FrameStack | None = None
        self.current = 0
        self.keyframes: dict[int, np.ndarray] = {}        # Frame → (4, 2)
        self.result: core.QuadTrackResult | None = None    # Rohdaten des Trackings
        self.stored: np.ndarray | None = None              # geglättete Ecken aus der Datei, bis neu getrackt ist
        self.smoothing = 3
        self.radius = core.CORNER_RADIUS
        self.search = core.CORNER_SEARCH
        self.anchor: tuple[float, float] | None = None     # Anker des Laufzeit-Texts (u, v); None = noch offen
        self.sections: dict[str, Any] = {}                 # weitere Projekt-Abschnitte (text, look …)
        self.legacy_track: TrackData | None = None         # alte .track.json: Textposition übernehmen
        self.pending: list[tuple[float, float]] = []       # Ecken, die gerade angeklickt werden
        self.collecting = False                            # nächste vier Klicks = neue Fläche
        self.dirty = False
        self.surface_version = 0                           # zählt jede Änderung der Fläche (für die Analyse)
        self.preview_text: dict[str, Any] = {}             # Beispieltext der Vorschau (Abschnitt editor)
        self._smoothed: np.ndarray | None = None

    # -- Abfragen -------------------------------------------------------------------

    @property
    def frame_count(self) -> int:
        return len(self.frames) if self.frames is not None else 0

    @property
    def source_size(self) -> tuple[int, int]:
        return self.frames.source_size if self.frames is not None else (1, 1)

    def quads(self) -> np.ndarray | None:
        """Ecken aller Frames (geglättet, Keyframes exakt) oder None, solange nichts getrackt ist."""
        if self._smoothed is None:
            if self.result is not None:
                keys = {k: q for k, q in self.keyframes.items()}
                self._smoothed = core.smooth_quads(self.result.quads, self.smoothing, keys)
            elif self.stored is not None:
                self._smoothed = self.stored
        return self._smoothed

    def quad(self, frame: int) -> np.ndarray | None:
        if frame in self.keyframes:
            return self.keyframes[frame]
        quads = self.quads()
        return None if quads is None else quads[frame]

    def confidence(self, frame: int) -> float | None:
        quad = self.quad(frame)
        if quad is not None and not is_convex([tuple(p) for p in quad]):
            return 0.0                    # ungültige Fläche zählt wie verloren, auch im Keyframe
        if frame in self.keyframes:
            return 1.0
        return None if self.result is None else float(self.result.confidence[frame].min())

    def invalid_frames(self) -> list[int]:
        """Frames, in denen die Fläche kein gültiges Viereck ist (überschlagen, entartet)."""
        quads = self.quads()
        if quads is None:
            return []
        return [i for i, q in enumerate(quads) if not is_convex([tuple(p) for p in q])]

    def low_confidence_frames(self) -> list[int]:
        """Unsichere oder ungültige Frames – dort sollte man nachschauen."""
        bad = set(self.invalid_frames())
        if self.result is not None:
            bad |= {i for i in range(self.frame_count) if self.confidence(i) < core.LOW_CONFIDENCE}
        return sorted(bad)

    def complete(self) -> bool:
        """Für jeden Frame ein Viereck – erst dann lässt sich speichern."""
        quads = self.quads()
        return quads is not None and len(quads) == self.frame_count

    # -- Ändern ---------------------------------------------------------------------

    def load(self, frames: core.FrameStack, media_path: Path) -> None:
        self.frames, self.media_path = frames, media_path
        self.current = 0
        self.keyframes, self.result, self.stored, self._smoothed = {}, None, None, None
        self.anchor, self.sections, self.pending, self.collecting = None, {}, [], False
        self.preview_text = {}
        self.surface_version += 1
        self.smoothing, self.radius, self.search = 3, core.CORNER_RADIUS, core.CORNER_SEARCH
        self.legacy_track = self._read_legacy_track(media_path)
        self._set_dirty(False)
        self.changed.emit()

    def set_frame(self, frame: int) -> None:
        frame = max(0, min(self.frame_count - 1, frame))
        if frame != self.current:
            self.current = frame
            self.pending, self.collecting = [], False
            self.changed.emit()

    def collects_corners(self) -> bool:
        """Zählen Klicks im aktuellen Frame als neue Ecken?"""
        return self.collecting or bool(self.pending) or self.quad(self.current) is None

    def start_collecting(self) -> None:
        self.collecting, self.pending = True, []
        self.changed.emit()

    def cancel_collecting(self) -> None:
        if self.collecting or self.pending:
            self.collecting, self.pending = False, []
            self.changed.emit()

    def add_pending_corner(self, point: tuple[float, float]) -> bool:
        """Ecke beim Anklicken sammeln; True, sobald vier beisammen sind (→ Keyframe)."""
        self.pending.append(point)
        if len(self.pending) == 4:
            quad = np.array(self.pending, dtype=float)
            self.pending, self.collecting = [], False
            if not is_convex([tuple(p) for p in quad]):
                self.changed.emit()
                raise ValueError("Die vier Ecken ergeben kein gültiges Viereck – Reihenfolge: "
                                 + ", ".join(CORNER_NAMES))
            self.set_keyframe(self.current, quad)
            return True
        self.changed.emit()
        return False

    def set_keyframe(self, frame: int, quad: np.ndarray, *, final: bool = True) -> None:
        self.keyframes[frame] = np.asarray(quad, dtype=float).copy()
        if self.anchor is None:
            self.anchor = self._anchor_from_legacy(frame, self.keyframes[frame])
        self._touch(tracking=final)

    def move_corner(self, frame: int, corner: int, point: tuple[float, float], *, final: bool = True) -> None:
        quad = self.quad(frame)
        if quad is None:
            return
        quad = quad.copy()
        quad[corner] = point
        self.set_keyframe(frame, quad, final=final)

    def remove_keyframe(self, frame: int) -> bool:
        if frame not in self.keyframes:
            return False
        del self.keyframes[frame]
        if not self.keyframes:
            self.result = self.stored = None
        self._touch(tracking=bool(self.keyframes))
        return True

    def clear_keyframes(self) -> None:
        self.keyframes, self.result, self.stored, self.pending = {}, None, None, []
        self.collecting = False
        self._touch()

    def set_result(self, result: core.QuadTrackResult | None) -> None:
        self.result = result
        if result is not None:
            self.stored = None
        self._smoothed = None
        self.surface_version += 1
        self.changed.emit()

    def set_smoothing(self, strength: int) -> None:
        if strength != self.smoothing:
            self.smoothing = strength
            self._touch()

    def set_tracking_options(self, radius: int, search: int) -> None:
        if (radius, search) != (self.radius, self.search):
            self.radius, self.search = radius, search
            self._touch(tracking=bool(self.keyframes))

    def set_anchor(self, anchor: tuple[float, float]) -> None:
        self.anchor = (float(anchor[0]), float(anchor[1]))
        self._touch(surface=False)

    def set_section(self, name: str, data: dict[str, Any]) -> None:
        """Projekt-Abschnitt (text, look …) ändern, ohne die Fläche anzufassen."""
        if self.sections.get(name) != data:
            self.sections[name] = data
            self._set_dirty(True)

    def set_preview_text(self, sample: dict[str, Any]) -> None:
        if sample != self.preview_text:
            self.preview_text = dict(sample)
            self._set_dirty(True)

    def mark_saved(self) -> None:
        self._set_dirty(False)

    # -- Projekt --------------------------------------------------------------------

    def project_file(self) -> Path | None:
        return project_path(self.media_path) if self.media_path is not None else None

    def to_project(self) -> SplashProject:
        """:raises ValueError: wenn noch nicht für jeden Frame ein Viereck da ist."""
        quads = self.quads()
        if self.media_path is None or quads is None:
            raise ValueError("Erst die vier Ecken setzen und verfolgen lassen")
        invalid = self.invalid_frames()
        if invalid:
            shown = ", ".join(map(str, invalid[:10])) + (" …" if len(invalid) > 10 else "")
            raise InvalidSurface(invalid, f"In Frame {shown} ist die Fläche kein gültiges Viereck "
                                          "(überschlagen) – dort die Ecken nachziehen.")
        sections = {**self.sections, EDITOR_SECTION: {
            "tool": "splash_studio", "radius": self.radius, "search": self.search,
            "preview_text": self.preview_text,
        }}
        return core.build_project(
            self.media_path, self.source_size, quads, self.keyframes,
            smoothing=self.smoothing, anchor=self.anchor or (0.5, 0.5), sections=sections,
        )

    def restore(self, project: SplashProject) -> None:
        """Projekt zum geladenen Medium übernehmen. :raises ProjectError: passt nicht."""
        if project.frame_count != self.frame_count:
            raise ProjectError(f"Projekt hat {project.frame_count} Frames, das Medium {self.frame_count}")
        if tuple(project.source_size) != tuple(self.source_size):
            raise ProjectError(f"Projekt ist für {project.source_size}, das Medium hat {self.source_size}")
        w, h = self.source_size
        scale = np.array([w, h], dtype=float)
        self.keyframes = {k: np.array(q, dtype=float) * scale for k, q in project.surface.keyframes.items()}
        self.stored = np.array(project.surface.quads, dtype=float) * scale
        self.result, self._smoothed = None, None
        self.smoothing = project.surface.smoothing
        self.anchor = tuple(project.anchor)
        sections = dict(project.sections)
        editor = sections.pop(EDITOR_SECTION, {}) or {}
        self.radius = int(editor.get("radius", core.CORNER_RADIUS))
        self.search = int(editor.get("search", core.CORNER_SEARCH))
        self.preview_text = dict(editor.get("preview_text") or {})
        self.sections = sections
        self.surface_version += 1
        self._set_dirty(False)
        self.changed.emit()

    def load_project_file(self) -> SplashProject | None:
        """Projekt neben dem Medium, falls vorhanden. :raises ProjectError: beschädigt oder passt nicht."""
        path = self.project_file()
        if path is None or not path.is_file():
            return None
        project = load_project(path)
        self.restore(project)
        return project

    # -- intern ---------------------------------------------------------------------

    def _read_legacy_track(self, media: Path) -> TrackData | None:
        path = sidecar_path(media)
        if not path.is_file():
            return None
        try:
            track = load_track(path)
        except TrackError:
            return None
        return track if track.frame_count == self.frame_count else None

    def _anchor_from_legacy(self, frame: int, quad: np.ndarray) -> tuple[float, float] | None:
        """Textposition der alten .track.json in Flächen-Koordinaten – steht dann wie bisher."""
        if self.legacy_track is None:
            return None
        x, y = self.legacy_track.anchor(frame)
        w, h = self.source_size
        return core.to_surface(quad, (x * w, y * h))

    def _touch(self, *, tracking: bool = False, surface: bool = True) -> None:
        self._smoothed = None
        if surface:
            self.surface_version += 1
        self._set_dirty(True)
        self.changed.emit()
        if tracking:
            self.tracking_needed.emit()

    def _set_dirty(self, dirty: bool) -> None:
        if dirty != self.dirty:
            self.dirty = dirty
            self.dirty_changed.emit(dirty)


def anchor_text(anchor: tuple[float, float] | None) -> str:
    return "Mitte der Fläche" if anchor is None else f"u={anchor[0]:.3f}, v={anchor[1]:.3f}"


def sections_summary(sections: Mapping[str, Any]) -> str:
    names = [k for k in sections if k != EDITOR_SECTION]
    return ", ".join(names) if names else "–"

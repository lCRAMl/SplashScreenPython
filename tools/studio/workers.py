"""Hintergrund-Arbeit des Studios: Frames laden, Fläche verfolgen."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal

import tracking_core as core


class LoadWorker(QThread):
    progress = pyqtSignal(int, int)
    loaded = pyqtSignal(object, object)  # Pfad, FrameStack
    failed = pyqtSignal(str)

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path

    def run(self) -> None:
        try:
            stack = core.load_frames(self.path, progress=self.progress.emit, cancelled=self.isInterruptionRequested)
        except core.Cancelled:
            return
        except Exception as exc:  # noqa: BLE001 – Meldung an die Oberfläche
            self.failed.emit(str(exc))
            return
        self.loaded.emit(self.path, stack)


class TrackWorker(QThread):
    """Verfolgt die vier Ecken; ``generation`` verwirft Ergebnisse überholter Läufe."""

    progress = pyqtSignal(int, int)
    done = pyqtSignal(int, object)  # Generation, QuadTrackResult
    failed = pyqtSignal(str)

    def __init__(
        self, generation: int, gray: list[np.ndarray], keyframes: dict[int, np.ndarray], radius: int, search: int
    ) -> None:
        super().__init__()
        self.generation = generation
        self._gray, self._keyframes = gray, {k: v.copy() for k, v in keyframes.items()}
        self._radius, self._search = radius, search

    def run(self) -> None:
        try:
            result = core.track_corners(
                self._gray, self._keyframes, radius=self._radius, search=self._search,
                progress=self.progress.emit, cancelled=self.isInterruptionRequested,
            )
        except core.Cancelled:
            return
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))
            return
        self.done.emit(self.generation, result)


class AnalysisWorker(QThread):
    """Liest die Ausschnitte um die Fläche und misst sie (Licht, Schärfe, Rauschen, Vorschläge)."""

    progress = pyqtSignal(int, int)
    done = pyqtSignal(int, object, object, object)  # Generation, Ausschnitte, Analyse, Vorschläge
    failed = pyqtSignal(int, str)

    def __init__(self, generation: int, media: Path, project) -> None:  # noqa: ANN001 – SplashProject
        super().__init__()
        self.generation, self._media, self._project = generation, media, project

    def run(self) -> None:
        from qt_splash.bake import analyse, suggest, surface_crops

        try:
            crops = surface_crops(self._media, self._project)
            if self.isInterruptionRequested():
                return
            analysis = analyse(crops, progress=lambda _stage, done, total: self.progress.emit(done, total))
            suggestions = suggest(analysis)
        except Exception as exc:  # noqa: BLE001 – Meldung an die Oberfläche
            self.failed.emit(self.generation, str(exc))
            return
        if not self.isInterruptionRequested():
            self.done.emit(self.generation, crops, analysis, suggestions)


class PreviewWorker(QThread):
    """Rechnet den Text in einen Frame. Der Renderer wird wiederverwendet, solange Text und Look gleich sind."""

    done = pyqtSignal(int, object, object)  # Generation, RenderedFrame, Renderer
    failed = pyqtSignal(int, str)

    def __init__(self, generation: int, crop, analysis, content, spec, look, renderer=None) -> None:  # noqa: ANN001
        super().__init__()
        self.generation = generation
        self._crop, self._analysis, self._content, self._spec, self._look = crop, analysis, content, spec, look
        self._renderer = renderer

    def run(self) -> None:
        from qt_splash.bake import SurfaceRenderer

        try:
            renderer = self._renderer
            same = renderer is not None and renderer.analysis is self._analysis and (
                (renderer.content, renderer.spec, renderer.look) == (self._content, self._spec, self._look))
            if not same:
                renderer = SurfaceRenderer(self._analysis, self._content, self._spec, self._look)
            rendered = renderer.render(self._crop)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(self.generation, str(exc))
            return
        self.done.emit(self.generation, rendered, renderer)

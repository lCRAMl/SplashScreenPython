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

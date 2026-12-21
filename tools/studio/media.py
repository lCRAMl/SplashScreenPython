"""Medien finden: Videos, Bilder und PNG-Ordner unter assets/."""

from __future__ import annotations

import os
from pathlib import Path

from qt_splash.sources import png_sequence_files

MEDIA_SUFFIXES = frozenset({".webp", ".gif", ".png", ".jpg", ".jpeg", ".bmp"})


def absolute(path: str | os.PathLike[str]) -> Path:
    """Absoluter Pfad ohne resolve(): ein Netzlaufwerk bleibt Z:\\… statt \\\\server\\…"""
    return Path(os.path.abspath(path))


ASSETS_DIR = absolute(Path(__file__).parent / "../../assets")


def find_media(root: Path) -> list[Path]:
    """Alle Splash-Medien unter ``root``; Ordner mit mehreren PNGs gelten als PNG-Sequenz.

    Vom Build erzeugte Overlays (``*.overlay.webp``) sind kein eigenes Medium.
    """
    if not root.is_dir():
        return []
    sequences = {folder for folder in root.rglob("*") if folder.is_dir() and len(png_sequence_files(folder)) > 1}
    found: list[Path] = list(sequences)
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in MEDIA_SUFFIXES:
            continue
        if path.name.endswith(".overlay.webp") or any(parent in sequences for parent in path.parents):
            continue
        found.append(path)
    return sorted(found, key=lambda p: str(p.relative_to(root)).lower())

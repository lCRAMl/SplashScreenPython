"""Pfade auflösen – immer relativ zum Hauptprogramm, nie zu diesem Paket.

Bilder und Videos gehören zum Programm, das den Splash anzeigt. Relative Pfade
werden deshalb gegen dessen Basisordner aufgelöst, egal ob das Programm aus dem
Quellcode läuft oder mit PyInstaller gebündelt wurde.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def app_base_dir() -> Path:
    """Basisordner des Hauptprogramms.

    - PyInstaller (onefile und onedir): ``sys._MEIPASS``
    - andere eingefrorene Builds (cx_Freeze …): Ordner der ausführbaren Datei
    - aus dem Quellcode gestartet: Ordner des Hauptskripts (``__main__.__file__``);
      bei ``python -m paket`` ist das der Ordner von ``paket/__main__.py``
    - interaktiv, ohne Hauptskript: aktuelles Arbeitsverzeichnis
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    main_file = getattr(sys.modules.get("__main__"), "__file__", None)
    if main_file:
        return Path(main_file).resolve().parent
    return Path.cwd()


def resource_path(path: str | os.PathLike[str]) -> Path:
    """Absolute Pfade bleiben unverändert, relative werden an :func:`app_base_dir` gehängt."""
    p = Path(path)
    return p if p.is_absolute() else app_base_dir() / p

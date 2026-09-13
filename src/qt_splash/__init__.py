"""qt_splash – animierter, transparenter Splash-Screen für PyQt6-Anwendungen.

Bilder und Videos liefert das Hauptprogramm; relative Pfade werden gegen dessen
Basisordner aufgelöst (siehe :func:`resource_path`).
"""

import logging

from .config import SplashConfig, SplashLink
from .paths import app_base_dir, resource_path
from .screen import SplashScreen
from .sources import SourceError
from .tracking import TrackData, TrackError, load_track, save_track, sidecar_path

__version__ = "1.1.0"

__all__ = [
    "SourceError",
    "SplashConfig",
    "SplashLink",
    "SplashScreen",
    "TrackData",
    "TrackError",
    "__version__",
    "app_base_dir",
    "load_track",
    "resource_path",
    "save_track",
    "sidecar_path",
]

# Bibliotheks-Konvention: Ausgabe steuert das Hauptprogramm über logging.basicConfig & Co.
logging.getLogger(__name__).addHandler(logging.NullHandler())

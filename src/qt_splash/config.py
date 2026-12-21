"""Konfiguration des Splash-Screens.

Alle Werte haben Defaults; das Hauptprogramm überschreibt nur, was es braucht::

    SplashConfig(font_size_pt=16, auto_close_ms=4000)

Die Dataclasses sind unveränderlich. Varianten erzeugt man mit
``dataclasses.replace(config, feld=wert)``.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor

_LINK_SCHEMES = frozenset({"http", "https"})


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


@dataclass(frozen=True)
class SplashLink:
    """Klickbare Zeile im Splash, z. B. der Commit, aus dem das Programm gebaut wurde.

    Das Hauptprogramm übergibt die fertige URL; der Splash baut sie nicht selbst
    zusammen (GitHub, GitLab & Co. verwenden unterschiedliche Pfade).
    Nur ``http``- und ``https``-URLs sind erlaubt.
    """

    text: str
    url: str

    def __post_init__(self) -> None:
        _require(bool(self.text.strip()), "SplashLink.text darf nicht leer sein")
        parts = urlsplit(self.url)
        _require(
            parts.scheme.lower() in _LINK_SCHEMES and bool(parts.netloc),
            f"SplashLink.url muss eine http(s)-URL sein, nicht {self.url!r}",
        )


@dataclass(frozen=True, kw_only=True)
class SplashConfig:
    """Aussehen und Verhalten des Splash-Screens."""

    # --- Pop-Animation -------------------------------------------------------
    intro_ms: int = 280            # Start-Scale → Overshoot
    settle_ms: int = 150           # Overshoot → 100 %
    fade_ms: int = 220             # Fade-in, parallel zur Intro-Phase
    start_scale: float = 0.82
    overshoot_scale: float = 1.03

    # --- Fenster -------------------------------------------------------------
    size: tuple[int, int] | None = None   # max. Breite/Höhe in px; None = Originalgröße.
                                          # Das Seitenverhältnis des Mediums bleibt erhalten.
    stay_on_top: bool = True
    vertical_offset: int = -50     # Verschiebung nach oben (<0) / unten (>0) beim Zentrieren
    close_on_click: bool = True
    auto_close_ms: int | None = None      # None = bleibt offen, bis geklickt oder finish()

    # --- Wiedergabe ----------------------------------------------------------
    speed_percent: int = 100
    loop_count: int = 0            # Durchläufe: 0 = endlos, 1 = einmal, n = n-mal
                                   # (auch wenn die Datei selbst etwas anderes vorgibt)
    close_when_done: bool = False  # nach dem letzten Durchlauf schließen (nur Animationen,
                                   # nur bei loop_count > 0); sonst bleibt der letzte Frame
    cache_all_frames: bool = False # True hält jeden dekodierten Frame im RAM
                                   # (960×960 RGBA ≈ 3,7 MB pro Frame)
    png_fps: int = 30              # nur für PNG-Sequenzen; WebP/GIF bringen ihr Timing mit
    png_buffer_frames: int = 90    # vorausgeladene Frames bei PNG-Sequenzen

    # --- Text ----------------------------------------------------------------
    # text_position: Punkt im Bild (0..1 relativ zu Breite/Höhe).
    # text_alignment: welcher Punkt des Textblocks dort sitzt, und wie die Zeilen
    # untereinander ausgerichtet sind (AlignHCenter|AlignTop = oben mittig).
    # Mit Tracking-Datei ersetzt der verfolgte Punkt + Offset die text_position.
    text_position: tuple[float, float] = (0.307, 0.455)
    follow_tracking: bool = True   # *.splash.json bzw. *.track.json verwenden, falls vorhanden
    use_overlay: bool = True       # gerechneten Text (*.overlay.json vom Build) verwenden, falls vorhanden
    text_alignment: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop
    font_family: str | None = None # None = Standardschrift des Systems
    font_size_pt: float = 20
    title_scale: float = 1.0       # Programmname relativ zu font_size_pt
    message_scale: float = 0.8     # Statuszeile (set_message) relativ zu font_size_pt
    bold: bool = True
    text_color: str = "#000000"
    outline_color: str = "#ffffff"
    outline_px: float = 2
    version_format: str = "Version {version}"

    # --- Link ----------------------------------------------------------------
    link_color: str = "#0b57d0"
    open_links: bool = True        # False = nur Signal link_activated, Host öffnet selbst
    close_on_link: bool = True     # Splash liegt sonst (stay_on_top) vor dem Browser

    def __post_init__(self) -> None:
        for name in ("intro_ms", "settle_ms", "fade_ms"):
            _require(getattr(self, name) >= 0, f"{name} darf nicht negativ sein")
        _require(self.start_scale > 0 and self.overshoot_scale > 0, "Scale-Werte müssen > 0 sein")
        if self.size is not None:
            _require(len(self.size) == 2 and min(self.size) > 0, "size muss (Breite, Höhe) > 0 sein")
        if self.auto_close_ms is not None:
            _require(self.auto_close_ms >= 0, "auto_close_ms darf nicht negativ sein")
        _require(self.speed_percent > 0, "speed_percent muss > 0 sein")
        _require(self.loop_count >= 0, "loop_count darf nicht negativ sein (0 = endlos)")
        _require(self.png_fps > 0, "png_fps muss > 0 sein")
        _require(self.png_buffer_frames >= 1, "png_buffer_frames muss >= 1 sein")
        _require(len(self.text_position) == 2, "text_position muss (x, y) sein")
        _require(
            self.font_size_pt > 0 and self.title_scale > 0 and self.message_scale > 0,
            "Schriftgrößen müssen > 0 sein",
        )
        _require(self.outline_px >= 0, "outline_px darf nicht negativ sein")
        for name in ("text_color", "outline_color", "link_color"):
            _require(QColor(getattr(self, name)).isValid(), f"{name} ist keine gültige Farbe")

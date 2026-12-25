# Changelog

Format nach [Keep a Changelog](https://keepachangelog.com/de/1.1.0/), Versionen nach [SemVer](https://semver.org/lang/de/).

## [1.1.0] – unveröffentlicht

### Neu
- **Text folgt einem Bildpunkt im Video.** Eine `*.track.json` neben dem Medium wird automatisch gefunden; alternativ `SplashScreen(tracking=…)`, abschaltbar mit `SplashConfig(follow_tracking=False)`. Der ganze Textblock samt Link-Klickfläche wandert mit; zur Laufzeit ohne neue Abhängigkeiten. Neu angelegt wird statt eines Punktes eine Fläche (Splash-Projekt, siehe unten); `*.track.json` wird weiter gelesen.
- `qt_splash.tracking`: `TrackData`, `load_track`, `save_track`, `sidecar_path`, `TrackError`.
- **Anzahl der Durchläufe einstellbar:** `SplashConfig(loop_count=…)` mit `0` = endlos (Standard), `1` = einmal, `n` = n-mal, unabhängig von der Loop-Angabe in der Datei. `close_when_done=True` schließt den Splash nach dem letzten Durchlauf, sonst bleibt der letzte Frame stehen. Neues Signal `SplashScreen.playback_finished`.
- **Splash-Projekt `*.splash.json`:** Fläche im Video (vier Ecken pro Frame) statt eines Punktes, Grundlage für Text, der beim Build auf die Fläche gerechnet wird. `qt_splash.project`: `SplashProject`, `SurfaceTrack`, `load_project`, `save_project`, `project_path`, `load_text_track`, `quad_point` (perspektivisch, ohne numpy). Der Splash findet `*.splash.json` neben dem Medium automatisch und nimmt sie vor einer `*.track.json`; der Laufzeit-Text folgt dem Anker auf der Fläche.
- **Gerechneter Text zur Laufzeit:** Liegt `<video>.overlay.json` neben dem Video (oder `SplashScreen(overlay=…)`), legt der Splash das Overlay im selben Frame über das Video, zeichnet keinen eigenen Text (außer der Statuszeile) und prüft den Link über seine Fläche pro Frame (Hand-Cursor). Benutzt wird es nur, wenn Frame-Anzahl, Videogröße und eingebrannter Text passen, sonst mit Warnung der gewohnte Laufzeit-Text. `SplashConfig(use_overlay=False)` schaltet es ab. `qt_splash.overlay`: `load_overlay`, `overlay_path`, `OverlayData`, `OverlayError`; `FrameSource.native_size()`.

### Geändert
- **Herstellen und Anzeigen getrennt:** Werkzeuge zum Herstellen von Splash-Videos – PNG → WebP, Fläche verfolgen, Text auf die Fläche rechnen (das frühere `qt_splash.bake` samt Schriften), Splash Studio – liegen jetzt in [SplashScreenStudio](https://github.com/lCRAMl/SplashScreenStudio). `qt_splash` zeigt Splash, Splash-Projekt und Overlay nur noch an und braucht dafür weiter nur PyQt6. Die Extras `tools` und `bake` entfallen.
- `build_text_lines()` und `OutlinedTextBlock.from_config()` gemeinsam für Splash und Werkzeuge; `sources.natural_sort_key` / `png_sequence_files` sind öffentlich.
- **Nicht kompatibel:** `SplashConfig.loop: bool` ist durch `loop_count: int` ersetzt. `loop=True` → weglassen (`loop_count=0`), `loop=False` → `loop_count=1`.

### Entfernt
- `examples/demo.py` und `tools/`: aufgegangen in SplashScreenStudio (Tab „Splash“ zum Testen, `splash-studio --no-gui` für den früheren Ablauf ohne Fenster).

## [1.0.0] – unveröffentlicht

Umbau zu einem installierbaren Paket. **Nicht kompatibel** mit den alten Dateien, siehe README, Abschnitt „Umstieg“.

### Geändert
- Paket heißt `qt_splash` (pip: `qt-splash`), Code liegt unter `src/`, installierbar per `pip install`.
- `splash.py`, `splash_video.py` und `splash_video_webP.py` sind zu einer Klasse `SplashScreen` zusammengeführt. Die Bildquelle (WebP/GIF, Standbild, PNG-Ordner) ergibt sich aus `animation`.
- Konstruktor: `SplashScreen(program_name, *, version, lines, link, animation, config, parent)` statt `SplashScreen(build_info)`.
- Alle Einstellungen über `SplashConfig` statt Modul-Konstanten.
- Assets kommen aus dem Hauptprogramm. Relative Pfade werden immer gegen dessen Basisordner aufgelöst (`resource_path`), das Modul enthält keine Bilder oder Videos mehr.
- Textposition relativ zum Bild (`text_position`, `text_alignment`) statt in px. Der Text skaliert mit der Pop-Animation.
- QMovie hält standardmäßig keine dekodierten Frames mehr im RAM (vorher etwa 530 MB bei 145 Frames mit 960×960).
- `print` ersetzt durch `logging`. Fehlende Medien führen zu einer Warnung und einem Splash nur mit Text.
- Systemschrift statt fest eingetragener „Segoe UI“.
- Fenstertyp `Qt.SplashScreen`: kein Taskleisten-Eintrag.
- `assets_helper/` → `tools/`.

### Neu
- Klickbarer Link (`SplashLink`) mit Hover-Unterstreichung und Hand-Cursor. Nur http(s) erlaubt.
- Signale `closed` und `link_activated(str)`, Methoden `finish()` und `set_message()`, Option `auto_close_ms`.
- `show_centered()` ohne Parent zentriert auf dem Bildschirm unter dem Mauszeiger und bleibt innerhalb des sichtbaren Bereichs.
- `qt_splash.buildinfo`: schreibt Commit, Remote-URL und Build-Zeit beim Build in ein Modul (`python -m qt_splash.buildinfo`) und liest sie zur Laufzeit (`load`).
- Beispiel `examples/demo.py`, Tests mit pytest-qt, `py.typed`.

### Behoben
- `from utils import resource_path` schlug als Paket fehl oder lud still die `utils.py` des Hauptprogramms.
- Ungültige Escape-Sequenz `\s` im Asset-Pfad (`SyntaxWarning`, künftig `SyntaxError`).
- Doppeltes Skalieren jedes Frames (beim Laden und beim Zeichnen).

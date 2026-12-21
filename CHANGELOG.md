# Changelog

Format nach [Keep a Changelog](https://keepachangelog.com/de/1.1.0/), Versionen nach [SemVer](https://semver.org/lang/de/).

## [1.1.0] – unveröffentlicht

### Neu
- **Text folgt einem Bildpunkt im Video.** Eine `*.track.json` neben dem Medium wird automatisch gefunden; alternativ `SplashScreen(tracking=…)`, abschaltbar mit `SplashConfig(follow_tracking=False)`. Der ganze Textblock samt Link-Klickfläche wandert mit; zur Laufzeit ohne neue Abhängigkeiten. Neu angelegt wird statt eines Punktes eine Fläche (Splash-Projekt, siehe unten); `*.track.json` wird weiter gelesen.
- `qt_splash.tracking`: `TrackData`, `load_track`, `save_track`, `sidecar_path`, `TrackError`.
- `tools/convert_png_sequence_to_webp.py`: Der Fortschritt beim Encodieren wird pro Frame gezählt statt nur als pulsierender Balken. Restzeit (ab Frame 18, gemessen auf etwa ±7 % genau), Status-Box mit aktuellem Frame, Tempo, vergangener Zeit und voraussichtlicher Uhrzeit, Fortschritt im Fenstertitel, Meilensteine und Dauer im Log. Neuer Button „Abbrechen“.
- **Anzahl der Durchläufe einstellbar:** `SplashConfig(loop_count=…)` mit `0` = endlos (Standard), `1` = einmal, `n` = n-mal, unabhängig von der Loop-Angabe in der Datei. `close_when_done=True` schließt den Splash nach dem letzten Durchlauf, sonst bleibt der letzte Frame stehen. Neues Signal `SplashScreen.playback_finished`.
- **Splash-Projekt `*.splash.json`:** Fläche im Video (vier Ecken pro Frame) statt eines Punktes, Grundlage für Text, der später auf die Fläche gerechnet wird. `qt_splash.project`: `SplashProject`, `SurfaceTrack`, `load_project`, `save_project`, `project_path`, `load_text_track`, `quad_point` (perspektivisch, ohne numpy). Der Splash findet `*.splash.json` neben dem Medium automatisch und nimmt sie vor einer `*.track.json`; der Laufzeit-Text folgt dem Anker auf der Fläche.
- `tools/tracking_core.py` (ohne GUI, mit Tests): `track_corners()` verfolgt die vier Ecken Frame für Frame, gegen den Keyframe nachkorrigiert (keine Drift) und mit Schätzung verdeckter Ecken; `smooth_quads()`, `to_surface()`, `build_project()`. `tools/make_splash_project.py` erzeugt ein Projekt ohne GUI und übernimmt die Textposition aus einer vorhandenen `*.track.json`.
- **`qt_splash.bake` (Extra `bake`): Text auf die Fläche rechnen.** Techniken Gravur (blank/gefüllt), Druck, Prägung (vertieft/erhaben) und Heißfolie; die Schrift verändert die echten Pixel der Fläche, bekommt das Licht, die Unschärfe, die Verwischung aus dem Track und das Rauschen jedes Frames und verschwindet hinter Fingern. Analyse über alle Frames (saubere Fläche, Licht, Schärfe, Rauschen, Glanz) mit Vorschlägen für Technik, Farbe, Schrift, Lichtrichtung und freie Zone. Text wie im Splash (Name, Version, Zusatzzeilen, Link), automatisch eingepasst; Link-Fläche pro Frame. Einstellungen als Abschnitte `text`/`look` im Splash-Projekt. Vorschau ohne GUI: `python -m qt_splash.bake.preview`.
- Mitgelieferte Schriften (SIL Open Font License): Cinzel, Marcellus, EB Garamond, Montserrat.
- **Overlay für den Build:** `qt_splash.bake.overlay.bake_overlay()` bzw. `python -m qt_splash.bake` rechnet den Text mit den Werten aus der Build-Info und schreibt `<video>.overlay.webp` (nur veränderte Pixel) und `<video>.overlay.json` (Position und Link-Fläche pro Frame, eingebrannter Text, Prüfschlüssel). Video + Overlay ergeben pixelgenau das gerechnete Bild, auch mit Qts WebP-Decoder. Cache im Zielordner und in einem eigenen Ordner, der geleerte Build-Ordner überlebt. Ohne Text-/Look-Einstellungen im Projekt bricht es mit einer Meldung ab.
- **Gerechneter Text zur Laufzeit:** Liegt `<video>.overlay.json` neben dem Video (oder `SplashScreen(overlay=…)`), legt der Splash das Overlay im selben Frame über das Video, zeichnet keinen eigenen Text (außer der Statuszeile) und prüft den Link über seine Fläche pro Frame (Hand-Cursor). Benutzt wird es nur, wenn Frame-Anzahl, Videogröße und eingebrannter Text passen, sonst mit Warnung der gewohnte Laufzeit-Text. `SplashConfig(use_overlay=False)` schaltet es ab. `qt_splash.overlay`: `load_overlay`, `overlay_path`, `OverlayData`, `OverlayError`; `FrameSource.native_size()`.
- **Splash Studio** (`tools/splash_studio.py`): ein Werkzeug für Fläche, Text und Splash-Test. Tab „Fläche“: Medienliste, Frame-Ansicht mit Zoom, Fläche per vier Klicks setzen und Ecken ziehen (Keyframes), Tracking im Hintergrund mit Zeitleiste (unsichere und ungültige Frames rot), Glättung, Anker des Laufzeit-Texts, Speichern/Laden der `*.splash.json` (weitere Abschnitte bleiben erhalten). Über Kreuz gezogene Ecken werden zurückgenommen; eine ungültige Fläche verhindert das Speichern mit Hinweis auf die Frames.
- Splash Studio, **Tab „Text & Look“:** misst die Fläche im Hintergrund, beginnt ohne gespeicherten Look mit den Vorschlägen, alle Einstellungen für Schrift, Zone, Technik und Licht, Live-Vorschau des gerechneten Textes in der Frame-Ansicht (für jeden Frame), Text-Zone als ziehbares Rechteck auf der Fläche, Sprung zu kritischen Frames, Prüfung von Lesbarkeit und Verdeckung. Einstellungen gehen als `text`/`look` ins Projekt, der Beispieltext in den Editor-Abschnitt.
- Splash Studio, **Tab „Splash“:** alle `SplashConfig`-Werte, „Splash zeigen“ (F5) wie beim Start aus dem Quellcode (Laufzeit-Text am Anker, auch mit ungespeichertem Stand) und „Testlauf wie AUTOBUILD“ (F6): rechnet das Overlay mit dem eingestellten Text über `qt_splash.bake` in einen Arbeitsordner unter `%TEMP%` (zugleich Cache, nie neben dem Video) und zeigt den Splash damit. Derselbe Beispieltext wie in „Text & Look“, „Aus Git“ für Link-Text und URL, Medien-Infos (Auflösung, Frames, Dauer, Durchläufe, RAM, wohin der Laufzeit-Text gehört), Config-Code in die Zwischenablage, Meldungen von `qt_splash` im Log. Kommandozeile: `--show`, und `--no-gui` zeigt nur den Splash.

### Geändert
- Extra `tools` enthält jetzt auch `opencv-python`, `numpy` und `scipy`.
- `build_text_lines()` und `OutlinedTextBlock.from_config()` gemeinsam für Splash und Werkzeuge; `sources.natural_sort_key` / `png_sequence_files` sind öffentlich.
- **Nicht kompatibel:** `SplashConfig.loop: bool` ist durch `loop_count: int` ersetzt. `loop=True` → weglassen (`loop_count=0`), `loop=False` → `loop_count=1`.

### Behoben
- `tools/convert_png_sequence_to_webp.py` schreibt zuerst in eine Temp-Datei. Eine vorhandene Ziel-.webp bleibt bei Abbruch oder Fehler erhalten; vorher hat Pillow sie schon beim Start geleert.

### Entfernt
- `examples/demo.py`: aufgegangen im Splash Studio (Tab „Splash“, `tools/splash_studio.py --no-gui` für den früheren Ablauf ohne Fenster).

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

# qt_splash

Animierter, transparenter Splash-Screen für PyQt6-Anwendungen.

- Pop-Animation beim Öffnen und Schließen im macOS-Stil (Fade + Overshoot)
- Hintergrund: **animiertes WebP/GIF**, **Standbild** (PNG, JPG …) oder **Ordner mit PNG-Frames**, jeweils mit Alpha-Kanal
- Programmname, Version, beliebige Zusatzzeilen und eine Statuszeile, schwarz mit weißer Kontur
- **Klickbarer Link**, z. B. auf den Git-Commit, aus dem das Programm gebaut wurde
- **Text folgt einer Fläche im Video** oder steht, beim Build hineingerechnet, als Gravur, Druck oder Prägung auf ihr. Hergestellt werden solche Splash-Videos mit [SplashScreenStudio](https://github.com/lCRAMl/SplashScreenStudio); dieses Paket zeigt sie nur an.
- Alle Einstellungen über `SplashConfig`; am Modul selbst muss nichts geändert werden
- Bilder und Videos liegen **im Hauptprogramm**. Das Modul enthält keine Assets.

---

## 1. Einbinden in ein Programm

Das Paket heißt beim Import `qt_splash` und bei pip `qt-splash`. Es muss **installiert** werden (normal oder editierbar), damit `import qt_splash` funktioniert. Das gilt auch bei Einbindung als Git-Submodul.

### Variante A: pip-Abhängigkeit über Git-Tag (empfohlen)

In der `requirements.txt` des Hauptprogramms:

```text
qt-splash @ git+https://github.com/lCRAMl/SplashScreenPython@v1.0.0
```

Danach `pip install -r requirements.txt`. Die Version ist über den Tag festgelegt; ein Update ist nur ein neuer Tag in dieser Zeile.

### Variante B: Git-Submodul

```powershell
git submodule add https://github.com/lCRAMl/SplashScreenPython.git third_party/SplashScreenPython
git -C third_party/SplashScreenPython checkout v1.0.0
git add .gitmodules third_party/SplashScreenPython
pip install -e third_party/SplashScreenPython
```

Wer das Hauptprogramm neu klont:

```powershell
git clone --recurse-submodules <repo-url>
pip install -e third_party/SplashScreenPython
```

In die `requirements.txt` des Hauptprogramms kann dafür die Zeile `-e third_party/SplashScreenPython` eingetragen werden.

### Variante C: Beide Projekte parallel entwickeln

```powershell
pip install -e ../SplashScreenPython
```

Änderungen am Modul wirken sofort im Hauptprogramm, ohne Neuinstallation.

---

## 2. Schnellstart

```python
import logging
import sys

from PyQt6.QtWidgets import QApplication, QMainWindow
from qt_splash import SplashConfig, SplashLink, SplashScreen

logging.basicConfig(level=logging.INFO)  # Warnungen des Splash sichtbar machen

app = QApplication(sys.argv)
window = QMainWindow()
window.show()

splash = SplashScreen(
    "Gallery Downloader",
    version="0.41",
    link=SplashLink("Commit 665907e", "https://github.com/lCRAMl/DownloadFromGalleryExtended/commit/665907e"),
    animation="assets/splash.webp",          # relativ zum Hauptprogramm
    config=SplashConfig(auto_close_ms=5000),
)
splash.closed.connect(lambda: print("Splash zu"))
splash.show_centered(window)

sys.exit(app.exec())
```

---

## 3. Bilder und Videos

### Wo die Dateien liegen

Assets gehören ins **Hauptprogramm**. Relative Pfade werden immer gegen dessen Basisordner aufgelöst, niemals gegen den Ordner dieses Moduls:

| Situation | Basisordner |
|---|---|
| `python main.py` | Ordner von `main.py` |
| `python -m mein_programm` | Ordner von `mein_programm/__main__.py` |
| PyInstaller (onefile und onedir) | `sys._MEIPASS` |
| andere gebündelte Programme (cx_Freeze …) | Ordner der `.exe` |

Absolute Pfade werden unverändert verwendet. Dieselbe Auflösung steht auch für eigene Dateien zur Verfügung:

```python
from qt_splash import resource_path
icon = resource_path("assets/icon.png")
```

### Formate

| `animation=` | Quelle | Hinweis |
|---|---|---|
| `.webp` / `.gif` mit mehreren Frames | `MovieSource` (QMovie) | FPS und Loop kommen aus der Datei; `speed_percent` skaliert |
| einzelnes Bild (`.png`, `.jpg`, `.webp` …) | `StaticImageSource` | |
| Ordner mit `*.png` | `PngSequenceSource` | natürlich sortiert (`2` vor `10`), `png_fps`, Dekodierung im Hintergrund |

Animierte WebP-Dateien aus einer PNG-Sequenz erzeugt [SplashScreenStudio](https://github.com/lCRAMl/SplashScreenStudio).

**RAM:** Standardmäßig hält QMovie keine dekodierten Frames vor (`cache_all_frames=False`). Mit `True` belegt ein 960×960-WebP mit 145 Frames etwa 530 MB.

Fehlt die Datei oder ist sie nicht lesbar, zeigt der Splash **nur den Text** und meldet eine Warnung über `logging`. Das Programm startet trotzdem.

---

## 4. Commit-Link

Das Hauptprogramm übergibt Linktext und fertige URL. Eine gebündelte EXE hat zur Laufzeit kein `.git`, deshalb werden die Git-Infos **beim Build** in ein Python-Modul geschrieben.

**a) Im Build-Skript des Hauptprogramms, vor PyInstaller:**

```powershell
python -m qt_splash.buildinfo mein_programm/_build_info.py
pyinstaller main.spec
```

Optionen: `--repo PFAD` (Standard: aktueller Ordner), `--require-clean` (bricht bei uncommitteten Änderungen ab), `--require-pushed` (bricht ab, wenn der Commit nicht gepusht ist; ein ungepushter Commit führt im Browser zu einem 404).

Die erzeugte Datei enthält `COMMIT`, `COMMIT_SHORT`, `DESCRIBE`, `DIRTY`, `PUSHED`, `REMOTE_URL`, `COMMIT_URL` und `BUILD_TIME`. In die `.gitignore` des Hauptprogramms gehört `_build_info.py`.

**b) Zur Laufzeit:**

```python
from pathlib import Path
from qt_splash.buildinfo import load

try:
    from mein_programm import _build_info   # statischer Import, damit PyInstaller es bündelt
except ImportError:
    _build_info = None

info = load(_build_info, repo_dir=Path(__file__).resolve().parent)
link = info.to_link("Build {short}") if info else None   # Platzhalter: {short} {commit} {describe}

splash = SplashScreen("Gallery Downloader", version="0.41", link=link, animation="assets/splash.webp")
```

`load` liest beim Start aus dem Quellcode live aus git (immer aktuell) und in der EXE aus `_build_info`. Builds mit uncommitteten Änderungen bekommen den Zusatz „(dirty)“ im Linktext. `commit_url` kennt GitHub, Gitea/Forgejo (`/commit/`), GitLab (`/-/commit/`) und Bitbucket (`/commits/`). Für andere Hosts die URL selbst bauen und `SplashLink(text, url)` direkt übergeben.

**Verhalten beim Klick:** Nur `http`/`https`-URLs sind erlaubt (sonst `ValueError` beim Erzeugen des `SplashLink`). Ein Klick auf den Link öffnet den Browser, sendet `link_activated(url)` und schließt den Splash. Der Splash liegt sonst über dem Browser. Ein Klick irgendwo anders schließt den Splash, ohne den Link zu öffnen.

---

## 5. Text im Video: Splash-Projekt und Overlay

Der Text kann einer **Fläche** im Video folgen, z. B. dem Namensschild eines Pokals oder einer Karte in der Hand: vier Ecken pro Frame, die auch Drehung, Größe und Perspektive mitbringen. Beim Build lässt er sich außerdem **in** diese Fläche rechnen, als Gravur, Druck, Prägung oder Heißfolie. Hergestellt werden Video, Splash-Projekt und Overlay mit [SplashScreenStudio](https://github.com/lCRAMl/SplashScreenStudio): PNG-Sequenz → WebP, Fläche festlegen und verfolgen, Schrift und Look einstellen, Splash testen, Overlay beim Build rechnen. Dieses Paket liest die Dateien nur und braucht dafür weiter nur PyQt6.

### a) Im Programm

Nichts weiter zu tun: Liegt `splash.splash.json` neben `splash.webp`, folgt der Text automatisch der Fläche.

```python
splash = SplashScreen(
    "Gallery Downloader", version="0.41", link=link,
    animation="assets/splash.webp",                 # findet assets/splash.splash.json
    config=SplashConfig(font_size_pt=14, text_alignment=Qt.AlignmentFlag.AlignCenter),  # aus dem Studio kopiert
)
```

- **Andere Datei:** `SplashScreen(..., tracking="assets/anderes.splash.json")`
- **Abschalten:** `SplashConfig(follow_tracking=False)`. Dann gilt wieder `text_position`.
- **Passt die Frame-Anzahl nicht zum Medium** (z. B. Video neu exportiert), wird die Datei mit einer Warnung ignoriert und der Text bleibt an `text_position`. Im Studio öffnen, prüfen, speichern.
- **Laufzeit:** Pro Frame wird nur ein Punkt auf der Fläche nachgeschlagen, es kommen keine neuen Abhängigkeiten dazu.
- **Vorrang:** Liegen `splash.splash.json` und `splash.track.json` neben dem Medium, nimmt der Splash das Projekt. `tracking=` akzeptiert beide Formate.

### b) Dateiformat `*.splash.json`

```json
{
  "format": "qt_splash-project",
  "version": 1,
  "media": "splash_ChristinaRicci.webp",
  "source_size": [960, 1280],
  "anchor": [0.487, 0.022],
  "surface": {
    "smoothing": 3,
    "keyframes": { "25": [[0.283854, 0.727344], [0.586979, 0.695312], [0.606771, 0.789844], [0.299479, 0.824219]] },
    "quads": [[[0.172155, 0.733881], [0.439154, 0.687144], [0.465312, 0.769095], [0.196325, 0.818331]], "…"]
  }
}
```

Ecken relativ zur Bildgröße, `anchor` in Flächen-Koordinaten ((0, 0) = erste, (1, 1) = dritte Ecke): dort sitzt der Laufzeit-Text. Weitere Abschnitte (`text` und `look` für das Overlay, `editor` für das Studio) bleiben beim Laden und Speichern erhalten; zur Laufzeit liest der Splash sie nicht.

### c) Overlay vom Build

Beim Build rechnet SplashScreenStudio den echten Text (aus der Build-Info) auf die Fläche und schreibt zwei Dateien neben das Video. Das große Video bleibt unverändert.

- `splash.overlay.webp`: pro Frame nur die veränderten Pixel, deckend; sonst durchsichtig. Video + Overlay ergeben pixelgenau das gerechnete Bild.
- `splash.overlay.json`: Position des Overlays und Fläche der Link-Zeile pro Frame, eingebrannter Text, Prüfschlüssel.

**Zur Laufzeit:** Liegt `splash.overlay.json` neben dem Video (bzw. `SplashScreen(..., overlay=pfad)`), legt der Splash das Overlay im selben Frame darüber und zeichnet keinen eigenen Text mehr; nur die Statuszeile (`set_message`) bleibt Laufzeit-Text. Der Link ist über seine Fläche pro Frame klickbar (Hand-Cursor), auch perspektivisch verzerrt und bei verkleinertem Splash. Das Overlay wird nur benutzt, wenn Frame-Anzahl, Videogröße und der eingebrannte Text (Name, Version, Zusatzzeilen, Link, Versions-Format) zu dem passen, was der Splash zeigen soll; sonst gibt es eine Warnung und der Text wird wie gewohnt gezeichnet. Beim Start aus dem Quellcode gibt es kein Overlay, also den gewohnten Laufzeit-Text. Abschalten: `SplashConfig(use_overlay=False)`.

### d) Ältere `*.track.json` (ein Punkt statt einer Fläche)

Vor dem Splash-Projekt folgte der Text einem einzelnen Bildpunkt, gespeichert in `*.track.json`. Der Splash liest solche Dateien weiter; liegt neben dem Medium auch ein Projekt, nimmt er das Projekt. SplashScreenStudio übernimmt beim ersten Setzen der Fläche die Textposition aus der `.track.json` als Anker, damit der Text wie bisher steht.

```json
{
  "format": "qt_splash-track",
  "version": 1,
  "frame_count": 145,
  "offset": [0.0, -0.05],
  "points": [[0.354167, 0.75], [0.354056, 0.749894], "…"],
  "editor": { "keyframes": { "0": [0.354167, 0.75] }, "radius": 90, "smoothing": 3, "preview": { "…": "…" } }
}
```

`points` enthält einen bereits geglätteten Punkt pro Frame, `offset` ist der Abstand des Textankers zum Punkt. Beide Werte sind relativ zur Bildgröße (0..1), damit sie auch bei `SplashConfig.size` passen. `editor` stammt vom früheren Tracking-Editor.

---

## 6. Splash beim Programmstart, vor dem Hauptfenster

```python
app = QApplication(sys.argv)

splash = SplashScreen("Gallery Downloader", version="0.41", animation="assets/splash.webp",
                      config=SplashConfig(close_on_click=False))
splash.show_centered()               # ohne Parent: Bildschirm unter dem Mauszeiger

splash.set_message("Lade Einstellungen …")
app.processEvents()                  # nötig, solange der GUI-Thread blockierend lädt
settings = load_settings()

splash.set_message("Starte …")
app.processEvents()
window = MainWindow(settings)
window.show()

splash.finish()                      # Pop-Down-Animation, danach Signal closed
sys.exit(app.exec())
```

Die Animation läuft nur, solange die Event-Loop läuft. Lange Ladevorgänge gehören deshalb in einen Thread (`QThread`), oder zwischendurch muss `processEvents()` aufgerufen werden.

---

## 7. Konfiguration (`SplashConfig`)

Alle Felder sind Keyword-Argumente mit Defaults. Die Klasse ist unveränderlich; Varianten erzeugt `dataclasses.replace(config, feld=wert)`.

| Feld | Default | Bedeutung |
|---|---|---|
| `intro_ms` / `settle_ms` / `fade_ms` | `280` / `150` / `220` | Dauer von Pop, Einrasten und Fade (0 = ohne Animation) |
| `start_scale` / `overshoot_scale` | `0.82` / `1.03` | Startgröße und Überschwingen |
| `size` | `None` | max. `(Breite, Höhe)`; `None` = Originalgröße. Das Seitenverhältnis bleibt erhalten. |
| `stay_on_top` | `True` | immer im Vordergrund |
| `vertical_offset` | `-50` | Verschiebung beim Zentrieren in px |
| `close_on_click` | `True` | Klick schließt den Splash |
| `auto_close_ms` | `None` | automatisch schließen nach … ms |
| `speed_percent` | `100` | Wiedergabegeschwindigkeit |
| `loop_count` | `0` | Durchläufe der Animation: `0` = endlos, `1` = einmal, `n` = n-mal (auch wenn die Datei etwas anderes vorgibt) |
| `close_when_done` | `False` | nach dem letzten Durchlauf selbst schließen (nur Animationen mit `loop_count > 0`); sonst bleibt der letzte Frame stehen |
| `cache_all_frames` | `False` | alle dekodierten Frames im RAM halten |
| `png_fps` / `png_buffer_frames` | `30` / `90` | nur PNG-Sequenzen |
| `text_position` | `(0.307, 0.455)` | Ankerpunkt des Textes, relativ zum Bild (0..1); mit Tracking-Datei ersetzt durch Punkt + Offset |
| `follow_tracking` | `True` | `*.splash.json` bzw. `*.track.json` verwenden, falls vorhanden (Abschnitt 5) |
| `use_overlay` | `True` | beim Build gerechneten Text (`*.overlay.json`) verwenden, falls vorhanden und passend (Abschnitt 5c) |
| `text_alignment` | `AlignHCenter \| AlignTop` | welcher Punkt des Textblocks am Anker sitzt, und Ausrichtung der Zeilen |
| `font_family` | `None` | `None` = Systemschrift |
| `font_size_pt` / `bold` | `20` / `True` | Grundschrift |
| `title_scale` / `message_scale` | `1.0` / `0.8` | Programmname bzw. Statuszeile relativ zur Grundschrift |
| `text_color` / `outline_color` / `outline_px` | `#000000` / `#ffffff` / `2` | Füllung und Kontur |
| `version_format` | `"Version {version}"` | Format der Versionszeile |
| `link_color` | `#0b57d0` | Farbe der Link-Zeile |
| `open_links` | `True` | `False` = nur Signal senden, der Host öffnet selbst |
| `close_on_link` | `True` | Splash nach Klick auf den Link schließen |

Die Textposition skaliert mit dem Bild und macht die Pop-Animation mit.

---

## 8. API

```python
SplashScreen(
    program_name: str,
    *,
    version: str | None = None,
    lines: Sequence[str] = (),          # Zusatzzeilen, z. B. "© 2026 …"
    link: SplashLink | None = None,
    animation: str | PathLike | None = None,
    tracking: str | PathLike | None = None,   # None = <animation>.splash.json bzw. .track.json, falls vorhanden
    overlay: str | PathLike | None = None,    # None = <animation>.overlay.json, falls vorhanden (vom Build)
    config: SplashConfig | None = None,
    parent: QWidget | None = None,
)
```

Reihenfolge der Zeilen: Programmname, Version, `lines`, Link, Statuszeile.

| Methode / Signal | |
|---|---|
| `show_centered(parent=None)` | zentriert über `parent` bzw. dem Bildschirm und startet die Animation (`show()` animiert ebenfalls) |
| `finish()` | schließt mit Pop-Down-Animation; mehrfache Aufrufe sind harmlos |
| `close()` | schließt sofort, ohne Animation |
| `set_message(text)` | Statuszeile setzen oder ändern |
| `config` | die verwendete `SplashConfig` |
| Signal `closed()` | genau einmal, sobald der Splash zu ist |
| Signal `link_activated(str)` | URL des angeklickten Links |
| Signal `playback_finished()` | alle `loop_count` Durchläufe sind gespielt (nie bei `loop_count=0` oder Standbildern) |

Weitere Exporte: `SplashLink`, `SplashConfig`, `resource_path`, `app_base_dir`, `SourceError`, `TrackData`, `TrackError`, `load_track`, `save_track`, `sidecar_path`, `SplashProject`, `SurfaceTrack`, `ProjectError`, `load_project`, `save_project`, `project_path`, `load_text_track`, `quad_point`, `qt_splash.buildinfo`.

---

## 9. PyInstaller

- **Assets mitgeben:** `--add-data "assets;assets"` (Windows) bzw. `datas=[("assets", "assets")]` in der `.spec`. Der Pfad `animation="assets/splash.webp"` funktioniert dann unverändert, und eine `splash.splash.json` (bzw. das Overlay vom Build) im selben Ordner kommt automatisch mit.
- **Build-Info:** Vor PyInstaller `python -m qt_splash.buildinfo …` ausführen und `_build_info` statisch importieren (siehe Abschnitt 4).
- **WebP:** Die Qt-Plugins (`imageformats/qwebp.dll`) bündelt PyInstaller automatisch mit. Wenn der Splash in der EXE nur Text zeigt, steht die Ursache in der Log-Warnung.
- `qt_splash` selbst braucht keine Datendateien und kein `--collect-data`. Editierbare Installationen (`pip install -e`) findet PyInstaller ebenfalls.

---

## 10. Umstieg von der alten Version (Ordner `SplashScreenPython/`)

| vorher | jetzt |
|---|---|
| `from SplashScreenPython.splash_video_webP import SplashScreen` | `from qt_splash import SplashScreen` |
| `SplashScreen("Gallery Downloader \nVersion 0.41\n")` | `SplashScreen("Gallery Downloader", version="0.41")` |
| Konstanten `ANIM_*`, `TEXT_*` im Modul ändern | `config=SplashConfig(...)` |
| `ANIM_PATH` im Modul | `animation="assets/…"` im Hauptprogramm, Datei liegt dort |
| `TEXT_X`/`TEXT_Y` in px | `text_position` relativ (0..1) + `text_alignment` |
| `splash.destroyed.connect(...)` | `splash.closed.connect(...)` |
| `splash.py`, `splash_video.py`, `splash_video_webP.py` | eine Klasse; die Quelle ergibt sich aus `animation` |

---

## 11. Entwicklung

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[test]"
pytest
```

Werkzeuge zum Herstellen von Splash-Videos (PNG → WebP, Fläche verfolgen, Text ins Video rechnen, Splash mit allen `SplashConfig`-Werten testen) liegen in [SplashScreenStudio](https://github.com/lCRAMl/SplashScreenStudio).

**Release:** `__version__` in `src/qt_splash/__init__.py` erhöhen, `CHANGELOG.md` ergänzen, committen und taggen:

```powershell
git tag -a v1.1.0 -m "qt_splash 1.1.0"
git push origin v1.1.0
```

Der Ordner `assets/` im Repo ist nur lokales Demo-Material und wird nicht mit dem Paket ausgeliefert.

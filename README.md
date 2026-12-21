# qt_splash

Animierter, transparenter Splash-Screen für PyQt6-Anwendungen.

- Pop-Animation beim Öffnen und Schließen im macOS-Stil (Fade + Overshoot)
- Hintergrund: **animiertes WebP/GIF**, **Standbild** (PNG, JPG …) oder **Ordner mit PNG-Frames**, jeweils mit Alpha-Kanal
- Programmname, Version, beliebige Zusatzzeilen und eine Statuszeile, schwarz mit weißer Kontur
- **Klickbarer Link**, z. B. auf den Git-Commit, aus dem das Programm gebaut wurde
- **Text folgt einer Fläche im Video** oder wird beim Build in sie gerechnet (Gravur, Druck, Prägung …), eingestellt und getestet im Splash Studio (`tools/splash_studio.py`)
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

Animierte WebP-Dateien aus einer PNG-Sequenz erzeugt `tools/convert_png_sequence_to_webp.py` (benötigt Pillow: `pip install -e ".[tools]"`).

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

## 5. Text im Video: Splash Studio

Der Text kann einer **Fläche** im Video folgen, z. B. dem Namensschild eines Pokals oder einer Karte in der Hand: vier Ecken pro Frame, die auch Drehung, Größe und Perspektive mitbringen. Beim Build lässt er sich außerdem **in** diese Fläche rechnen (Abschnitt 5d). Eingestellt wird alles im Splash Studio.

### a) Splash Studio

```powershell
pip install -e ".[tools,bake]"       # OpenCV, numpy, scipy, Pillow – nur für die Werkzeuge
python tools/splash_studio.py                                              # Medien aus assets/
python tools/splash_studio.py assets/splashvid/meine_animation.webp --show # Splash gleich zeigen
python tools/splash_studio.py --no-gui --message --auto-close 4000 --no-host   # nur der Splash, ohne Studio
```

Links die Medien aus `assets/` (oder per „Datei …“, „PNG-Ordner …“, Drag & Drop), in der Mitte der Frame mit Zeitleiste, rechts drei Tabs.

**„Fläche“:** In einem gut sichtbaren Frame die vier Ecken anklicken (oben links, oben rechts, unten rechts, unten links), das Tracking läuft im Hintergrund. Gut sind kleine, kontrastreiche Punkte wie Schrauben oder Kartenecken. Die Zeitleiste zeigt sichere (grün) und unsichere oder ungültige Frames (rot); dort eine Ecke nachziehen, das wird ein Keyframe. Mausrad zoomt, rechte Maustaste verschiebt, Umschalt + Ziehen setzt den Anker des Laufzeit-Texts, Strg+S speichert `<medium>.splash.json`. Eine vorhandene `.track.json` liefert die Textposition (Abschnitt 5e).

**„Text & Look“:** Das Studio misst die Fläche (Licht, Schärfe, Rauschen, Glanz) und schlägt Technik, Farbe, Schrift, Lichtrichtung und eine freie Zone vor; hat das Projekt noch keinen Look, beginnt es mit diesen Vorschlägen. Die Frame-Ansicht zeigt den Text so, wie der Build ihn rechnet („Gerechneten Text zeigen“), für jeden Frame. Die Text-Zone ist ein Rechteck auf der Fläche, dessen Ecken sich im Bild ziehen lassen. Knöpfe springen zu den kritischen Frames (kleinste/größte Fläche, schnellste Bewegung, unschärfster, hellster, dunkelster); „Prüfen“ zeigt die kleinste Versalhöhe und die Verdeckung.

**„Splash“:** alle Werte der `SplashConfig` (Laufzeit-Text, Ablauf und Durchläufe, Schließen, Fenster und Animation) und zwei Wege, den echten Splash zu zeigen:

- **Splash zeigen (F5):** wie beim Start aus dem Quellcode. Der Text wird zur Laufzeit gezeichnet und folgt dem Anker auf der Fläche, mit dem aktuellen, auch ungespeicherten Stand.
- **Testlauf wie AUTOBUILD (F6):** rechnet das Overlay mit dem eingestellten Text über denselben Weg wie der Build (`qt_splash.bake`) und zeigt den Splash damit. Die Dateien landen in einem Arbeitsordner unter `%TEMP%\qt_splash_studio`, nie neben dem Video; ein zweiter Testlauf mit gleichem Stand kommt aus dem Cache.

Der Text (Name, Version, Zusatzzeile, Link-Text) ist in „Text & Look“ und „Splash“ derselbe und nur ein Beispiel; beim Build kommen Name, Version, Build-Zeit und Commit aus der Build-Info. Eine leere Zusatzzeile steht für die Build-Zeit, „Aus Git“ holt Link-Text und URL vom aktuellen Commit. Die Medien-Infos zeigen Auflösung, Frames, Dauer pro Durchlauf, RAM-Bedarf und wohin der Laufzeit-Text gehört. „Config-Code kopieren“ legt `SplashConfig(…)` mit den geänderten Werten in die Zwischenablage. Meldungen von `qt_splash` (z. B. „Overlay ignoriert“) erscheinen im Log des Tabs.

### b) Im Programm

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
- **Mit Overlay vom Build** steht der Text auf der Fläche statt darüber (Abschnitt 5d).

### c) Splash-Projekt `*.splash.json`

Ohne GUI erzeugt ein Skript das Projekt:

```powershell
python tools/make_splash_project.py assets/splashvid/splash_ChristinaRicci.webp `
    --frame 25 --corners 272.5,931 563.5,890 582.5,1011 287.5,1055
```

- **Ecken** in Pixeln, Reihenfolge oben links, oben rechts, unten rechts, unten links, im Frame `--frame` (ab 0). Gut geeignet sind kleine, kontrastreiche Punkte auf der Fläche, etwa Schrauben.
- **Verfolgung:** Frame für Frame, gegen den Keyframe nachkorrigiert (keine Drift), verdeckte Ecken werden aus den drei sichtbaren geschätzt. Die Ausgabe nennt den schlechtesten Treffer je Ecke und unsichere Frames.
- **Laufzeit-Text:** Der Anker des Textes liegt auf der Fläche (`anchor`, 0..1). Liegt schon eine `*.track.json` neben dem Video, übernimmt das Skript deren Textposition; sonst die Mitte oder `--anchor u,v`.
- **Vorrang:** Liegen `splash.splash.json` und `splash.track.json` neben dem Medium, nimmt der Splash das Projekt. `tracking=` akzeptiert beide Formate.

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

Ecken relativ zur Bildgröße, `anchor` in Flächen-Koordinaten ((0, 0) = erste, (1, 1) = dritte Ecke). Weitere Abschnitte (`text` und `look` aus dem Studio, `editor` für das Studio selbst) bleiben beim Laden und Speichern erhalten.

### d) Text auf die Fläche rechnen (`qt_splash.bake`)

Statt den Text über das Video zu legen, kann er **in** die Fläche gerechnet werden, als Gravur, Druck, Prägung oder Heißfolie, mit dem Licht, der Unschärfe und dem Rauschen jedes einzelnen Frames. Gerechnet wird beim Build als Overlay; zur Laufzeit legt der Splash es nur über das Video und braucht dafür weiter nur PyQt6.

```powershell
pip install -e ".[bake]"                                   # numpy, OpenCV, Pillow
python -m qt_splash.bake.preview assets/splashvid/splash_ChristinaRicci.splash.json
python -m qt_splash.bake.preview projekt.splash.json --technique print --color "#2a1a0c" --save
```

Die Vorschau misst die Fläche über alle Frames, schlägt Technik, Farbe, Schrift, Lichtrichtung und eine freie Zone vor, rechnet den Text in die kritischen Frames (kleinste und größte Fläche, schnellste Bewegung, unschärfster, hellster, dunkelster Frame) und schreibt ein Bild `<projekt>.preview.png`. `--save` speichert die Einstellungen im Projekt (Abschnitte `text` und `look`). Der Text ist ein Beispiel; beim Build kommen Name, Version, Build-Zeit und Commit aus der Build-Info.

| Technik | passt auf | Wirkung |
|---|---|---|
| `engrave` / `engrave_filled` | Metall, Stein | Rille mit Licht- und Schattenkante; gefüllt mit Lack |
| `print` | Karton, Papier | Druckfarbe, Struktur und Licht der Fläche bleiben |
| `deboss` / `emboss` | Karton, Leder | Prägung vertieft bzw. erhaben, ohne Farbe |
| `foil` | Karton, dunkle Flächen | Heißfolie, glänzt mit dem Licht des Frames |

**Gemessen pro Video:** die *saubere Fläche* (Median aller entzerrten Frames), daraus Licht pro Frame; Schärfe pro Frame über das Verhältnis feiner zu mittlerer Details (unabhängig von wandernden Spiegelungen) und daraus mit der Bewegung aus dem Track die Verwischung; Rauschen; Verdeckung durch Finger & Co. über den Farbton (auf glänzendem Metall standardmäßig aus, weil gespiegelte Haut wie ein Finger aussieht).

**Schriften:** mitgeliefert unter der SIL Open Font License (Lizenz je Ordner in `src/qt_splash/bake/fonts/`): Cinzel, Marcellus, EB Garamond, Montserrat. Eine eigene Schrift geht als Pfad zu einer `.ttf`.

**Overlay für den Build:** Beim Build wird der echte Text (aus der Build-Info) gerechnet und als kleines Overlay gespeichert. Das große Video bleibt unverändert.

```powershell
python -m qt_splash.bake assets/splashvid/splash_ChristinaRicci.splash.json --out build/assets/splashvid `
    --name "API Image Generator" --version v2.9.7 --line "2026-12-21 21:01" --link "Commit 68dd390" `
    --cache .splash_cache
```

```python
from qt_splash.bake import TextContent
from qt_splash.bake.overlay import bake_overlay

result = bake_overlay(project_file, TextContent(name, version, (build_time,), f"Commit {commit}"), out_dir,
                      cache_dir=cache_dir)         # BakeError, wenn etwas nicht passt
```

- **Dateien:** `splash.overlay.webp` (pro Frame nur die veränderten Pixel, deckend; sonst durchsichtig) und `splash.overlay.json` (Position und Fläche der Link-Zeile pro Frame, eingebrannter Text, Prüfschlüssel). Video + Overlay ergeben pixelgenau das gerechnete Bild.
- **Cache:** Gleiches Video, gleiche Fläche, gleiche Einstellungen und gleicher Text werden nicht neu gerechnet, weder im Zielordner noch in `--cache` (überlebt geleerte Build-Ordner).
- **Voraussetzung:** Das Projekt braucht gespeicherte Text- und Look-Einstellungen (Splash Studio, Tab „Text & Look“, oder `preview … --save`); sonst bricht der Build mit einer Meldung ab. Ausprobieren ohne Build: „Testlauf wie AUTOBUILD“ im Studio (Abschnitt 5a).
- Beim Pokal-Video (145 Frames, 960×1280) dauert das Rechnen etwa 18 s; das Overlay hat 318×118 px und 3,3 MB.

**Zur Laufzeit:** Liegt `splash.overlay.json` neben dem Video (bzw. `SplashScreen(..., overlay=pfad)`), legt der Splash das Overlay im selben Frame darüber und zeichnet keinen eigenen Text mehr; nur die Statuszeile (`set_message`) bleibt Laufzeit-Text. Der Link ist über seine Fläche pro Frame klickbar (Hand-Cursor), auch perspektivisch verzerrt und bei verkleinertem Splash. Das Overlay wird nur benutzt, wenn Frame-Anzahl, Videogröße und der eingebrannte Text (Name, Version, Zusatzzeilen, Link, Versions-Format) zu dem passen, was der Splash zeigen soll; sonst gibt es eine Warnung und der Text wird wie gewohnt gezeichnet. Beim Start aus dem Quellcode gibt es kein Overlay, also den gewohnten Laufzeit-Text. Abschalten: `SplashConfig(use_overlay=False)`.

### e) Ältere `*.track.json` (ein Punkt statt einer Fläche)

Vor dem Splash-Projekt folgte der Text einem einzelnen Bildpunkt, gespeichert in `*.track.json` (vom inzwischen entfernten Tracking-Editor). Der Splash liest solche Dateien weiter; liegt neben dem Medium auch ein Projekt, nimmt er das Projekt. Das Studio und `make_splash_project.py` übernehmen beim ersten Setzen der Fläche die Textposition aus der `.track.json` als Anker, damit der Text wie bisher steht.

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
| `use_overlay` | `True` | beim Build gerechneten Text (`*.overlay.json`) verwenden, falls vorhanden und passend (Abschnitt 5d) |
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
pip install -e ".[test,tools]"
pytest
```

Neue Splash-Bilder und -WebPs testet man im Splash Studio, Tab „Splash“ (Abschnitt 5a): Medium wählen, `SplashConfig` einstellen, F5.

Werkzeuge unter `tools/` (brauchen `pip install -e ".[tools,bake]"`):

| Datei | Zweck |
|---|---|
| `splash_studio.py` | Splash Studio: Fläche festlegen und verfolgen, Text und Look mit Vorschau, Splash testen – mit Laufzeit-Text oder wie nach AUTOBUILD (Abschnitt 5a) |
| `make_splash_project.py` | Splash-Projekt (Fläche, 4 Ecken) ohne GUI erzeugen (Abschnitt 5c) |
| `python -m qt_splash.bake.preview` | Text auf die Fläche rechnen, Vorschau und Vorschläge (Abschnitt 5d) |
| `tracking_core.py` | Frames laden, Fläche verfolgen und glätten, ohne GUI (für Studio und `make_splash_project.py`) |
| `convert_png_sequence_to_webp.py` | PNG-Sequenz → animiertes WebP; Fortschritt pro encodiertem Frame mit Restzeit, abbrechbar |

**Release:** `__version__` in `src/qt_splash/__init__.py` erhöhen, `CHANGELOG.md` ergänzen, committen und taggen:

```powershell
git tag -a v1.1.0 -m "qt_splash 1.1.0"
git push origin v1.1.0
```

Der Ordner `assets/` im Repo ist nur lokales Demo-Material und wird nicht mit dem Paket ausgeliefert.

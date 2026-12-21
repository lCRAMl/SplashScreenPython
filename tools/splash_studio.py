"""Splash Studio – Fläche im Video festlegen, Text und Look einstellen, Splash testen.

    pip install -e ".[tools,bake]"
    python tools/splash_studio.py [MEDIUM]            # Studio, Medium gleich öffnen
    python tools/splash_studio.py MEDIUM --show       # … und den Splash zeigen, sobald es geladen ist
    python tools/splash_studio.py [MEDIUM] --no-gui [--loop-count 1] [--close-when-done]
                                  [--auto-close 3000] [--message] [--no-host]

Ohne Medium zeigt das Studio die Videos und Bilder aus ``assets/``. Ergebnis ist
``<medium>.splash.json`` neben dem Medium – das Splash-Projekt, aus dem der Build
den Text auf die Fläche rechnet. Bedienung: siehe ``studio/window.py``.

``--no-gui`` zeigt nur den Splash, wie ihn ein Programm beim Start zeigt (Text zur
Laufzeit, Projekt bzw. ``.track.json`` neben dem Medium), und endet, wenn er
geschlossen wird.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QMainWindow

from studio.media import ASSETS_DIR, absolute

DEFAULT_MEDIA = ASSETS_DIR / "splashvid" / "splash_ChristinaRicci2.webp"
DEMO_NAME = "Gallery Downloader"
DEMO_VERSION = "0.41"
DEMO_MESSAGES = ["Lade Einstellungen …", "Verbinde …", "Bereit"]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("media", nargs="?", type=Path, help="Video (WebP/GIF), Bild oder PNG-Ordner")
    parser.add_argument("--show", action="store_true", help="im Studio den Splash zeigen, sobald das Medium geladen ist")
    parser.add_argument("--no-gui", action="store_true", help="ohne Studio, nur den Splash zeigen")
    parser.add_argument("--loop-count", type=int, metavar="N", help="Durchläufe: 0 = endlos (Standard), 1 = einmal")
    parser.add_argument("--close-when-done", action="store_true", help="nach dem letzten Durchlauf schließen")
    parser.add_argument("--auto-close", type=int, metavar="MS", help="nach MS Millisekunden schließen")
    parser.add_argument("--message", action="store_true", help="Statuszeilen wie beim Programmstart zeigen")
    parser.add_argument("--no-host", action="store_true", help="ohne Host-Fenster, auf dem Bildschirm zentriert")
    return parser.parse_args(argv)


def apply_args(window, args: argparse.Namespace) -> None:  # noqa: ANN001 – MainWindow
    """Kommandozeilen-Optionen als Startwerte im Tab „Splash“."""
    panel = window.splash_panel
    if args.loop_count is not None:
        panel.loop_count.setValue(args.loop_count)
    if args.close_when_done:
        panel.close_when_done.setChecked(True)
    if args.auto_close is not None:
        panel.auto_close_check.setChecked(True)
        panel.auto_close_ms.setValue(args.auto_close)
    if args.message:
        panel.simulate_check.setChecked(True)
    if args.no_host:
        panel.display_mode.setCurrentIndex(1)
    if args.show:
        window.show_after_load = True
        window.tabs.setCurrentWidget(panel)


def run_without_gui(args: argparse.Namespace, app: QApplication) -> int:
    """Host-Fenster (optional) und ein Splash; beim Schließen ist Schluss."""
    from qt_splash import SplashConfig, SplashScreen
    from qt_splash.buildinfo import detect

    host = None
    if not args.no_host:
        host = QMainWindow()
        host.setWindowTitle("qt_splash – Host")
        host.resize(900, 700)
        host.show()

    info = detect(Path(__file__).parent)   # Link auf den aktuellen Commit dieses Repos
    splash = SplashScreen(
        DEMO_NAME,
        version=DEMO_VERSION,
        link=info.to_link() if info else None,
        animation=absolute(args.media) if args.media else DEFAULT_MEDIA,
        config=SplashConfig(
            auto_close_ms=args.auto_close,
            loop_count=args.loop_count or 0,
            close_when_done=args.close_when_done,
        ),
    )
    splash.link_activated.connect(lambda url: print(f"Link geöffnet: {url}"))
    splash.playback_finished.connect(lambda: print("Alle Durchläufe gespielt"))
    splash.closed.connect(lambda: print("Splash geschlossen"))
    splash.closed.connect(app.quit)

    if args.message:
        steps = iter(DEMO_MESSAGES)
        timer = QTimer(splash)
        timer.timeout.connect(lambda: splash.set_message(next(steps, DEMO_MESSAGES[-1])))
        timer.start(800)

    splash.show_centered(host)
    return app.exec()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    app = QApplication.instance() or QApplication(sys.argv)
    if args.no_gui:
        return run_without_gui(args, app)

    from studio.window import MainWindow

    window = MainWindow()
    apply_args(window, args)
    window.show()
    if args.media is not None:
        window.open_media(absolute(args.media))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

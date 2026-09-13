"""Demo-Host für qt_splash.

    python examples/demo.py                          # ../assets/splash.png
    python examples/demo.py pfad/zur/animation.webp  # WebP, GIF, PNG oder PNG-Ordner
    python examples/demo.py --auto-close 3000 --message

Das Skript spielt das Hauptprogramm: Der Standardpfad ist deshalb relativ zu
diesem Skript angegeben, ein Pfad auf der Kommandozeile relativ zum aktuellen Ordner.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QMainWindow

from qt_splash import SplashConfig, SplashScreen
from qt_splash.buildinfo import detect

DEFAULT_ANIMATION = "../assets/splash.png"  # relativ zum Hauptprogramm (= diesem Skript)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("animation", nargs="?", type=Path, help="Bild, Animation oder PNG-Ordner")
    parser.add_argument("--auto-close", type=int, metavar="MS", help="nach MS Millisekunden schließen")
    parser.add_argument("--message", action="store_true", help="Statuszeilen wie beim Programmstart zeigen")
    parser.add_argument("--no-host", action="store_true", help="ohne Hauptfenster, auf dem Bildschirm zentriert")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    app = QApplication(sys.argv)

    host = None
    if not args.no_host:
        host = QMainWindow()
        host.setWindowTitle("qt_splash – Demo-Host")
        host.resize(900, 700)
        host.show()

    # In der Demo verlinkt der Splash auf den aktuellen Commit dieses Repos.
    info = detect(Path(__file__).resolve().parent)
    splash = SplashScreen(
        "Gallery Downloader",
        version="0.41",
        link=info.to_link() if info else None,
        animation=args.animation.resolve() if args.animation else DEFAULT_ANIMATION,
        config=SplashConfig(auto_close_ms=args.auto_close),
    )
    splash.link_activated.connect(lambda url: print(f"Link geöffnet: {url}"))
    splash.closed.connect(lambda: print("Splash geschlossen"))
    splash.closed.connect(app.quit)

    if args.message:
        steps = iter(["Lade Einstellungen …", "Verbinde …", "Bereit"])
        timer = QTimer(splash)
        timer.timeout.connect(lambda: splash.set_message(next(steps, "Bereit")))
        timer.start(800)

    splash.show_centered(host)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

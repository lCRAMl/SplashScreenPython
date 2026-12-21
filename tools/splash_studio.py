"""Splash Studio – Fläche im Video festlegen, Text und Look einstellen, Splash testen.

    pip install -e ".[tools,bake]"
    python tools/splash_studio.py [MEDIUM]

Ohne Medium zeigt das Studio die Videos und Bilder aus ``assets/``. Ergebnis ist
``<medium>.splash.json`` neben dem Medium – das Splash-Projekt, aus dem der Build
den Text auf die Fläche rechnet. Bedienung: siehe ``studio/window.py``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PyQt6.QtWidgets import QApplication

from studio.media import absolute
from studio.window import MainWindow


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("media", nargs="?", type=Path, help="Video (WebP/GIF), Bild oder PNG-Ordner")
    args = parser.parse_args(argv)
    app = QApplication.instance() or QApplication(sys.argv)
    window = MainWindow()
    window.show()
    if args.media is not None:
        window.open_media(absolute(args.media))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

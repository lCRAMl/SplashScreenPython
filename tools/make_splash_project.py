"""Splash-Projekt für ein Video erzeugen, ohne GUI (bis das Splash Studio fertig ist).

    python tools/make_splash_project.py assets/splashvid/splash_ChristinaRicci.webp ^
        --frame 25 --corners 272.5,931 563.5,890 582.5,1011 287.5,1055

Die vier Ecken (Pixel, Reihenfolge oben links, oben rechts, unten rechts, unten
links) markieren in Frame ``--frame`` die Fläche, auf die der Text gehört, z. B.
die Schrauben eines Schilds. Das Skript verfolgt sie über alle Frames, glättet
und schreibt ``<video>.splash.json`` neben das Video (oder nach ``--out``).

Den Ankerpunkt des Laufzeit-Texts übernimmt es aus einer vorhandenen
``<video>.track.json``, damit der Text an derselben Stelle steht wie bisher;
sonst die Mitte der Fläche oder ``--anchor u,v``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PyQt6.QtGui import QGuiApplication

import tracking_core as core
from qt_splash import TrackError, load_track, project_path, save_project, sidecar_path


def _pair(text: str) -> tuple[float, float]:
    try:
        x, y = (float(v) for v in text.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError(f"erwartet x,y – nicht {text!r}") from None
    return x, y


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("media", type=Path, help="Video (WebP/GIF) oder PNG-Ordner")
    parser.add_argument("--frame", type=int, required=True, help="Frame, in dem die Ecken gesetzt sind (ab 0)")
    parser.add_argument("--corners", type=_pair, nargs=4, required=True, metavar="X,Y",
                        help="vier Ecken in Pixeln: oben links, oben rechts, unten rechts, unten links")
    parser.add_argument("--anchor", type=_pair, metavar="U,V",
                        help="Anker des Laufzeit-Texts auf der Fläche (0..1); Standard: aus .track.json oder Mitte")
    parser.add_argument("--smoothing", type=int, default=3, help="Glättung über ±N Frames (0 = aus)")
    parser.add_argument("--radius", type=int, default=core.CORNER_RADIUS, help="Größe der Vorlage um jede Ecke")
    parser.add_argument("--search", type=int, default=core.CORNER_SEARCH, help="Suchbereich pro Frame in px")
    parser.add_argument("--out", type=Path, help="Zieldatei, Standard: <video>.splash.json daneben")
    return parser.parse_args(argv)


def anchor_from_track(media: Path, quad, frame: int, size: tuple[int, int], frames: int) -> tuple[float, float] | None:
    """Textanker der bisherigen .track.json in Flächen-Koordinaten – gleiche Stelle wie bisher."""
    path = sidecar_path(media)
    if not path.is_file():
        return None
    try:
        track = load_track(path)
    except TrackError as exc:
        print(f"⚠ {path.name} nicht lesbar, Anker = Mitte: {exc}")
        return None
    if track.frame_count != frames:
        print(f"⚠ {path.name} hat {track.frame_count} statt {frames} Frames, Anker = Mitte")
        return None
    x, y = track.anchor(frame)
    return core.to_surface(quad, (x * size[0], y * size[1]))


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)  # noqa: F841 – QImage braucht Qt

    print(f"Lade {args.media} …")
    stack = core.load_frames(args.media, with_display=False)
    n = len(stack)
    if not 0 <= args.frame < n:
        print(f"✖ --frame {args.frame} liegt außerhalb von 0…{n - 1}")
        return 2
    keyframes = {args.frame: args.corners}

    print(f"Verfolge 4 Ecken über {n} Frames …")
    result = core.track_corners(stack.gray, keyframes, radius=args.radius, search=args.search)
    quads = core.smooth_quads(result.quads, args.smoothing, keyframes)

    anchor = args.anchor
    source = "--anchor"
    if anchor is None:
        anchor = anchor_from_track(args.media, args.corners, args.frame, stack.source_size, n)
        source = f"aus {sidecar_path(args.media).name}" if anchor else "Mitte der Fläche"
    anchor = anchor or (0.5, 0.5)

    project = core.build_project(
        args.media, stack.source_size, quads, keyframes, smoothing=args.smoothing, anchor=anchor
    )
    target = save_project(project, args.out or project_path(args.media))

    worst = result.confidence.min(axis=0)
    unsure = [i for i in range(n) if result.confidence[i].min() < core.LOW_CONFIDENCE]
    print(f"✔ {target}")
    print(f"  Treffer je Ecke (schlechtester Frame): {', '.join(f'{c:.2f}' for c in worst)}")
    if unsure:
        print(f"  ⚠ {len(unsure)} Frames unter {core.LOW_CONFIDENCE}: {unsure[:12]}{' …' if len(unsure) > 12 else ''}")
    print(f"  Anker des Laufzeit-Texts: u={anchor[0]:.3f}, v={anchor[1]:.3f} ({source})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

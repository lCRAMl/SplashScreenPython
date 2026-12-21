"""Vorschau: Text auf die Fläche rechnen und kritische Frames als Bild ausgeben.

    python -m qt_splash.bake.preview assets/splashvid/splash_ChristinaRicci.splash.json
    python -m qt_splash.bake.preview projekt.splash.json --technique print --color "#2a1a0c" --save

Ohne Einstellungen im Projekt nimmt die Vorschau die Vorschläge der Analyse.
``--save`` schreibt die verwendeten Einstellungen (Abschnitte ``text`` und ``look``)
ins Projekt – bis das Splash Studio das übernimmt. Der Text ist ein Beispiel; beim
Build kommen Name, Version, Build-Zeit und Commit aus der Build-Info.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ..project import load_project, save_project
from .analysis import analyse, suggest
from .fonts import FONTS
from .frames import BakeError, surface_crops
from .render import TECHNIQUES, SurfaceRenderer
from .settings import MIN_LEGIBLE_PX, legibility, look, suggested_settings, text_spec, with_settings
from .text import TextContent

TILE = (520, 312)


def critical_frames(analysis, limit: int = 6) -> list[int]:
    """Frames, an denen sich Fehler zuerst zeigen."""
    light = analysis.light.reshape(analysis.frame_count, -1).mean(axis=1)
    candidates = [
        int(np.argmin(analysis.surface_px)),                   # kleinste Fläche: Lesbarkeit
        int(np.argmax(analysis.surface_px)),                   # größte Fläche: Details sichtbar
        int(np.argmax(np.linalg.norm(analysis.motion, axis=1))),  # schnellste Bewegung
        int(np.argmax(analysis.blur_equivalent)),              # unschärfster Frame
        int(np.argmax(light)),                                 # hellster
        int(np.argmin(light)),                                 # dunkelster
    ]
    return sorted(dict.fromkeys(candidates))[:limit]


def _font(size: int) -> ImageFont.ImageFont:
    for name in ("segoeuib.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _tile(rendered, crop, label: str) -> Image.Image:
    image = Image.fromarray(rendered.rgba)
    background = Image.new("RGBA", image.size, (40, 40, 40, 255))
    background.alpha_composite(image)
    quad = crop.local_quad
    cx, cy = quad.mean(axis=0)
    span = (quad[:, 0].max() - quad[:, 0].min()) * 1.25
    ratio = TILE[1] / TILE[0]
    box = (int(cx - span / 2), int(cy - span * ratio / 2), int(cx + span / 2), int(cy + span * ratio / 2))
    tile = background.convert("RGB").crop(box).resize(TILE, Image.LANCZOS)
    draw = ImageDraw.Draw(tile)
    draw.rectangle((0, 0, TILE[0], 24), fill=(0, 0, 0))
    draw.text((6, 3), label, font=_font(16), fill=(255, 255, 255))
    return tile


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", type=Path, help="Splash-Projekt (*.splash.json)")
    parser.add_argument("--media", type=Path, help="Video, Standard: neben dem Projekt laut Projekt")
    parser.add_argument("--frames", help="z. B. 0,25,144; Standard: kritische Frames")
    parser.add_argument("--out", type=Path, help="Bild, Standard: <projekt>.preview.png")
    parser.add_argument("--technique", choices=list(TECHNIQUES))
    parser.add_argument("--color", help="Füllung, Druckfarbe bzw. Folie, z. B. #2a1a0c")
    parser.add_argument("--font", help=f"mitgeliefert: {', '.join(FONTS)} – oder Pfad zu einer .ttf")
    parser.add_argument("--uppercase", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--occlusion", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--name", default="Gallery Downloader")
    parser.add_argument("--version", default="v1.0.0")
    parser.add_argument("--line", action="append", help="Zusatzzeile (mehrfach möglich), Standard: jetzige Uhrzeit")
    parser.add_argument("--link", default="Commit 0000000")
    parser.add_argument("--save", action="store_true", help="verwendete Einstellungen ins Projekt schreiben")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        project = load_project(args.project)
        media = args.media or args.project.with_name(project.media)
        print(f"Lese {media.name} …")
        crops = surface_crops(media, project)
    except (BakeError, ValueError) as exc:
        print(f"✖ {exc}")
        return 2

    analysis = analyse(crops)
    suggestions = suggest(analysis)
    spec_default, look_default = suggested_settings(suggestions)
    spec = text_spec(project) or spec_default
    look_ = look(project) or look_default
    try:
        if args.font:
            spec = replace(spec, font=args.font)
        if args.uppercase is not None:
            spec = replace(spec, uppercase=args.uppercase)
        changes = {k: v for k, v in (("technique", args.technique), ("color", args.color), ("occlusion", args.occlusion)) if v is not None}
        look_ = replace(look_, **changes)
    except ValueError as exc:
        print(f"✖ {exc}")
        return 2

    lines = tuple(args.line) if args.line else (datetime.now().strftime("%Y-%m-%d %H:%M"),)
    content = TextContent(args.name, args.version, lines, args.link)
    try:
        renderer = SurfaceRenderer(analysis, content, spec, look_)
    except ValueError as exc:
        print(f"✖ {exc}")
        return 2
    frames = [int(f) for f in args.frames.split(",")] if args.frames else critical_frames(analysis)

    print(f"Fläche: {suggestions.material}, Seitenverhältnis {analysis.aspect:.2f}")
    print(f"Vorschlag: {TECHNIQUES[suggestions.technique]}, Farbe {suggestions.color}, Schrift {suggestions.font}, "
          f"Licht von {suggestions.light_from:.0f}°, Zone {suggestions.area}")
    for note in suggestions.notes:
        print(f"  Hinweis: {note}")
    print(f"Verwendet: {TECHNIQUES[look_.technique]}, Farbe {look_.color}, Schrift {spec.font}, "
          f"Verdeckung {'an' if look_.occlusion else 'aus'}")
    print(f"Gemessen: Unschärfe {analysis.blur_equivalent.min():.1f}–{analysis.blur_equivalent.max():.1f} px, "
          f"Verschluss {analysis.shutter:.2f}, Rauschen bis {analysis.noise.max() * 255:.1f}/255, Glanz {analysis.gloss:.2f}")
    smallest, frame = legibility(renderer.layout, analysis, renderer.size[1])
    warn = "  ⚠ zu klein" if smallest < MIN_LEGIBLE_PX else ""
    print(f"Lesbarkeit: kleinste Versalhöhe {smallest:.1f} px (Frame {frame}){warn}")
    if not renderer.layout.fits:
        print("  ⚠ Text passt selbst in kleinster Schrift nicht in die Zone")

    tiles = []
    for index in frames:
        crop = crops[index]
        rendered = renderer.render(crop)
        label = (f"Frame {index} · σ {analysis.blur_equivalent[index]:.1f} · "
                 f"Bewegung {np.linalg.norm(analysis.motion[index]):.1f} px"
                 + (f" · verdeckt {rendered.occluded:.0%}" if look_.occlusion else ""))
        tiles.append(_tile(rendered, crop, label))
    cols = min(3, len(tiles))
    sheet = Image.new("RGB", (TILE[0] * cols, TILE[1] * ((len(tiles) + cols - 1) // cols)))
    for k, tile in enumerate(tiles):
        sheet.paste(tile, ((k % cols) * TILE[0], (k // cols) * TILE[1]))
    out = args.out or args.project.with_name(args.project.name.replace(".splash.json", "") + ".preview.png")
    sheet.save(out)
    print(f"✔ Vorschau: {out}")

    if args.save:
        save_project(with_settings(project, spec, look_), args.project)
        print(f"✔ Einstellungen gespeichert: {args.project}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

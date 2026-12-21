"""Overlay für den Build: Text auf die Fläche rechnen und als kleine Animation speichern.

Das Overlay enthält pro Frame nur die Pixel, die die Schrift verändert – deckend,
alles andere durchsichtig. Zur Laufzeit über das unveränderte Video gelegt,
ergibt es exakt das gerechnete Bild; das große Video muss nie neu encodiert werden.

Dateien neben dem Ziel (Namen vom Video abgeleitet)::

    splash.overlay.webp   Animation, so viele Frames wie das Video, feste Größe
    splash.overlay.json   Position je Frame, Fläche der Link-Zeile je Frame,
                          eingebrannter Text, Prüfschlüssel für den Cache

Kommandozeile (z. B. aus AUTOBUILD)::

    python -m qt_splash.bake assets/splashvid/splash.splash.json --out build/assets/splashvid ^
        --name "API Image Generator" --version v2.9.7 --line "2026-12-21 21:01" --link "Commit 68dd390"
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from ..project import SplashProject, load_project
from ..tracking import sidecar_path
from .analysis import analyse
from .frames import BakeError, surface_crops
from .render import SurfaceRenderer
from .settings import look, text_spec
from .text import TextContent

FORMAT = "qt_splash-overlay"
VERSION = 1
RENDER_VERSION = 1              # erhöhen, wenn sich das Rechnen ändert – macht alte Caches ungültig
OVERLAY_SUFFIX = ".overlay.webp"
META_SUFFIX = ".overlay.json"
Progress = Callable[[str, int, int], None]


@dataclass
class OverlayResult:
    overlay: Path
    metadata: Path
    cached: bool               # aus dem Cache bzw. schon aktuell im Ziel
    frames: int
    box: tuple[int, int]       # Größe des Overlays (px)
    seconds: float


def overlay_paths(media: Path, out_dir: Path) -> tuple[Path, Path]:
    """``splash.webp`` → ``<out_dir>/splash.overlay.webp`` und ``splash.overlay.json``."""
    meta = out_dir / sidecar_path(media, suffix=META_SUFFIX).name
    return meta.with_name(meta.name.replace(META_SUFFIX, OVERLAY_SUFFIX)), meta


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    files = sorted(p for p in path.iterdir() if p.is_file()) if path.is_dir() else [path]
    for file in files:
        digest.update(file.name.encode())
        with file.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
    return digest.hexdigest()


def cache_key(project: SplashProject, media: Path, content: TextContent) -> str:
    """Alles, was das Ergebnis beeinflusst: Video, Fläche, Einstellungen, Text, Rechenstand."""
    payload = {
        "render": RENDER_VERSION,
        "media": _file_digest(media),
        "size": list(project.source_size),
        "quads": [[list(p) for p in q] for q in project.surface.quads],
        "text": project.sections.get("text"),
        "look": project.sections.get("look"),
        "content": asdict(content),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _cached(meta: Path, key: str) -> dict | None:
    try:
        data = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    overlay = meta.with_name(data.get("overlay", ""))
    if data.get("format") == FORMAT and data.get("key") == key and overlay.is_file():
        return data
    return None


def bake_overlay(
    project_file: Path,
    content: TextContent,
    out_dir: Path,
    *,
    media: Path | None = None,
    cache_dir: Path | None = None,
    method: int = 4,
    progress: Progress | None = None,
) -> OverlayResult:
    """Rechnet das Overlay für ``content`` und schreibt beide Dateien nach ``out_dir``.

    ``cache_dir``: dort bleiben Ergebnisse über Builds hinweg liegen (der Build-Ordner
    wird oft geleert); bei gleichem Schlüssel wird nur kopiert.
    ``method``: WebP-Aufwand 0–6 (verlustfrei; höher = kleiner, langsamer).

    :raises BakeError: Projekt ohne Einstellungen, Medium passt nicht, Text passt nicht.
    """
    started = time.monotonic()
    project = load_project(project_file)
    spec, look_ = text_spec(project), look(project)
    if spec is None or look_ is None:
        raise BakeError(
            f"{project_file.name} hat keine Text- und Look-Einstellungen – im Splash Studio festlegen "
            "oder vorerst: python -m qt_splash.bake.preview <projekt> --save"
        )
    media = media or project_file.with_name(project.media)
    if not media.exists():
        raise BakeError(f"Medium nicht gefunden: {media}")
    out_dir.mkdir(parents=True, exist_ok=True)
    overlay_file, meta_file = overlay_paths(media, out_dir)

    def report(stage: str, done: int, total: int) -> None:
        if progress is not None:
            progress(stage, done, total)

    report("Prüfen", 0, 1)
    key = cache_key(project, media, content)
    data = _cached(meta_file, key)
    if data is None and cache_dir is not None:
        cached_overlay, cached_meta = overlay_paths(media, cache_dir / key[:16])
        if _cached(cached_meta, key) is not None:
            shutil.copy2(cached_overlay, overlay_file)
            shutil.copy2(cached_meta, meta_file)
            data = _cached(meta_file, key)
    if data is not None:
        return OverlayResult(overlay_file, meta_file, True, data["frame_count"], tuple(data["box"]),
                             time.monotonic() - started)

    report("Lesen", 0, 1)
    crops = surface_crops(media, project)
    n = len(crops)
    report("Analyse", 0, 1)
    analysis = analyse(crops, progress=progress)
    renderer = SurfaceRenderer(analysis, content, spec, look_)
    if not renderer.layout.fits:
        raise BakeError("Der Text passt selbst in kleinster Schrift nicht in die Zone der Fläche")

    patches, boxes, links = [], [], []
    for i, crop in enumerate(crops):
        rendered = renderer.render(crop)
        # nur veränderte, deckende Pixel – am halbtransparenten Rand der Figur nichts doppelt mischen
        changed = np.any(rendered.rgba != crop.rgba, axis=2) & (crop.rgba[..., 3] == 255)
        ys, xs = np.nonzero(changed)
        if len(xs):
            x0, y0, x1, y1 = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
            patch = np.zeros((y1 - y0, x1 - x0, 4), np.uint8)
            patch[..., :3] = rendered.rgba[y0:y1, x0:x1, :3]
            patch[..., 3] = changed[y0:y1, x0:x1] * 255
            ox, oy = crop.origin
            boxes.append((int(ox + x0), int(oy + y0), int(ox + x1), int(oy + y1)))
            patches.append(patch)
        else:
            boxes.append(None)
            patches.append(None)
        links.append(None if rendered.link_quad is None else np.round(rendered.link_quad, 2).tolist())
        report("Rendern", i + 1, n)

    sizes = [(b[2] - b[0], b[3] - b[1]) for b in boxes if b is not None]
    width, height = project.source_size
    box_w = int(max((s[0] for s in sizes), default=1))
    box_h = int(max((s[1] for s in sizes), default=1))
    positions, frames = [], []
    last = (0, 0)
    for box, patch in zip(boxes, patches):
        canvas = np.zeros((box_h, box_w, 4), np.uint8)
        if box is not None:
            # Feste Overlay-Größe; am Bildrand nach innen schieben, damit sie ganz im Frame liegt
            x = min(box[0], width - box_w)
            y = min(box[1], height - box_h)
            canvas[box[1] - y:box[3] - y, box[0] - x:box[2] - x] = patch
            last = (int(x), int(y))
        positions.append(list(last))
        frames.append(Image.fromarray(canvas, "RGBA"))

    meta = {
        "format": FORMAT,
        "version": VERSION,
        "media": media.name,
        "media_size": [width, height],
        "frame_count": n,
        "overlay": overlay_file.name,
        "box": [box_w, box_h],
        "positions": positions,
        "link": links,
        "text": asdict(content),
        "key": key,
    }
    meta_text = json.dumps(meta, ensure_ascii=False, indent=1) + "\n"   # vor dem Schreiben: kein halbes Ergebnis

    report("Encodieren", 0, 1)
    frames[0].save(
        overlay_file, format="WEBP", save_all=True, append_images=frames[1:],
        lossless=True, method=method, duration=40, loop=0,
    )
    meta_file.write_text(meta_text, encoding="utf-8")
    if cache_dir is not None:
        target = cache_dir / key[:16]
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy2(overlay_file, target / overlay_file.name)
        shutil.copy2(meta_file, target / meta_file.name)
    report("Fertig", 1, 1)
    return OverlayResult(overlay_file, meta_file, False, n, (box_w, box_h), time.monotonic() - started)


# ---------------------------------------------------------------------------
# Kommandozeile
# ---------------------------------------------------------------------------

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m qt_splash.bake", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("project", type=Path, help="Splash-Projekt (*.splash.json) mit Text- und Look-Einstellungen")
    parser.add_argument("--out", type=Path, required=True, help="Zielordner für .overlay.webp/.overlay.json")
    parser.add_argument("--name", required=True, help="Programmname")
    parser.add_argument("--version", help="Version (ohne „Version“)")
    parser.add_argument("--version-format", default="Version {version}")
    parser.add_argument("--line", action="append", default=[], help="Zusatzzeile, z. B. Build-Zeit (mehrfach möglich)")
    parser.add_argument("--link", help="Text der Link-Zeile, z. B. „Commit 68dd390“")
    parser.add_argument("--media", type=Path, help="Video, Standard: laut Projekt neben dem Projekt")
    parser.add_argument("--cache", type=Path, help="Cache-Ordner, der Builds überlebt")
    parser.add_argument("--method", type=int, default=4, choices=range(7), help="WebP-Aufwand (verlustfrei)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    content = TextContent(args.name, args.version, tuple(args.line), args.link, args.version_format)
    last_stage = [""]

    def progress(stage: str, done: int, total: int) -> None:
        if stage != last_stage[0]:
            last_stage[0] = stage
            print(f"  {stage} …", flush=True)

    try:
        result = bake_overlay(
            args.project, content, args.out, media=args.media, cache_dir=args.cache, method=args.method, progress=progress
        )
    except (BakeError, ValueError) as exc:
        print(f"✖ Overlay: {exc}")
        return 2
    source = "aus dem Cache" if result.cached else f"gerechnet in {result.seconds:.1f} s"
    print(f"✔ Overlay {result.overlay.name} ({result.frames} Frames, {result.box[0]}×{result.box[1]} px, "
          f"{result.overlay.stat().st_size / 1e6:.1f} MB) {source}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

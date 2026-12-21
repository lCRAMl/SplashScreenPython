import json
from dataclasses import replace

import numpy as np
import pytest

pytest.importorskip("cv2")
Image = pytest.importorskip("PIL.Image")

from qt_splash import save_project  # noqa: E402
from qt_splash.bake import BakeError, SurfaceRenderer, TextContent, analyse, read_frames, surface_crops  # noqa: E402
from qt_splash.bake.overlay import bake_overlay, main, overlay_paths  # noqa: E402
from qt_splash.bake.render import Look  # noqa: E402
from qt_splash.bake.settings import look, text_spec, with_settings  # noqa: E402
from qt_splash.bake.text import TextSpec  # noqa: E402
from test_bake import make_video  # noqa: E402

CONTENT = TextContent("API Image Generator", "v2.9.7", ("2026-12-21 21:01",), "Commit 68dd390")


@pytest.fixture
def project_file(tmp_path):
    path, project, _ = make_video(tmp_path / "plate.webp", n=8)
    project = with_settings(project, TextSpec(font="ebgaramond"), Look(technique="print", color="#20140a"))
    return save_project(project, tmp_path / "plate.splash.json")


def _composite(project_file, meta, overlay_frames):
    """Video + Overlay so, wie die Laufzeit es zeichnen wird (deckende Pixel ersetzen)."""
    media = project_file.with_name(meta["media"])
    w, h = meta["box"]
    result = []
    for i, frame in enumerate(read_frames(media)):
        out = frame.copy()
        x, y = meta["positions"][i]
        region = out[y:y + h, x:x + w]
        mask = overlay_frames[i][..., 3] == 255
        region[mask] = overlay_frames[i][mask]
        result.append(out)
    return result


def _decoded(path):
    with Image.open(path) as image:
        frames = []
        for i in range(image.n_frames):
            image.seek(i)
            frames.append(np.asarray(image.convert("RGBA")))
        return frames


def _expected(project_file, content=CONTENT):
    from qt_splash import load_project

    project = load_project(project_file)
    crops = surface_crops(project_file.with_name(project.media), project)
    renderer = SurfaceRenderer(analyse(crops), content, text_spec(project), look(project))
    frames = []
    for crop, frame in zip(crops, read_frames(project_file.with_name(project.media))):
        r = renderer.render(crop)
        ox, oy = r.origin
        full = frame.copy()
        full[oy:oy + r.rgba.shape[0], ox:ox + r.rgba.shape[1]] = r.rgba
        frames.append(full)
    return frames


def test_overlay_over_video_is_pixel_identical(project_file, tmp_path):
    result = bake_overlay(project_file, CONTENT, tmp_path / "out")
    assert not result.cached
    meta = json.loads(result.metadata.read_text(encoding="utf-8"))
    overlay = _decoded(result.overlay)
    assert len(overlay) == meta["frame_count"] == 8
    assert overlay[0].shape[:2] == (meta["box"][1], meta["box"][0])
    composite = _composite(project_file, meta, overlay)
    for got, want in zip(composite, _expected(project_file)):
        assert np.array_equal(got, want)


def test_qt_reads_the_overlay_like_pillow(qapp, project_file, tmp_path):  # noqa: ARG001
    from PyQt6.QtGui import QImage, QImageReader

    result = bake_overlay(project_file, CONTENT, tmp_path / "out")
    reader = QImageReader(str(result.overlay))
    for expected in _decoded(result.overlay):
        image = reader.read().convertToFormat(QImage.Format.Format_RGBA8888)
        bits = image.constBits()
        bits.setsize(image.sizeInBytes())
        rows = np.frombuffer(bits, np.uint8).reshape(image.height(), image.bytesPerLine())
        got = rows[:, : image.width() * 4].reshape(image.height(), image.width(), 4)
        visible = expected[..., 3] > 0
        assert np.array_equal(got[visible], expected[visible])


def test_metadata_describes_frames_link_and_text(project_file, tmp_path):
    result = bake_overlay(project_file, CONTENT, tmp_path / "out")
    meta = json.loads(result.metadata.read_text(encoding="utf-8"))
    assert meta["format"] == "qt_splash-overlay"
    assert meta["media"] == "plate.webp"
    assert meta["media_size"] == [320, 240]
    assert len(meta["positions"]) == len(meta["link"]) == 8
    assert all(len(quad) == 4 for quad in meta["link"])
    assert meta["text"]["program_name"] == "API Image Generator"
    assert meta["text"]["link_text"] == "Commit 68dd390"
    assert result.metadata.name == "plate.overlay.json" and result.overlay.name == "plate.overlay.webp"


def test_only_changed_pixels_are_opaque(project_file, tmp_path):
    result = bake_overlay(project_file, CONTENT, tmp_path / "out")
    for frame in _decoded(result.overlay):
        alpha = np.unique(frame[..., 3])
        assert set(alpha.tolist()) <= {0, 255}
        assert 0 < (frame[..., 3] == 255).mean() < 0.9


def test_cache_in_target_and_cache_folder(project_file, tmp_path):
    out, cache = tmp_path / "out", tmp_path / "cache"
    first = bake_overlay(project_file, CONTENT, out, cache_dir=cache)
    again = bake_overlay(project_file, CONTENT, out, cache_dir=cache)
    assert not first.cached and again.cached

    for file in out.iterdir():          # Build-Ordner geleert
        file.unlink()
    restored = bake_overlay(project_file, CONTENT, out, cache_dir=cache)
    assert restored.cached and restored.overlay.is_file() and restored.metadata.is_file()

    other_text = bake_overlay(project_file, replace(CONTENT, version="v2.9.8"), out, cache_dir=cache)
    assert not other_text.cached
    meta = json.loads(other_text.metadata.read_text(encoding="utf-8"))
    assert meta["text"]["version"] == "v2.9.8"


def test_changed_look_is_rendered_again(project_file, tmp_path):
    out = tmp_path / "out"
    bake_overlay(project_file, CONTENT, out)
    from qt_splash import load_project

    project = load_project(project_file)
    save_project(with_settings(project, text_spec(project), Look(technique="deboss")), project_file)
    assert not bake_overlay(project_file, CONTENT, out).cached


def test_project_without_settings_is_refused(tmp_path):
    path, project, _ = make_video(tmp_path / "plate.webp", n=4)
    bare = save_project(project, tmp_path / "plate.splash.json")
    with pytest.raises(BakeError, match="preview .* --save"):
        bake_overlay(bare, CONTENT, tmp_path / "out")
    assert not (tmp_path / "out" / "plate.overlay.webp").exists()


def test_text_that_cannot_fit_is_refused(tmp_path):
    path, project, _ = make_video(tmp_path / "plate.webp", n=4)
    tiny = with_settings(project, TextSpec(area=(0.0, 0.0, 0.01, 0.01)), Look())
    with pytest.raises(BakeError, match="passt"):
        bake_overlay(save_project(tiny, tmp_path / "plate.splash.json"), CONTENT, tmp_path / "out")


def test_missing_media_is_reported(project_file, tmp_path):
    project_file.with_name("plate.webp").unlink()
    with pytest.raises(BakeError, match="nicht gefunden"):
        bake_overlay(project_file, CONTENT, tmp_path / "out")


def test_overlay_paths_for_png_folder(tmp_path):
    (tmp_path / "frames").mkdir()
    webp, meta = overlay_paths(tmp_path / "frames", tmp_path / "out")
    assert webp.name == "frames.overlay.webp" and meta.name == "frames.overlay.json"


def test_command_line(project_file, tmp_path, capsys):
    args = [str(project_file), "--out", str(tmp_path / "out"), "--name", "App", "--version", "1.0",
            "--line", "heute", "--link", "Commit abc"]
    assert main(args) == 0
    assert "gerechnet" in capsys.readouterr().out
    assert main(args) == 0
    assert "aus dem Cache" in capsys.readouterr().out


def test_command_line_reports_errors(tmp_path, capsys):
    path, project, _ = make_video(tmp_path / "plate.webp", n=4)
    bare = save_project(project, tmp_path / "plate.splash.json")
    assert main([str(bare), "--out", str(tmp_path / "out"), "--name", "App"]) == 2
    assert "✖ Overlay" in capsys.readouterr().out

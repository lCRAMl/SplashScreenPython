import json
import logging

import numpy as np
import pytest

pytest.importorskip("cv2")
Image = pytest.importorskip("PIL.Image")

from PyQt6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QDesktopServices, QImage, QImageReader  # noqa: E402

from qt_splash import OverlayError, SplashConfig, SplashLink, SplashScreen, load_overlay, overlay_path, save_project  # noqa: E402
from qt_splash.bake import TextContent  # noqa: E402
from qt_splash.bake.overlay import bake_overlay  # noqa: E402
from qt_splash.bake.render import Look  # noqa: E402
from qt_splash.bake.settings import with_settings  # noqa: E402
from qt_splash.bake.text import TextSpec  # noqa: E402
from qt_splash.overlay import OverlayFrames  # noqa: E402
from test_bake import make_video  # noqa: E402

NAME, VERSION, LINES = "API Image Generator", "v2.9.7", ["2026-12-21 21:01"]
LINK = SplashLink("Commit 68dd390", "https://example.com/commit/68dd390")
FAST = SplashConfig(intro_ms=0, settle_ms=0, fade_ms=0)


@pytest.fixture
def baked(qapp, tmp_path):  # noqa: ARG001
    """Video mit Overlay daneben – wie im Build."""
    video, project, quads = make_video(tmp_path / "plate.webp", n=8)
    project = with_settings(project, TextSpec(font="ebgaramond"), Look(technique="print", color="#20140a"))
    project_file = save_project(project, tmp_path / "plate.splash.json")
    content = TextContent(NAME, VERSION, tuple(LINES), LINK.text)
    bake_overlay(project_file, content, tmp_path)
    return video, quads


def _splash(video, **kwargs) -> SplashScreen:
    options = {"version": VERSION, "lines": LINES, "link": LINK, "animation": video, "config": FAST, **kwargs}
    return SplashScreen(NAME, **options)


def _frames(video):
    reader = QImageReader(str(video))
    return [reader.read() for _ in range(8)]


def _rgba(image: QImage) -> np.ndarray:
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    bits = image.constBits()
    bits.setsize(image.sizeInBytes())
    rows = np.frombuffer(bits, np.uint8).reshape(image.height(), image.bytesPerLine())
    return rows[:, : image.width() * 4].reshape(image.height(), image.width(), 4).copy()


def _show_frame(splash: SplashScreen, frames, index: int) -> None:
    splash._source._image = frames[index]
    splash._on_frame_changed(index)


def test_overlay_is_found_and_replaces_runtime_text(qtbot, baked, caplog):
    video, _ = baked
    with caplog.at_level(logging.INFO, logger="qt_splash"):
        splash = _splash(video)
    assert splash._overlay is not None
    assert splash._text._lines == []
    assert "Text aus gerechnetem Overlay" in caplog.text
    splash.close()


def test_painted_splash_is_video_plus_overlay(qtbot, baked):
    video, _ = baked
    meta = json.loads(overlay_path(video).read_text(encoding="utf-8"))
    with Image.open(video.with_name(meta["overlay"])) as overlay_file:
        overlay = []
        for i in range(8):
            overlay_file.seek(i)
            overlay.append(np.asarray(overlay_file.convert("RGBA")))
    splash = _splash(video)
    frames = _frames(video)
    for index in (0, 3, 7):
        _show_frame(splash, frames, index)
        got = _rgba(splash.grab().toImage())
        expected = _rgba(frames[index])
        x, y = meta["positions"][index]
        w, h = meta["box"]
        mask = overlay[index][..., 3] == 255
        expected[y:y + h, x:x + w][mask] = overlay[index][mask]
        assert np.abs(got[..., :3].astype(int) - expected[..., :3].astype(int)).max() <= 1
    splash.close()


def test_stale_overlay_falls_back_to_runtime_text(qtbot, baked, caplog):
    video, _ = baked
    with caplog.at_level(logging.WARNING, logger="qt_splash"):
        splash = _splash(video, version="v2.9.8")
    assert splash._overlay is None
    assert len(splash._text._lines) == 4
    assert "Version im Overlay 'v2.9.7', im Splash 'v2.9.8'" in caplog.text
    splash.close()


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"link": None}, "Link im Overlay"),
        ({"lines": []}, "Zusatzzeilen"),
        ({"config": SplashConfig(intro_ms=0, settle_ms=0, fade_ms=0, version_format="v{version}")}, "Versions-Format"),
    ],
)
def test_every_text_part_is_checked(qtbot, baked, caplog, kwargs, message):
    video, _ = baked
    with caplog.at_level(logging.WARNING, logger="qt_splash"):
        splash = _splash(video, **kwargs)
    assert splash._overlay is None
    assert message in caplog.text
    splash.close()


def test_overlay_can_be_disabled_or_given_explicitly(qtbot, baked, tmp_path, caplog):
    video, _ = baked
    with caplog.at_level(logging.WARNING, logger="qt_splash"):
        off = _splash(video, config=SplashConfig(intro_ms=0, settle_ms=0, fade_ms=0, use_overlay=False))
    assert off._overlay is None and caplog.text == ""
    off.close()

    moved = tmp_path / "anderswo"
    moved.mkdir()
    for file in tmp_path.glob("plate.overlay.*"):
        file.rename(moved / file.name)
    assert _splash(video)._overlay is None                      # nicht mehr neben dem Video
    explicit = _splash(video, overlay=moved / "plate.overlay.json")
    assert explicit._overlay is not None
    explicit.close()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"frame_count": 9, "positions": [[0, 0]] * 9, "link": [None] * 9}, "9 Frames"),
        ({"media_size": [640, 480]}, "640×480"),
        ({"format": "etwas"}, "Keine qt_splash-Overlay-Datei"),
    ],
)
def test_overlay_that_does_not_fit_is_ignored(qtbot, baked, caplog, change, message):
    video, _ = baked
    path = overlay_path(video)
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(change)
    path.write_text(json.dumps(data), encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="qt_splash"):
        splash = _splash(video)
    assert splash._overlay is None
    assert message in caplog.text
    splash.close()


def test_link_on_the_surface_is_clickable(qtbot, baked, monkeypatch):
    video, quads = baked
    opened: list[str] = []
    monkeypatch.setattr(QDesktopServices, "openUrl", staticmethod(lambda url: opened.append(url.toString()) or True))
    splash = _splash(video)
    splash.show_centered()
    qtbot.waitExposed(splash)
    qtbot.waitUntil(lambda: splash.popScale == 1.0)
    splash._source.stop()                    # Frames von Hand weiterschalten
    frames = _frames(video)
    _show_frame(splash, frames, 2)
    before = splash._link_hit_rect()
    _show_frame(splash, frames, 6)
    after = splash._link_hit_rect()
    assert after.center().x() > before.center().x()            # Fläche wandert mit
    quad = splash._overlay.links[6]
    center = QPointF(sum(p[0] for p in quad) / 4, sum(p[1] for p in quad) / 4)
    assert splash._is_over_link(center)
    assert not splash._is_over_link(QPointF(2, 2))

    qtbot.mouseMove(splash, center.toPoint())
    assert splash.cursor().shape() == Qt.CursorShape.PointingHandCursor
    with qtbot.waitSignal(splash.link_activated):
        qtbot.mouseClick(splash, Qt.MouseButton.LeftButton, pos=center.toPoint())
    assert opened == [LINK.url]


def test_link_area_scales_with_the_splash(qtbot, baked):
    video, _ = baked
    full = _splash(video)
    small = _splash(video, config=SplashConfig(intro_ms=0, settle_ms=0, fade_ms=0, size=(160, 120)))
    assert small._overlay is not None
    ratio = small.width() / full.width()
    assert small._link_hit_rect().center().x() == pytest.approx(full._link_hit_rect().center().x() * ratio, abs=2)
    small.grab()                                              # zeichnet skaliert ohne Fehler
    full.close()
    small.close()


def test_status_message_stays_runtime_text(qtbot, baked):
    video, _ = baked
    splash = _splash(video)
    splash.set_message("Lade Einstellungen …")
    assert [item.line.text for item in splash._text._lines] == ["Lade Einstellungen …"]
    splash.set_message("")
    assert splash._text._lines == []
    splash.close()


def test_overlay_frames_follow_the_video_index(qtbot, baked):
    video, _ = baked
    data = load_overlay(overlay_path(video))
    frames = OverlayFrames(data)
    first, fifth = _rgba(frames.frame(0)), _rgba(frames.frame(5))
    assert not np.array_equal(first, fifth)
    assert np.array_equal(_rgba(frames.frame(0)), first)       # zurückspringen liest neu von vorn
    assert np.array_equal(_rgba(frames.frame(8)), first)       # nächster Durchlauf
    cached = OverlayFrames(data, cache_all=True)
    cached.frame(3)
    assert 3 in cached._cache


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"version": 2}, "Version"),
        ({"positions": [[0, 0]]}, "positions"),
        ({"link": "x"}, "link"),
        ({"link": [[[0, 0]]] * 8}, "vier Ecken"),
        ({"text": None}, "text"),
        ({"overlay": "fehlt.webp"}, "fehlt"),
    ],
)
def test_load_overlay_validates(qtbot, baked, change, message):
    video, _ = baked
    path = overlay_path(video)
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(change)
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(OverlayError, match=message):
        load_overlay(path)


def test_overlay_without_video_is_ignored(qtbot, tmp_path):
    splash = SplashScreen(NAME, overlay=tmp_path / "egal.overlay.json", config=FAST)
    assert splash._overlay is None
    splash.close()

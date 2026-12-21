import pytest
from PyQt6.QtCore import QSize

from qt_splash import SourceError, SplashConfig
from qt_splash.sources import (
    MovieSource,
    PngSequenceSource,
    StaticImageSource,
    fit_size,
    open_source,
)


def test_fit_size_keeps_aspect_ratio():
    assert fit_size(QSize(1200, 900), (600, 600)) == QSize(600, 450)
    assert fit_size(QSize(1200, 900), None) == QSize(1200, 900)


def test_static_image(png_file):
    source = open_source(png_file, SplashConfig())
    assert isinstance(source, StaticImageSource)
    assert source.size() == QSize(120, 80)
    assert not source.current_image().isNull()


def test_static_image_scaled_to_config_size(png_file):
    source = open_source(png_file, SplashConfig(size=(60, 60)))
    assert source.size() == QSize(60, 40)
    assert source.current_image().size() == QSize(60, 40)


def test_animated_webp_uses_movie(qtbot, animated_webp):
    source = open_source(animated_webp, SplashConfig(size=(50, 50)))
    assert isinstance(source, MovieSource)
    assert source.frame_count() == 4
    assert source.size() == QSize(50, 25)
    assert source.current_image().size() == QSize(50, 25)

    with qtbot.waitSignal(source.frame_changed, timeout=2000):
        source.start()
    source.stop()


def test_png_sequence_plays_in_natural_order(qtbot, png_sequence):
    source = open_source(png_sequence, SplashConfig(png_fps=100))
    assert isinstance(source, PngSequenceSource)
    assert source.frame_count() == 3
    assert [p.name for p in source._files] == ["frame_1.png", "frame_2.png", "frame_10.png"]

    seen: list[int] = []
    source.frame_changed.connect(seen.append)
    source.start()
    qtbot.waitUntil(lambda: len(seen) >= 4, timeout=3000)
    source.stop()
    assert seen[:4] == [1, 2, 0, 1]  # Index läuft beim Loopen wieder bei 0 los


def test_png_sequence_plays_once_and_stops_at_last_frame(qtbot, png_sequence):
    source = open_source(png_sequence, SplashConfig(png_fps=100, loop_count=1))
    seen: list[int] = []
    source.frame_changed.connect(seen.append)
    with qtbot.waitSignal(source.playback_finished, timeout=3000):
        source.start()
    qtbot.wait(100)
    source.stop()
    assert seen == [1, 2]


def test_png_sequence_loop_count(qtbot, png_sequence):
    source = open_source(png_sequence, SplashConfig(png_fps=100, loop_count=3))
    seen: list[int] = []
    finished: list[bool] = []
    source.frame_changed.connect(seen.append)
    source.playback_finished.connect(lambda: finished.append(True))
    source.start()
    qtbot.waitUntil(lambda: bool(finished), timeout=3000)
    qtbot.wait(100)
    source.stop()
    assert seen == [1, 2, 0, 1, 2, 0, 1, 2]  # 3 Durchläufe à 3 Frames, Frame 0 ist schon da
    assert finished == [True]


@pytest.mark.parametrize("loop_count", [1, 2])
def test_movie_loop_count(qtbot, animated_webp, loop_count):
    # Die Datei selbst loopt endlos (loop=0); loop_count begrenzt trotzdem
    source = open_source(animated_webp, SplashConfig(loop_count=loop_count))
    last_frames: list[int] = []
    finished: list[bool] = []
    source.frame_changed.connect(lambda i: last_frames.append(i) if i == 3 else None)
    source.playback_finished.connect(lambda: finished.append(True))
    source.start()
    qtbot.waitUntil(lambda: bool(finished), timeout=3000)
    qtbot.wait(150)
    source.stop()
    assert len(last_frames) == loop_count
    assert finished == [True]
    assert not source.current_image().isNull()  # letzter Frame bleibt stehen


def test_movie_endless_by_default(qtbot, animated_webp):
    source = open_source(animated_webp, SplashConfig())
    passes: list[int] = []
    source.frame_changed.connect(lambda i: passes.append(i) if i == 3 else None)
    source.playback_finished.connect(lambda: pytest.fail("endlos darf nie fertig melden"))
    source.start()
    qtbot.waitUntil(lambda: len(passes) >= 3, timeout=3000)
    source.stop()


def test_negative_loop_count_is_rejected():
    with pytest.raises(ValueError, match="loop_count"):
        SplashConfig(loop_count=-1)


def test_missing_file(tmp_path):
    with pytest.raises(SourceError, match="nicht gefunden"):
        open_source(tmp_path / "fehlt.webp", SplashConfig())


def test_unreadable_file(qapp, tmp_path):  # noqa: ARG001
    path = tmp_path / "kaputt.webp"
    path.write_bytes(b"kein bild")
    with pytest.raises(SourceError):
        open_source(path, SplashConfig())


def test_empty_folder(tmp_path):
    with pytest.raises(SourceError, match="Keine PNG"):
        open_source(tmp_path, SplashConfig())

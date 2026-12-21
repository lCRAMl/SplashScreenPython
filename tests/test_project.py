import json
import logging
import math

import pytest

from qt_splash import (
    ProjectError,
    SplashProject,
    SplashScreen,
    SurfaceTrack,
    TrackData,
    TrackError,
    load_project,
    load_text_track,
    project_path,
    quad_point,
    save_project,
    save_track,
    sidecar_path,
)
from qt_splash.project import is_convex

SQUARE = ((0.2, 0.4), (0.6, 0.4), (0.6, 0.8), (0.2, 0.8))
PERSPECTIVE = ((0.30, 0.42), (0.71, 0.36), (0.74, 0.62), (0.28, 0.70))


def _project(frame_count: int = 4, anchor=(0.5, 0.5), **sections) -> SplashProject:
    # Fläche wandert pro Frame um 0,05 nach rechts
    quads = tuple(tuple((round(x + 0.05 * i, 6), y) for x, y in SQUARE) for i in range(frame_count))
    return SplashProject(
        media="anim.webp",
        source_size=(100, 50),
        surface=SurfaceTrack(frame_count=frame_count, quads=quads, keyframes={1: quads[1]}, smoothing=2),
        anchor=anchor,
        sections=sections,
    )


# --- Geometrie -------------------------------------------------------------------------

def test_quad_point_hits_the_corners():
    for (u, v), corner in zip([(0, 0), (1, 0), (1, 1), (0, 1)], PERSPECTIVE):
        assert quad_point(PERSPECTIVE, u, v) == pytest.approx(corner)


def test_quad_point_on_a_rectangle_is_linear():
    assert quad_point(SQUARE, 0.5, 0.5) == pytest.approx((0.4, 0.6))
    assert quad_point(SQUARE, 0.25, 1.0) == pytest.approx((0.3, 0.8))


def test_quad_point_matches_opencv():
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    h = cv2.getPerspectiveTransform(np.float32([(0, 0), (1, 0), (1, 1), (0, 1)]), np.float32(PERSPECTIVE))
    for u, v in [(0.5, 0.5), (0.1, 0.9), (0.8, 0.3), (0.5, 0.022)]:
        expected = cv2.perspectiveTransform(np.float32([[(u, v)]]), h)[0, 0]
        assert quad_point(PERSPECTIVE, u, v) == pytest.approx(tuple(expected), abs=1e-6)


@pytest.mark.parametrize(
    ("quad", "convex"),
    [
        (SQUARE, True),
        (SQUARE[::-1], True),                                  # andere Drehrichtung
        (PERSPECTIVE, True),
        (((0, 0), (1, 1), (1, 0), (0, 1)), False),             # überschlagen
        (((0, 0), (1, 0), (2, 0), (0, 1)), False),             # drei Ecken auf einer Linie
    ],
)
def test_is_convex(quad, convex):
    assert is_convex(quad) is convex


# --- Datei ---------------------------------------------------------------------------

def test_roundtrip_keeps_everything(tmp_path):
    project = _project(anchor=(0.48, 0.03), text={"lines": ["Name"]}, editor={"zoom": 2})
    loaded = load_project(save_project(project, tmp_path / "a.splash.json"))
    assert loaded == project
    assert loaded.sections["text"] == {"lines": ["Name"]}


def test_saved_file_has_one_quad_per_line(tmp_path):
    path = save_project(_project(), tmp_path / "a.splash.json")
    lines = path.read_text(encoding="utf-8").splitlines()
    quad_lines = [line for line in lines if "[[" in line]
    assert len(quad_lines) == 4 + 1  # 4 Frames + 1 Keyframe
    assert json.loads(path.read_text(encoding="utf-8"))["format"] == "qt_splash-project"


def test_project_path():
    assert project_path("x/splash.webp").name == "splash.splash.json"
    assert sidecar_path("x/splash.webp").name == "splash.track.json"


def test_project_path_for_png_folder(tmp_path):
    (tmp_path / "frames").mkdir()
    assert project_path(tmp_path / "frames") == tmp_path / "frames.splash.json"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"format": "etwas"}, "Keine qt_splash-Projektdatei"),
        ({"version": 99}, "Version 99"),
        ({"surface": {}}, "surface.quads"),
        ({"surface": {"quads": [[[0, 0], [1, 1], [1, 0], [0, 1]]]}}, "überschlagen"),
        ({"surface": {"quads": [[[0, 0], [1, 0], [1, 1]]]}}, "vier Ecken"),
        ({"surface": {"quads": [[[0, 0], [1, 0], [1, 1], [0, math.inf]]]}}, "ungültige Zahlen"),
        ({"source_size": [0, 10]}, "source_size"),
        ({"anchor": [1]}, "anchor"),
    ],
)
def test_invalid_files_raise(tmp_path, change, message):
    path = save_project(_project(), tmp_path / "a.splash.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(change)
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ProjectError, match=message):
        load_project(path)


def test_broken_and_missing_files_raise(tmp_path):
    path = tmp_path / "kaputt.splash.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(ProjectError, match="kein gültiges JSON"):
        load_project(path)
    with pytest.raises(ProjectError, match="nicht lesbar"):
        load_project(tmp_path / "fehlt.splash.json")
    assert issubclass(ProjectError, TrackError)  # der Splash fängt beide gleich ab


def test_keyframe_outside_the_video_is_rejected():
    with pytest.raises(ProjectError, match="Keyframe 9"):
        SurfaceTrack(frame_count=1, quads=(SQUARE,), keyframes={9: SQUARE})


# --- Laufzeit-Text --------------------------------------------------------------------

def test_text_track_follows_the_surface():
    track = _project(anchor=(0.5, 0.0)).text_track()
    assert track.frame_count == 4
    assert track.anchor(0) == pytest.approx((0.4, 0.4))   # Mitte der Oberkante
    assert track.anchor(3) == pytest.approx((0.55, 0.4))


def test_load_text_track_reads_both_formats(tmp_path):
    project = save_project(_project(), tmp_path / "a.splash.json")
    old = save_track(TrackData(frame_count=2, points=((0.1, 0.2), (0.3, 0.4))), tmp_path / "a.track.json")
    assert load_text_track(project).frame_count == 4
    assert load_text_track(old).anchor(1) == (0.3, 0.4)
    other = tmp_path / "fremd.json"
    other.write_text('{"format": "etwas"}', encoding="utf-8")
    with pytest.raises(TrackError, match="Weder"):
        load_text_track(other)


# --- Integration im SplashScreen --------------------------------------------------------

def test_splash_prefers_project_over_track_file(qtbot, animated_webp, fast_config):
    save_track(TrackData(frame_count=4, points=((0.9, 0.9),) * 4), sidecar_path(animated_webp))
    save_project(_project(anchor=(0.5, 0.5)), project_path(animated_webp))
    splash = SplashScreen("App", animation=animated_webp, config=fast_config)
    assert splash._track is not None
    assert splash._track.anchor(0) == pytest.approx((0.4, 0.6))

    x_first = splash._text_transform().dx()
    splash._on_frame_changed(2)
    assert splash._text_transform().dx() == pytest.approx(x_first + 0.1 * splash.width())
    splash.close()


def test_explicit_project_path(qtbot, animated_webp, tmp_path, fast_config):
    other = save_project(_project(), tmp_path / "woanders.splash.json")
    splash = SplashScreen("App", animation=animated_webp, tracking=other, config=fast_config)
    assert splash._track is not None
    splash.close()


def test_project_with_wrong_frame_count_is_ignored(qtbot, animated_webp, fast_config, caplog):
    save_project(_project(frame_count=6), project_path(animated_webp))
    with caplog.at_level(logging.WARNING, logger="qt_splash"):
        splash = SplashScreen("App", animation=animated_webp, config=fast_config)
    assert splash._track is None
    assert "6 Frames" in caplog.text
    splash.close()


def test_broken_project_is_ignored_with_warning(qtbot, animated_webp, fast_config, caplog):
    project_path(animated_webp).write_text("{", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="qt_splash"):
        splash = SplashScreen("App", animation=animated_webp, config=fast_config)
    assert splash._track is None
    assert "Tracking ignoriert" in caplog.text
    splash.close()

import time

import numpy as np
import pytest

pytest.importorskip("cv2")
pytest.importorskip("scipy")
Image = pytest.importorskip("PIL.Image")

from PyQt6.QtCore import QPointF, Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from qt_splash import TrackData, load_project, project_path, save_project, save_track, sidecar_path  # noqa: E402
from studio.media import find_media  # noqa: E402
from studio.window import MainWindow  # noqa: E402
from test_tracking_core import synthetic_plate_video  # noqa: E402

KEY = 10


@pytest.fixture
def video(tmp_path):
    frames, truth = synthetic_plate_video(n=24)
    images = [Image.fromarray(f).convert("RGBA") for f in frames]
    path = tmp_path / "plate.webp"
    images[0].save(path, save_all=True, append_images=images[1:], duration=40, loop=0, lossless=True)
    return path, truth


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    # Rückfragen im Test nicht blockieren lassen
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Discard)
    win = MainWindow(assets_dir=tmp_path)
    qtbot.addWidget(win)
    win.resize(1200, 800)
    win.show()
    qtbot.waitExposed(win)
    return win


def _open(win: MainWindow, path) -> None:
    win.open_media(path)
    deadline = time.monotonic() + 20
    while win.model.media_path != path and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert win.model.media_path == path


def _click(qtbot, win: MainWindow, point, **kwargs) -> None:
    qtbot.mouseClick(win.view, Qt.MouseButton.LeftButton, pos=win.view.to_view(point).toPoint(), **kwargs)


def _set_corners(qtbot, win: MainWindow, quad, frame: int | None = None) -> None:
    if frame is not None:
        win.model.set_frame(frame)
    for p in quad:
        _click(qtbot, win, tuple(p))


def test_media_list_finds_videos_and_skips_overlays(tmp_path, video):
    (tmp_path / "plate.overlay.webp").write_bytes(b"x")
    frames = tmp_path / "frames"
    frames.mkdir()
    for i in range(3):
        Image.new("RGB", (8, 8)).save(frames / f"f{i}.png")
    found = find_media(tmp_path)
    assert video[0] in found and frames in found
    assert tmp_path / "plate.overlay.webp" not in found


def test_four_clicks_set_a_surface_and_track_it(qtbot, window, video):
    path, truth = video
    _open(window, path)
    _set_corners(qtbot, window, truth[KEY], KEY)
    assert KEY in window.model.keyframes
    assert window.wait_for_tracking()
    quads = window.model.quads()
    # Klicks landen auf ganzen Bildschirm-Pixeln; die Verfolgung selbst ist genauer
    assert np.abs(quads - truth).max() < 2.0
    assert window.model.low_confidence_frames() == []


def test_crossed_corners_are_refused(qtbot, window, video):
    path, truth = video
    _open(window, path)
    messages = []
    window.view.message.connect(messages.append)
    q = truth[0]
    _set_corners(qtbot, window, [q[0], q[2], q[1], q[3]])
    assert window.model.keyframes == {}
    assert "kein gültiges Viereck" in messages[-1]


def test_dragging_a_corner_makes_a_keyframe(qtbot, window, video):
    path, truth = video
    _open(window, path)
    _set_corners(qtbot, window, truth[KEY], KEY)
    window.wait_for_tracking()
    window.model.set_frame(20)
    corner = window.model.quad(20)[1]
    start = window.view.to_view(tuple(corner)).toPoint()
    target = window.view.to_view((float(corner[0]) + 3, float(corner[1]) + 2)).toPoint()
    qtbot.mousePress(window.view, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(window.view, pos=target)
    qtbot.mouseRelease(window.view, Qt.MouseButton.LeftButton, pos=target)
    assert 20 in window.model.keyframes
    assert window.wait_for_tracking()
    assert window.model.quad(20)[1] == pytest.approx(window.view.to_source(QPointF(target)), abs=1e-6)


def test_new_corners_on_a_tracked_frame(qtbot, window, video):
    path, truth = video
    _open(window, path)
    _set_corners(qtbot, window, truth[KEY], KEY)
    window.wait_for_tracking()
    window.model.set_frame(18)
    window.start_new_quad()
    assert window.model.collecting
    _set_corners(qtbot, window, truth[18])
    assert 18 in window.model.keyframes and not window.model.collecting


def test_save_and_reopen_keeps_everything(qtbot, window, video, tmp_path):
    path, truth = video
    _open(window, path)
    _set_corners(qtbot, window, truth[KEY], KEY)
    window.wait_for_tracking()
    window.smooth_slider.setValue(5)
    window.model.set_anchor((0.4, 0.2))
    assert window.save()
    project = load_project(project_path(path))
    assert project.frame_count == 24
    assert project.surface.smoothing == 5
    assert project.anchor == pytest.approx((0.4, 0.2))
    assert np.array(project.surface.keyframes[KEY]) * (320, 240) == pytest.approx(window.model.keyframes[KEY], abs=1e-3)

    # Abschnitte, die das Studio (noch) nicht bearbeitet, bleiben erhalten
    from dataclasses import replace
    save_project(replace(project, sections={**project.sections, "look": {"technique": "print"}}), project_path(path))
    other = MainWindow(assets_dir=tmp_path)
    qtbot.addWidget(other)
    _open(other, path)
    assert KEY in other.model.keyframes
    assert other.model.smoothing == 5 and other.smooth_slider.value() == 5
    assert other.model.anchor == pytest.approx((0.4, 0.2))
    assert other.model.sections["look"] == {"technique": "print"}
    assert other.wait_for_tracking()                       # Treffer-Qualität wird neu bestimmt
    assert other.model.result is not None
    other.model.set_frame(3)
    assert other.save()
    assert load_project(project_path(path)).sections["look"] == {"technique": "print"}


def test_invalid_surface_blocks_saving_and_shows_the_frame(qtbot, window, video, monkeypatch):
    path, truth = video
    _open(window, path)
    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    window.model.set_keyframe(0, truth[0])
    window.wait_for_tracking()
    crossed = truth[12][[0, 2, 1, 3]]                      # Ecken über Kreuz
    window.model.keyframes[12] = crossed
    window.model._smoothed = None
    assert 12 in window.model.invalid_frames()
    assert window.model.confidence(12) == 0.0
    assert not window.save()
    invalid = window.model.invalid_frames()
    assert 12 in invalid                                   # Glättung trägt es in die Nachbarframes
    assert "12" in shown[0]
    assert window.model.current == invalid[0]              # springt zum ersten betroffenen Frame


def test_dragging_a_corner_across_is_undone(qtbot, window, video):
    path, truth = video
    _open(window, path)
    window.model.set_keyframe(0, truth[0])
    messages = []
    window.view.message.connect(messages.append)
    top_left, bottom_right = truth[0][0], truth[0][2]
    beyond = bottom_right + (bottom_right - top_left) * 0.3   # weit über die gegenüberliegende Ecke hinaus
    qtbot.mousePress(window.view, Qt.MouseButton.LeftButton, pos=window.view.to_view(tuple(top_left)).toPoint())
    qtbot.mouseMove(window.view, pos=window.view.to_view(tuple(beyond)).toPoint())
    qtbot.mouseRelease(window.view, Qt.MouseButton.LeftButton, pos=window.view.to_view(tuple(beyond)).toPoint())
    assert window.model.keyframes[0] == pytest.approx(truth[0])
    assert "zurückgesetzt" in messages[-1]


def test_saving_needs_a_surface(qtbot, window, video, monkeypatch):
    path, _ = video
    _open(window, path)
    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    assert not window.save()
    assert "vier Ecken" in shown[0]


def test_text_position_is_taken_over_from_old_track_file(qtbot, window, video):
    path, truth = video
    from qt_splash import quad_point

    quad = [(x / 320, y / 240) for x, y in truth[KEY]]
    x, y = quad_point(quad, 0.5, 0.0)
    save_track(TrackData(frame_count=24, points=((x, y),) * 24), sidecar_path(path))
    _open(window, path)
    window.model.set_frame(KEY)
    window.model.set_keyframe(KEY, truth[KEY])
    assert window.model.anchor == pytest.approx((0.5, 0.0), abs=1e-4)


def test_shift_drag_moves_the_text_anchor(qtbot, window, video):
    path, truth = video
    _open(window, path)
    from qt_splash import quad_point

    window.model.set_keyframe(0, truth[0])
    target = quad_point([tuple(p) for p in truth[0]], 0.5, 0.5)   # Flächenmitte, perspektivisch
    _click(qtbot, window, target, modifier=Qt.KeyboardModifier.ShiftModifier)
    assert window.model.anchor == pytest.approx((0.5, 0.5), abs=0.02)


def test_project_that_does_not_fit_is_not_loaded(qtbot, window, video, monkeypatch):
    path, truth = video
    from qt_splash import SplashProject, SurfaceTrack

    quad = tuple(tuple(p) for p in truth[0] / (320, 240))
    wrong = SplashProject("plate.webp", (320, 240), SurfaceTrack(frame_count=3, quads=(quad,) * 3))
    save_project(wrong, project_path(path))
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warnings.append(a[2]))
    _open(window, path)
    assert window.model.keyframes == {}
    assert "3 Frames" in warnings[0]


def test_delete_and_clear_keyframes(qtbot, window, video, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    path, truth = video
    _open(window, path)
    window.model.set_keyframe(0, truth[0])
    window.model.set_keyframe(5, truth[5])
    window.model.set_frame(5)
    window.delete_keyframe()
    assert list(window.model.keyframes) == [0]
    window._clear_keyframes()
    assert window.model.keyframes == {} and window.model.quads() is None


def test_zoom_keeps_the_point_under_the_mouse(qtbot, window, video):
    path, _ = video
    _open(window, path)
    pos = QPointF(400, 300)
    before = window.view.to_source(pos, clamp=False)
    window.view.zoom_at(3.0, pos)
    assert window.view.to_source(pos, clamp=False) == pytest.approx(before, abs=1e-6)
    assert window.view.to_source(window.view.to_view((100.0, 80.0))) == pytest.approx((100.0, 80.0))
    window.view.fit()
    assert window.view.zoom == 1.0


def test_timeline_and_keyboard_navigation(qtbot, window, video):
    path, truth = video
    _open(window, path)
    qtbot.mouseClick(window.timeline, Qt.MouseButton.LeftButton, pos=QPointF(window.timeline.x_of(7), 30).toPoint())
    assert window.model.current == 7
    window.model.set_keyframe(2, truth[2])
    window.model.set_keyframe(15, truth[15])
    window._jump_keyframe(1)
    assert window.model.current == 15
    window._jump_keyframe(-1)
    assert window.model.current == 2

import numpy as np
import pytest

pytest.importorskip("cv2")
pytest.importorskip("scipy")
Image = pytest.importorskip("PIL.Image")

from PyQt6.QtCore import QPoint, Qt  # noqa: E402

import tracking_core as core  # noqa: E402
import track_editor  # noqa: E402
from qt_splash import SplashScreen, load_track, sidecar_path  # noqa: E402
from test_tracking_core import synthetic_video  # noqa: E402


@pytest.fixture
def moving_webp(qapp, tmp_path):  # noqa: ARG001
    frames, truth = synthetic_video(n=20)
    images = [Image.fromarray(f).convert("RGBA") for f in frames]
    path = tmp_path / "moving.webp"
    images[0].save(path, save_all=True, append_images=images[1:], duration=40, loop=0, lossless=True)
    return path, truth


@pytest.fixture
def editor(qtbot, moving_webp, monkeypatch):
    # Rückfragen (ungespeicherte Änderungen) im Test nicht blockieren lassen
    monkeypatch.setattr(track_editor.MainWindow, "_confirm_discard", lambda self: True)
    window = track_editor.MainWindow()
    qtbot.addWidget(window)
    window.resize(900, 700)
    window.show()
    qtbot.waitExposed(window)
    path, _ = moving_webp
    window._on_loaded(path, core.load_frames(path))
    return window


def _click(qtbot, view, point):
    qtbot.mouseClick(view, Qt.MouseButton.LeftButton, pos=view.to_view(point).toPoint())


def test_click_sets_keyframe_and_tracks(qtbot, editor, moving_webp):
    _, truth = moving_webp
    model = editor.model
    model.set_frame(5)
    _click(qtbot, editor.view, tuple(truth[5]))

    assert 5 in model.keyframes
    assert np.allclose(model.keyframes[5], truth[5], atol=2.0)  # Rundung durch die Anzeige-Skalierung
    assert editor.wait_for_tracking()
    path = model.smoothed()
    assert np.abs(path - truth).max() < 2.5
    assert model.dirty


def test_text_drag_sets_offset(qtbot, editor, moving_webp):
    _, truth = moving_webp
    _click(qtbot, editor.view, tuple(truth[0]))
    editor.text_act.trigger()
    rect = editor.view.text_rect()
    start = rect.center().toPoint()
    qtbot.mousePress(editor.view, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(editor.view, start + QPoint(40, 0))
    qtbot.mouseRelease(editor.view, Qt.MouseButton.LeftButton, pos=start + QPoint(40, 0))
    assert editor.model.offset[0] == pytest.approx(40 / editor.view.image_rect().width(), abs=0.01)
    assert editor.model.offset[1] == pytest.approx(0.0, abs=0.01)


def test_delete_keyframe(qtbot, editor, moving_webp):
    _, truth = moving_webp
    _click(qtbot, editor.view, tuple(truth[0]))
    editor.delete_keyframe()
    assert editor.model.keyframes == {}
    assert editor.model.result is None


def test_save_reopen_and_use_in_splash(qtbot, editor, moving_webp, fast_config):
    path, truth = moving_webp
    model = editor.model
    _click(qtbot, editor.view, tuple(truth[0]))
    model.set_frame(15)
    _click(qtbot, editor.view, tuple(truth[15]))
    model.set_offset((0.05, -0.1))
    editor.name_edit.setText("Mein Programm")

    assert editor.save()
    assert not model.dirty
    track = load_track(sidecar_path(path))
    assert track.frame_count == 20
    w, h = model.frames.source_size
    assert np.abs(np.array(track.points) * (w, h) - truth).max() < 2.5
    assert track.offset == pytest.approx((0.05, -0.1))
    assert set(track.editor["keyframes"]) == {"0", "15"}
    assert track.editor["preview"]["program_name"] == "Mein Programm"

    # Wieder öffnen: Keyframes, Offset und Vorschautext kommen zurück
    reopened = track_editor.MainWindow()
    qtbot.addWidget(reopened)
    reopened._on_loaded(path, core.load_frames(path))
    assert set(reopened.model.keyframes) == {0, 15}
    assert reopened.model.offset == pytest.approx((0.05, -0.1))
    assert reopened.name_edit.text() == "Mein Programm"
    assert reopened.wait_for_tracking()
    assert not reopened.model.dirty

    # Der Splash findet die Datei neben dem Medium
    splash = SplashScreen("Mein Programm", animation=path, config=fast_config)
    assert splash._track is not None
    splash.close()


def test_code_snippet_matches_preview(editor):
    editor.font_spin.setValue(16)
    editor.align_combo.setCurrentIndex(editor.align_combo.findData("center"))
    code = editor.preview.code("moving.track.json")
    assert "font_size_pt=16" in code
    assert "Qt.AlignmentFlag.AlignCenter" in code

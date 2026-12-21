import time

import numpy as np
import pytest

pytest.importorskip("cv2")
pytest.importorskip("scipy")
Image = pytest.importorskip("PIL.Image")

from PyQt6.QtCore import QPointF, Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from qt_splash import load_project, project_path, quad_point, save_project  # noqa: E402
from qt_splash.bake import Look, TextSpec  # noqa: E402
from qt_splash.bake.settings import with_settings  # noqa: E402
from studio.window import MainWindow  # noqa: E402
from test_bake import make_video  # noqa: E402


@pytest.fixture
def plate(tmp_path):
    """Video mit fertiger Fläche im Projekt (ohne Text/Look), wie nach dem Tracking gespeichert."""
    video, project, quads = make_video(tmp_path / "plate.webp", n=8, logo=True)
    save_project(project, project_path(video))
    return video, quads


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Discard)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    win = MainWindow(assets_dir=tmp_path)
    qtbot.addWidget(win)
    win.resize(1300, 850)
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


def _look_tab(win: MainWindow) -> None:
    win.tabs.setCurrentWidget(win.look_panel)
    assert win.wait_for_preview()


def test_look_tab_measures_and_starts_with_suggestions(qtbot, window, plate):
    video, _ = plate
    _open(window, video)
    assert window._analysis is None                      # erst, wenn der Tab offen ist
    _look_tab(window)
    assert window._analysis is not None
    assert window.look_panel.look().technique == "print"  # matte Goldkarte
    assert window.look_panel.spec().area[0] > 0.3        # Zone rechts vom Logo
    assert {"text", "look"} <= set(window.model.sections)
    assert window.model.dirty
    assert window.view.has_preview()
    assert "Versalhöhe" in window.look_panel.check_label.text()
    assert "Vorschlag" in window.look_panel.analysis_label.text()


def test_preview_shows_computed_pixels_on_the_surface(qtbot, window, plate):
    video, _ = plate
    _open(window, video)
    _look_tab(window)
    frame, image, origin = window.view._preview
    assert frame == window.model.current
    crop = window._crops[frame]
    assert origin == crop.origin
    assert (image.width(), image.height()) == (crop.rgba.shape[1], crop.rgba.shape[0])
    with_text = window.view.grab().toImage()
    window.preview_check.setChecked(False)
    without = window.view.grab().toImage()
    assert with_text != without


def test_changing_the_look_updates_project_and_preview(qtbot, window, plate):
    video, _ = plate
    _open(window, video)
    _look_tab(window)
    generation = window._preview_gen
    panel = window.look_panel
    panel.technique.setCurrentIndex(panel.technique.findData("deboss"))
    assert window.model.sections["look"]["technique"] == "deboss"
    assert window.wait_for_preview()
    assert window._preview_gen > generation
    assert window._renderer.look.technique == "deboss"


def test_invalid_colour_is_reported_and_not_stored(qtbot, window, plate):
    video, _ = plate
    _open(window, video)
    _look_tab(window)
    before = window.model.sections["look"]["color"]
    window.look_panel.color.set_text("keine-farbe")
    assert "Ungültige Einstellung" in window.look_panel.check_label.text()
    assert window.model.sections["look"]["color"] == before


def test_zone_corner_can_be_dragged_in_the_image(qtbot, window, plate):
    video, quads = plate
    _open(window, video)
    _look_tab(window)
    window.look_panel.set_area((0.2, 0.2, 0.8, 0.8))
    corners = [tuple(p) for p in quads[0]]
    start = window.view.to_view(quad_point(corners, 0.8, 0.8)).toPoint()
    target = window.view.to_view(quad_point(corners, 0.9, 0.85)).toPoint()
    qtbot.mousePress(window.view, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(window.view, pos=target)
    qtbot.mouseRelease(window.view, Qt.MouseButton.LeftButton, pos=target)
    u0, v0, u1, v1 = window.look_panel.spec().area
    assert (u0, v0) == pytest.approx((0.2, 0.2))
    assert (u1, v1) == pytest.approx((0.9, 0.85), abs=0.02)
    assert window.model.sections["text"]["area"][2] == pytest.approx(u1)
    assert window.model.keyframes == {}                  # Zone ziehen verändert die Fläche nicht


def test_save_and_reopen_keeps_text_look_and_sample(qtbot, window, plate, tmp_path):
    video, _ = plate
    _open(window, video)
    _look_tab(window)
    panel = window.look_panel
    panel.technique.setCurrentIndex(panel.technique.findData("foil"))
    panel.color.set_text("#c8ccd2")
    panel.name_edit.setText("API Image Generator")
    assert window.save()
    project = load_project(project_path(video))
    assert project.sections["look"]["technique"] == "foil"
    assert project.sections["editor"]["preview_text"]["name"] == "API Image Generator"

    other = MainWindow(assets_dir=tmp_path)
    qtbot.addWidget(other)
    _open(other, video)
    assert other.look_panel.look().technique == "foil"
    assert other.look_panel.look().color == "#c8ccd2"
    assert other.look_panel.name_edit.text() == "API Image Generator"
    other.tabs.setCurrentWidget(other.look_panel)
    assert other.wait_for_preview()
    assert other.look_panel.look().technique == "foil"   # gespeicherter Look bleibt, keine Vorschläge drüber
    assert not other.model.dirty


def test_existing_settings_are_not_replaced_by_suggestions(qtbot, window, tmp_path):
    video, project, _ = make_video(tmp_path / "plate.webp", n=8)
    save_project(with_settings(project, TextSpec(font="marcellus"), Look(technique="engrave")), project_path(video))
    _open(window, video)
    _look_tab(window)
    assert window.look_panel.look().technique == "engrave"
    assert window.look_panel.spec().font == "marcellus"
    window.apply_suggestions()                           # nur auf Knopfdruck
    assert window.look_panel.look().technique != "engrave"


def test_surface_change_measures_again(qtbot, window, plate):
    video, quads = plate
    _open(window, video)
    _look_tab(window)
    first = window._analysis
    window.model.set_keyframe(0, quads[0] + 0.5)         # Fläche ändert sich → neu verfolgen und messen
    assert window.wait_for_tracking()
    assert window.wait_for_preview()
    assert window._analysis is not first
    assert window._analysed_version == window.model.surface_version


def test_critical_frame_buttons_jump(qtbot, window, plate):
    video, _ = plate
    _open(window, video)
    _look_tab(window)
    layout = window.look_panel.critical_row
    assert layout.count() >= 1
    button = layout.itemAt(layout.count() - 1).widget()
    frame = int(button.text().split()[1].rstrip(":"))
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert window.model.current == frame


def test_without_complete_surface_the_tab_explains_why(qtbot, window, tmp_path):
    video, _, _ = make_video(tmp_path / "leer.webp", n=6)
    _open(window, video)
    window.tabs.setCurrentWidget(window.look_panel)
    window.wait_for_preview()
    assert "Noch nicht möglich" in window.look_panel.analysis_label.text()
    assert not window.view.has_preview()

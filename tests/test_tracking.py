import json
import logging

import pytest
from PyQt6.QtCore import QPoint, Qt

from qt_splash import SplashConfig, SplashLink, SplashScreen, TrackData, TrackError, load_track, save_track, sidecar_path


def _track(frame_count: int, **kwargs) -> TrackData:
    points = tuple((0.2 + 0.1 * i, 0.5) for i in range(frame_count))
    return TrackData(frame_count=frame_count, points=points, **kwargs)


def test_sidecar_path(tmp_path):
    assert sidecar_path(tmp_path / "splash.webp") == tmp_path / "splash.track.json"
    folder = tmp_path / "frames"
    folder.mkdir()
    assert sidecar_path(folder) == tmp_path / "frames.track.json"


def test_roundtrip_keeps_editor_section(tmp_path):
    track = _track(3, offset=(0.01, -0.02), editor={"radius": 64, "keyframes": {"0": [0.2, 0.5]}})
    loaded = load_track(save_track(track, tmp_path / "a.track.json"))
    assert loaded.frame_count == 3
    assert [c for p in loaded.points for c in p] == pytest.approx([c for p in track.points for c in p])
    assert loaded.offset == pytest.approx((0.01, -0.02))
    assert loaded.editor["radius"] == 64


def test_saved_file_has_one_point_per_line(tmp_path):
    text = save_track(_track(3), tmp_path / "a.track.json").read_text(encoding="utf-8")
    assert "[0.2, 0.5]" in text


def test_anchor_adds_offset_and_wraps():
    track = _track(3, offset=(0.05, 0.1))
    assert track.anchor(1) == pytest.approx((0.35, 0.6))
    assert track.anchor(4) == track.anchor(1)


@pytest.mark.parametrize(
    "content",
    [
        "kein json",
        json.dumps({"format": "etwas-anderes", "version": 1}),
        json.dumps({"format": "qt_splash-track", "version": 99, "frame_count": 1, "points": [[0, 0]]}),
        json.dumps({"format": "qt_splash-track", "version": 1, "frame_count": 2, "points": [[0, 0]]}),
        json.dumps({"format": "qt_splash-track", "version": 1, "frame_count": 1, "points": [[0]]}),
    ],
)
def test_invalid_files_raise(tmp_path, content):
    path = tmp_path / "x.track.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(TrackError):
        load_track(path)


def test_missing_file_raises(tmp_path):
    with pytest.raises(TrackError):
        load_track(tmp_path / "fehlt.track.json")


# --- Integration im SplashScreen ---------------------------------------------


def test_splash_finds_sidecar_and_follows_frames(qtbot, animated_webp, fast_config):
    save_track(_track(4, offset=(0.0, 0.0)), sidecar_path(animated_webp))
    splash = SplashScreen("App", animation=animated_webp, config=fast_config)
    assert splash._track is not None

    x_first = splash._text_transform().dx()
    splash._on_frame_changed(2)
    assert splash._text_transform().dx() == pytest.approx(x_first + 0.2 * splash.width())
    splash.close()


def test_link_hit_area_moves_with_track(qtbot, animated_webp, fast_config, monkeypatch):
    save_track(_track(4), sidecar_path(animated_webp))
    splash = SplashScreen("App", link=SplashLink("Commit", "https://example.com/c"), animation=animated_webp, config=fast_config)
    splash.show_centered()
    qtbot.waitUntil(lambda: splash.popScale == 1.0)
    splash._source.stop()  # Frames von Hand weiterschalten
    splash._on_frame_changed(0)
    before = splash._link_hit_rect()
    splash._on_frame_changed(1)
    after = splash._link_hit_rect()
    assert after.center().x() > before.center().x()

    monkeypatch.setattr("PyQt6.QtGui.QDesktopServices.openUrl", staticmethod(lambda url: True))
    with qtbot.waitSignal(splash.link_activated):
        qtbot.mouseClick(splash, Qt.MouseButton.LeftButton, pos=QPoint(after.center().toPoint()))


def test_explicit_tracking_path(qtbot, animated_webp, tmp_path, fast_config):
    other = save_track(_track(4), tmp_path / "anders.json")
    splash = SplashScreen("App", animation=animated_webp, tracking=other, config=fast_config)
    assert splash._track is not None
    splash.close()


def test_follow_tracking_can_be_disabled(qtbot, animated_webp):
    save_track(_track(4), sidecar_path(animated_webp))
    config = SplashConfig(intro_ms=0, settle_ms=0, fade_ms=0, follow_tracking=False)
    splash = SplashScreen("App", animation=animated_webp, config=config)
    assert splash._track is None
    splash.close()


def test_frame_count_mismatch_is_ignored(qtbot, animated_webp, fast_config, caplog):
    save_track(_track(7), sidecar_path(animated_webp))
    with caplog.at_level(logging.WARNING, logger="qt_splash"):
        splash = SplashScreen("App", animation=animated_webp, config=fast_config)
    assert splash._track is None
    assert "7 Frames" in caplog.text
    splash.close()


def test_without_sidecar_text_stays_static(qtbot, animated_webp, fast_config, caplog):
    with caplog.at_level(logging.WARNING, logger="qt_splash"):
        splash = SplashScreen("App", animation=animated_webp, config=fast_config)
    assert splash._track is None
    assert caplog.text == ""
    splash.close()

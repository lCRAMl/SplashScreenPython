from pathlib import Path

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QGuiApplication

import demo
from qt_splash import SplashConfig, TrackData, save_track


@pytest.fixture
def window(qtbot, tmp_path):
    win = demo.DemoWindow(assets_dir=tmp_path)
    qtbot.addWidget(win)
    return win


def _fast(win: demo.DemoWindow) -> None:
    for spin in (win.intro_ms, win.settle_ms, win.fade_ms):
        spin.setValue(0)


# ------------------------------------------------------------- Config-Code

def test_config_code_for_defaults():
    assert demo.config_code(SplashConfig()) == "SplashConfig()"


def test_config_code_lists_only_changes_and_round_trips():
    config = SplashConfig(
        loop_count=1,
        close_when_done=True,
        size=(400, 300),
        text_position=(0.5, 0.25),
        text_alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
        text_color="#112233",
        font_family="Aptos",
    )
    code = demo.config_code(config)
    assert code.splitlines()[0] == "SplashConfig("
    assert "    loop_count=1," in code
    assert "    text_alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom," in code
    assert '    font_family="Aptos",' in code
    assert "intro_ms" not in code
    assert eval(code, {"SplashConfig": SplashConfig, "Qt": Qt}) == config  # noqa: S307


# ------------------------------------------------------------------ Medien

def test_find_media(tmp_path, png_sequence, png_file):
    (tmp_path / "videos").mkdir()
    (tmp_path / "videos" / "a.webp").write_bytes(b"x")
    (tmp_path / "videos" / "a.track.json").write_text("{}")
    (tmp_path / "notes.txt").write_text("x")
    found = demo.find_media(tmp_path)
    assert found == [png_sequence, png_file, tmp_path / "videos" / "a.webp"]


def test_describe_animation_reads_durations(animated_webp):
    quick = demo.describe_media(animated_webp)
    assert quick.kind == "Animation (WEBP)"
    assert (quick.width, quick.height, quick.frames) == (100, 50, 4)
    assert quick.duration_ms is None

    full = demo.describe_media(animated_webp, read_delays=True)
    assert full.duration_ms == 80
    assert full.file_loop is not None


def test_describe_static_sequence_and_missing(png_file, png_sequence, tmp_path):
    static = demo.describe_media(png_file)
    assert static.kind == "Standbild (PNG)"
    assert not static.animated
    sequence = demo.describe_media(png_sequence)
    assert sequence.kind == "PNG-Sequenz (Ordner)"
    assert sequence.frames == 3
    assert demo.describe_media(tmp_path / "fehlt.webp").error == "Datei nicht gefunden"


def test_describe_can_be_stopped(animated_webp):
    assert demo.describe_media(animated_webp, read_delays=True, should_stop=lambda: True) is None


def test_info_rows_follow_config(animated_webp):
    info = demo.describe_media(animated_webp, read_delays=True)
    rows = demo.media_info_rows(info, SplashConfig(loop_count=2, speed_percent=200))
    assert rows["duration"].startswith("0,04 s pro Durchlauf")
    assert rows["duration"].endswith("(bei 200 %)")
    assert rows["passes"].startswith("2 × 0,04 s = 0,08 s, dann bleibt der letzte Frame")

    rows = demo.media_info_rows(info, SplashConfig(loop_count=1, close_when_done=True, size=(50, 50)))
    assert "dann schließen" in rows["passes"]
    assert rows["resolution"] == "100×50 px → angezeigt 50×25 px"
    assert demo.media_info_rows(info, SplashConfig())["passes"].startswith("endlos")


def test_tracking_text(animated_webp):
    assert demo.tracking_text(animated_webp, "", 4, True) == "keine anim.track.json → Text steht fest"
    assert demo.tracking_text(animated_webp, "", 4, False) == "aus (follow_tracking=False)"
    save_track(TrackData(4, ((0.5, 0.5),) * 4), animated_webp.with_suffix(".track.json"))
    assert demo.tracking_text(animated_webp, "", 4, True).endswith("✓ Text folgt dem Punkt")
    assert "wird ignoriert" in demo.tracking_text(animated_webp, "", 5, True)


# ------------------------------------------------------------------ Fenster

def test_window_defaults_match_splash_config(window):
    assert window.current_config() == SplashConfig()
    window.copy_config_code()
    assert QGuiApplication.clipboard().text() == "SplashConfig()"


def test_reset_restores_defaults(window):
    window.loop_count.setValue(3)
    window.text_color.setText("red")
    window.size_check.setChecked(True)
    window.reset_settings()
    assert window.current_config() == SplashConfig()


def test_command_line_sets_start_values(window, animated_webp):
    args = demo.parse_args([
        str(animated_webp), "--loop-count", "1", "--close-when-done",
        "--auto-close", "3000", "--message", "--no-host",
    ])
    window.apply_args(args)
    cfg = window.current_config()
    assert (cfg.loop_count, cfg.close_when_done, cfg.auto_close_ms) == (1, True, 3000)
    assert window.simulate_check.isChecked()
    assert demo.DISPLAY_MODES[window.display_mode.currentIndex()][1] == "screen"
    assert window.selected_media() == animated_webp


def test_info_panel_gets_duration_in_background(qtbot, window, animated_webp):
    window.select_media(animated_webp)
    assert window._info["frames"].text() == "4"
    qtbot.waitUntil(lambda: window._info["duration"].text().startswith("0,08 s"), timeout=5000)
    window.loop_count.setValue(2)
    assert window._info["passes"].text().startswith("2 × 0,08 s = 0,16 s")


def test_show_plays_once_and_closes(qtbot, window, animated_webp):
    _fast(window)
    window.select_media(animated_webp)
    window.loop_count.setValue(1)
    window.close_when_done.setChecked(True)
    window.show_splash()
    assert window.finish_btn.isEnabled()
    qtbot.waitUntil(lambda: window._splash is None, timeout=5000)

    log = window.log_edit.toPlainText()
    assert "Splash gezeigt: anim.webp" in log
    assert "Alle Durchläufe gespielt (loop_count=1)" in log
    assert log.index("Alle Durchläufe gespielt") < log.index("Splash geschlossen")
    assert not window.finish_btn.isEnabled()


def test_show_again_replaces_open_splash(qtbot, window, png_file):
    _fast(window)
    window.select_media(png_file)
    window.show_splash()
    first = window._splash
    window.show_splash()
    assert window._splash is not None and window._splash is not first
    window.finish_splash()
    qtbot.waitUntil(lambda: window._splash is None, timeout=3000)


def test_invalid_setting_is_reported(window):
    window.text_color.setText("keine-farbe")
    window.show_splash()
    assert window._splash is None
    assert "Ungültige Einstellung: text_color ist keine gültige Farbe" in window.log_edit.toPlainText()


def test_library_warnings_reach_the_log(qtbot, window, tmp_path):
    _fast(window)
    window.select_media(Path(tmp_path / "fehlt.webp"))
    window.show_splash()
    assert "Splash zeigt nur Text" in window.log_edit.toPlainText()
    window._splash.close()

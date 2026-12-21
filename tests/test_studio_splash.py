"""Tab „Splash“ im Splash Studio – und die Hilfen, die früher in examples/demo.py lagen."""

import time

import pytest

pytest.importorskip("cv2")
pytest.importorskip("scipy")
pytest.importorskip("PIL.Image")

from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtGui import QGuiApplication  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import splash_studio  # noqa: E402
from qt_splash import SplashConfig, load_project, project_path, save_project  # noqa: E402
from qt_splash.bake import Look, TextSpec  # noqa: E402
from qt_splash.bake.settings import with_settings  # noqa: E402
from qt_splash.buildinfo import GitInfo  # noqa: E402
from studio import splash_panel as sp  # noqa: E402
from studio.window import MainWindow  # noqa: E402
from test_bake import make_video  # noqa: E402


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Discard)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    win = MainWindow(assets_dir=tmp_path, work_dir=tmp_path / "work")
    qtbot.addWidget(win)
    win.resize(1300, 850)
    win.show()
    qtbot.waitExposed(win)
    panel = win.splash_panel
    for spin in (panel.intro_ms, panel.settle_ms, panel.fade_ms):
        spin.setValue(0)
    panel.link_url.setText("https://example.com/commit/0000000")   # ohne git im Test
    return win


@pytest.fixture
def plate(tmp_path):
    """Video mit Fläche und Text-/Look-Einstellungen im Projekt – bereit für den Testlauf."""
    video, project, _ = make_video(tmp_path / "plate.webp", n=6, logo=True)
    save_project(with_settings(project, TextSpec(), Look(technique="print", color="#2a1a0c")), project_path(video))
    return video


def _open(win: MainWindow, path) -> None:
    win.open_media(path)
    deadline = time.monotonic() + 20
    while win.model.media_path != path and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert win.model.media_path == path


def _log(win: MainWindow) -> str:
    return win.splash_panel.log_edit.toPlainText()


# ------------------------------------------------------------- Config-Code

def test_config_code_for_defaults():
    assert sp.config_code(SplashConfig()) == "SplashConfig()"


def test_config_code_lists_only_changes_and_round_trips():
    config = SplashConfig(
        loop_count=1,
        close_when_done=True,
        size=(400, 300),
        text_position=(0.5, 0.25),
        text_alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
        text_color="#112233",
        font_family="Aptos",
        use_overlay=False,
    )
    code = sp.config_code(config)
    assert code.splitlines()[0] == "SplashConfig("
    assert "    loop_count=1," in code
    assert "    text_alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom," in code
    assert '    font_family="Aptos",' in code
    assert "intro_ms" not in code
    assert eval(code, {"SplashConfig": SplashConfig, "Qt": Qt}) == config  # noqa: S307


# ------------------------------------------------------------------ Medien

def test_describe_animation_reads_durations(animated_webp):
    quick = sp.describe_media(animated_webp)
    assert quick.kind == "Animation (WEBP)"
    assert (quick.width, quick.height, quick.frames) == (100, 50, 4)
    assert quick.duration_ms is None

    full = sp.describe_media(animated_webp, read_delays=True)
    assert full.duration_ms == 80
    assert full.file_loop is not None


def test_describe_static_sequence_and_missing(png_file, png_sequence, tmp_path):
    static = sp.describe_media(png_file)
    assert static.kind == "Standbild (PNG)"
    assert not static.animated
    sequence = sp.describe_media(png_sequence)
    assert sequence.kind == "PNG-Sequenz (Ordner)"
    assert sequence.frames == 3
    assert sp.describe_media(tmp_path / "fehlt.webp").error == "Datei nicht gefunden"


def test_describe_can_be_stopped(animated_webp):
    assert sp.describe_media(animated_webp, read_delays=True, should_stop=lambda: True) is None


def test_info_rows_follow_config(animated_webp):
    info = sp.describe_media(animated_webp, read_delays=True)
    rows = sp.media_info_rows(info, SplashConfig(loop_count=2, speed_percent=200))
    assert rows["duration"].startswith("0,04 s pro Durchlauf")
    assert rows["duration"].endswith("(bei 200 %)")
    assert rows["passes"].startswith("2 × 0,04 s = 0,08 s, dann bleibt der letzte Frame")

    rows = sp.media_info_rows(info, SplashConfig(loop_count=1, close_when_done=True, size=(50, 50)))
    assert "dann schließen" in rows["passes"]
    assert rows["resolution"] == "100×50 px → angezeigt 50×25 px"
    assert sp.media_info_rows(info, SplashConfig())["passes"].startswith("endlos")


# ----------------------------------------------------------- Einstellungen

def test_panel_defaults_match_splash_config(window):
    panel = window.splash_panel
    panel.reset_settings()
    assert panel.current_config() == SplashConfig()
    panel.copy_config_code()
    assert QGuiApplication.clipboard().text() == "SplashConfig()"


def test_reset_restores_defaults_but_keeps_text(window):
    panel = window.splash_panel
    panel.loop_count.setValue(3)
    panel.text_color.set_text("red")
    panel.size_check.setChecked(True)
    panel.use_overlay.setChecked(False)
    panel.sample_text.name_edit.setText("Mein Programm")
    panel.reset_settings()
    assert panel.current_config() == SplashConfig()
    assert panel.sample_text.name_edit.text() == "Mein Programm"


def test_command_line_sets_start_values(window, animated_webp):
    args = splash_studio.parse_args([
        str(animated_webp), "--loop-count", "1", "--close-when-done",
        "--auto-close", "3000", "--message", "--no-host", "--show",
    ])
    splash_studio.apply_args(window, args)
    panel = window.splash_panel
    cfg = panel.current_config()
    assert (cfg.loop_count, cfg.close_when_done, cfg.auto_close_ms) == (1, True, 3000)
    assert panel.simulate_check.isChecked()
    assert sp.DISPLAY_MODES[panel.display_mode.currentIndex()][1] == "screen"
    assert window.show_after_load and window.tabs.currentWidget() is panel


def test_text_is_the_same_in_both_tabs(window, plate):
    _open(window, plate)
    window.look_panel.name_edit.setText("API Image Generator")
    assert window.splash_panel.sample_text.name_edit.text() == "API Image Generator"
    window.splash_panel.sample_text.version_edit.setText("v2.9.7")
    assert window.look_panel.version_edit.text() == "v2.9.7"
    assert window.model.preview_text["name"] == "API Image Generator"
    assert window.model.preview_text["version"] == "v2.9.7"
    assert window.current_content().version_format == "Version {version}"
    window.splash_panel.version_format.setText("v{version}")
    assert window.current_content().entries()[1] == ("vv2.9.7", "body")


def test_broken_version_format_is_reported(window):
    window.splash_panel.version_format.setText("Version {versio}")
    with pytest.raises(ValueError, match="Versions-Format"):
        window.current_content()


def test_fill_from_git(window, monkeypatch):
    info = GitInfo("abcdef1234567890", "abcdef1", "abcdef1", False, True, "https://github.com/me/app")
    monkeypatch.setattr(sp, "detect", lambda folder: info)
    window.splash_panel.fill_from_git()
    assert window.splash_panel.sample_text.link_edit.text() == "Commit abcdef1"
    assert window.splash_panel.link_url.text() == "https://github.com/me/app/commit/abcdef1234567890"
    assert window.look_panel.link_edit.text() == "Commit abcdef1"        # auch im Tab „Text & Look“


def test_link_without_url_needs_git(window, monkeypatch):
    monkeypatch.setattr(sp, "detect", lambda folder: None)
    window.splash_panel.link_url.setText("")
    assert window.splash_panel.show_splash(None) is None
    assert "Link-URL fehlt" in _log(window)


# ------------------------------------------------------------------ Splash

def test_info_panel_gets_duration_in_background(qtbot, window, animated_webp):
    panel = window.splash_panel
    panel.set_media(animated_webp)
    assert panel._info["frames"].text() == "4"
    qtbot.waitUntil(lambda: panel._info["duration"].text().startswith("0,08 s"), timeout=5000)
    panel.loop_count.setValue(2)
    assert panel._info["passes"].text().startswith("2 × 0,08 s = 0,16 s")


def test_show_plays_once_and_closes(qtbot, window, animated_webp):
    _open(window, animated_webp)
    panel = window.splash_panel
    panel.loop_count.setValue(1)
    panel.close_when_done.setChecked(True)
    window.show_splash()
    assert panel.finish_btn.isEnabled()
    qtbot.waitUntil(lambda: panel.splash is None, timeout=5000)

    log = _log(window)
    assert "Splash gezeigt (Laufzeit-Text): anim.webp" in log
    assert "Alle Durchläufe gespielt (loop_count=1)" in log
    assert log.index("Alle Durchläufe gespielt") < log.index("Splash geschlossen")
    assert not panel.finish_btn.isEnabled()


def test_show_again_replaces_open_splash(qtbot, window, png_file):
    panel = window.splash_panel
    first = panel.show_splash(png_file)
    second = panel.show_splash(png_file)
    assert first is not None and second is not None and panel.splash is second
    panel.finish_splash()
    qtbot.waitUntil(lambda: panel.splash is None, timeout=3000)


def test_invalid_setting_is_reported(window, png_file):
    window.splash_panel.text_color.set_text("keine-farbe")
    assert window.splash_panel.show_splash(png_file) is None
    assert "Ungültige Einstellung: text_color ist keine gültige Farbe" in _log(window)


def test_library_warnings_reach_the_log(window, tmp_path):
    splash = window.splash_panel.show_splash(tmp_path / "fehlt.webp")
    assert "Splash zeigt nur Text" in _log(window)
    splash.close()


def test_runtime_splash_follows_the_unsaved_surface(qtbot, window, plate):
    _open(window, plate)
    assert "folgt der Fläche" in window.splash_panel._info["text"].text()
    window.model.set_anchor((0.25, 0.75))                 # ungespeichert
    window.show_splash()
    splash = window.splash_panel.splash
    assert splash is not None and splash._track is not None and splash._overlay is None
    work_project = load_project(window.work_dir(plate) / project_path(plate).name)
    assert work_project.anchor == pytest.approx((0.25, 0.75))
    assert load_project(project_path(plate)).anchor != pytest.approx((0.25, 0.75))   # Datei neben dem Video bleibt
    splash.close()


# ---------------------------------------------------------------- Testlauf

def test_test_run_bakes_overlay_and_shows_it(qtbot, window, plate):
    _open(window, plate)
    window.look_panel.name_edit.setText("API Image Generator")
    window.test_run()
    assert window.wait_for_bake()
    splash = window.splash_panel.splash
    assert splash is not None
    assert splash._overlay is not None                     # eingebrannter Text passt zum gezeigten
    assert splash._overlay.text.program_name == "API Image Generator"
    log = _log(window)
    assert "Splash gezeigt (wie AUTOBUILD): plate.webp" in log
    assert "Text aus gerechnetem Overlay" in log
    assert "gerechnet in" in log
    folder = window.work_dir(plate)
    assert (folder / "plate.overlay.webp").is_file() and (folder / "plate.overlay.json").is_file()
    assert not (plate.parent / "plate.overlay.json").exists()        # nie neben das Video

    window.test_run()                                      # gleicher Stand → aus dem Cache
    assert window.wait_for_bake()
    assert "aus dem Cache" in _log(window)
    window.splash_panel.close_splash()


def test_test_run_needs_text_and_look(window, tmp_path):
    video, project, _ = make_video(tmp_path / "ohne.webp", n=6)
    save_project(project, project_path(video))
    _open(window, video)
    window.test_run()
    assert not window.bake_running()
    assert "Schrift und Look fehlen" in _log(window)


def test_test_run_needs_a_surface(window, animated_webp):
    _open(window, animated_webp)
    window.test_run()
    assert not window.bake_running()
    assert "Testlauf nicht möglich" in _log(window)

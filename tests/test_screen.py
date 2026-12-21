import logging

import pytest
from PyQt6.QtCore import QPoint, QSize, Qt
from PyQt6.QtGui import QDesktopServices

from qt_splash import SplashLink, SplashScreen
from qt_splash.config import SplashConfig

LINK = SplashLink("Commit 665907e", "https://github.com/lCRAMl/App/commit/665907e")


@pytest.fixture
def opened_urls(monkeypatch):
    urls: list[str] = []

    def fake_open(url):
        urls.append(url.toString())
        return True

    monkeypatch.setattr(QDesktopServices, "openUrl", staticmethod(fake_open))
    return urls


def _show(qtbot, splash: SplashScreen) -> SplashScreen:
    splash.show_centered()
    qtbot.waitExposed(splash)
    qtbot.waitUntil(lambda: splash.popScale == 1.0 and splash.windowOpacity() == 1.0)
    return splash


def _link_center(splash: SplashScreen) -> QPoint:
    rect = splash._link_hit_rect()
    assert rect is not None
    return rect.center().toPoint()


def test_size_follows_media(qtbot, png_file, fast_config):
    splash = SplashScreen("App", animation=png_file, config=fast_config)
    assert splash.size() == QSize(120, 80)
    splash.close()


def test_missing_media_shows_text_only(qtbot, tmp_path, fast_config, caplog):
    with caplog.at_level(logging.WARNING, logger="qt_splash"):
        splash = SplashScreen("App", animation=tmp_path / "fehlt.webp", config=fast_config)
    assert splash._source is None
    assert "nur Text" in caplog.text
    splash.close()


def test_text_lines(qtbot, fast_config):
    splash = SplashScreen("App", version="1.2", lines=["© 2026"], link=LINK, config=fast_config)
    texts = [item.line.text for item in splash._text._lines]
    assert texts == ["App", "Version 1.2", "© 2026", "Commit 665907e"]

    splash.set_message("Lade …")
    assert splash._text._lines[-1].line.text == "Lade …"
    splash.close()


def test_click_on_link_opens_url_and_closes(qtbot, fast_config, opened_urls):
    splash = _show(qtbot, SplashScreen("App", link=LINK, config=fast_config))
    with qtbot.waitSignal(splash.link_activated) as activated, qtbot.waitSignal(splash.closed):
        qtbot.mouseClick(splash, Qt.MouseButton.LeftButton, pos=_link_center(splash))
    assert activated.args == [LINK.url]
    assert opened_urls == [LINK.url]


def test_link_without_open_and_close(qtbot, opened_urls):
    config = SplashConfig(intro_ms=0, settle_ms=0, fade_ms=0, open_links=False, close_on_link=False)
    splash = _show(qtbot, SplashScreen("App", link=LINK, config=config))
    with qtbot.waitSignal(splash.link_activated):
        qtbot.mouseClick(splash, Qt.MouseButton.LeftButton, pos=_link_center(splash))
    assert opened_urls == []
    assert splash.isVisible()
    splash.close()


def test_click_outside_link_closes_without_opening(qtbot, fast_config, opened_urls):
    splash = _show(qtbot, SplashScreen("App", link=LINK, config=fast_config))
    with qtbot.waitSignal(splash.closed):
        qtbot.mouseClick(splash, Qt.MouseButton.LeftButton, pos=QPoint(2, 2))
    assert opened_urls == []


def test_hover_over_link_changes_cursor(qtbot, fast_config):
    splash = _show(qtbot, SplashScreen("App", link=LINK, config=fast_config))
    qtbot.mouseMove(splash, _link_center(splash))
    qtbot.waitUntil(lambda: splash._link_hovered)
    assert splash.cursor().shape() == Qt.CursorShape.PointingHandCursor
    splash.close()


def test_auto_close_emits_closed_once(qtbot):
    config = SplashConfig(intro_ms=0, settle_ms=0, fade_ms=0, auto_close_ms=50)
    splash = SplashScreen("App", config=config)
    emitted: list[bool] = []
    splash.closed.connect(lambda: emitted.append(True))
    with qtbot.waitSignal(splash.closed, timeout=2000):
        splash.show_centered()
    qtbot.wait(50)
    assert emitted == [True]


def test_close_when_done_closes_after_last_pass(qtbot, animated_webp):
    config = SplashConfig(intro_ms=0, settle_ms=0, fade_ms=0, loop_count=2, close_when_done=True)
    splash = SplashScreen("App", animation=animated_webp, config=config)
    order: list[str] = []
    splash.playback_finished.connect(lambda: order.append("fertig"))
    splash.closed.connect(lambda: order.append("zu"))
    with qtbot.waitSignal(splash.closed, timeout=3000):
        splash.show_centered()
    assert order == ["fertig", "zu"]


def test_without_close_when_done_last_frame_stays(qtbot, animated_webp):
    config = SplashConfig(intro_ms=0, settle_ms=0, fade_ms=0, loop_count=1)
    splash = SplashScreen("App", animation=animated_webp, config=config)
    with qtbot.waitSignal(splash.playback_finished, timeout=3000):
        splash.show_centered()
    qtbot.wait(150)
    assert splash.isVisible()
    assert splash._frame_index == 3
    splash.close()


def test_finish_before_show_closes_immediately(qtbot, fast_config):
    splash = SplashScreen("App", config=fast_config)
    with qtbot.waitSignal(splash.closed, timeout=500):
        splash.finish()
    splash.finish()  # zweiter Aufruf ist harmlos


def test_link_scales_with_pop_animation(qtbot, fast_config):
    splash = _show(qtbot, SplashScreen("App", link=LINK, config=fast_config))
    full = splash._link_hit_rect()
    splash.popScale = 0.5
    half = splash._link_hit_rect()
    assert half.width() == pytest.approx(full.width() / 2)
    splash.close()

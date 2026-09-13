import pytest

from qt_splash import SplashConfig, SplashLink


@pytest.mark.parametrize("url", ["https://github.com/a/b/commit/1", "http://example.com"])
def test_link_accepts_http_urls(url):
    assert SplashLink("Commit 1", url).url == url


@pytest.mark.parametrize(
    "url", ["javascript:alert(1)", "file:///C:/Windows", "ftp://example.com", "https://", "github.com/a/b"]
)
def test_link_rejects_other_urls(url):
    with pytest.raises(ValueError):
        SplashLink("Commit 1", url)


def test_link_rejects_empty_text():
    with pytest.raises(ValueError):
        SplashLink("  ", "https://example.com")


def test_config_defaults_are_valid():
    config = SplashConfig()
    assert config.cache_all_frames is False
    assert config.size is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"intro_ms": -1},
        {"start_scale": 0},
        {"size": (0, 100)},
        {"speed_percent": 0},
        {"png_fps": 0},
        {"auto_close_ms": -5},
        {"font_size_pt": 0},
        {"text_color": "keine-farbe"},
    ],
)
def test_config_rejects_invalid_values(kwargs):
    with pytest.raises(ValueError):
        SplashConfig(**kwargs)


def test_config_requires_keywords():
    with pytest.raises(TypeError):
        SplashConfig(280)  # type: ignore[misc]

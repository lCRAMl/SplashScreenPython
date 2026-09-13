import os
from pathlib import Path

import pytest

# Tests laufen ohne sichtbare Fenster (muss vor dem Erzeugen der QApplication gesetzt sein).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtGui import QColor, QImage  # noqa: E402

from qt_splash import SplashConfig  # noqa: E402


def _make_image(path: Path, width: int = 120, height: int = 80, color: str = "#3366cc") -> Path:
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(color))
    assert image.save(str(path))
    return path


@pytest.fixture
def fast_config() -> SplashConfig:
    """Ohne Animationszeit, damit Tests nicht warten."""
    return SplashConfig(intro_ms=0, settle_ms=0, fade_ms=0)


@pytest.fixture
def png_file(qapp, tmp_path: Path) -> Path:  # noqa: ARG001 – qapp: Qt muss laufen
    return _make_image(tmp_path / "splash.png")


@pytest.fixture
def png_sequence(qapp, tmp_path: Path) -> Path:  # noqa: ARG001
    folder = tmp_path / "frames"
    folder.mkdir()
    # 10 muss nach 2 kommen (natürliche Sortierung)
    for index, color in [(10, "#0000ff"), (1, "#ff0000"), (2, "#00ff00")]:
        _make_image(folder / f"frame_{index}.png", color=color)
    return folder


@pytest.fixture
def animated_webp(qapp, tmp_path: Path) -> Path:  # noqa: ARG001
    image = pytest.importorskip("PIL.Image")
    frames = [image.new("RGBA", (100, 50), (i * 60, 0, 0, 255)) for i in range(4)]
    path = tmp_path / "anim.webp"
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=20, loop=0, lossless=True)
    return path

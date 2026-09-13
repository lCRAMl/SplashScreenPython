import numpy as np
import pytest

pytest.importorskip("cv2")
pytest.importorskip("scipy")

import tracking_core as core  # noqa: E402  (tools/ liegt über pytest.ini_options.pythonpath im Suchpfad)
from PyQt6.QtGui import QColor, QImage  # noqa: E402


def synthetic_video(n: int = 30, size=(240, 180), start=(60.0, 70.0), velocity=(3.0, 1.5)):
    """Glatter Verlauf mit einem texturierten Quadrat, das sich gleichmäßig bewegt."""
    rng = np.random.default_rng(7)
    texture = rng.integers(0, 255, (40, 40)).astype(np.uint8)
    w, h = size
    background = np.tile(np.linspace(90, 160, w, dtype=np.uint8), (h, 1))
    frames, truth = [], []
    for i in range(n):
        frame = background.copy()
        cx, cy = start[0] + velocity[0] * i, start[1] + velocity[1] * i
        x0, y0 = int(round(cx)) - 20, int(round(cy)) - 20
        frame[y0:y0 + 40, x0:x0 + 40] = texture
        frames.append(frame)
        truth.append((x0 + 20.0, y0 + 20.0))
    return frames, np.array(truth)


def test_single_keyframe_tracks_forward_and_backward():
    frames, truth = synthetic_video()
    key = 12
    result = core.track(frames, {key: tuple(truth[key])}, radius=24)
    assert np.abs(result.points - truth).max() < 1.0
    assert result.confidence[key] == 1.0
    assert result.confidence.min() > 0.9


def test_two_keyframes_hit_exactly():
    frames, truth = synthetic_video()
    keys = {3: tuple(truth[3] + (2.0, 0.0)), 25: tuple(truth[25])}  # absichtlich verschoben
    result = core.track(frames, keys, radius=24)
    assert tuple(result.points[3]) == keys[3]
    assert tuple(result.points[25]) == keys[25]
    assert np.abs(result.points[10:20] - truth[10:20]).max() < 2.5


def test_progress_and_cancel():
    frames, truth = synthetic_video(n=10)
    calls = []
    core.track(frames, {0: tuple(truth[0])}, radius=24, progress=lambda d, t: calls.append((d, t)))
    assert calls[-1] == (9, 9)
    with pytest.raises(core.Cancelled):
        core.track(frames, {0: tuple(truth[0])}, radius=24, cancelled=lambda: True)


def test_flat_patch_holds_position():
    frames = [np.full((100, 100), 128, np.uint8) for _ in range(5)]
    result = core.track(frames, {0: (50.0, 50.0)}, radius=20)
    assert np.all(result.points == (50.0, 50.0))
    assert result.confidence[1:].max() == 0.0
    assert core.patch_texture(frames[0], (50, 50), 20) < core.LOW_TEXTURE_STD


def test_smooth_reduces_jitter_but_pins_keyframes():
    rng = np.random.default_rng(1)
    line = np.stack([np.linspace(0, 100, 50), np.full(50, 20.0)], axis=1)
    noisy = line + rng.normal(0, 1.5, line.shape)
    keyframes = {0: (0.0, 20.0), 30: tuple(noisy[30])}
    smoothed = core.smooth(noisy, 5, keyframes)
    assert np.abs(smoothed - line).mean() < np.abs(noisy - line).mean()
    assert tuple(smoothed[0]) == pytest.approx(keyframes[0])
    assert tuple(smoothed[30]) == pytest.approx(keyframes[30])
    assert np.array_equal(core.smooth(noisy, 0), noisy)


def test_gray_array_puts_transparency_on_neutral_gray(qapp):  # noqa: ARG001
    image = QImage(4, 3, QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    image.setPixelColor(1, 1, QColor(255, 255, 255, 255))
    gray = core.gray_array(image)
    assert gray.shape == (3, 4)
    assert gray[0, 0] == core.NEUTRAL_GRAY
    assert gray[1, 1] == 255


def test_load_frames_from_animated_webp(qapp, animated_webp):  # noqa: ARG001
    stack = core.load_frames(animated_webp, display_max=50)
    assert len(stack) == 4
    assert stack.source_size == (100, 50)
    assert stack.gray[0].shape == (50, 100)
    assert stack.display[0].width() == 50


def test_load_frames_from_png_folder(qapp, png_sequence):  # noqa: ARG001
    stack = core.load_frames(png_sequence)
    assert len(stack) == 3

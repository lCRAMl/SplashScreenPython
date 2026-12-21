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


# --- Fläche: vier Ecken -----------------------------------------------------------------

PLATE_SCREWS = [(14, 14), (186, 14), (186, 106), (14, 106)]


def synthetic_plate_video(n: int = 40, size=(320, 240), hide=None):
    """Texturierte Platte mit vier hellen Schrauben, die sich perspektivisch bewegt.

    Sie wandert, wird größer (0,6 → 0,95), dreht sich (−8° → +2°) und richtet sich auf
    (oben anfangs schmaler) – wie das Schild im Pokal-Video. ``hide=(ecke, frames)``
    deckt eine Schraube in diesen Frames mit Hintergrund ab.
    """
    import math

    import cv2

    rng = np.random.default_rng(3)
    plate = cv2.GaussianBlur(rng.integers(60, 200, (120, 200)).astype(np.float32), (0, 0), 2)
    for x, y in PLATE_SCREWS:
        cv2.circle(plate, (x, y), 6, 250, -1)
        cv2.circle(plate, (x, y), 2, 30, -1)
    w, h = size
    background = np.tile(np.linspace(70, 130, w, dtype=np.float32), (h, 1))
    src = np.float32([(0, 0), (200, 0), (200, 120), (0, 120)])
    frames, truth = [], []
    for i in range(n):
        t = i / (n - 1)
        scale, angle = 0.6 + 0.35 * t, math.radians(-8 + 10 * t)
        cx, cy, tilt = 130 + 50 * t, 110 + 15 * t, 0.15 * (1 - t)
        hw, hh = 100 * scale, 60 * scale
        local = [(-hw * (1 - tilt), -hh), (hw * (1 - tilt), -hh), (hw, hh), (-hw, hh)]
        c, s = math.cos(angle), math.sin(angle)
        dst = np.float32([(cx + x * c - y * s, cy + x * s + y * c) for x, y in local])
        m = cv2.getPerspectiveTransform(src, dst)
        warped = cv2.warpPerspective(plate, m, size, flags=cv2.INTER_LINEAR)
        inside = cv2.warpPerspective(np.ones_like(plate), m, size) > 0.5
        frame = np.where(inside, warped, background)
        screws = cv2.perspectiveTransform(np.float32([PLATE_SCREWS]), m)[0]
        if hide is not None and i in hide[1]:
            x, y = screws[hide[0]]
            cv2.circle(frame, (int(x), int(y)), 14, 100, -1)
        frames.append(np.clip(frame, 0, 255).astype(np.uint8))
        truth.append(screws)
    return frames, np.array(truth, dtype=float)


def test_corners_follow_perspective_motion():
    frames, truth = synthetic_plate_video()
    key = 20
    result = core.track_corners(frames, {key: [tuple(p) for p in truth[key]]})
    assert result.quads.shape == (40, 4, 2)
    assert np.abs(result.quads[key] - truth[key]).max() == 0
    assert np.abs(result.quads - truth).max() < 0.3          # über 40 Frames, Größe ×1,6: keine Drift
    assert result.confidence.min() > 0.8


def test_corner_keyframes_are_hit_exactly():
    frames, truth = synthetic_plate_video(n=30)
    keys = {3: [tuple(p) for p in truth[3]], 26: [tuple(p) for p in truth[26]]}
    result = core.track_corners(frames, keys)
    assert np.array_equal(result.quads[3], truth[3])
    assert np.array_equal(result.quads[26], truth[26])
    assert np.abs(result.quads[4:26] - truth[4:26]).max() < 0.3


def test_hidden_corner_is_flagged_and_found_again():
    hidden = range(14, 18)
    frames, truth = synthetic_plate_video(hide=(1, hidden))
    result = core.track_corners(frames, {0: [tuple(p) for p in truth[0]]})
    assert result.confidence[list(hidden), 1].max() < core.LOW_CONFIDENCE
    assert result.confidence[list(hidden), 0].min() > 0.8     # die anderen Ecken stören sich nicht daran
    # verdeckt: aus den drei sichtbaren Ecken geschätzt; danach wieder exakt
    assert np.abs(result.quads[list(hidden), 1] - truth[list(hidden), 1]).max() < 2.0
    assert np.abs(result.quads[18:, 1] - truth[18:, 1]).max() < 0.3


def test_corner_tracking_progress_and_cancel():
    frames, truth = synthetic_plate_video(n=8)
    calls = []
    core.track_corners(frames, {0: [tuple(p) for p in truth[0]]}, progress=lambda d, t: calls.append((d, t)))
    assert calls[-1] == (7, 7)
    with pytest.raises(core.Cancelled):
        core.track_corners(frames, {0: [tuple(p) for p in truth[0]]}, cancelled=lambda: True)
    with pytest.raises(ValueError, match="vier Ecken"):
        core.track_corners(frames, {0: [tuple(p) for p in truth[0][:3]]})


def test_smooth_quads_pins_keyframes():
    frames, truth = synthetic_plate_video(n=30)
    rng = np.random.default_rng(2)
    noisy = truth + rng.normal(0, 0.8, truth.shape)
    keys = {10: [tuple(p) for p in noisy[10]]}
    smoothed = core.smooth_quads(noisy, 4, keys)
    assert np.abs(smoothed - truth).mean() < np.abs(noisy - truth).mean()
    assert smoothed[10] == pytest.approx(noisy[10])


def test_to_surface_inverts_quad_point():
    from qt_splash import quad_point

    quad = [(30.0, 42.0), (71.0, 36.0), (74.0, 62.0), (28.0, 70.0)]
    for u, v in [(0.5, 0.5), (0.1, 0.9), (0.487, 0.022)]:
        assert core.to_surface(quad, quad_point(quad, u, v)) == pytest.approx((u, v), abs=1e-5)


def test_build_project_stores_relative_coordinates(tmp_path):
    frames, truth = synthetic_plate_video(n=5)
    project = core.build_project(tmp_path / "video.webp", (320, 240), truth, {2: truth[2]}, smoothing=3)
    assert project.media == "video.webp"
    assert project.frame_count == 5
    assert project.surface.quads[0][0] == pytest.approx((truth[0][0][0] / 320, truth[0][0][1] / 240))
    assert project.surface.keyframes[2][2] == pytest.approx((truth[2][2][0] / 320, truth[2][2][1] / 240))


def test_load_frames_without_display_images(qapp, animated_webp):  # noqa: ARG001
    stack = core.load_frames(animated_webp, with_display=False)
    assert len(stack) == 4
    assert stack.display == []

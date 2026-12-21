import numpy as np
import pytest

pytest.importorskip("cv2")
pytest.importorskip("scipy")
Image = pytest.importorskip("PIL.Image")

import make_splash_project as cli  # noqa: E402
from qt_splash import TrackData, load_project, project_path, quad_point, save_track, sidecar_path  # noqa: E402
from test_tracking_core import synthetic_plate_video  # noqa: E402

KEY = 6


@pytest.fixture
def plate_webp(qapp, tmp_path):  # noqa: ARG001 – QImageReader braucht Qt
    frames, truth = synthetic_plate_video(n=12)
    images = [Image.fromarray(f).convert("RGBA") for f in frames]
    path = tmp_path / "plate.webp"
    images[0].save(path, save_all=True, append_images=images[1:], duration=40, loop=0, lossless=True)
    return path, truth


def _corner_args(truth):
    return ["--frame", str(KEY), "--corners", *[f"{x},{y}" for x, y in truth[KEY]]]


def test_writes_project_next_to_video(plate_webp, capsys):
    path, truth = plate_webp
    assert cli.main([str(path), *_corner_args(truth)]) == 0
    project = load_project(project_path(path))
    assert project.frame_count == 12
    assert project.source_size == (320, 240)
    assert project.anchor == (0.5, 0.5)
    quads = np.array(project.surface.quads) * (320, 240)
    assert np.abs(quads - truth).max() < 0.5
    assert np.array(project.surface.keyframes[KEY]) * (320, 240) == pytest.approx(truth[KEY], abs=1e-3)
    assert "Mitte der Fläche" in capsys.readouterr().out


def test_anchor_is_taken_over_from_track_file(plate_webp):
    path, truth = plate_webp
    # bisheriger Anker: Mitte der Oberkante der Platte in Frame KEY
    quad = [(x / 320, y / 240) for x, y in truth[KEY]]
    x, y = quad_point(quad, 0.5, 0.0)
    save_track(TrackData(frame_count=12, points=((x, y),) * 12), sidecar_path(path))

    assert cli.main([str(path), *_corner_args(truth)]) == 0
    assert load_project(project_path(path)).anchor == pytest.approx((0.5, 0.0), abs=1e-4)


def test_explicit_anchor_and_output(plate_webp, tmp_path):
    path, truth = plate_webp
    out = tmp_path / "woanders.splash.json"
    assert cli.main([str(path), *_corner_args(truth), "--anchor", "0.3,0.7", "--out", str(out)]) == 0
    assert load_project(out).anchor == pytest.approx((0.3, 0.7))
    assert not project_path(path).exists()


def test_frame_outside_video_is_refused(plate_webp, capsys):
    path, truth = plate_webp
    args = [str(path), "--frame", "99", "--corners", *[f"{x},{y}" for x, y in truth[KEY]]]
    assert cli.main(args) == 2
    assert "außerhalb" in capsys.readouterr().out


def test_bad_corner_syntax_is_rejected(plate_webp):
    path, _ = plate_webp
    with pytest.raises(SystemExit):
        cli.parse_args([str(path), "--frame", "0", "--corners", "1;2", "3,4", "5,6", "7,8"])

import math

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")
Image = pytest.importorskip("PIL.Image")

from qt_splash import SplashProject, SurfaceTrack, load_project, save_project  # noqa: E402
from qt_splash.bake import (  # noqa: E402
    FONTS,
    BakeError,
    TextContent,
    TextSpec,
    analyse,
    layout_text,
    load_font,
    suggest,
    surface_crops,
)
from qt_splash.bake import preview  # noqa: E402
from qt_splash.bake.render import TECHNIQUES, Look, SurfaceRenderer  # noqa: E402
from qt_splash.bake.settings import look, suggested_settings, text_spec, with_settings  # noqa: E402

PLATE = (200, 120)                       # Breite, Höhe der Platte in ihren eigenen Pixeln
SIZE = (320, 240)
CONTENT = TextContent("Gallery Downloader", "v2.9.7", ("2026-12-21 21:01",), "Commit 68dd390")


def make_video(path, n=12, *, color=(205, 165, 80), logo=False, occluder=(), blurred=(), noise=0.0, light=None):
    """Goldene Platte, die sich perspektivisch bewegt; Sollwerte bekannt.

    logo: dunkle Striche im linken Drittel · occluder: Frames mit „Finger“ (Hautfarbe) ·
    blurred: Frames mit σ = 1,5 · noise: σ des Rauschens (0..255) · light: Helligkeit je Frame.
    """
    rng = np.random.default_rng(5)
    w, h = PLATE
    texture = cv2.GaussianBlur(rng.normal(0, 10, (h, w)).astype(np.float32), (0, 0), 1.2)
    plate = np.clip(np.float32(color)[None, None] + texture[..., None], 0, 255)
    if logo:
        for k in range(4):
            cv2.line(plate, (20 + 9 * k, 25), (45 + 5 * k, 95), (60, 45, 25), 3)
    src = np.float32([(0, 0), (w, 0), (w, h), (0, h)])
    frames, quads = [], []
    for i in range(n):
        t = i / max(n - 1, 1)
        scale, angle = 0.75 + 0.2 * t, math.radians(-6 + 8 * t)
        cx, cy, tilt = 150 + 30 * t, 120 + 8 * t, 0.12 * (1 - t)
        hw, hh = w / 2 * scale, h / 2 * scale
        local = [(-hw * (1 - tilt), -hh), (hw * (1 - tilt), -hh), (hw, hh), (-hw, hh)]
        c, s = math.cos(angle), math.sin(angle)
        dst = np.float32([(cx + x * c - y * s, cy + x * s + y * c) for x, y in local])
        m = cv2.getPerspectiveTransform(src, dst)
        lit = plate * (light[i] if light is not None else 1.0)
        warped = cv2.warpPerspective(lit, m, SIZE, flags=cv2.INTER_LINEAR)
        inside = cv2.warpPerspective(np.ones((h, w), np.float32), m, SIZE) > 0.5
        frame = np.where(inside[..., None], warped, np.float32([45, 45, 50]))
        if i in occluder:
            cv2.circle(frame, (int(cx), int(cy)), 22, (225, 160, 135), -1)
        if i in blurred:
            frame = cv2.GaussianBlur(frame, (0, 0), 1.5)
        if noise:
            frame = frame + rng.normal(0, noise, frame.shape)
        rgba = np.dstack([np.clip(frame, 0, 255), np.full(frame.shape[:2], 255)]).astype(np.uint8)
        frames.append(Image.fromarray(rgba, "RGBA"))
        quads.append(dst)
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=40, loop=0, lossless=True)
    quads = np.array(quads, dtype=float)
    project = SplashProject(
        media=path.name, source_size=SIZE,
        surface=SurfaceTrack(frame_count=n, quads=tuple(tuple(map(tuple, q / SIZE)) for q in quads)),
    )
    return path, project, quads


@pytest.fixture
def plate(tmp_path):
    return make_video(tmp_path / "plate.webp")


# --- Schriften und Text ------------------------------------------------------------

def test_bundled_fonts_have_license_and_load():
    for face in FONTS.values():
        assert face.path.is_file()
        assert "SIL Open Font License" in (face.path.parent / "OFL.txt").read_text(encoding="utf-8")
        assert load_font(face.id, 20).getlength("Abc") > 0


def test_variable_weight_changes_width():
    assert load_font("montserrat", 40, 900).getlength("Gallery") > load_font("montserrat", 40, 100).getlength("Gallery")


def test_font_by_path_and_unknown_font():
    assert load_font(str(FONTS["marcellus"].path), 12).getlength("A") > 0
    with pytest.raises(ValueError, match="nicht lesbar"):
        load_font("gibts-nicht", 12)


def test_content_entries_in_splash_order():
    assert CONTENT.entries() == [
        ("Gallery Downloader", "title"), ("Version v2.9.7", "body"), ("2026-12-21 21:01", "body"), ("Commit 68dd390", "link"),
    ]
    assert TextContent("App", lines=("", " ")).entries() == [("App", "title")]


def test_text_spec_roundtrip_and_validation():
    spec = TextSpec(font="ebgaramond", area=(0.2, 0.1, 0.9, 0.9), uppercase=True)
    assert TextSpec.from_dict({**spec.to_dict(), "unbekannt": 1}) == spec
    assert TextSpec.from_dict(None) == TextSpec()
    with pytest.raises(ValueError, match="area"):
        TextSpec(area=(0.5, 0.1, 0.4, 0.9))
    with pytest.raises(ValueError, match="align"):
        TextSpec(align="mitte")


def test_layout_fits_area_and_shrinks_for_longer_text():
    size = (800, 300)
    spec = TextSpec(area=(0.1, 0.1, 0.9, 0.9))
    short = layout_text(CONTENT, spec, size)
    longer = layout_text(TextContent("Gallery Downloader Extended Edition", "v12.345.6789"), spec, size)
    assert longer.title_px < short.title_px
    ys, xs = np.nonzero(short.mask > 0.5)
    assert xs.min() >= 0.1 * 800 - 2 and xs.max() <= 0.9 * 800 + 2
    assert ys.min() >= 0.1 * 300 - 2 and ys.max() <= 0.9 * 300 + 2
    assert short.link_box() == short.lines[-1].box


def test_layout_respects_max_size_and_reports_overflow():
    capped = layout_text(TextContent("A"), TextSpec(max_size=0.2), (400, 200))
    assert capped.title_px == pytest.approx(0.2 * 200)
    tiny = layout_text(CONTENT, TextSpec(area=(0.0, 0.0, 0.01, 0.01)), (400, 200))
    assert not tiny.fits


def test_layout_options():
    size = (800, 300)
    plain = layout_text(TextContent("Gallery"), TextSpec(max_size=0.3), size)
    spaced = layout_text(TextContent("Gallery"), TextSpec(max_size=0.3, letter_spacing=0.2), size)
    upper = layout_text(TextContent("Gallery"), TextSpec(max_size=0.3, uppercase=True), size)
    left = layout_text(TextContent("Gallery"), TextSpec(max_size=0.3, align="left"), size)
    width = lambda layout: layout.lines[0].box[2] - layout.lines[0].box[0]  # noqa: E731
    assert width(spaced) > width(plain)
    assert upper.lines[0].text == "GALLERY"
    assert left.lines[0].box[0] == pytest.approx(TextSpec().area[0] * 800)


# --- Frames und Analyse ---------------------------------------------------------------

def test_surface_crops_keep_only_the_surface(plate):
    path, project, quads = plate
    crops = surface_crops(path, project)
    assert len(crops) == 12
    for crop, quad in zip(crops, quads):
        h, w = crop.rgba.shape[:2]
        local = crop.local_quad
        assert np.allclose(local + crop.origin, quad)
        assert local.min() >= 0 and local[:, 0].max() <= w and local[:, 1].max() <= h
        assert w < SIZE[0] or h < SIZE[1]


def test_surface_crops_check_size_and_count(plate):
    path, project, _ = plate
    from dataclasses import replace
    with pytest.raises(BakeError, match="erwartet"):
        surface_crops(path, replace(project, source_size=(100, 100)))
    longer = replace(project, surface=SurfaceTrack(frame_count=13, quads=project.surface.quads + project.surface.quads[:1]))
    with pytest.raises(BakeError, match="13"):
        surface_crops(path, longer)


def test_analysis_measures_the_surface(tmp_path):
    light = [1.0] * 12
    light[5] = 1.25
    path, project, quads = make_video(tmp_path / "v.webp", blurred=(8,), noise=2.0, light=light)
    a = analyse(surface_crops(path, project))
    assert a.aspect == pytest.approx(PLATE[0] / PLATE[1], rel=0.06)
    assert a.light[5].mean() > 1.15 * a.light[4].mean()               # Licht je Frame
    assert a.blur_equivalent[8] > 0.8 > a.blur_equivalent[4]           # unscharfer Frame erkannt
    assert 1.0 / 255 < float(np.median(a.noise)) < 4.0 / 255           # Rauschen in der richtigen Größenordnung
    speed = np.linalg.norm(a.motion, axis=1)
    assert speed[3] == pytest.approx(np.linalg.norm(quads[4].mean(0) - quads[2].mean(0)) / 2, rel=0.2)
    assert a.clean.shape[:2] == (a.size[1], a.size[0])
    assert a.clean.mean(axis=(0, 1)) == pytest.approx(np.float32([205, 165, 80]) / 255, abs=0.06)


def test_suggestions_for_matte_gold_card_with_logo(tmp_path):
    path, project, _ = make_video(tmp_path / "card.webp", logo=True)
    s = suggest(analyse(surface_crops(path, project)))
    assert s.technique == "print"
    assert s.occlusion
    assert s.area[0] > 0.3                         # Text rechts vom Logo
    assert s.font in FONTS


def test_suggestions_for_dark_surface(tmp_path):
    path, project, _ = make_video(tmp_path / "dark.webp", color=(40, 30, 50))
    s = suggest(analyse(surface_crops(path, project)))
    assert s.technique == "foil"


# --- Rendern --------------------------------------------------------------------------

def _renderer(path, project, **look_changes):
    crops = surface_crops(path, project)
    a = analyse(crops)
    look_ = Look(**{"technique": "print", "color": "#20140a", **look_changes})
    return crops, SurfaceRenderer(a, CONTENT, TextSpec(font="ebgaramond"), look_)


def _inside(crop, shrink=0.0):
    from qt_splash.bake.analysis import _quad_mask
    return _quad_mask(crop.rgba.shape[:2], crop.local_quad, shrink)


@pytest.mark.parametrize("technique", list(TECHNIQUES))
def test_every_technique_changes_only_the_surface(plate, technique):
    path, project, _ = plate
    crops, renderer = _renderer(path, project, technique=technique, color="#d4af37" if technique == "foil" else "#20140a")
    crop = crops[6]
    rendered = renderer.render(crop)
    diff = np.abs(rendered.rgba.astype(int) - crop.rgba.astype(int)).max(axis=2)
    outside = ~_inside(crop, -0.05)
    assert diff[outside].max() <= 1
    assert (diff > 8).sum() > 200                  # Schrift sichtbar
    assert np.array_equal(rendered.rgba[..., 3], crop.rgba[..., 3])


def test_print_darkens_and_is_deterministic(plate):
    path, project, _ = plate
    crops, renderer = _renderer(path, project)
    first, again = renderer.render(crops[3]), renderer.render(crops[3])
    assert np.array_equal(first.rgba, again.rgba)
    assert first.rgba[..., :3].astype(int).sum() < crops[3].rgba[..., :3].astype(int).sum()


def test_link_quad_lies_on_the_surface(plate):
    path, project, quads = plate
    crops, renderer = _renderer(path, project)
    for index in (0, 11):
        link = renderer.render(crops[index]).link_quad
        assert link.shape == (4, 2)
        contour = quads[index].astype(np.float32)
        assert all(cv2.pointPolygonTest(contour, tuple(map(float, p)), False) >= 0 for p in link)
        assert link[:, 1].mean() > quads[index][:, 1].mean()     # Link ist die unterste Zeile


def test_occluder_hides_the_text(tmp_path):
    path, project, _ = make_video(tmp_path / "finger.webp", occluder=(6,))
    crops, renderer = _renderer(path, project, occlusion=True)
    rendered = renderer.render(crops[6])
    finger = np.all(np.abs(crops[6].rgba[..., :3].astype(int) - (225, 160, 135)) < 12, axis=2)
    finger = cv2.erode(finger.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
    assert finger.sum() > 100
    assert np.abs(rendered.rgba[finger].astype(int) - crops[6].rgba[finger].astype(int)).max() <= 2
    assert rendered.occluded > 0.02
    no_finger = renderer.render(crops[5])
    assert no_finger.occluded == 0.0


# --- Einstellungen im Projekt und Vorschau -----------------------------------------------

def test_settings_roundtrip_in_project(plate, tmp_path):
    _, project, _ = plate
    assert text_spec(project) is None and look(project) is None
    spec, look_ = TextSpec(font="cinzel", uppercase=True), Look(technique="foil", color="#c8ccd2")
    saved = load_project(save_project(with_settings(project, spec, look_), tmp_path / "p.splash.json"))
    assert text_spec(saved) == spec
    assert look(saved) == look_


def test_look_validation():
    with pytest.raises(ValueError, match="technique"):
        Look(technique="laser")
    with pytest.raises(ValueError, match="Farbe"):
        Look(color="keine-farbe")
    assert Look.from_dict(Look(depth=0.5).to_dict()) == Look(depth=0.5)


def test_suggested_settings(tmp_path):
    path, project, _ = make_video(tmp_path / "card.webp", logo=True)
    spec, look_ = suggested_settings(suggest(analyse(surface_crops(path, project))))
    assert look_.technique == "print" and look_.occlusion
    assert spec.area[0] > 0.3


def test_preview_command_line(plate, tmp_path, capsys):
    path, project, _ = plate
    project_file = save_project(project, tmp_path / "plate.splash.json")
    out = tmp_path / "vorschau.png"
    code = preview.main([str(project_file), "--frames", "0,11", "--out", str(out), "--technique", "deboss", "--save"])
    assert code == 0
    with Image.open(out) as image:
        assert image.size == (2 * preview.TILE[0], preview.TILE[1])
    text = capsys.readouterr().out
    assert "Vorschlag:" in text and "Lesbarkeit" in text
    assert look(load_project(project_file)).technique == "deboss"


def test_preview_reports_problems(tmp_path, capsys):
    assert preview.main([str(tmp_path / "fehlt.splash.json")]) == 2
    assert "✖" in capsys.readouterr().out

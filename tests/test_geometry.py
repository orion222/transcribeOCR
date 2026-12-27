import pytest
from PIL import Image

from scoreocr.stages.geometry import (
    GeometryConfidenceError,
    detect_page_geometry,
)
from tests.conftest import LEDGER_REACH


def test_detects_two_systems_four_measures(synthetic_page):
    geo = detect_page_geometry(synthetic_page, "p01")
    assert len(geo.systems) == 2
    for system in geo.systems:
        assert len(system.staves) == 2
        assert all(len(s.line_ys) == 5 for s in system.staves)
        assert len(system.barline_xs) == 5   # 4 measures
        assert len(system.measure_numbers) == 4


def test_measure_numbers_continue_across_systems(synthetic_page):
    geo = detect_page_geometry(synthetic_page, "p01")
    assert geo.systems[0].measure_numbers == [1, 2, 3, 4]
    assert geo.systems[1].measure_numbers == [5, 6, 7, 8]


def test_inter_staff_brackets_are_not_staff_lines(synthetic_page_with_brackets):
    """Short collinear marks must not sum into a phantom staff line.

    Engraved scores put tuplet/pedal brackets in the gap between the staves of a
    grand staff, one per measure and all on the same row. Scoring a row by total
    dark pixels counts them as a single line spanning half the page, which
    yields a staff-line count that is not a multiple of 5.
    """
    geo = detect_page_geometry(synthetic_page_with_brackets, "p01")
    assert len(geo.systems) == 2
    for system in geo.systems:
        assert [len(s.line_ys) for s in system.staves] == [5, 5]


def test_stacked_stems_are_not_barlines(synthetic_page_with_stems):
    """Vertically stacked collinear marks must not sum into a phantom barline.

    A treble stem above a bass stem at the same x inks more of the system band
    than a barline threshold allows for, without ever forming a barline's
    continuous run. Counting it splits one measure into two, which silently
    shifts every measure number after it.
    """
    geo = detect_page_geometry(synthetic_page_with_stems, "p01")
    for system in geo.systems:
        assert len(system.barline_xs) == 5   # 4 measures
        assert len(system.measure_numbers) == 4
    assert geo.systems[1].measure_numbers == [5, 6, 7, 8]


def test_content_bounds_reach_past_ledger_notes(synthetic_page_with_ledger_notes):
    """A system's content bounds have to follow the ink, not a fixed margin.

    `top` and `bottom` are the outermost staff lines, but notes live outside
    them: ledger lines, high and low noteheads, stems and beams. How far out
    scales with the page's staff spacing, so no constant number of pixels can
    hold them all — one that fits a 300 DPI scan shears the notes off a larger
    one.
    """
    geo = detect_page_geometry(synthetic_page_with_ledger_notes, "p01")
    for system in geo.systems:
        assert system.content_top <= system.top - LEDGER_REACH
        assert system.content_bottom >= system.bottom + LEDGER_REACH


def test_content_bounds_stop_before_the_neighbouring_system(synthetic_page_with_ledger_notes):
    """Following the ink must not let one system swallow the next."""
    geo = detect_page_geometry(synthetic_page_with_ledger_notes, "p01")
    upper, lower = geo.systems
    assert upper.content_bottom < lower.top
    assert lower.content_top > upper.bottom
    for system in geo.systems:
        assert 0 <= system.content_top < system.top
        assert system.bottom < system.content_bottom < geo.height


def test_content_bounds_are_measured_not_configured(synthetic_page_mixed_scale):
    """Two systems on one page, sharing no dimension, must crop differently.

    Neither how big a staff is nor how far its notes reach outside it can be
    known ahead of time, so both are read off the page: the spacing from the
    system's own staff lines, the reach by following the ink. Any constant
    number of pixels fits at most one of these two systems.
    """
    geo = detect_page_geometry(synthetic_page_mixed_scale, "p01")
    small, large = geo.systems
    assert (small.staff_spacing, large.staff_spacing) == (8.0, 16.0)
    for system, ledger_lines in ((small, 2), (large, 6)):
        for reach in (system.top - system.content_top,
                      system.content_bottom - system.bottom):
            assert reach / system.staff_spacing >= ledger_lines
    # And the difference is real, not the same margin twice over.
    assert (large.top - large.content_top) > 3 * (small.top - small.content_top)


def test_blank_page_raises(tmp_path):
    blank = tmp_path / "blank.png"
    Image.new("L", (1200, 800), color=255).save(blank)
    with pytest.raises(GeometryConfidenceError):
        detect_page_geometry(blank, "p01")


def _degraded_page(tmp_path, image, sigma, noise):
    import cv2
    import numpy as np

    # Simulate thin printed strokes before scanning.
    thin = cv2.dilate(np.asarray(image), np.ones((2, 1), np.uint8))
    gray = cv2.GaussianBlur(thin, (0, 0), sigma)
    noisy = gray + np.random.default_rng(123).normal(0, noise, gray.shape)
    path = tmp_path / "scan.jpg"
    assert cv2.imwrite(str(path), noisy.clip(0, 255).astype(np.uint8),
                       [cv2.IMWRITE_JPEG_QUALITY, 30])
    return path


@pytest.mark.parametrize("sigma,noise", [(1.25, 14), (1.8, 22)])
def test_degraded_page_keeps_staff_and_bar_positions(tmp_path, sigma, noise):
    from tests.conftest import draw_page

    page = draw_page(inter_staff_brackets=True, stacked_stems=True, ledger_notes=True)
    path = _degraded_page(tmp_path, page, sigma, noise)
    geo = detect_page_geometry(path, "scan")
    assert len(geo.systems) == 2
    for system, top in zip(geo.systems, (200, 500)):
        assert system.barline_xs == pytest.approx([101, 351, 601, 851, 1101], abs=2)
        for staff, start in zip(system.staves, (top, top + 120)):
            assert staff.line_ys == pytest.approx([start + 12*i for i in range(5)], abs=2)


def test_degraded_noise_is_not_a_score(tmp_path):
    path = _degraded_page(tmp_path, Image.new("L", (960, 320), 255), 1.8, 22)
    with pytest.raises(GeometryConfidenceError):
        detect_page_geometry(path, "noise")


@pytest.mark.parametrize("irregular", [True, False])
def test_faint_lines_still_require_regular_spacing_and_barlines(tmp_path, irregular):
    from PIL import ImageDraw

    image = Image.new("L", (960, 320), 255)
    draw = ImageDraw.Draw(image)
    # Dark ink dominates Otsu, leaving the faint ruling for the recovery pass.
    draw.rectangle((20, 10, 200, 40), fill=0)
    for top in (60, 204):
        for dy in (0, 12, 24, 36, 55 if irregular else 48):
            draw.line((40, top + dy, 920, top + dy), fill=210)
    if not irregular:
        draw.line((40, 60, 40, 252), fill=0, width=3)
    else:
        for x in (40, 920):
            draw.line((x, 60, x, 259), fill=0, width=3)
    path = tmp_path / "ruled.png"
    image.save(path)
    with pytest.raises(GeometryConfidenceError, match="irregular spacing" if irregular else "barlines"):
        detect_page_geometry(path, "ruled")


def test_recovery_ignores_extra_stroke_before_first_bar(tmp_path):
    from PIL import ImageDraw

    image = Image.new("L", (960, 320), 255)
    draw = ImageDraw.Draw(image)
    for top in (60, 204):
        for y in range(top, top + 49, 12):
            draw.line((40, y, 920, y), fill=210)
    draw.line((60, 150, 890, 150), fill=210)
    for x in (28, 40, 480, 920):
        draw.line((x, 60, x, 252), fill=0, width=3)
    path = tmp_path / "brace.png"
    image.save(path)
    assert detect_page_geometry(path, "p").systems[0].barline_xs == [40, 480, 920]

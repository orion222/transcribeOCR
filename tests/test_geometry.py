import pytest
from PIL import Image

from scoreocr.stages.geometry import (
    GeometryConfidenceError, detect_page_geometry,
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

import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

from scoreocr.pitch_probe import Report, main, probe
from scoreocr.stages.geometry import detect_page_geometry


@pytest.fixture
def page(tmp_path, synthetic_page_with_ledger_notes):
    source = tmp_path / "source.png"
    synthetic_page_with_ledger_notes.rename(source)
    geo = detect_page_geometry(source, "p01")
    (tmp_path / "geometry.json").write_text(geo.model_dump_json())
    return tmp_path


def test_lines_stems_and_ledger_notes(page):
    assert len(probe(page).heads) == 4
    source = page / "source.png"
    image = cv2.imread(str(source), cv2.IMREAD_GRAYSCALE)
    for x, y in [(200, 248), (500, 338), (900, 500)]:
        cv2.ellipse(image, (x, y), (7, 5), -15, 0, 360, 0, -1)
        cv2.line(image, (x + 7, y), (x + 7, y - 35), 0, 2)
    cv2.imwrite(str(source), image)
    heads = probe(page, "treble", "bass").heads
    assert sorted((h.measure, h.staff, h.position, h.pitch) for h in heads) == sorted([
        (1, "upper", 0, "E4"),
        (2, "upper", 14, "E6"), (2, "lower", -6, "A1"),
        (2, "lower", 5, "E3"),
        (6, "upper", 14, "E6"), (6, "lower", -6, "A1"),
        (8, "upper", 8, "F5"),
    ])


def test_mask_cli(page, monkeypatch, capsys):
    mask = np.zeros((800, 1200), np.uint8)
    for x, value in [(250, 128), (450, 127)]:
        cv2.ellipse(mask, (x, 218), (7, 5), 0, 0, 360, value, -1)
    path = page / "heads.png"
    cv2.imwrite(str(path), mask)
    before = {p: p.read_bytes() for p in page.iterdir()}
    monkeypatch.setattr(sys, "argv", ["probe", str(page), "--mask", str(path)])
    main()
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.detector == "mask"
    head, = report.heads
    assert head.pitch is None and head.position == 5
    assert head.center == pytest.approx((250, 218), abs=0.2)
    assert head.box == (243, 213, 258, 224)
    assert 0 < head.confidence <= 1
    assert before == {p: p.read_bytes() for p in page.iterdir()}


@pytest.mark.parametrize("shape,dtype", [
    ((800, 1200, 3), np.uint8), ((800, 1200), np.uint16), ((400, 600), np.uint8),
])
def test_reject_incompatible_masks(page, shape, dtype):
    path = page / "mask.png"
    cv2.imwrite(str(path), np.zeros(shape, dtype))
    with pytest.raises(ValueError, match="grayscale"):
        probe(page, mask=path)


def test_mask_uses_source_ledger_evidence_and_rejects_gaps(page):
    # A head in the space beyond a ledger needs the line underneath.
    source = page / "source.png"
    image = cv2.imread(str(source), 0)
    mask = np.zeros_like(image)
    for x, y in [(240, 182), (520, 182), (650, 170)]:
        cv2.ellipse(mask, (x, y), (7, 5), 0, 0, 360, 255, -1)
    for x, y in [(240, 188), (650, 176)]:
        cv2.line(image, (x - 12, y), (x + 12, y), 0, 2)
    cv2.imwrite(str(source), image)
    cv2.imwrite(str(page / "mask.png"), mask)
    head, = probe(page, "treble", "bass", page / "mask.png").heads
    assert head.position == 11 and head.pitch == "B5"


def test_between_staves_has_only_one_owner(page):
    source = page / "source.png"
    image = cv2.imread(str(source), 0)
    for y in range(260, 320, 12):
        cv2.line(image, (238, y), (262, y), 0, 2)
    cv2.ellipse(image, (250, 272), (7, 5), 0, 0, 360, 0, -1)
    cv2.imwrite(str(source), image)
    head, = [h for h in probe(page, "treble", "bass").heads if h.measure == 1]
    assert (head.staff, head.position, head.pitch) == ("upper", -4, "A3")


def test_six_ledger_lines_and_adjacent_space_are_the_limit(page):
    source = page / "source.png"
    image = cv2.imread(str(source), 0)
    mask = np.zeros_like(image)
    for x, y in [(200, 122), (300, 116)]:
        for line in range(188, 115, -12):
            cv2.line(image, (x - 12, line), (x + 12, line), 0, 2)
        cv2.ellipse(mask, (x, y), (7, 5), 0, 0, 360, 255, -1)
    cv2.imwrite(str(source), image)
    cv2.imwrite(str(page / "mask.png"), mask)
    head, = probe(page, "treble", "bass", page / "mask.png").heads
    assert (head.position, head.pitch) == (21, "E7")


def test_in_staff_threshold_ignores_ledger_margins(tmp_path):
    from scoreocr.recognition_benchmark import degrade, fixture

    image, truth = fixture(42)
    source = tmp_path / "source.png"
    cv2.imwrite(str(source), degrade(image, "severe", 42))
    geo = detect_page_geometry(source, "p01")
    (tmp_path / "geometry.json").write_text(geo.model_dump_json())
    assert len(probe(tmp_path).heads) == len(truth)


def test_auto_clef_change_and_carry(page):
    from scoreocr import pitch_probe

    source = page / "source.png"
    image = cv2.imread(str(source), 0)
    glyph = cv2.imread(str(Path(pitch_probe.__file__).with_name("treble.png")), 0)
    small = cv2.resize(glyph, (24, 63), interpolation=cv2.INTER_AREA)
    # Lower staff G line at 356, with the anchor 63% down the sign.
    region = image[316:379, 388:412]
    np.minimum(region, 255 - small, out=region)
    cv2.imwrite(str(source), image)
    mask = np.zeros_like(image)
    for center in [(250, 368), (600, 368), (600, 668), (600, 248)]:
        cv2.ellipse(mask, center, (7, 5), -15, 0, 360, 255, -1)
    path = page / "mask.png"
    cv2.imwrite(str(path), mask)
    report = probe(page, "auto", "auto", path)
    assert [e.clef for e in report.clef_events] == ["treble"]
    assert [h.pitch for h in report.heads] == ["G2", "E4", "E4", "E4"]
    assert [h.pitch for h in probe(page, None, "bass", path).heads] == [
        "G2", None, "G2", "G2"
    ]


def test_full_size_bass_on_upper_staff(page):
    from scoreocr import pitch_probe

    source = page / "source.png"
    image = cv2.imread(str(source), 0)
    glyph = cv2.imread(str(Path(pitch_probe.__file__).with_name("bass.png")), 0)
    region = image[199:243, 120:154]
    np.minimum(region, 255 - cv2.resize(glyph, (34, 44)), out=region)
    cv2.imwrite(str(source), image)
    report = probe(page, "auto", "auto")
    assert [(e.system, e.staff, e.clef) for e in report.clef_events] == [
        (1, "upper", "bass")
    ]
    assert [h.pitch for h in report.heads if h.position == 14] == ["G4", "G4"]

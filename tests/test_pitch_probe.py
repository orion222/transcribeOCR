import sys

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
    assert probe(page).heads == []
    source = page / "source.png"
    image = cv2.imread(str(source), cv2.IMREAD_GRAYSCALE)
    for x, y in [(200, 248), (500, 338), (900, 500)]:
        cv2.ellipse(image, (x, y), (7, 5), -15, 0, 360, 0, -1)
        cv2.line(image, (x + 7, y), (x + 7, y - 35), 0, 2)
    cv2.imwrite(str(source), image)
    heads = probe(page, "treble", "bass").heads
    assert [(h.measure, h.staff, h.position, h.pitch) for h in heads] == [
        (1, "upper", 0, "E4"), (2, "lower", 5, "E3"), (8, "upper", 8, "F5"),
    ]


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
